"""Validate reviewed source chunks and print a reproducible index manifest.

No automatic scraping: source changes require editorial review of medical claims,
licensing and citations before updating the versioned JSON in source control.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.knowledge import Knowledge

if __name__ == "__main__":
    kb = Knowledge()
    print(json.dumps({"version": kb.version, "sha256": kb.digest, "chunks": len(kb.chunks), "indexed_terms": sum(len(v) for v in kb.index.values()), "retrieval": "deterministic lexical TF/IDF"}, indent=2))
