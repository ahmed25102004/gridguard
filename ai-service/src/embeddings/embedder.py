import hashlib
import logging
import math
import re
import time
from abc import ABC, abstractmethod
from typing import List, Optional
from ..config import settings
from ..schemas.document import DocumentChunk


logger = logging.getLogger(__name__)


_RATE_LIMIT_MARKERS = ("429", "quota", "rate limit", "rate-limit", "resourceexhausted", "resource exhausted")


def _is_rate_limit_error(exc: Exception) -> bool:
    """Detect provider throttling / quota errors without depending on SDK-specific types."""
    text = f"{type(exc).__name__} {exc}".lower()
    return any(marker in text for marker in _RATE_LIMIT_MARKERS)


class BaseEmbedder(ABC):
    """
    Abstract interface for generating vector embeddings from text strings.

    Every concrete embedder declares a stable `model_id` and output `dimension`.
    The vector store uses these to refuse mixing embeddings produced by different
    models: a silent model/dimension mismatch would corrupt cosine ranking and
    make document embeddings incomparable with query embeddings.
    """

    model_id: str = "unknown"
    dimension: Optional[int] = None

    @abstractmethod
    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        """Generate vector embeddings for a batch of text chunks."""
        pass

    @abstractmethod
    def embed_query(self, text: str) -> List[float]:
        """Generate a vector embedding for a single search query."""
        pass


class MockEmbedder(BaseEmbedder):
    """
    Deterministic pseudo-embedding generator producing unit-normalized 384-dimensional vectors.
    Useful for unit tests, offline development, and CI/CD pipelines without external API costs.
    """

    def __init__(self, dimension: int = 384):
        self.dimension = dimension
        self.model_id = f"mock-sha256-{dimension}"

    def _generate_vector(self, text: str) -> List[float]:
        cleaned = text.strip().lower()
        if not cleaned:
            return [0.0] * self.dimension

        # Generate deterministic floats seeded from sha256 of text tokens
        words = re.findall(r"\w+", cleaned)
        vector = [0.0] * self.dimension

        for word in words:
            h = hashlib.sha256(word.encode("utf-8")).digest()
            for j in range(self.dimension):
                byte_val = h[j % len(h)]
                val = (byte_val - 128) / 128.0
                vector[j] += val

        # Normalize to unit length (L2 norm) for cosine distance
        norm = math.sqrt(sum(x * x for x in vector))
        if norm > 0:
            return [x / norm for x in vector]
        return [1.0 / math.sqrt(self.dimension)] * self.dimension

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        return [self._generate_vector(t) for t in texts]

    def embed_query(self, text: str) -> List[float]:
        return self._generate_vector(text)


class GeminiEmbedder(BaseEmbedder):
    """
    Embedding generator using Google Gemini's embedding model
    (configured via EMBEDDING_MODEL_NAME, default `models/gemini-embedding-001`).

    Requests are throttled and retried with exponential backoff so that bulk manual
    ingestion respects provider per-minute quota limits (e.g. the Gemini free tier
    caps `embed_content` at 100 requests/minute) instead of aborting mid-ingestion.
    """

    def __init__(self, api_key: Optional[str] = None, model_name: Optional[str] = None):
        self.api_key = api_key or settings.GEMINI_API_KEY
        self.model_name = model_name or settings.EMBEDDING_MODEL_NAME
        # gemini-embedding-001 emits 3072-dim vectors; identity is pinned so the
        # vector store can detect a provider/model switch against a persisted index.
        self.dimension = 3072
        self.model_id = self.model_name

        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is not configured in settings or environment.")

        self.batch_size = max(1, int(settings.EMBEDDING_BATCH_SIZE))
        self.min_interval_sec = max(0.0, float(settings.EMBEDDING_MIN_INTERVAL_SEC))
        self.max_retries = max(0, int(settings.EMBEDDING_MAX_RETRIES))
        self.retry_base_delay_sec = max(0.0, float(settings.EMBEDDING_RETRY_BASE_DELAY_SEC))
        self._last_request_ts = 0.0

        try:
            from google import genai
            from google.genai import types

            self._genai_types = types
            self._client = genai.Client(api_key=self.api_key)
        except ImportError:
            raise ImportError(
                "google-genai package is required for Gemini embeddings. "
                "Install it using: pip install google-genai"
            )

    def _throttle(self, n_items: int) -> None:
        """Rate-limit outbound calls so bulk ingestion stays within provider quotas."""
        if self.min_interval_sec <= 0:
            return
        target = self._last_request_ts + self.min_interval_sec * max(1, n_items)
        now = time.monotonic()
        if now < target:
            time.sleep(target - now)
        self._last_request_ts = time.monotonic()

    def _embed_batch(self, batch: List[str], task_type: str) -> List[List[float]]:
        """Embed one batch with throttling and exponential-backoff retry on quota errors."""
        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            self._throttle(len(batch))
            try:
                response = self._client.models.embed_content(
                    model=self.model_name,
                    contents=batch,
                    config=self._genai_types.EmbedContentConfig(task_type=task_type),
                )
                results: List[List[float]] = []
                for item in getattr(response, "embeddings", None) or []:
                    vals = getattr(item, "values", None)
                    if vals is None and isinstance(item, dict):
                        vals = item.get("values")
                    results.append(list(vals or []))
                return results
            except Exception as exc:  # noqa: BLE001 - retry on quota, re-raise otherwise
                last_exc = exc
                if not _is_rate_limit_error(exc) or attempt == self.max_retries:
                    raise
                delay = self.retry_base_delay_sec * (2 ** attempt)
                logger.warning(
                    "Gemini embedding rate-limited (attempt %d/%d); retrying in %.1fs.",
                    attempt + 1,
                    self.max_retries,
                    delay,
                )
                time.sleep(delay)
        raise last_exc  # pragma: no cover - defensive, loop always returns/raises

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        results: List[List[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i : i + self.batch_size]
            results.extend(self._embed_batch(batch, task_type="retrieval_document"))
        return results

    def embed_query(self, text: str) -> List[float]:
        embs = self._embed_batch([text], task_type="retrieval_query")
        return embs[0] if embs else []


class OnnxMiniLMEmbedder(BaseEmbedder):
    """
    Offline semantic embedding generator backed by ChromaDB's bundled ONNX
    `all-MiniLM-L6-v2` (384-dim).

    No API key and no network on the query path: the model is fetched once and
    then served fully locally, so retrieval latency is deterministic and free of
    provider throttling. Documents and queries MUST both be embedded with this
    same model; the vector store enforces that via `model_id`/`dimension`.
    """

    model_id = "all-MiniLM-L6-v2"
    dimension = 384

    def __init__(self):
        try:
            from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2
        except ImportError as exc:  # pragma: no cover - depends on chromadb install
            raise ImportError(
                "chromadb with ONNX support is required for the local all-MiniLM-L6-v2 "
                "embedder (install chromadb>=0.4)."
            ) from exc
        self._ef = ONNXMiniLM_L6_V2()

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        return [[float(x) for x in vec] for vec in self._ef(list(texts))]

    def embed_query(self, text: str) -> List[float]:
        vectors = self._ef([text])
        return [float(x) for x in vectors[0]] if vectors else []


class OpenAIEmbedder(BaseEmbedder):
    """
    Embedding generator using OpenAI's embedding API.
    """

    def __init__(self, api_key: Optional[str] = None, model_name: str = "text-embedding-3-small"):
        self.api_key = api_key or settings.OPENAI_API_KEY
        self.model_name = model_name
        self.dimension = 1536  # text-embedding-3-small output size
        self.model_id = self.model_name

        if not self.api_key:
            raise ValueError("OPENAI_API_KEY is not configured in settings or environment.")

        try:
            from openai import OpenAI
            self._client = OpenAI(api_key=self.api_key)
        except ImportError:
            raise ImportError(
                "openai package is required for OpenAI embeddings. "
                "Install it using: pip install openai"
            )

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        response = self._client.embeddings.create(input=texts, model=self.model_name)
        return [item.embedding for item in response.data]

    def embed_query(self, text: str) -> List[float]:
        response = self._client.embeddings.create(input=[text], model=self.model_name)
        return response.data[0].embedding


def get_embedder(provider: Optional[str] = None) -> BaseEmbedder:
    """
    Factory function returning the configured BaseEmbedder instance.

    Supported providers (selected via `EMBEDDING_PROVIDER` or the `provider` arg):
      - "onnx":   local, offline Chroma ONNX `all-MiniLM-L6-v2` (384-dim). No API key,
                  no network on the query path; the recommended production default.
      - "gemini": Google `models/gemini-embedding-001` (3072-dim) via the API; kept as
                  an alternative provider and switchable purely through configuration.
      - "openai": OpenAI embeddings API.
      - "mock":   deterministic hash vectors for unit tests / CI only.

    A missing credential is never allowed to silently degrade retrieval quality:
    falling back to MockEmbedder is logged as a warning because its hash-based vectors
    are not semantically meaningful and do not share the persisted index's dimension.
    """
    selected_provider = (provider or settings.EMBEDDING_PROVIDER).lower()

    if selected_provider == "onnx":
        # Local model: no credentials required, fails loudly if chromadb ONNX is missing.
        return OnnxMiniLMEmbedder()
    elif selected_provider == "gemini":
        if settings.GEMINI_API_KEY:
            return GeminiEmbedder()
        logger.warning(
            "EMBEDDING_PROVIDER='gemini' but GEMINI_API_KEY is not set; "
            "falling back to MockEmbedder. Semantic retrieval quality and vector "
            "dimension compatibility with the persisted index are NOT guaranteed."
        )
        return MockEmbedder()
    elif selected_provider == "openai":
        if settings.OPENAI_API_KEY:
            return OpenAIEmbedder()
        logger.warning(
            "EMBEDDING_PROVIDER='openai' but OPENAI_API_KEY is not set; "
            "falling back to MockEmbedder. Semantic retrieval quality and vector "
            "dimension compatibility with the persisted index are NOT guaranteed."
        )
        return MockEmbedder()
    else:
        return MockEmbedder()


def _split_large_markdown_table(table_md: str, max_table_chars: int = 6000) -> List[str]:
    """
    Keep tables as ONE atomic chunk whenever possible (<= max_table_chars).
    If a table genuinely exceeds max_table_chars, split ONLY on row boundaries
    while repeating the [TABLE | ...] title and Markdown column header in every chunk.
    """
    cleaned = table_md.strip()
    if len(cleaned) <= max_table_chars:
        return [cleaned]

    lines = [ln for ln in cleaned.splitlines() if ln.strip()]
    header_lines: List[str] = []
    body_start = 0
    for idx, ln in enumerate(lines):
        header_lines.append(ln)
        if re.match(r"^\|\s*---", ln):
            body_start = idx + 1
            break

    if body_start == 0 or body_start >= len(lines):
        return [cleaned]

    header_block = "\n".join(header_lines)
    body_lines = lines[body_start:]

    parts: List[str] = []
    current_rows: List[str] = []
    current_len = len(header_block)

    for row in body_lines:
        row_len = len(row) + 1
        if current_rows and current_len + row_len > max_table_chars:
            parts.append(header_block + "\n" + "\n".join(current_rows))
            current_rows = [row]
            current_len = len(header_block) + row_len
        else:
            current_rows.append(row)
            current_len += row_len

    if current_rows:
        parts.append(header_block + "\n" + "\n".join(current_rows))

    return parts


def chunk_text_by_page(
    text: str,
    page_num: int,
    manual_id: str,
    asset_type: str,
    manufacturer: str,
    document_name: str,
    chunk_size: Optional[int] = None,
    chunk_overlap: Optional[int] = None,
    images: Optional[List[str]] = None,
    tables: Optional[List[str]] = None,
    printed_page: Optional[int] = None,
    section_title: Optional[str] = None,
    content_manufacturer: Optional[str] = None,
) -> List[DocumentChunk]:
    """
    Table-aware page chunker:
      - Preserves every extracted Markdown table as ONE atomic chunk (preserving newlines,
        header rows, section title, PDF page number, and printed page number).
      - Chunks narrative body text separately (excluding duplicate appended table text)
        into overlapping windows with section & page context prepended.
    """
    size = chunk_size or settings.CHUNK_SIZE
    overlap = chunk_overlap or settings.CHUNK_OVERLAP
    page_images = images or []
    page_tables = [t.strip() for t in (tables or []) if t and t.strip()]

    if not text or not text.strip():
        return []

    # Separate narrative body from appended `### Technical Data Tables:` block so tables
    # are NEVER flattened or sliced mid-row by character-window chunking.
    narrative_text = text
    table_marker = "### Technical Data Tables:"
    if page_tables and table_marker in text:
        narrative_text = text.split(table_marker, 1)[0].strip()

    # Build lightweight provenance prefix for chunks
    prefix_parts: List[str] = []
    if section_title:
        prefix_parts.append(f"Section: {section_title}")
    if printed_page is not None and printed_page != page_num:
        prefix_parts.append(f"PDF Page: {page_num} (Printed Page: {printed_page})")
    else:
        prefix_parts.append(f"PDF Page: {page_num}")
    context_prefix = f"[{' | '.join(prefix_parts)}]\n" if prefix_parts else ""

    base_meta = {
        "manual_id": manual_id,
        "asset_type": asset_type,
        "manufacturer": manufacturer,
        "document_name": document_name,
        "page_num": page_num,
    }
    if printed_page is not None:
        base_meta["printed_page"] = int(printed_page)
    if section_title:
        base_meta["section_title"] = section_title
    if content_manufacturer:
        base_meta["content_manufacturer"] = content_manufacturer

    chunks: List[DocumentChunk] = []
    chunk_idx = 0

    # 1. Emit atomic table chunks FIRST (preserving Markdown newlines & all rows together)
    for tab_md in page_tables:
        for tab_part in _split_large_markdown_table(tab_md, max_table_chars=6000):
            # Ensure section/page context is present at top of table chunk
            if not tab_part.startswith("[TABLE |") and context_prefix:
                tab_body = f"{context_prefix}{tab_part}"
            else:
                tab_body = tab_part

            chunk_id = f"{manual_id}_p{page_num}_c{chunk_idx}"
            meta = dict(base_meta)
            meta["chunk_index"] = chunk_idx
            meta["has_table"] = True
            meta["chunk_type"] = "table"
            chunks.append(
                DocumentChunk(
                    chunk_id=chunk_id,
                    manual_id=manual_id,
                    asset_type=asset_type,
                    manufacturer=manufacturer,
                    document_name=document_name,
                    page_num=page_num,
                    chunk_index=chunk_idx,
                    chunk_text=tab_body,
                    images=page_images,
                    tables=[tab_part],
                    metadata=meta,
                )
            )
            chunk_idx += 1

    # 2. Emit overlapping narrative chunks for body text
    cleaned_text = re.sub(r"\s+", " ", narrative_text).strip()
    if cleaned_text:
        start = 0
        text_length = len(cleaned_text)

        while start < text_length:
            end = min(start + size, text_length)

            if end < text_length:
                sentence_end = max(
                    cleaned_text.rfind(". ", start, end),
                    cleaned_text.rfind(".\n", start, end),
                    cleaned_text.rfind("; ", start, end),
                )
                if sentence_end > start + (size * 0.6):
                    end = sentence_end + 1
                else:
                    last_space = cleaned_text.rfind(" ", start, end)
                    if last_space > start + (size // 2):
                        end = last_space

            chunk_segment = cleaned_text[start:end].strip()
            if chunk_segment:
                body_with_ctx = f"{context_prefix}{chunk_segment}" if context_prefix else chunk_segment
                chunk_id = f"{manual_id}_p{page_num}_c{chunk_idx}"
                meta = dict(base_meta)
                meta["chunk_index"] = chunk_idx
                meta["has_table"] = False
                meta["chunk_type"] = "narrative"
                chunks.append(
                    DocumentChunk(
                        chunk_id=chunk_id,
                        manual_id=manual_id,
                        asset_type=asset_type,
                        manufacturer=manufacturer,
                        document_name=document_name,
                        page_num=page_num,
                        chunk_index=chunk_idx,
                        chunk_text=body_with_ctx,
                        images=page_images,
                        tables=page_tables if not chunks else [],
                        metadata=meta,
                    )
                )
                chunk_idx += 1

            if end >= text_length:
                break

            next_start = max(start + 1, end - overlap)
            if next_start < text_length:
                space_pos = cleaned_text.find(" ", next_start)
                if space_pos != -1 and space_pos < next_start + 40:
                    next_start = space_pos + 1
            start = next_start

    return chunks
