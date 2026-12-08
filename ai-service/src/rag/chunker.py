"""
GridGuard AI - Recursive Token-Aware Chunking Pipeline (Sprint 3)
Student 4: AI Engineer 2 (RAG Assistant & Anomaly Detection)
Lane 2: AI Service (RAG & Stream)

Implements a 500-token recursive chunking strategy with 50-token overlap using
LangChain's RecursiveCharacterTextSplitter, strictly enforcing verified
manual_id, filename, manual_title, and page_num metadata on every chunk.
"""

import re
from typing import Any, Dict, List, Optional
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pydantic import BaseModel, Field, field_validator

from .parser import ParsedManual, ParsedPage
from ..schemas.document import DocumentChunk


TOKEN_PATTERN = re.compile(r"[A-Za-z0-9]+(?:[-/.][A-Za-z0-9]+)*|[^\w\s]")


def count_tokens(text: str) -> int:
    """
    Deterministic technical token counter preserving alphanumeric codes (e.g. F-012, 8DA10, 50/51)
    without requiring external network downloads.
    """
    if not text or not text.strip():
        return 0
    return len(TOKEN_PATTERN.findall(text))


class ManualChunk(BaseModel):
    """
    Verified manual chunk ready for both ChromaDB dense indexing and BM25Okapi sparse indexing.
    """

    chunk_id: str = Field(..., min_length=1)
    text: str = Field(..., min_length=1)
    manual_id: str = Field(..., min_length=1)
    filename: str = Field(..., min_length=1)
    manual_title: str = Field(..., min_length=1)
    page_num: int = Field(..., ge=1)
    chunk_index: int = Field(..., ge=0)
    manufacturer: str = "Unknown"
    asset_type: str = "electrical_equipment"
    section_header: str = "General Section"
    has_table: bool = False
    token_count: int = Field(..., ge=1)
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("manual_id", "filename", "manual_title")
    @classmethod
    def _must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Verified metadata fields (manual_id, filename, manual_title) cannot be blank.")
        return cleaned

    def to_document_chunk(self) -> DocumentChunk:
        """Convert to VectorStoreManager's DocumentChunk schema."""
        return DocumentChunk(
            chunk_id=self.chunk_id,
            manual_id=self.manual_id,
            asset_type=self.asset_type,
            manufacturer=self.manufacturer,
            document_name=self.filename,
            page_num=self.page_num,
            chunk_index=self.chunk_index,
            chunk_text=self.text,
            images=[],
            tables=[self.text] if self.has_table else [],
            metadata=dict(self.metadata),
        )


class RecursiveManualChunker:
    """
    LangChain RecursiveCharacterTextSplitter pipeline configured for:
      - chunk_size = 500 tokens
      - chunk_overlap = 50 tokens
    preserving manual title, manual_id, filename, and page number metadata on every chunk.
    """

    DEFAULT_CHUNK_TOKENS = 500
    DEFAULT_OVERLAP_TOKENS = 50

    def __init__(
        self,
        chunk_size_tokens: int = DEFAULT_CHUNK_TOKENS,
        chunk_overlap_tokens: int = DEFAULT_OVERLAP_TOKENS,
        separators: Optional[List[str]] = None,
    ):
        if chunk_size_tokens <= 0:
            raise ValueError("chunk_size_tokens must be positive.")
        if chunk_overlap_tokens < 0 or chunk_overlap_tokens >= chunk_size_tokens:
            raise ValueError("chunk_overlap_tokens must be >= 0 and < chunk_size_tokens.")

        self.chunk_size_tokens = chunk_size_tokens
        self.chunk_overlap_tokens = chunk_overlap_tokens
        self.separators = separators or ["\n\n", "\n", ". ", "; ", ", ", " ", ""]

        self._splitter = RecursiveCharacterTextSplitter(
            chunk_size=self.chunk_size_tokens,
            chunk_overlap=self.chunk_overlap_tokens,
            length_function=count_tokens,
            separators=self.separators,
            is_separator_regex=False,
        )

    @staticmethod
    def _validate_provenance(
        manual_id: str,
        filename: str,
        page_num: int,
        manual_title: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not manual_id or not str(manual_id).strip():
            raise ValueError("Metadata violation: verified 'manual_id' is strictly required.")
        if not filename or not str(filename).strip():
            raise ValueError("Metadata violation: verified 'filename' is strictly required.")
        if page_num is None or int(page_num) < 1:
            raise ValueError("Metadata violation: verified 'page_num' (>= 1) is strictly required.")

        clean_id = str(manual_id).strip()
        clean_file = str(filename).strip()
        clean_title = (manual_title or clean_file).strip() or clean_file

        return {
            "manual_id": clean_id,
            "filename": clean_file,
            "document_name": clean_file,
            "manual_title": clean_title,
            "page_num": int(page_num),
        }

    def split_text(self, text: str) -> List[str]:
        """Split arbitrary text recursively by 500-token windows with 50-token overlap."""
        if not text or not text.strip():
            return []
        return [seg.strip() for seg in self._splitter.split_text(text.strip()) if seg.strip()]

    def _build_chunk_record(
        self,
        chunk_text: str,
        prov: Dict[str, Any],
        chunk_index: int,
        manufacturer: str,
        asset_type: str,
        section_header: str,
        has_table: bool,
        chunk_suffix: str,
    ) -> ManualChunk:
        tokens = max(1, count_tokens(chunk_text))
        cid = f"{prov['manual_id']}_p{prov['page_num']}_{chunk_suffix}"
        metadata: Dict[str, Any] = {
            "manual_id": prov["manual_id"],
            "filename": prov["filename"],
            "document_name": prov["filename"],
            "manual_title": prov["manual_title"],
            "page_num": prov["page_num"],
            "chunk_index": int(chunk_index),
            "manufacturer": manufacturer,
            "asset_type": asset_type,
            "section_header": section_header,
            "has_table": bool(has_table),
            "token_count": tokens,
        }
        return ManualChunk(
            chunk_id=cid,
            text=chunk_text,
            manual_id=prov["manual_id"],
            filename=prov["filename"],
            manual_title=prov["manual_title"],
            page_num=prov["page_num"],
            chunk_index=chunk_index,
            manufacturer=manufacturer,
            asset_type=asset_type,
            section_header=section_header,
            has_table=has_table,
            token_count=tokens,
            metadata=metadata,
        )

    def chunk_page(
        self,
        page: ParsedPage,
        start_chunk_index: int = 0,
        include_tables: bool = True,
    ) -> List[ManualChunk]:
        """Chunk a single ParsedPage (text and extracted tables) preserving verified provenance."""
        prov = self._validate_provenance(
            manual_id=page.manual_id,
            filename=page.filename,
            page_num=page.page_num,
            manual_title=page.manual_title,
        )

        chunks: List[ManualChunk] = []
        idx = start_chunk_index

        if page.text and page.text.strip():
            for split_i, segment in enumerate(self.split_text(page.text)):
                chunks.append(
                    self._build_chunk_record(
                        chunk_text=segment,
                        prov=prov,
                        chunk_index=idx,
                        manufacturer=page.manufacturer,
                        asset_type=page.asset_type,
                        section_header=page.section_header,
                        has_table=False,
                        chunk_suffix=f"c{split_i}",
                    )
                )
                idx += 1

        if include_tables and page.tables:
            for tab_i, table in enumerate(page.tables):
                table_md = table.to_markdown()
                if not table_md.strip():
                    continue
                md_lines = [ln for ln in table_md.splitlines() if ln.strip()]
                header_block = (
                    f"{md_lines[0]}\n{md_lines[1]}"
                    if len(md_lines) >= 2 and "---" in md_lines[1]
                    else ""
                )
                prefixed = f"[TABLE: {page.section_header}]\n{table_md}"
                for part_i, segment in enumerate(self.split_text(prefixed)):
                    if part_i > 0 and header_block and header_block not in segment:
                        segment = f"[TABLE: {page.section_header}]\n{header_block}\n{segment}"
                    suffix = f"tab{tab_i}" if part_i == 0 else f"tab{tab_i}_{part_i}"
                    chunks.append(
                        self._build_chunk_record(
                            chunk_text=segment,
                            prov=prov,
                            chunk_index=idx,
                            manufacturer=page.manufacturer,
                            asset_type=page.asset_type,
                            section_header=f"{page.section_header} (Table {tab_i + 1})",
                            has_table=True,
                            chunk_suffix=suffix,
                        )
                    )
                    idx += 1

        return chunks

    def chunk_manual(
        self,
        parsed_manual: ParsedManual,
        include_tables: bool = True,
    ) -> List[ManualChunk]:
        """Chunk every page of a ParsedManual with monotonic chunk indices."""
        all_chunks: List[ManualChunk] = []
        running_index = 0
        for page in parsed_manual.pages:
            page_chunks = self.chunk_page(
                page=page,
                start_chunk_index=running_index,
                include_tables=include_tables,
            )
            all_chunks.extend(page_chunks)
            running_index += len(page_chunks)
        return all_chunks

    def chunk_text_with_metadata(
        self,
        text: str,
        manual_id: str,
        filename: str,
        page_num: int,
        manual_title: Optional[str] = None,
        manufacturer: str = "Unknown",
        asset_type: str = "electrical_equipment",
        section_header: str = "General Section",
    ) -> List[ManualChunk]:
        """Convenience helper to chunk raw page text directly with strict metadata validation."""
        prov = self._validate_provenance(
            manual_id=manual_id,
            filename=filename,
            page_num=page_num,
            manual_title=manual_title,
        )
        chunks: List[ManualChunk] = []
        for split_i, segment in enumerate(self.split_text(text)):
            chunks.append(
                self._build_chunk_record(
                    chunk_text=segment,
                    prov=prov,
                    chunk_index=split_i,
                    manufacturer=manufacturer,
                    asset_type=asset_type,
                    section_header=section_header,
                    has_table=False,
                    chunk_suffix=f"c{split_i}",
                )
            )
        return chunks
