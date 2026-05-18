from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List
import hashlib

import chromadb
from chromadb.config import Settings
import fitz

from agent.config import resolve_path
from agent.clients import OllamaEmbeddingClient


def get_client(cfg: Dict[str, Any]):
    persist_dir = resolve_path(cfg["rag"]["persist_directory"])
    persist_dir.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(persist_dir), settings=Settings(anonymized_telemetry=False))


def get_collection(cfg: Dict[str, Any], collection_key: str):
    collection_name = cfg["rag"]["collections"].get(collection_key, collection_key)
    client = get_client(cfg)
    return client.get_or_create_collection(name=collection_name)


def split_text(text: str, chunk_size: int, chunk_overlap: int) -> List[str]:
    text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
    if not text:
        return []
    chunks: List[str] = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        chunks.append(text[start:end])
        if end >= len(text):
            break
        start = max(end - chunk_overlap, start + 1)
    return chunks


def read_pdf_pages(path: Path) -> Iterable[tuple[int, str]]:
    doc = fitz.open(path)
    try:
        for idx, page in enumerate(doc, start=1):
            yield idx, page.get_text("text")
    finally:
        doc.close()


def read_text_file(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore")


def iter_documents_for_domain(cfg: Dict[str, Any], domain: str) -> Iterable[Dict[str, Any]]:
    doc_dir = resolve_path(cfg["rag"]["doc_dirs"][domain])
    if not doc_dir.exists():
        return
    chunk_size = int(cfg["rag"].get("chunk_size", 1500))
    chunk_overlap = int(cfg["rag"].get("chunk_overlap", 150))

    for path in sorted(doc_dir.rglob("*")):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            for page, page_text in read_pdf_pages(path):
                for i, chunk in enumerate(split_text(page_text, chunk_size, chunk_overlap)):
                    yield {
                        "id": stable_id(domain, path, page, i),
                        "text": chunk,
                        "metadata": {
                            "domain": domain,
                            "source": str(path.relative_to(resolve_path("."))),
                            "source_file": path.name,
                            "file_type": "pdf",
                            "page": page,
                            "chunk_index": i,
                        },
                    }
        elif suffix in {".md", ".txt"}:
            text = read_text_file(path)
            for i, chunk in enumerate(split_text(text, chunk_size, chunk_overlap)):
                yield {
                    "id": stable_id(domain, path, None, i),
                    "text": chunk,
                    "metadata": {
                        "domain": domain,
                        "source": str(path.relative_to(resolve_path("."))),
                        "source_file": path.name,
                        "file_type": suffix.lstrip("."),
                        "page": None,
                        "chunk_index": i,
                    },
                }


def stable_id(domain: str, path: Path, page: int | None, chunk_index: int) -> str:
    raw = f"{domain}|{path}|{page}|{chunk_index}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()


def build_indices(cfg: Dict[str, Any], embed_client: OllamaEmbeddingClient, rebuild: bool = False) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    client = get_client(cfg)
    for domain in cfg["rag"]["doc_dirs"]:
        collection_name = cfg["rag"]["collections"].get(domain, domain)
        if rebuild:
            try:
                client.delete_collection(collection_name)
            except Exception:
                pass
        collection = client.get_or_create_collection(name=collection_name)
        docs = list(iter_documents_for_domain(cfg, domain) or [])
        if not docs:
            counts[domain] = 0
            continue
        ids = [d["id"] for d in docs]
        texts = [d["text"] for d in docs]
        metas = [d["metadata"] for d in docs]
        embeddings = embed_client.embed(texts)
        collection.upsert(ids=ids, documents=texts, metadatas=metas, embeddings=embeddings)
        counts[domain] = len(docs)
    return counts


def retrieve(
    cfg: Dict[str, Any],
    embed_client: OllamaEmbeddingClient,
    query: str,
    collection_keys: List[str],
    top_k: int | None = None,
) -> List[Dict[str, Any]]:
    if top_k is None:
        top_k = int(cfg["rag"].get("top_k", 5))
    query_emb = embed_client.embed([query])[0]
    results: List[Dict[str, Any]] = []
    for key in collection_keys:
        try:
            collection = get_collection(cfg, key)
            if collection.count() == 0:
                continue
            out = collection.query(query_embeddings=[query_emb], n_results=top_k)
            docs = out.get("documents", [[]])[0]
            metas = out.get("metadatas", [[]])[0]
            dists = out.get("distances", [[]])[0]
            ids = out.get("ids", [[]])[0]
            for doc, meta, dist, item_id in zip(docs, metas, dists, ids):
                results.append({"id": item_id, "text": doc, "metadata": meta, "distance": dist, "collection": key})
        except Exception:
            continue
    results.sort(key=lambda x: x.get("distance", 1e9))
    return results[:top_k]
