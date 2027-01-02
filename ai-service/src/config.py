import os
from pathlib import Path
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict

_BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """
    Configuration settings for GridGuard AI Service & RAG Engine.
    Loads configurations from environment variables or .env file.
    """

    model_config = SettingsConfigDict(
        env_file=(".env", "ai-service/.env", str(_BASE_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Service configuration
    SERVICE_NAME: str = "GridGuard AI Service"
    SERVICE_VERSION: str = "1.0.0"
    DEBUG: bool = False
    HOST: str = "0.0.0.0"
    PORT: int = 8001

    # Data & Catalogs Storage Configuration
    DATA_DIR: str = str(_BASE_DIR / "data")
    MANUALS_DIR: str = str(_BASE_DIR / "data" / "manuals")
    IMAGES_DIR: str = str(_BASE_DIR / "data" / "images")

    # Vector Database (ChromaDB) Configuration
    CHROMA_PERSIST_DIR: str = str(_BASE_DIR / "data" / "chroma_db")
    CHROMA_COLLECTION_NAME: str = "substation_manuals"

    # Embedding Provider ("onnx", "gemini", "openai", "mock")
    # "onnx"   -> local, offline Chroma ONNX `all-MiniLM-L6-v2` (384-dim), no API key.
    # "gemini" -> Google `models/gemini-embedding-001` (3072-dim) via API (alternative).
    # Switching provider requires re-indexing: the vector store refuses to mix
    # embeddings from different models/dimensions in one collection.
    EMBEDDING_PROVIDER: str = "onnx"
    EMBEDDING_MODEL_NAME: str = "models/gemini-embedding-001"
    GEMINI_API_KEY: Optional[str] = None
    GEMINI_CHAT_MODEL: str = "gemini-3.1-flash-lite"
    GEMINI_FALLBACK_MODELS: str = "gemini-3.5-flash-lite,gemini-3.5-flash"
    OPENAI_API_KEY: Optional[str] = None
    OPENAI_CHAT_MODEL: str = "gpt-4o"
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "llama3"
    OLLAMA_ENABLED: bool = False

    # Redis Semantic Query Cache Settings (Sprint 6)
    REDIS_URL: str = "redis://localhost:6379/0"
    RAG_CACHE_ENABLED: bool = True
    RAG_CACHE_SIMILARITY_THRESHOLD: float = 0.96
    RAG_CACHE_TTL_SECONDS: int = 3600
    RAG_CACHE_MAX_ENTRIES: int = 1000

    # Multi-Provider Circuit Breaker Settings (Sprint 6)
    LLM_CIRCUIT_FAILURE_THRESHOLD: int = 1
    LLM_CIRCUIT_RECOVERY_TIMEOUT_SEC: float = 30.0
    LLM_PROVIDER_TIMEOUT_SEC: float = 10.0

    # Remote Embedding Throttling (protects against provider per-minute quota limits,
    # e.g. Gemini free-tier embed_content limit of 100 requests/minute).
    EMBEDDING_BATCH_SIZE: int = 20
    EMBEDDING_MIN_INTERVAL_SEC: float = 0.7
    EMBEDDING_MAX_RETRIES: int = 5
    EMBEDDING_RETRY_BASE_DELAY_SEC: float = 15.0

    # Text Chunking Settings
    CHUNK_SIZE: int = 800
    CHUNK_OVERLAP: int = 150

    # RAG Retrieval & Grounding Thresholds
    # Cosine distance ranges from 0 (identical) to 2 (opposite).
    # Similarity score is defined as: 1.0 - distance (or calibrated hybrid score).
    SIMILARITY_THRESHOLD: float = 0.70
    RELEVANCE_THRESHOLD: float = 0.45
    MAX_RETRIEVAL_RETRIES: int = 2
    USE_HYBRID_SEARCH: bool = True
    DEFAULT_TOP_K: int = 4

    # PyMuPDF Table Extraction Hardening
    # find_tables() can be very slow on irregular/vector-heavy OEM PDFs. Table
    # extraction is therefore globally switchable and bounded; text + page
    # metadata extraction is never affected by these settings.
    EXTRACT_TABLES_ENABLED: bool = True
    TABLE_EXTRACTION_MAX_ROWS: int = 200

    # Sprint 7: Data & Concept Drift Monitoring thresholds (override via .env)
    DRIFT_KS_PVALUE_THRESHOLD: float = 0.01
    DRIFT_PSI_THRESHOLD: float = 0.20
    DRIFT_MIN_SAMPLES: int = 100
    DRIFT_MIN_LABELS: int = 30
    DRIFT_CONCEPT_BRIER_DELTA: float = 0.10
    DRIFT_BASELINE_PATH: Optional[str] = None

    # Sprint 8: Automated ML Retraining Pipeline, Rollback Guard & Registry
    MODEL_REGISTRY_DIR: str = str(_BASE_DIR / "data" / "model_registry")
    RETRAINING_DRIFT_MIN_FEATURES: int = 3
    RETRAINING_DRIFT_CONSECUTIVE_HOURS: float = 48.0
    RETRAINING_MAX_MACRO_F1_DROP: float = 0.02
    RETRAINING_MAX_PRODUCTION_VERSIONS: int = 3
    RETRAINING_LGBM_THREADS: int = 1
    RETRAINING_API_KEY: Optional[str] = None


settings = Settings()
