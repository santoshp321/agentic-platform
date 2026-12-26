from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import chromadb
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from ollama import Client

COLLECTION_NAME = "return_policy"
EMBEDDING_MODEL = os.environ.get("OLLAMA_EMBEDDING_MODEL", "nomic-embed-text:v1.5")
REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_POLICY_PATH = REPOSITORY_ROOT / "docs/policies/return-policy.docx"
DEFAULT_INDEX_PATH = Path(__file__).resolve().parents[2] / "data/chroma"


class EmbeddingProvider(Protocol):
    model_name: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class OllamaEmbeddings:
    def __init__(self, model_name: str = EMBEDDING_MODEL, host: str | None = None,
                 timeout: float = 30):
        self.model_name = model_name
        configured_host = host or os.environ.get("OLLAMA_HOST") or None
        self.client = Client(host=configured_host, timeout=timeout)

    def embed(self, texts: list[str]) -> list[list[float]]:
        response = self.client.embed(model=self.model_name, input=texts)
        return response.embeddings


@dataclass(frozen=True)
class PolicyChunk:
    chunk_id: str
    section_title: str
    text: str
    source_path: str
    document_hash: str


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    section_title: str
    text: str
    source_path: str
    document_hash: str
    score: float


class StalePolicyIndexError(RuntimeError):
    """Raised when the indexed policy does not match the current source file."""


class PolicyNotIndexedError(RuntimeError):
    """Raised when the policy source has not been indexed yet."""


def _iter_blocks(document: Document):
    """Yield top-level DOCX paragraphs and tables in document order."""
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.text.paragraph import Paragraph

    parent = document.element.body
    for child in parent.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, document)
        elif isinstance(child, CT_Tbl):
            yield Table(child, document)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def extract_policy_chunks(path: Path, source_path: str | None = None) -> list[PolicyChunk]:
    """Read headings, prose and labelled table rows from the policy DOCX."""
    path = path.resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Policy document not found: {path}")

    document_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    try:
        stable_source = source_path or path.relative_to(REPOSITORY_ROOT).as_posix()
    except ValueError:
        stable_source = path.name

    document = Document(path)
    chunks: list[PolicyChunk] = []
    current_title = "Policy overview"
    paragraphs: list[str] = []

    def emit(title: str, text: str, discriminator: str) -> None:
        text = _clean(text)
        if not text:
            return
        digest = hashlib.sha256(f"{title}\n{discriminator}\n{text}".encode()).hexdigest()[:20]
        chunks.append(PolicyChunk(digest, title, text, stable_source, document_hash))

    def flush_paragraphs() -> None:
        if paragraphs:
            emit(current_title, "\n".join(paragraphs), "section")
            paragraphs.clear()

    for block in _iter_blocks(document):
        if isinstance(block, Paragraph):
            text = _clean(block.text)
            if not text:
                continue
            if block.style.name.startswith("Heading"):
                flush_paragraphs()
                current_title = text
            else:
                paragraphs.append(text)
            continue

        flush_paragraphs()
        if not block.rows:
            continue
        headers = [_clean(cell.text) for cell in block.rows[0].cells]
        for row_number, row in enumerate(block.rows[1:], start=1):
            values = [_clean(cell.text) for cell in row.cells]
            labelled = [f"{header}: {value}" for header, value in zip(headers, values) if value]
            if labelled:
                emit(current_title, f"{current_title}. " + ". ".join(labelled), f"table-row-{row_number}")

    flush_paragraphs()
    return chunks


class PolicyIndex:
    def __init__(self, persist_path: Path, embeddings: EmbeddingProvider):
        self.client = chromadb.PersistentClient(path=str(persist_path))
        self.collection = self.client.get_or_create_collection(
            name=COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )
        self.embeddings = embeddings

    def ingest(self, policy_path: Path, source_path: str | None = None) -> list[PolicyChunk]:
        chunks = extract_policy_chunks(policy_path, source_path)
        vectors = self.embeddings.embed([chunk.text for chunk in chunks])
        if len(vectors) != len(chunks):
            raise ValueError("Embedding provider returned a different number of vectors than chunks")

        previous = self.collection.get(where={"source_path": chunks[0].source_path}, include=[])
        if previous["ids"]:
            self.collection.delete(ids=previous["ids"])
        self.collection.add(
            ids=[chunk.chunk_id for chunk in chunks],
            documents=[chunk.text for chunk in chunks],
            embeddings=vectors,
            metadatas=[
                {
                    "section_title": chunk.section_title,
                    "source_path": chunk.source_path,
                    "document_hash": chunk.document_hash,
                    "embedding_model": self.embeddings.model_name,
                }
                for chunk in chunks
            ],
        )
        return chunks

    def search(self, query: str, policy_path: Path, limit: int = 3) -> list[RetrievedChunk]:
        if not query.strip():
            raise ValueError("query must not be blank")
        if not 1 <= limit <= 10:
            raise ValueError("limit must be between 1 and 10")
        current_hash = hashlib.sha256(policy_path.read_bytes()).hexdigest()
        source_path = self._source_path(policy_path)
        indexed = self.collection.get(where={"source_path": source_path}, include=["metadatas"])
        if not indexed["ids"]:
            raise PolicyNotIndexedError("Return policy is not indexed; run ingestion before retrieval")
        if any(item["document_hash"] != current_hash for item in indexed["metadatas"]):
            raise StalePolicyIndexError("Return policy changed; re-run ingestion before retrieval")
        query_vector = self.embeddings.embed([query])[0]
        results = self.collection.query(
            query_embeddings=[query_vector],
            n_results=limit,
            where={"source_path": source_path},
            include=["documents", "metadatas", "distances"],
        )
        found: list[RetrievedChunk] = []
        for chunk_id, text, metadata, distance in zip(
            results["ids"][0], results["documents"][0], results["metadatas"][0], results["distances"][0]
        ):
            if metadata["document_hash"] != current_hash:
                raise StalePolicyIndexError("Return policy changed; re-run ingestion before retrieval")
            found.append(
                RetrievedChunk(
                    chunk_id=chunk_id,
                    section_title=metadata["section_title"],
                    text=text,
                    source_path=metadata["source_path"],
                    document_hash=metadata["document_hash"],
                    score=1.0 - float(distance),
                )
            )
        return found

    @staticmethod
    def _source_path(policy_path: Path) -> str:
        path = policy_path.resolve()
        try:
            return path.relative_to(REPOSITORY_ROOT).as_posix()
        except ValueError:
            return path.name
