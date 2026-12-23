from __future__ import annotations

import argparse
import json
from pathlib import Path

from customer_support_agent.policy_rag import (
    DEFAULT_INDEX_PATH,
    DEFAULT_POLICY_PATH,
    EMBEDDING_MODEL,
    OllamaEmbeddings,
    PolicyIndex,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest and retrieve return-policy evidence")
    parser.add_argument("command", choices=("ingest", "search"))
    parser.add_argument("query", nargs="?", help="Natural-language policy question for search")
    parser.add_argument("--policy", default=str(DEFAULT_POLICY_PATH), help="Source return-policy DOCX")
    parser.add_argument("--index", default=str(DEFAULT_INDEX_PATH), help="Local Chroma persistence directory")
    parser.add_argument("--model", default=EMBEDDING_MODEL, help="Ollama embedding model tag")
    parser.add_argument("--limit", type=int, default=3, help="Maximum retrieved chunks (1–10)")
    arguments = parser.parse_args()

    index = PolicyIndex(Path(arguments.index), OllamaEmbeddings(arguments.model))
    if arguments.command == "ingest":
        chunks = index.ingest(Path(arguments.policy))
        print(f"Indexed {len(chunks)} chunks from {arguments.policy}")
        print(f"Policy SHA-256: {chunks[0].document_hash}")
        print(f"Embedding model: {arguments.model}")
        return

    if not arguments.query:
        parser.error("search requires a natural-language question")
    matches = index.search(arguments.query, Path(arguments.policy), arguments.limit)
    print(json.dumps([
        {
            "chunkId": match.chunk_id,
            "sectionTitle": match.section_title,
            "text": match.text,
            "sourcePath": match.source_path,
            "documentHash": match.document_hash,
            "score": match.score,
        }
        for match in matches
    ], indent=2))


if __name__ == "__main__":
    main()
