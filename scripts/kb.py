"""Operator commands for the knowledge base: validate, migrate and seed (spec §6).

Migrations and seeding use the write identity in KB_ADMIN_DATABASE_URL. The app itself reads
with the read-only DATABASE_URL and never runs these.

Usage:
    uv run python -m scripts.kb validate
    uv run python -m scripts.kb migrate
    uv run python -m scripts.kb seed [--embedder ollama|hashing]
"""

import argparse
import os
import sys
from pathlib import Path

from investigator.config import DEFAULT_KB_DIR, EMBEDDING_TIMEOUT_S
from investigator.embeddings import Embedder, HashingEmbedder, OllamaEmbedder
from investigator.kb_store import apply_migrations, seed
from investigator.retrieval import load_corpus

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
SEED_TIMEOUT_S = 60.0  # seeding embeds the whole corpus at once, outside any request


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("command", choices=["validate", "migrate", "seed"])
    parser.add_argument("--embedder", choices=["ollama", "hashing"], default="ollama")
    args = parser.parse_args()
    chunks = load_corpus(Path(os.environ.get("KB_DIR", DEFAULT_KB_DIR)))
    if args.command == "validate":
        print(f"{len(chunks)} chunks are valid.")
        return
    conninfo = os.environ.get("KB_ADMIN_DATABASE_URL")
    if not conninfo:
        sys.exit("Set KB_ADMIN_DATABASE_URL to the migration and seed identity.")
    if args.command == "migrate":
        applied = apply_migrations(conninfo, MIGRATIONS_DIR)
        print(f"Applied: {', '.join(applied) or 'nothing new'}.")
        return
    report = seed(conninfo, chunks, _embedder(args.embedder))
    print(
        f"Activated corpus {report.corpus_version}: "
        f"{report.embedded} chunks embedded, {report.reused} reused."
    )


def _embedder(name: str) -> Embedder:
    if name == "hashing":
        return HashingEmbedder()
    base_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
    model = os.environ.get("EMBEDDING_MODEL", "nomic-embed-text")
    return OllamaEmbedder(base_url, model, timeout_s=max(SEED_TIMEOUT_S, EMBEDDING_TIMEOUT_S))


if __name__ == "__main__":
    main()
