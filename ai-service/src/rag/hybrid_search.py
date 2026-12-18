"""
GridGuard AI - Hybrid Vector & BM25 Retrieval Engine with RRF (Sprint 3)
Student 4: AI Engineer 2 (RAG Assistant & Anomaly Detection)
Lane 2: AI Service (RAG & Stream)

Combines ChromaDB dense semantic search and BM25Okapi sparse keyword retrieval
via Reciprocal Rank Fusion (RRF), preserving verified metadata and formatting
citations as `[Manual Name, Page X]` with <200ms latency across 10,000 chunks.
"""

import time
from typing import Any, Dict, List, Optional, Sequence, Union
from pydantic import BaseModel, Field

from .bm25_retriever import BM25Retriever, BM25SearchResult
from .chunker import ManualChunk, RecursiveManualChunker
from .citation_formatter import CitationFormatter, validate_provenance
from .parser import ParsedManual
from .query_understanding import QueryUnderstandingResult
from .relevance_validator import validate_chunk_relevance
from ..embeddings.embedder import BaseEmbedder, get_embedder
from ..schemas.document import Citation
from ..vector_store import VectorStoreManager


class HybridSearchResult(BaseModel):
    """Single ranked document chunk returned by HybridRetriever."""

    chunk_id: str
    text: str
    rrf_score: float
    dense_score: Optional[float] = None
    dense_rank: Optional[int] = None
    bm25_score: Optional[float] = None
    bm25_rank: Optional[int] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    citation: str


class HybridSearchResponse(BaseModel):
    """Complete hybrid search response including latency telemetry and verified context."""

    query: str
    top_k: int
    total_indexed_chunks: int
    total_candidates_fused: int
    latency_ms: float
    results: List[HybridSearchResult] = Field(default_factory=list)
    formatted_context: str = ""
    citations: List[Citation] = Field(default_factory=list)


class HybridSearchDiagnostics(BaseModel):
    """
    Per-engine diagnostic snapshot exposing the raw Dense and BM25 candidate lists
    (rank / score / page / manual_id / text) alongside the post-fusion ranking.

    Read-only: it reuses the existing _dense_search / BM25Retriever.search /
    reciprocal_rank_fusion paths and does NOT alter the RRF algorithm.
    """

    query: str
    total_indexed_chunks: int
    candidate_k: int
    dense_count: int
    bm25_count: int
    dense_results: List[Dict[str, Any]] = Field(default_factory=list)
    bm25_results: List[Dict[str, Any]] = Field(default_factory=list)
    fused_results: List[HybridSearchResult] = Field(default_factory=list)


class HybridRetriever:
    """
    Hybrid Retrieval Engine unifying:
      1. Dense semantic retrieval in ChromaDB (cosine distance HNSW index)
      2. Sparse keyword retrieval in BM25Okapi (exact fault codes & OEM model IDs)
      3. Reciprocal Rank Fusion (RRF): sum(w / (k_rrf + rank))
    """

    DEFAULT_RRF_K = 60

    def __init__(
        self,
        vector_store: Optional[VectorStoreManager] = None,
        bm25_retriever: Optional[BM25Retriever] = None,
        persist_directory: Optional[str] = None,
        collection_name: Optional[str] = None,
        embedder: Optional[BaseEmbedder] = None,
        rrf_k: int = DEFAULT_RRF_K,
        dense_weight: float = 1.0,
        bm25_weight: float = 1.0,
        auto_sync_bm25: bool = True,
    ):
        if rrf_k <= 0:
            raise ValueError("rrf_k must be a positive integer.")

        self.vector_store = vector_store or VectorStoreManager(
            persist_directory=persist_directory,
            collection_name=collection_name,
            embedder=embedder or get_embedder(),
        )
        self.bm25 = bm25_retriever or BM25Retriever()
        self.rrf_k = int(rrf_k)
        self.dense_weight = float(dense_weight)
        self.bm25_weight = float(bm25_weight)

        # Populate BM25 index if ChromaDB already holds persisted chunks and BM25 is empty
        if auto_sync_bm25 and self.bm25.count() == 0 and self.vector_store.count() > 0:
            self.sync_bm25_from_vector_store()

    def sync_bm25_from_vector_store(self) -> int:
        """Load existing chunks and metadata from ChromaDB into the BM25Okapi index."""
        total = self.vector_store.count()
        if total == 0:
            self.bm25.build_index([])
            return 0

        stored = self.vector_store.collection.get(include=["documents", "metadatas"])
        ids = stored.get("ids") or []
        docs = stored.get("documents") or []
        metas = stored.get("metadatas") or []

        chunk_dicts: List[Dict[str, Any]] = []
        for i, cid in enumerate(ids):
            text = docs[i] if i < len(docs) and docs[i] else ""
            meta = dict(metas[i]) if i < len(metas) and metas[i] else {}
            if text.strip():
                # Ensure filename alias exists for strict provenance validation
                if "filename" not in meta and "document_name" in meta:
                    meta["filename"] = meta["document_name"]
                chunk_dicts.append({"chunk_id": cid, "text": text, "metadata": meta})

        return self.bm25.build_index(chunk_dicts)

    def index_chunks(
        self,
        chunks: Sequence[ManualChunk],
        batch_size: int = 250,
    ) -> int:
        """
        Index verified ManualChunk records into both ChromaDB (dense vectors) and
        BM25Okapi (sparse keyword index) simultaneously.
        """
        if not chunks:
            return 0

        total_indexed = 0
        chunk_list = list(chunks)

        for i in range(0, len(chunk_list), batch_size):
            batch = chunk_list[i : i + batch_size]
            texts = [c.text for c in batch]
            embeddings = self.vector_store.embedder.embed_documents(texts)

            ids = [c.chunk_id for c in batch]
            metadatas = []
            for c in batch:
                meta = dict(c.metadata)
                # Ensure ChromaDB metadata only contains primitive scalar types
                safe_meta = {
                    "manual_id": str(meta.get("manual_id", c.manual_id)),
                    "filename": str(meta.get("filename", c.filename)),
                    "document_name": str(meta.get("document_name", c.filename)),
                    "manual_title": str(meta.get("manual_title", c.manual_title)),
                    "asset_type": str(meta.get("asset_type", c.asset_type)),
                    "manufacturer": str(meta.get("manufacturer", c.manufacturer)),
                    "page_num": int(meta.get("page_num", c.page_num)),
                    "chunk_index": int(meta.get("chunk_index", c.chunk_index)),
                    "section_header": str(meta.get("section_header", c.section_header)),
                    "has_table": bool(meta.get("has_table", c.has_table)),
                    "token_count": int(meta.get("token_count", c.token_count)),
                }
                validate_provenance(safe_meta)
                metadatas.append(safe_meta)

            self.vector_store.collection.upsert(
                ids=ids,
                embeddings=embeddings,
                documents=texts,
                metadatas=metadatas,
            )
            total_indexed += len(batch)

        self.bm25.add_chunks(chunk_list)
        return total_indexed

    def index_manual(
        self,
        parsed_manual: ParsedManual,
        chunker: Optional[RecursiveManualChunker] = None,
        include_tables: bool = True,
    ) -> int:
        """Chunk a ParsedManual (500 tokens / 50 overlap) and index into both stores."""
        active_chunker = chunker or RecursiveManualChunker()
        chunks = active_chunker.chunk_manual(parsed_manual, include_tables=include_tables)
        return self.index_chunks(chunks)

    def delete_manual(self, manual_id: str) -> None:
        """Remove all chunks belonging to a manual_id from both ChromaDB and BM25."""
        self.vector_store.delete_manual(manual_id)
        self.bm25.delete_by_manual_id(manual_id)

    def _dense_search(
        self,
        query: str,
        candidate_k: int,
        filter_dict: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Query ChromaDB HNSW vector index directly, preserving chunk_id."""
        total = self.vector_store.count()
        if total == 0 or candidate_k <= 0:
            return []

        query_embedding = self.vector_store.embedder.embed_query(query)
        query_args: Dict[str, Any] = {
            "query_embeddings": [query_embedding],
            "n_results": min(candidate_k, total),
            "include": ["documents", "metadatas", "distances"],
        }

        if filter_dict:
            items = [
                {k: v} for k, v in filter_dict.items()
                if v is not None and str(v).strip() != ""
            ]
            if len(items) == 1:
                query_args["where"] = items[0]
            elif len(items) > 1:
                query_args["where"] = {"$and": items}

        raw = self.vector_store.collection.query(**query_args)
        if not raw or not raw.get("ids") or not raw["ids"][0]:
            return []

        ids = raw["ids"][0]
        docs = raw["documents"][0] if raw.get("documents") else []
        metas = raw["metadatas"][0] if raw.get("metadatas") else []
        dists = raw["distances"][0] if raw.get("distances") else []

        dense_hits: List[Dict[str, Any]] = []
        for rank_idx, cid in enumerate(ids, start=1):
            idx = rank_idx - 1
            meta = dict(metas[idx]) if idx < len(metas) and metas[idx] else {}
            if "filename" not in meta and "document_name" in meta:
                meta["filename"] = meta["document_name"]
            text = docs[idx] if idx < len(docs) and docs[idx] else ""
            dist = float(dists[idx]) if idx < len(dists) else 1.0
            similarity = max(0.0, min(1.0, 1.0 - dist))
            dense_hits.append(
                {
                    "chunk_id": cid,
                    "text": text,
                    "score": round(similarity, 6),
                    "rank": rank_idx,
                    "metadata": meta,
                }
            )
        return dense_hits

    @staticmethod
    def reciprocal_rank_fusion(
        dense_results: Sequence[Dict[str, Any]],
        bm25_results: Sequence[BM25SearchResult],
        rrf_k: int = DEFAULT_RRF_K,
        dense_weight: float = 1.0,
        bm25_weight: float = 1.0,
    ) -> List[HybridSearchResult]:
        """
        Fuse ranked dense and BM25 lists using Reciprocal Rank Fusion (RRF):
          score(d) = dense_weight / (k + rank_dense) + bm25_weight / (k + rank_bm25)
        """
        fused: Dict[str, Dict[str, Any]] = {}

        for item in dense_results:
            cid = item["chunk_id"]
            rank = int(item["rank"])
            rrf_contrib = dense_weight / (rrf_k + rank)
            entry = fused.setdefault(
                cid,
                {
                    "chunk_id": cid,
                    "text": item["text"],
                    "metadata": dict(item["metadata"]),
                    "rrf_score": 0.0,
                    "dense_score": None,
                    "dense_rank": None,
                    "bm25_score": None,
                    "bm25_rank": None,
                },
            )
            entry["rrf_score"] += rrf_contrib
            entry["dense_score"] = float(item["score"])
            entry["dense_rank"] = rank

        for b_item in bm25_results:
            cid = b_item.chunk_id
            rank = int(b_item.rank)
            rrf_contrib = bm25_weight / (rrf_k + rank)
            entry = fused.setdefault(
                cid,
                {
                    "chunk_id": cid,
                    "text": b_item.text,
                    "metadata": dict(b_item.metadata),
                    "rrf_score": 0.0,
                    "dense_score": None,
                    "dense_rank": None,
                    "bm25_score": None,
                    "bm25_rank": None,
                },
            )
            entry["rrf_score"] += rrf_contrib
            entry["bm25_score"] = float(b_item.score)
            entry["bm25_rank"] = rank

        # Sort deterministically by descending RRF score, then dual-signal strength, then normalized secondary score
        ordered = sorted(
            fused.values(),
            key=lambda x: (
                -round(x["rrf_score"], 9),
                -(1 if (x["dense_rank"] is not None and x["bm25_rank"] is not None) else 0),
                -((x["dense_score"] or 0.0) + min(1.0, (x["bm25_score"] or 0.0) / 25.0)),
                x["chunk_id"],
            ),
        )

        results: List[HybridSearchResult] = []
        for entry in ordered:
            meta = entry["metadata"]
            validate_provenance(meta)
            cit_str = CitationFormatter.format_inline_citation(meta)
            results.append(
                HybridSearchResult(
                    chunk_id=entry["chunk_id"],
                    text=entry["text"],
                    rrf_score=round(entry["rrf_score"], 6),
                    dense_score=entry["dense_score"],
                    dense_rank=entry["dense_rank"],
                    bm25_score=entry["bm25_score"],
                    bm25_rank=entry["bm25_rank"],
                    metadata=meta,
                    citation=cit_str,
                )
            )
        return results

    def search_diagnostics(
        self,
        query: str,
        candidate_k: int = 20,
        filter_dict: Optional[Dict[str, Any]] = None,
    ) -> HybridSearchDiagnostics:
        """
        Return the raw pre-fusion candidate lists from each engine (Dense, BM25)
        plus the RRF-fused ranking, for relevance inspection and debugging.

        This is a read-only diagnostic surface: it calls the same `_dense_search`,
        `BM25Retriever.search`, and `reciprocal_rank_fusion` used by `search()`
        and does not modify the fusion algorithm or scoring.
        """
        total_indexed = max(self.vector_store.count(), self.bm25.count())
        clean_query = (query or "").strip()

        dense_hits = (
            self._dense_search(query=clean_query, candidate_k=candidate_k, filter_dict=filter_dict)
            if clean_query and total_indexed > 0
            else []
        )
        bm25_hits = (
            self.bm25.search(query=clean_query, top_k=candidate_k, filter_dict=filter_dict)
            if clean_query and total_indexed > 0
            else []
        )

        fused = self.reciprocal_rank_fusion(
            dense_results=dense_hits,
            bm25_results=bm25_hits,
            rrf_k=self.rrf_k,
            dense_weight=self.dense_weight,
            bm25_weight=self.bm25_weight,
        )

        dense_rows = [
            {
                "rank": int(d["rank"]),
                "chunk_id": d["chunk_id"],
                "score": float(d["score"]),
                "manual_id": d["metadata"].get("manual_id"),
                "page_num": d["metadata"].get("page_num"),
                "text": d["text"],
            }
            for d in dense_hits
        ]
        bm25_rows = [
            {
                "rank": int(b.rank),
                "chunk_id": b.chunk_id,
                "score": float(b.score),
                "manual_id": b.metadata.get("manual_id"),
                "page_num": b.metadata.get("page_num"),
                "text": b.text,
            }
            for b in bm25_hits
        ]

        return HybridSearchDiagnostics(
            query=clean_query,
            total_indexed_chunks=total_indexed,
            candidate_k=candidate_k,
            dense_count=len(dense_rows),
            bm25_count=len(bm25_rows),
            dense_results=dense_rows,
            bm25_results=bm25_rows,
            fused_results=fused,
        )

    def search(
        self,
        query: str,
        top_k: int = 5,
        filter_dict: Optional[Dict[str, Any]] = None,
        candidate_multiplier: int = 4,
        rrf_k: Optional[int] = None,
        dense_weight: Optional[float] = None,
        bm25_weight: Optional[float] = None,
    ) -> HybridSearchResponse:
        """
        Execute end-to-end hybrid retrieval (ChromaDB dense + BM25Okapi + RRF)
        and return top-k verified results with formatted citations and latency telemetry.
        """
        t0 = time.perf_counter()

        total_indexed = max(self.vector_store.count(), self.bm25.count())
        if not query or not query.strip() or top_k <= 0 or total_indexed == 0:
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            return HybridSearchResponse(
                query=query,
                top_k=top_k,
                total_indexed_chunks=total_indexed,
                total_candidates_fused=0,
                latency_ms=elapsed_ms,
                results=[],
                formatted_context="No verified technical documentation excerpts found.",
                citations=[],
            )

        candidate_k = max(top_k, top_k * candidate_multiplier)
        active_rrf_k = rrf_k or self.rrf_k
        active_dense_w = self.dense_weight if dense_weight is None else dense_weight
        active_bm25_w = self.bm25_weight if bm25_weight is None else bm25_weight

        dense_hits = self._dense_search(
            query=query,
            candidate_k=candidate_k,
            filter_dict=filter_dict,
        )
        bm25_hits = self.bm25.search(
            query=query,
            top_k=candidate_k,
            filter_dict=filter_dict,
        )

        fused = self.reciprocal_rank_fusion(
            dense_results=dense_hits,
            bm25_results=bm25_hits,
            rrf_k=active_rrf_k,
            dense_weight=active_dense_w,
            bm25_weight=active_bm25_w,
        )

        top_results = fused[:top_k]
        formatted_ctx = CitationFormatter.format_context(top_results, include_scores=True)
        citations = CitationFormatter.to_citations(top_results)

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        return HybridSearchResponse(
            query=query,
            top_k=top_k,
            total_indexed_chunks=total_indexed,
            total_candidates_fused=len(fused),
            latency_ms=elapsed_ms,
            results=top_results,
            formatted_context=formatted_ctx,
            citations=citations,
        )

    def search_multi_query(
        self,
        queries: Sequence[str],
        top_k: int = 10,
        filter_dict: Optional[Dict[str, Any]] = None,
        candidate_multiplier: int = 4,
    ) -> HybridSearchResponse:
        """
        Execute hybrid retrieval across decomposed sub-queries (e.g., one per maintenance
        frequency group), merging and deduplicating chunks by chunk_id while boosting
        chunks that satisfy multiple sub-queries.
        """
        t0 = time.perf_counter()
        unique_queries = [q.strip() for q in queries if q and q.strip()]
        if not unique_queries:
            return self.search("", top_k=top_k, filter_dict=filter_dict)

        merged: Dict[str, HybridSearchResult] = {}
        hit_counts: Dict[str, int] = {}

        for sub_q in unique_queries:
            sub_res = self.search(
                query=sub_q,
                top_k=top_k,
                filter_dict=filter_dict,
                candidate_multiplier=candidate_multiplier,
            )
            for hit in sub_res.results:
                hit_counts[hit.chunk_id] = hit_counts.get(hit.chunk_id, 0) + 1
                existing = merged.get(hit.chunk_id)
                if existing is None:
                    merged[hit.chunk_id] = hit.model_copy(deep=True)
                else:
                    existing.rrf_score = max(existing.rrf_score, hit.rrf_score)
                    if hit.dense_score is not None:
                        existing.dense_score = max(float(existing.dense_score or 0.0), float(hit.dense_score))
                    if hit.bm25_score is not None:
                        existing.bm25_score = max(float(existing.bm25_score or 0.0), float(hit.bm25_score))

        # Slight multi-query consensus boost so atomic table chunks matching all 7 groups rank #1
        ranked = sorted(
            merged.values(),
            key=lambda h: (
                h.rrf_score * (1.0 + 0.12 * min(hit_counts.get(h.chunk_id, 1) - 1, 5)),
                float(h.dense_score or 0.0),
            ),
            reverse=True,
        )
        top_results = ranked[:top_k]
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return HybridSearchResponse(
            query=unique_queries[0],
            top_k=top_k,
            total_indexed_chunks=max(self.vector_store.count(), self.bm25.count()),
            total_candidates_fused=len(ranked),
            latency_ms=elapsed_ms,
            results=top_results,
            formatted_context=CitationFormatter.format_context(top_results, include_scores=True),
            citations=CitationFormatter.to_citations(top_results),
        )

    def expand_neighbor_chunks(
        self,
        results: Sequence[HybridSearchResult],
        *,
        window: int = 1,
        include_page_tables: bool = True,
        max_total: int = 12,
    ) -> List[HybridSearchResult]:
        """
        Expand top retrieved hits by fetching adjacent chunks (chunk_index ± window)
        and any complete table chunks on the SAME (manual_id, page_num) so split tables
        or surrounding section context are never lost.
        """
        if not results:
            return []

        corpus = getattr(self.bm25, "_chunks", None) or []
        if not corpus:
            return list(results)[:max_total]

        # Index corpus by (manual_id, page_num) for O(1) neighbor lookup
        by_page: Dict[tuple, List[Dict[str, Any]]] = {}
        for item in corpus:
            meta = item.get("metadata") or {}
            key = (str(meta.get("manual_id") or ""), int(meta.get("page_num") or 0))
            by_page.setdefault(key, []).append(item)

        expanded: List[HybridSearchResult] = list(results)
        seen_ids = {h.chunk_id for h in expanded}

        # Expand neighbors for the top 3 anchor hits
        for anchor in list(results)[:3]:
            a_meta = anchor.metadata or {}
            a_key = (str(a_meta.get("manual_id") or ""), int(a_meta.get("page_num") or 0))
            a_idx = int(a_meta.get("chunk_index", 0))
            siblings = by_page.get(a_key, [])
            for sib in siblings:
                sib_id = str(sib.get("chunk_id") or "")
                if not sib_id or sib_id in seen_ids:
                    continue
                s_meta = dict(sib.get("metadata") or {})
                s_idx = int(s_meta.get("chunk_index", 0))
                is_table_sib = bool(s_meta.get("has_table")) or "[TABLE |" in str(sib.get("text") or "")
                if abs(s_idx - a_idx) <= window or (include_page_tables and is_table_sib):
                    seen_ids.add(sib_id)
                    doc_name = str(s_meta.get("document_name") or s_meta.get("filename") or "Manual")
                    pg = int(s_meta.get("page_num") or 1)
                    expanded.append(
                        HybridSearchResult(
                            chunk_id=sib_id,
                            text=str(sib.get("text") or ""),
                            rrf_score=round(anchor.rrf_score * (0.98 if is_table_sib else 0.92), 6),
                            dense_score=round(float(anchor.dense_score or 0.72) * (0.98 if is_table_sib else 0.94), 4),
                            bm25_score=anchor.bm25_score,
                            metadata=s_meta,
                            citation=f"[{doc_name}, Page {pg}]",
                        )
                    )
                    if len(expanded) >= max_total:
                        return expanded

        return expanded[:max_total]

    @staticmethod
    def rerank_for_intent(
        results: Sequence[HybridSearchResult],
        qu: QueryUnderstandingResult,
        min_relevance_score: float = 0.45,
    ) -> List[HybridSearchResult]:
        """
        Rerank RRF candidates by combining dual-engine retrieval strength with
        non-equipment topic & intent alignment, demoting TOC and mismatched sections,
        and boosting atomic table chunks & exact requested section headings.
        """
        scored: List[tuple] = []
        req_sec = (qu.requested_section or "").strip().lower()
        for hit in results:
            ass = validate_chunk_relevance(
                hit.text,
                hit.metadata,
                qu,
                chunk_id=hit.chunk_id,
                dense_score=hit.dense_score,
                bm25_score=hit.bm25_score,
                min_relevance_score=min_relevance_score,
            )
            composite = (
                (0.55 * ass.relevance_score)
                + (0.25 * float(hit.dense_score or 0.0))
                + (0.20 * min(1.0, float(hit.rrf_score) * 30.0))
            )
            is_table_chunk = bool((hit.metadata or {}).get("has_table")) or "[TABLE |" in hit.text
            if qu.requests_table and is_table_chunk and not ass.is_toc_or_boilerplate:
                composite += 0.16
            if req_sec and not ass.is_toc_or_boilerplate:
                sec_meta = str((hit.metadata or {}).get("section_title") or "").lower()
                text_head = hit.text[:260].lower()
                if (
                    sec_meta.startswith(f"{req_sec} ")
                    or f"| {req_sec} " in sec_meta
                    or f"section: {req_sec} " in text_head
                    or f"\n{req_sec} " in text_head
                    or text_head.startswith(f"{req_sec} ")
                ):
                    composite += 0.22
            if ass.is_toc_or_boilerplate or ass.is_mismatched_section:
                composite *= 0.25
            scored.append((1 if ass.is_relevant else 0, round(composite, 6), hit))

        scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
        return [row[2] for row in scored]
