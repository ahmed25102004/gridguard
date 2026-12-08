"""
GridGuard AI - Multimodal RAG & Hybrid Retrieval Package
Student 4: AI Engineer 2 (RAG Assistant & Anomaly Detection)
Lane 2: AI Service (RAG & Stream)
"""

from .pdf_parser import (
    MultimodalPDFParser,
    ExtractedTable,
    ExtractedImage,
    ParsedPage,
    ParsedManual,
)
from .metadata_extractor import (
    TechnicalMetadataExtractor,
    KNOWN_OEMS,
    EQUIPMENT_KEYWORDS,
    FAULT_CATEGORIES,
)
from .manual_ingester import (
    RecursiveTokenTextSplitter,
    ManualIngestionWorker,
    ChunkRecord,
    IngestionSummary,
    DEFAULT_TROUBLESHOOTING_DIR,
    DEFAULT_COLLECTION_NAME,
)
from .parser import (
    PDFManualParser,
    ParsedPage as Sprint3ParsedPage,
    ParsedManual as Sprint3ParsedManual,
    ExtractedTable as Sprint3ExtractedTable,
)
from .chunker import (
    RecursiveManualChunker,
    ManualChunk,
    count_tokens,
)
from .bm25_retriever import (
    BM25Retriever,
    BM25SearchResult,
    tokenize_technical_text,
)
from .citation_formatter import (
    CitationFormatter,
    ProvenanceValidationError,
    validate_provenance,
)
from .hybrid_search import (
    HybridRetriever,
    HybridSearchResult,
    HybridSearchResponse,
)
from .provenance_tracker import (
    DocumentIndexEntry,
    ProvenanceRecord,
    ProvenanceTracker,
)
from .citation_engine import (
    DEFAULT_SIMILARITY_THRESHOLD,
    POLITE_UNGROUNDED_REFUSAL,
    POLITE_UNGROUNDED_REFUSAL_AR,
    CitationVerificationEngine,
    FormattedCitation,
    VerifiedAnswerResult,
)

__all__ = [
    "MultimodalPDFParser",
    "ExtractedTable",
    "ExtractedImage",
    "ParsedPage",
    "ParsedManual",
    "TechnicalMetadataExtractor",
    "KNOWN_OEMS",
    "EQUIPMENT_KEYWORDS",
    "FAULT_CATEGORIES",
    "RecursiveTokenTextSplitter",
    "ManualIngestionWorker",
    "ChunkRecord",
    "IngestionSummary",
    "DEFAULT_TROUBLESHOOTING_DIR",
    "DEFAULT_COLLECTION_NAME",
    "PDFManualParser",
    "Sprint3ParsedPage",
    "Sprint3ParsedManual",
    "Sprint3ExtractedTable",
    "RecursiveManualChunker",
    "ManualChunk",
    "count_tokens",
    "BM25Retriever",
    "BM25SearchResult",
    "tokenize_technical_text",
    "CitationFormatter",
    "ProvenanceValidationError",
    "validate_provenance",
    "HybridRetriever",
    "HybridSearchResult",
    "HybridSearchResponse",
    "DocumentIndexEntry",
    "ProvenanceRecord",
    "ProvenanceTracker",
    "DEFAULT_SIMILARITY_THRESHOLD",
    "POLITE_UNGROUNDED_REFUSAL",
    "POLITE_UNGROUNDED_REFUSAL_AR",
    "CitationVerificationEngine",
    "FormattedCitation",
    "VerifiedAnswerResult",
]
