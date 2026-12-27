"""Shared BGE-M3 encoder and lossless per-project Chroma storage.

Batching/normalization follows original src/embedding/build_index.py; destructive
whole-collection rebuilds are replaced by paper-scoped replacement.
"""
from __future__ import annotations

import hashlib
import json
import gc
from pathlib import Path

from shared.schemas import Chunk

MODEL = "BAAI/bge-m3"
MODEL_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"


class BGEEncoder:
    def __init__(self, device: str = "cpu", local_only: bool = True):
        self.device, self.local_only = device, local_only
        self._model = None

    @property
    def model(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(MODEL, revision=MODEL_REVISION, device=self.device,
                                               local_files_only=self.local_only)
            self._model.max_seq_length = 1024
            if self.device.startswith("cuda"):
                self._model.half()
        return self._model

    def encode(self, texts: list[str]):
        return self.model.encode(texts, batch_size=16, normalize_embeddings=True,
                                 show_progress_bar=False, convert_to_numpy=True).tolist()

    def release(self):
        """Drop the owned model before a separate LLM process needs VRAM.

        Allocator statistics are local to PyTorch, not Ollama or total GPU use.
        Callers must measure external GPU memory separately.
        """
        if self._model is None:
            return {"model_loaded": False}
        self._model = None
        gc.collect()
        if self.device.startswith("cuda"):
            import torch
            torch.cuda.synchronize()
            torch.cuda.empty_cache()
            return {"model_loaded": False, "torch_allocated_bytes": torch.cuda.memory_allocated(),
                    "torch_reserved_bytes": torch.cuda.memory_reserved()}
        return {"model_loaded": False}


class ChromaIndex:
    def __init__(self, project_id: str, path: str | Path = "data/chroma", encoder=None, client=None):
        import chromadb
        self.encoder = encoder or BGEEncoder()
        self.query_trace = []
        Path(path).mkdir(parents=True, exist_ok=True)
        self.client = client or chromadb.PersistentClient(path=str(path))
        name = "rgpt_v2_" + hashlib.sha256(project_id.encode()).hexdigest()[:24]
        signature = getattr(self.encoder, "signature", f"{MODEL}@{MODEL_REVISION}:1024:normalized")
        self.collection = self.client.get_or_create_collection(name=name, embedding_function=None,
            metadata={"hnsw:space": "cosine", "embedding_signature": signature})
        if self.collection.metadata.get("embedding_signature") != signature:
            raise ValueError("collection embedding configuration mismatch")

    def replace_paper(self, paper_id: str, chunks: list[Chunk]):
        if any(c.paper_id != paper_id for c in chunks):
            raise ValueError("cannot index chunks from a different paper")
        if len({c.chunk_id for c in chunks}) != len(chunks):
            raise ValueError("duplicate chunk_id")
        vectors = self.encoder.encode([c.text for c in chunks]) if chunks else []
        # Encode before mutation, so an unavailable model does not erase a good index.
        old = set(self.collection.get(where={"paper_id": paper_id})["ids"])
        for start in range(0, len(chunks), 500):
            batch = chunks[start:start + 500]
            self.collection.upsert(ids=[c.chunk_id for c in batch], documents=[c.text for c in batch],
                embeddings=vectors[start:start + 500], metadatas=[{"paper_id": c.paper_id,
                    "chunk_json": c.model_dump_json()} for c in batch])
        stale = old - {c.chunk_id for c in chunks}
        if stale:
            self.collection.delete(ids=sorted(stale))

    def drop(self) -> None:
        """Delete this project's whole collection (all papers' chunks and vectors)."""
        self.client.delete_collection(self.collection.name)

    def all_chunks(self, paper_id: str) -> list[Chunk]:
        result = self.collection.get(where={"paper_id": paper_id}, include=["metadatas"])
        return sorted([Chunk.model_validate_json(m["chunk_json"]) for m in result["metadatas"]],
                      key=lambda c: c.chunk_index)

    def search(self, query: str, paper_id: str, n: int = 50) -> list[Chunk]:
        """Exact cosine search over one paper's stored vectors.

        Chroma's HNSW index is approximate, and with a paper filter its results
        depend on every other paper in the project: adding papers could change
        which passages a paper gets (seen as a Kaggle answer refused with
        RemoteRequestChanged). A paper has a few hundred chunks, so scoring all
        of them is cheap, and the result depends only on the paper and query.
        Ties are broken by chunk id."""
        import numpy as np
        stored = self.collection.get(where={"paper_id": paper_id}, include=["embeddings", "metadatas"])
        if not stored["ids"]:
            return []
        vectors = np.asarray(stored["embeddings"], dtype=np.float64)
        q = np.asarray(self.encoder.encode([query]), dtype=np.float64)[0]
        norms = np.linalg.norm(vectors, axis=1) * np.linalg.norm(q)
        distances = 1.0 - (vectors @ q) / np.where(norms == 0, 1.0, norms)
        order = sorted(range(len(stored["ids"])), key=lambda i: (round(float(distances[i]), 12), stored["ids"][i]))[:n]
        chunks = [Chunk.model_validate_json(stored["metadatas"][i]["chunk_json"]) for i in order]
        self.query_trace.append({"query": query, "strategy": "dense_cosine_exact", "requested_hits": n,
            "hits": [{"chunk_id": c.chunk_id, "rank": rank, "score": 1-float(distances[i]),
                      "distance": float(distances[i]), "score_kind": "cosine_similarity",
                      "source_ref": c.reference().model_dump()} for rank, (c, i)
                     in enumerate(zip(chunks, order), 1)]})
        return chunks

    def release_encoder(self):
        release = getattr(self.encoder, "release", None)
        return release() if release else None
