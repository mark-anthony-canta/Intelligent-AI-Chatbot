"""Offline verification for hybrid semantic OKF ranking."""

from __future__ import annotations

import time

import okf_tools


def _concept(path: str, title: str, body: str) -> dict[str, object]:
    return {
        "path": path,
        "title": title,
        "type": "Approved FAQ",
        "description": "",
        "tags": ["FAQ"],
        "body": body,
        "modifiedTime": "test",
    }


def main() -> None:
    store = _concept(
        "faq/store-timeline.md",
        "Shopify Project Timeline",
        "A store schedule depends on scope and requirements.",
    )
    unrelated = _concept(
        "faq/contact.md",
        "Contact Mark",
        "Use the documented email address to contact Mark.",
    )
    original_catalog = okf_tools._catalog
    original_expiry = okf_tools._catalog_expires_at
    original_snapshot_attempted = okf_tools._catalog_snapshot_load_attempted
    original_semantic_scores = okf_tools._semantic_scores

    try:
        okf_tools._catalog = {
            "concepts": [store, unrelated],
            "filesByPath": {},
            "directories": [],
            "errors": [],
            "builtAt": time.time(),
        }
        okf_tools._catalog_expires_at = time.monotonic() + 3600
        okf_tools._catalog_snapshot_load_attempted = True
        okf_tools._semantic_scores = lambda _query, _concepts: {
            "faq/store-timeline.md": 0.88,
            "faq/contact.md": 0.12,
        }

        results = okf_tools.search_okf(
            "How quickly can you build my ecommerce site?",
            limit=2,
        )
        assert results
        assert results[0]["path"] == "faq/store-timeline.md"
        assert results[0]["keywordScore"] == 0
        assert results[0]["semanticScore"] == 0.88
        assert results[0]["searchMode"] == "hybrid"

        assert round(okf_tools._cosine_similarity([1, 0], [1, 0]), 4) == 1.0
        assert round(okf_tools._cosine_similarity([1, 0], [0, 1]), 4) == 0.0
    finally:
        okf_tools._catalog = original_catalog
        okf_tools._catalog_expires_at = original_expiry
        okf_tools._catalog_snapshot_load_attempted = original_snapshot_attempted
        okf_tools._semantic_scores = original_semantic_scores

    print("Semantic search verification passed.")


if __name__ == "__main__":
    main()
