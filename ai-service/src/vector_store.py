import json
import logging
from typing import Any, Dict, List, Optional
import chromadb
from chromadb.config import Settings as ChromaSettings

from .config import settings
from .embeddings.embedder import BaseEmbedder, get_embedder
from .schemas.document import Citation, DocumentChunk


logger = logging.getLogger(__name__)


class EmbeddingModelMismatchError(ValueError):
    """
    Raised when the active embedder does not match the embedding model/dimension
    that the persisted collection was built with.

    Mixing embeddings from a different model (or a different output dimension) is
    never safe: cosine similarity between vectors from two different models is
    meaningless and would silently return corrupt rankings. We fail fast instead.
    """


class VectorStoreManager:
    """
    Manages persistent ChromaDB vector storage with cosine distance metric
    for substation equipment manuals and datasheets.

    The collection's metadata records the embedding `model_id` and `dimension`
    that produced its vectors. On open, the configured embedder is verified
    against that identity so a provider/model switch (e.g. Gemini 3072-dim vs
    ONNX `all-MiniLM-L6-v2` 384-dim) can never silently mix incompatible indices.
    """

    def __init__(
        self,
        persist_directory: Optional[str] = None,
        collection_name: Optional[str] = None,
        embedder: Optional[BaseEmbedder] = None,
    ):
        self.persist_directory = persist_directory or settings.CHROMA_PERSIST_DIR
        self.collection_name = collection_name or settings.CHROMA_COLLECTION_NAME
        self.embedder = embedder or get_embedder()

        # Initialize persistent ChromaDB client instance
        self.client = chromadb.PersistentClient(
            path=self.persist_directory,
            settings=ChromaSettings(anonymized_telemetry=False),
        )

        # Enforce cosine distance metric and record the embedding identity.
        # `get_or_create_collection` keeps the existing metadata of a pre-existing
        # collection, so for a legacy collection the identity is verified below.
        self.collection = self.client.get_or_create_collection(
            name=self.collection_name,
            metadata=self._embedding_metadata(),
        )
        self._verify_embedding_identity()

    def _embedding_metadata(self) -> Dict[str, Any]:
        """Build collection metadata carrying the cosine metric and embedder identity."""
        meta: Dict[str, Any] = {"hnsw:space": "cosine"}
        model_id = getattr(self.embedder, "model_id", None)
        dimension = getattr(self.embedder, "dimension", None)
        if model_id:
            meta["embedding_model"] = str(model_id)
        if dimension:
            meta["embedding_dimension"] = int(dimension)
        return meta

    def _verify_embedding_identity(self) -> None:
        """
        Refuse to open a collection whose recorded embedding model/dimension does
        not match the configured embedder. Legacy collections created before this
        guard are logged (not blocked) so existing indices keep working.
        """
        existing = dict(self.collection.metadata or {})
        existing_model = existing.get("embedding_model")
        existing_dim = existing.get("embedding_dimension")
        current_model = getattr(self.embedder, "model_id", None)
        current_dim = getattr(self.embedder, "dimension", None)

        if existing_model is None and existing_dim is None:
            if self.collection.count() > 0:
                logger.warning(
                    "Collection '%s' has no recorded embedding identity; cannot verify it "
                    "was built with model '%s' (%s-dim). Re-index after switching providers.",
                    self.collection_name,
                    current_model,
                    current_dim,
                )
            return

        if (
            existing_dim is not None
            and current_dim is not None
            and int(existing_dim) != int(current_dim)
        ):
            raise EmbeddingModelMismatchError(
                f"Collection '{self.collection_name}' was built with {existing_dim}-dim "
                f"embeddings ('{existing_model}') but the configured embedder '{current_model}' "
                f"produces {current_dim}-dim vectors. Re-index the collection before switching models."
            )

        if existing_model is not None and current_model and str(existing_model) != str(current_model):
            raise EmbeddingModelMismatchError(
                f"Collection '{self.collection_name}' was built with embedding model "
                f"'{existing_model}' but '{current_model}' is configured. "
                f"Re-index the collection before switching embedding models."
            )

    def validate_embedding_dimension(self, vectors: List[List[float]]) -> None:
        """Ensure every vector matches the embedder's declared output dimension."""
        expected = getattr(self.embedder, "dimension", None)
        if not expected:
            return
        for vec in vectors:
            if len(vec) != int(expected):
                raise EmbeddingModelMismatchError(
                    f"Embedding dimension {len(vec)} does not match embedder "
                    f"'{getattr(self.embedder, 'model_id', 'unknown')}' ({expected}-dim). "
                    "Document and query embeddings must come from the same model."
                )

    def add_chunks(
        self,
        chunks: List[DocumentChunk],
        embeddings: Optional[List[List[float]]] = None,
        batch_size: int = 64,
    ) -> int:
        """
        Store document chunks with embeddings and metadata in ChromaDB in bounded
        batches so large 200+ page OEM manuals index quickly without memory spikes.
        """
        if not chunks:
            return 0

        total_stored = 0
        step = max(1, int(batch_size))

        for start in range(0, len(chunks), step):
            batch_chunks = chunks[start : start + step]
            if embeddings is None:
                texts = [c.chunk_text for c in batch_chunks]
                batch_embeddings = self.embedder.embed_documents(texts)
            else:
                batch_embeddings = embeddings[start : start + step]

            # Guard against indexing vectors from a different model/dimension
            self.validate_embedding_dimension(batch_embeddings)

            ids = [c.chunk_id for c in batch_chunks]
            documents = [c.chunk_text for c in batch_chunks]
            metadatas: List[Dict[str, Any]] = []
            for c in batch_chunks:
                meta: Dict[str, Any] = {
                    "manual_id": c.manual_id,
                    "asset_type": c.asset_type,
                    "manufacturer": c.manufacturer,
                    "document_name": c.document_name,
                    "page_num": int(c.page_num),
                    "chunk_index": int(c.chunk_index),
                    "images": json.dumps(c.images),
                    "has_table": bool((c.metadata or {}).get("has_table", False)),
                    "chunk_type": str((c.metadata or {}).get("chunk_type", "narrative")),
                }
                if (c.metadata or {}).get("printed_page") is not None:
                    meta["printed_page"] = int(c.metadata["printed_page"])
                if (c.metadata or {}).get("section_title"):
                    meta["section_title"] = str(c.metadata["section_title"])
                if (c.metadata or {}).get("content_manufacturer"):
                    meta["content_manufacturer"] = str(c.metadata["content_manufacturer"])
                metadatas.append(meta)

            self.collection.upsert(
                ids=ids,
                embeddings=batch_embeddings,
                documents=documents,
                metadatas=metadatas,
            )
            total_stored += len(batch_chunks)

        return total_stored

    def similarity_search(
        self,
        query: str,
        top_k: Optional[int] = None,
        filter_dict: Optional[Dict[str, Any]] = None,
        query_embedding: Optional[List[float]] = None,
    ) -> List[Citation]:
        """
        Query ChromaDB using cosine distance and return formatted citations with page numbers.
        Cosine distance in ChromaDB is in [0, 2], where 0 = identical.
        Similarity score is converted as: max(0.0, 1.0 - distance).
        """
        k = top_k or settings.DEFAULT_TOP_K

        if query_embedding is None:
            query_embedding = self.embedder.embed_query(query)

        # Query vectors must come from the same model as the indexed documents
        self.validate_embedding_dimension([query_embedding])

        query_args: Dict[str, Any] = {
            "query_embeddings": [query_embedding],
            "n_results": min(k, max(1, self.collection.count())),
            "include": ["documents", "metadatas", "distances"],
        }

        if filter_dict:
            # ChromaDB requires $and logical operator when filtering on multiple fields
            items = [{k: v} for k, v in filter_dict.items() if v is not None and str(v).strip()]
            if len(items) == 1:
                query_args["where"] = items[0]
            elif len(items) > 1:
                query_args["where"] = {"$and": items}

        # If collection is empty, return empty list
        if self.collection.count() == 0:
            return []

        results = self.collection.query(**query_args)

        citations: List[Citation] = []
        if not results or not results.get("ids") or not results["ids"][0]:
            return citations

        ids = results["ids"][0]
        docs = results["documents"][0] if results.get("documents") else []
        metas = results["metadatas"][0] if results.get("metadatas") else []
        dists = results["distances"][0] if results.get("distances") else []

        for i in range(len(ids)):
            meta = metas[i] if i < len(metas) else {}
            doc_text = docs[i] if i < len(docs) else ""
            distance = dists[i] if i < len(dists) else 1.0

            # Convert cosine distance to a [0.0, 1.0] similarity metric
            similarity = max(0.0, min(1.0, 1.0 - distance))

            raw_images = meta.get("images", "[]")
            try:
                cit_images = json.loads(raw_images) if isinstance(raw_images, str) else []
            except Exception:
                cit_images = []

            citations.append(
                Citation(
                    document_name=str(meta.get("document_name", "Unknown Manual")),
                    manual_id=str(meta.get("manual_id", "")),
                    manufacturer=str(meta.get("manufacturer", "Unknown")),
                    asset_type=str(meta.get("asset_type", "General Substation Asset")),
                    page_num=int(meta.get("page_num", 1)),
                    similarity_score=round(similarity, 4),
                    excerpt=doc_text,
                    images=cit_images,
                )
            )

        return citations

    def delete_manual(self, manual_id: str) -> None:
        """
        Delete all chunks associated with a specific manual ID from ChromaDB.
        """
        self.collection.delete(where={"manual_id": manual_id})

    def count(self) -> int:
        """Return total number of stored chunks in the collection."""
        return self.collection.count()

    def reset(self) -> None:
        """Clear all stored documents and recreate the collection."""
        self.client.delete_collection(self.collection_name)
        self.collection = self.client.get_or_create_collection(
            name=self.collection_name,
            metadata=self._embedding_metadata(),
        )


# Global singleton instance for the application
_vector_store_instance: Optional[VectorStoreManager] = None


def get_vector_store() -> VectorStoreManager:
    """Return or initialize global VectorStoreManager singleton."""
    global _vector_store_instance
    if _vector_store_instance is None:
        _vector_store_instance = VectorStoreManager()
    return _vector_store_instance
