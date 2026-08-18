"""
OKF tools for the Google Drive knowledge base.

This module:

- Finds Markdown files inside the configured Google Drive folder.
- Reads YAML frontmatter from each OKF concept.
- Builds an in-memory searchable catalog.
- Caches unchanged files using their Google Drive file ID and modified time.
- Provides tools that Gemini can use later.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from threading import Event, Lock, RLock, Thread
from typing import Any

import yaml
from dotenv import load_dotenv
from google import genai
from google.genai import types

from drive_tools import list_drive_files, read_drive_file, refresh_drive_catalog


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

OKF_CATALOG_CACHE_SECONDS = max(
    30,
    int(os.getenv("OKF_CATALOG_CACHE_SECONDS", "300")),
)

OKF_DEFAULT_SEARCH_RESULTS = max(
    1,
    int(os.getenv("OKF_SEARCH_RESULTS", "5")),
)

OKF_SEMANTIC_SEARCH_ENABLED = (
    os.getenv("OKF_SEMANTIC_SEARCH_ENABLED", "true").strip().lower()
    in {"1", "true", "yes", "on"}
)
OKF_EMBEDDING_MODEL = os.getenv(
    "OKF_EMBEDDING_MODEL",
    "gemini-embedding-001",
).strip()
OKF_EMBEDDING_DIMENSIONS = max(
    128,
    int(os.getenv("OKF_EMBEDDING_DIMENSIONS", "768")),
)
OKF_EMBEDDING_BATCH_SIZE = max(
    1,
    min(int(os.getenv("OKF_EMBEDDING_BATCH_SIZE", "20")), 100),
)
OKF_EMBEDDING_MAX_CHARS = max(
    1000,
    int(os.getenv("OKF_EMBEDDING_MAX_CHARS", "12000")),
)
OKF_SEMANTIC_MIN_SCORE = min(
    1.0,
    max(0.0, float(os.getenv("OKF_SEMANTIC_MIN_SCORE", "0.60"))),
)
OKF_SEMANTIC_SCORE_WEIGHT = max(
    1.0,
    float(os.getenv("OKF_SEMANTIC_SCORE_WEIGHT", "50")),
)
OKF_APPROVED_FAQ_BONUS = max(
    0.0,
    float(os.getenv("OKF_APPROVED_FAQ_BONUS", "20")),
)
OKF_EMBEDDING_CACHE_FILE = os.getenv(
    "OKF_EMBEDDING_CACHE_FILE",
    "data/okf-embeddings.json",
).strip()
OKF_CATALOG_SNAPSHOT_FILE = os.getenv(
    "OKF_CATALOG_SNAPSHOT_FILE",
    "data/okf-catalog.json",
).strip()
OKF_BACKGROUND_REFRESH_ENABLED = (
    os.getenv("OKF_BACKGROUND_REFRESH_ENABLED", "true").strip().lower()
    in {"1", "true", "yes", "on"}
)
OKF_BACKGROUND_REFRESH_SECONDS = max(
    30,
    int(os.getenv("OKF_BACKGROUND_REFRESH_SECONDS", "300")),
)

WORD_PATTERN = re.compile(r"[a-zA-Z0-9_-]+")

QUERY_STOP_WORDS = {
    "a",
    "about",
    "an",
    "and",
    "are",
    "can",
    "do",
    "does",
    "for",
    "from",
    "give",
    "has",
    "have",
    "his",
    "in",
    "is",
    "me",
    "of",
    "on",
    "please",
    "show",
    "tell",
    "the",
    "to",
    "what",
    "which",
    "who",
    "with",
}

IDENTITY_WORDS = {"mark", "anthony", "canta"}

_catalog_lock = RLock()
_embedding_lock = RLock()
_refresh_lock = Lock()
_refresh_stop_event = Event()
_catalog: dict[str, Any] | None = None
_catalog_expires_at = 0.0
_catalog_snapshot_load_attempted = False
_refresh_thread: Thread | None = None
_embedding_client: genai.Client | None = None
_query_embedding_cache: dict[str, list[float]] = {}
_refresh_status: dict[str, Any] = {
    "state": "not_loaded",
    "source": None,
    "lastRefreshAt": None,
    "lastRefreshDurationMs": None,
    "lastError": None,
    "semanticError": None,
}

logger = logging.getLogger(__name__)

# File contents are cached using:
#
#     Google Drive file ID + modifiedTime
#
# If a file is updated in Drive, its modifiedTime changes and the old cached
# content is no longer used.
_content_cache: dict[str, str] = {}


def _embedding_cache_path() -> Path:
    path = Path(OKF_EMBEDDING_CACHE_FILE)
    if not path.is_absolute():
        path = Path(BASE_DIR) / path
    return path.resolve()


def _catalog_snapshot_path() -> Path:
    path = Path(OKF_CATALOG_SNAPSHOT_FILE)
    if not path.is_absolute():
        path = Path(BASE_DIR) / path
    return path.resolve()


def _drive_folder_fingerprint() -> str:
    folder_id = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "").strip()
    return hashlib.sha256(folder_id.encode("utf-8")).hexdigest()


def _snapshot_payload(catalog: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": 1,
        "driveFolderFingerprint": _drive_folder_fingerprint(),
        "savedAt": datetime.now(timezone.utc).isoformat(),
        "catalog": {
            "concepts": catalog["concepts"],
            "directories": catalog["directories"],
            "errors": catalog["errors"],
            "builtAt": catalog["builtAt"],
        },
    }


def _save_catalog_snapshot(catalog: dict[str, Any]) -> None:
    path = _catalog_snapshot_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    temporary_path.write_text(
        json.dumps(
            _snapshot_payload(catalog),
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        ),
        encoding="utf-8",
    )
    temporary_path.replace(path)


def _load_catalog_snapshot() -> dict[str, Any] | None:
    path = _catalog_snapshot_path()
    if not path.exists():
        return None

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        logger.warning("Persistent OKF catalog could not be read.")
        return None

    catalog = payload.get("catalog")
    if (
        payload.get("version") != 1
        or payload.get("driveFolderFingerprint") != _drive_folder_fingerprint()
        or not isinstance(catalog, dict)
        or not isinstance(catalog.get("concepts"), list)
    ):
        return None

    concepts = catalog["concepts"]
    return {
        "concepts": concepts,
        "filesByPath": {
            concept["path"].lower(): concept
            for concept in concepts
            if isinstance(concept, dict) and concept.get("path")
        },
        "directories": catalog.get("directories", []),
        "errors": catalog.get("errors", []),
        "builtAt": catalog.get("builtAt", 0.0),
    }


def _get_embedding_client() -> genai.Client:
    global _embedding_client

    if _embedding_client is None:
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is required for semantic search.")
        _embedding_client = genai.Client(api_key=api_key)
    return _embedding_client


def _cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0

    dot_product = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))

    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot_product / (left_norm * right_norm)


def _semantic_document_text(concept: dict[str, Any]) -> str:
    tags = ", ".join(concept["tags"])
    text = (
        f"Title: {concept['title']}\n"
        f"Type: {concept['type']}\n"
        f"Path: {concept['path']}\n"
        f"Description: {concept['description']}\n"
        f"Tags: {tags}\n\n"
        f"{concept['body']}"
    )
    return text[:OKF_EMBEDDING_MAX_CHARS]


def _load_embedding_cache() -> dict[str, Any]:
    path = _embedding_cache_path()
    if not path.exists():
        return {"version": 1, "items": {}}

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {"version": 1, "items": {}}

    if (
        data.get("version") != 1
        or data.get("model") != OKF_EMBEDDING_MODEL
        or data.get("dimensions") != OKF_EMBEDDING_DIMENSIONS
        or not isinstance(data.get("items"), dict)
    ):
        return {"version": 1, "items": {}}
    return data


def _save_embedding_cache(items: dict[str, Any]) -> None:
    path = _embedding_cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "model": OKF_EMBEDDING_MODEL,
        "dimensions": OKF_EMBEDDING_DIMENSIONS,
        "items": items,
    }
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    temporary_path.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    temporary_path.replace(path)


def _embed_documents(texts: list[str]) -> list[list[float]]:
    response = _get_embedding_client().models.embed_content(
        model=OKF_EMBEDDING_MODEL,
        contents=texts,
        config=types.EmbedContentConfig(
            task_type="RETRIEVAL_DOCUMENT",
            output_dimensionality=OKF_EMBEDDING_DIMENSIONS,
        ),
    )
    return [list(embedding.values or []) for embedding in response.embeddings or []]


def _embed_query(query: str) -> list[float]:
    cache_key = hashlib.sha256(query.strip().lower().encode("utf-8")).hexdigest()
    cached = _query_embedding_cache.get(cache_key)
    if cached is not None:
        return cached

    response = _get_embedding_client().models.embed_content(
        model=OKF_EMBEDDING_MODEL,
        contents=query,
        config=types.EmbedContentConfig(
            task_type="RETRIEVAL_QUERY",
            output_dimensionality=OKF_EMBEDDING_DIMENSIONS,
        ),
    )
    embeddings = response.embeddings or []
    values = list(embeddings[0].values or []) if embeddings else []
    if values:
        if len(_query_embedding_cache) >= 128:
            _query_embedding_cache.pop(next(iter(_query_embedding_cache)))
        _query_embedding_cache[cache_key] = values
    return values


def _ensure_document_embeddings(
    concepts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Load or create document vectors for the active OKF catalog."""

    if not OKF_SEMANTIC_SEARCH_ENABLED or not OKF_EMBEDDING_MODEL:
        return {}

    with _embedding_lock:
        cache = _load_embedding_cache()
        cached_items = cache.get("items", {})
        current_items: dict[str, Any] = {}
        missing: list[tuple[dict[str, Any], str, str]] = []

        for concept in concepts:
            text = _semantic_document_text(concept)
            content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
            cached = cached_items.get(concept["path"])

            if (
                isinstance(cached, dict)
                and cached.get("contentHash") == content_hash
                and isinstance(cached.get("values"), list)
                and len(cached["values"]) == OKF_EMBEDDING_DIMENSIONS
            ):
                current_items[concept["path"]] = cached
            else:
                missing.append((concept, text, content_hash))

        for start in range(0, len(missing), OKF_EMBEDDING_BATCH_SIZE):
            batch = missing[start : start + OKF_EMBEDDING_BATCH_SIZE]
            vectors = _embed_documents([item[1] for item in batch])
            if len(vectors) != len(batch):
                raise RuntimeError("Embedding API returned an unexpected batch size.")

            for (concept, _text, content_hash), vector in zip(batch, vectors):
                if len(vector) != OKF_EMBEDDING_DIMENSIONS:
                    raise RuntimeError("Embedding API returned an unexpected dimension.")
                current_items[concept["path"]] = {
                    "contentHash": content_hash,
                    "modifiedTime": concept.get("modifiedTime"),
                    "values": vector,
                }

        if missing or set(current_items) != set(cached_items):
            _save_embedding_cache(current_items)

        return current_items


def _semantic_scores(
    query: str,
    concepts: list[dict[str, Any]],
) -> dict[str, float]:
    """Return cosine-similarity scores, caching unchanged documents locally."""

    document_embeddings = _ensure_document_embeddings(concepts)
    if not document_embeddings:
        return {}

    query_vector = _embed_query(query)
    if not query_vector:
        return {}

    return {
        path: _cosine_similarity(query_vector, item["values"])
        for path, item in document_embeddings.items()
    }


def _normalize_path(path: str) -> str:
    """
    Convert a supplied OKF path into a safe bundle-relative path.
    """

    normalized = path.strip().replace("\\", "/").strip("/")

    if not normalized:
        return ""

    path_parts = PurePosixPath(normalized).parts

    if ".." in path_parts:
        raise ValueError("Parent-directory paths are not allowed.")

    return "/".join(path_parts)


def _default_title(path: str) -> str:
    """
    Create a readable title from a Markdown filename.
    """

    stem = PurePosixPath(path).stem
    return stem.replace("-", " ").replace("_", " ").strip().title()


def _parse_frontmatter(
    content: str,
) -> tuple[dict[str, Any], str, str | None]:
    """
    Parse YAML frontmatter and return:

        metadata, Markdown body, error
    """

    lines = content.splitlines()

    if not lines or lines[0].strip() != "---":
        return {}, content, None

    closing_line = None

    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            closing_line = index
            break

    if closing_line is None:
        return {}, content, "YAML frontmatter has no closing '---' line."

    yaml_text = "\n".join(lines[1:closing_line])
    body = "\n".join(lines[closing_line + 1 :]).strip()

    try:
        metadata = yaml.safe_load(yaml_text) or {}
    except yaml.YAMLError as exc:
        return {}, body, f"Invalid YAML frontmatter: {exc}"

    if not isinstance(metadata, dict):
        return {}, body, "YAML frontmatter must contain key-value fields."

    return metadata, body, None


def _normalize_tags(value: Any) -> list[str]:
    """
    Convert an OKF tags field into a clean list of strings.
    """

    if value is None:
        return []

    if isinstance(value, list):
        return [
            str(tag).strip()
            for tag in value
            if str(tag).strip()
        ]

    if isinstance(value, str):
        return [
            tag.strip()
            for tag in value.split(",")
            if tag.strip()
        ]

    return [str(value).strip()]


def _read_cached_drive_file(file_info: dict[str, Any]) -> str:
    """
    Read a Drive file, reusing its cached contents when it has not changed.
    """

    file_id = file_info["id"]
    modified_time = file_info.get("modifiedTime") or ""
    cache_key = f"{file_id}:{modified_time}"

    cached_content = _content_cache.get(cache_key)

    if cached_content is not None:
        return cached_content

    content = read_drive_file(file_id)

    # drive_tools.py adds a display header before the actual file contents.
    # Remove that header so YAML frontmatter begins with "---".
    if content.startswith("FILE NAME: "):
        header, separator, raw_content = content.partition("\n\n")

        if separator and "DRIVE FILE ID:" in header:
            content = raw_content

    _content_cache[cache_key] = content

    return content


def _build_catalog(
    previous_catalog: dict[str, Any] | None = None,
    *,
    force_drive_refresh: bool = False,
) -> dict[str, Any]:
    """
    Scan Drive and create an OKF metadata and content catalog.
    """

    drive_files = (
        refresh_drive_catalog()
        if force_drive_refresh
        else list_drive_files()
    )

    concepts: list[dict[str, Any]] = []
    files_by_path: dict[str, dict[str, Any]] = {}
    directories: set[str] = set()
    errors: list[str] = []
    changed_documents = 0
    reused_documents = 0
    previous_by_id = {
        concept["id"]: concept
        for concept in (previous_catalog or {}).get("concepts", [])
        if concept.get("id")
    }

    def add_concept(concept: dict[str, Any]) -> None:
        concepts.append(concept)
        files_by_path[concept["path"].lower()] = concept

        path_parts = PurePosixPath(concept["path"]).parts[:-1]
        for depth in range(1, len(path_parts) + 1):
            directories.add("/".join(path_parts[:depth]))

        if concept.get("frontmatterError"):
            errors.append(
                f"{concept['path']}: {concept['frontmatterError']}"
            )
        if concept.get("isConcept") and not concept.get("metadata", {}).get("type"):
            errors.append(
                f"{concept['path']}: Missing required OKF frontmatter field 'type'."
            )

    for drive_file in drive_files:
        path = _normalize_path(str(drive_file.get("path", "")))

        # OKF v0.2 concept documents use Markdown files.
        if not path.lower().endswith(".md"):
            continue

        previous = previous_by_id.get(drive_file["id"])
        if (
            previous
            and previous.get("path") == path
            and previous.get("modifiedTime") == drive_file.get("modifiedTime")
            and isinstance(previous.get("content"), str)
        ):
            add_concept(previous)
            reused_documents += 1
            continue

        content = _read_cached_drive_file(drive_file)

        if content.startswith("Error:") or content.startswith("Could not read"):
            errors.append(f"{path}: {content}")
            continue

        metadata, body, frontmatter_error = _parse_frontmatter(content)

        filename = PurePosixPath(path).name
        lower_filename = filename.lower()

        is_index = lower_filename == "index.md"
        is_log = lower_filename == "log.md"
        is_concept = not is_index and not is_log

        title = str(
            metadata.get("title") or _default_title(path)
        ).strip()

        concept_type = str(
            metadata.get("type")
            or ("Index" if is_index else "Log" if is_log else "Unknown")
        ).strip()

        description = str(metadata.get("description") or "").strip()
        tags = _normalize_tags(metadata.get("tags"))

        parent_path = str(PurePosixPath(path).parent)

        if parent_path == ".":
            parent_path = ""

        concept = {
            "id": drive_file["id"],
            "path": path,
            "parentPath": parent_path,
            "name": filename,
            "title": title,
            "type": concept_type,
            "description": description,
            "tags": tags,
            "resource": metadata.get("resource"),
            "metadata": metadata,
            "body": body,
            "content": content,
            "modifiedTime": drive_file.get("modifiedTime"),
            "isIndex": is_index,
            "isLog": is_log,
            "isConcept": is_concept,
            "frontmatterError": frontmatter_error,
        }
        add_concept(concept)
        changed_documents += 1

    concepts.sort(key=lambda item: item["path"].lower())

    return {
        "concepts": concepts,
        "filesByPath": files_by_path,
        "directories": sorted(directories, key=str.lower),
        "errors": errors,
        "builtAt": time.time(),
        "changedDocuments": changed_documents,
        "reusedDocuments": reused_documents,
    }


def _ensure_catalog_snapshot_loaded() -> None:
    global _catalog
    global _catalog_expires_at
    global _catalog_snapshot_load_attempted

    with _catalog_lock:
        if _catalog_snapshot_load_attempted:
            return
        _catalog_snapshot_load_attempted = True
        snapshot = _load_catalog_snapshot()
        if snapshot is None:
            return
        _catalog = snapshot
        _catalog_expires_at = time.monotonic() + OKF_CATALOG_CACHE_SECONDS
        _refresh_status.update(
            {
                "state": "ready",
                "source": "persistent_snapshot",
                "lastError": None,
            }
        )


def _refresh_catalog_from_drive(
    *,
    force_drive_refresh: bool,
) -> dict[str, Any]:
    global _catalog
    global _catalog_expires_at

    with _refresh_lock:
        _ensure_catalog_snapshot_loaded()
        with _catalog_lock:
            previous_catalog = _catalog
            _refresh_status.update(
                {
                    "state": "refreshing",
                    "lastError": None,
                    "semanticError": None,
                }
            )

        started_at = time.perf_counter()

        try:
            refreshed = _build_catalog(
                previous_catalog,
                force_drive_refresh=force_drive_refresh,
            )

            try:
                _save_catalog_snapshot(refreshed)
            except Exception as exc:
                logger.warning("Persistent OKF catalog could not be saved: %s", exc)

            semantic_error = None
            try:
                _ensure_document_embeddings(refreshed["concepts"])
            except Exception as exc:
                semantic_error = str(exc)
                logger.warning("Background embedding refresh failed: %s", exc)

            duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
            with _catalog_lock:
                _catalog = refreshed
                _catalog_expires_at = (
                    time.monotonic() + OKF_CATALOG_CACHE_SECONDS
                )
                _refresh_status.update(
                    {
                        "state": "ready",
                        "source": "google_drive",
                        "lastRefreshAt": datetime.now(timezone.utc).isoformat(),
                        "lastRefreshDurationMs": duration_ms,
                        "lastError": None,
                        "semanticError": semantic_error,
                        "changedDocuments": refreshed["changedDocuments"],
                        "reusedDocuments": refreshed["reusedDocuments"],
                    }
                )
            return refreshed
        except Exception as exc:
            with _catalog_lock:
                _refresh_status.update(
                    {
                        "state": "ready" if _catalog else "error",
                        "lastError": str(exc),
                        "lastRefreshDurationMs": round(
                            (time.perf_counter() - started_at) * 1000,
                            2,
                        ),
                    }
                )
            raise


def refresh_okf_catalog(force: bool = False) -> dict[str, Any]:
    """Return the active snapshot, or synchronously build the first one."""

    _ensure_catalog_snapshot_loaded()

    if force:
        return _refresh_catalog_from_drive(force_drive_refresh=True)

    with _catalog_lock:
        if _catalog is not None:
            return _catalog

    return _refresh_catalog_from_drive(force_drive_refresh=False)


def _background_refresh_loop() -> None:
    while not _refresh_stop_event.is_set():
        try:
            _refresh_catalog_from_drive(force_drive_refresh=True)
        except Exception:
            logger.exception("Background OKF refresh failed.")
        if _refresh_stop_event.wait(OKF_BACKGROUND_REFRESH_SECONDS):
            break


def start_okf_background_refresh() -> None:
    """Load the persistent snapshot and refresh Drive on a daemon thread."""

    global _refresh_thread

    _ensure_catalog_snapshot_loaded()
    if not OKF_BACKGROUND_REFRESH_ENABLED:
        return

    with _catalog_lock:
        if _refresh_thread and _refresh_thread.is_alive():
            return
        _refresh_stop_event.clear()
        _refresh_thread = Thread(
            target=_background_refresh_loop,
            name="okf-background-refresh",
            daemon=True,
        )
        _refresh_thread.start()


def stop_okf_background_refresh() -> None:
    """Stop the background worker during application shutdown."""

    global _refresh_thread

    _refresh_stop_event.set()
    thread = _refresh_thread
    if thread and thread.is_alive():
        thread.join(timeout=5)
    if thread and thread.is_alive():
        logger.info("OKF background refresh is finishing after shutdown.")
    else:
        _refresh_thread = None


def get_okf_refresh_status() -> dict[str, Any]:
    """Return public-safe readiness and background refresh information."""

    _ensure_catalog_snapshot_loaded()
    with _catalog_lock:
        catalog = _catalog
        return {
            **_refresh_status,
            "ready": catalog is not None,
            "conceptCount": len(catalog["concepts"]) if catalog else 0,
            "catalogBuiltAt": catalog.get("builtAt") if catalog else None,
            "backgroundRefreshEnabled": OKF_BACKGROUND_REFRESH_ENABLED,
            "backgroundRefreshSeconds": OKF_BACKGROUND_REFRESH_SECONDS,
        }


def search_okf(
    query: str,
    limit: int = OKF_DEFAULT_SEARCH_RESULTS,
) -> list[dict[str, Any]]:
    """
    Search OKF concepts using their title, description, tags, type, path,
    and Markdown body.

    Returns metadata only. It does not return full document contents.
    """

    cleaned_query = query.strip()

    if not cleaned_query:
        return []

    limit = max(1, min(int(limit), 20))
    all_query_words = {
        word.lower()
        for word in WORD_PATTERN.findall(cleaned_query)
        if word.lower() not in QUERY_STOP_WORDS
    }

    # When a query includes a specific topic such as "skills" or "projects",
    # do not let the person's repeated name dominate the relevance score.
    topic_words = all_query_words - IDENTITY_WORDS
    query_words = topic_words or all_query_words

    query_phrase = cleaned_query.lower()
    catalog = refresh_okf_catalog()
    keyword_scores: dict[str, int] = {}

    for concept in catalog["concepts"]:
        title = concept["title"].lower()
        description = concept["description"].lower()
        concept_type = concept["type"].lower()
        path = concept["path"].lower()
        tags = " ".join(concept["tags"]).lower()
        body = concept["body"].lower()

        title_words = set(WORD_PATTERN.findall(title))
        description_words = set(WORD_PATTERN.findall(description))
        type_words = set(WORD_PATTERN.findall(concept_type))
        path_words = set(WORD_PATTERN.findall(path))
        tag_words = set(WORD_PATTERN.findall(tags))
        body_words = set(WORD_PATTERN.findall(body))

        score = 0

        if query_phrase in title:
            score += 20

        if query_phrase in description:
            score += 12

        if query_phrase in tags:
            score += 12

        if query_phrase in body:
            score += 5

        for word in query_words:
            if word in title_words:
                score += 8

            if word in tag_words:
                score += 7

            if word in type_words:
                score += 6

            if word in description_words:
                score += 5

            if word in path_words:
                score += 3

            if word in body_words:
                score += 1

        if score > 0:
            keyword_scores[concept["path"]] = score

    semantic_scores: dict[str, float] = {}
    semantic_error: str | None = None

    try:
        semantic_scores = _semantic_scores(cleaned_query, catalog["concepts"])
    except Exception as exc:
        semantic_error = str(exc)
        logger.warning("Semantic OKF search unavailable; using keywords: %s", exc)

    ranked_results: list[tuple[float, dict[str, Any]]] = []

    for concept in catalog["concepts"]:
        path = concept["path"]
        keyword_score = keyword_scores.get(path, 0)
        semantic_score = semantic_scores.get(path, 0.0)

        if keyword_score <= 0 and semantic_score < OKF_SEMANTIC_MIN_SCORE:
            continue

        is_semantic_faq_match = (
            concept["type"].strip().lower() == "approved faq"
            and semantic_score >= OKF_SEMANTIC_MIN_SCORE
        )
        faq_bonus = OKF_APPROVED_FAQ_BONUS if is_semantic_faq_match else 0.0
        combined_score = keyword_score + (
            semantic_score * OKF_SEMANTIC_SCORE_WEIGHT
        ) + faq_bonus
        result = {
            "path": path,
            "title": concept["title"],
            "type": concept["type"],
            "description": concept["description"],
            "tags": concept["tags"],
            "modifiedTime": concept["modifiedTime"],
            "score": round(combined_score, 4),
            "keywordScore": keyword_score,
            "semanticScore": round(semantic_score, 6),
            "approvedFaqBonus": faq_bonus,
            "searchMode": "hybrid" if semantic_scores else "keyword",
        }
        if semantic_error:
            result["semanticError"] = semantic_error
        ranked_results.append((combined_score, result))

    ranked_results.sort(
        key=lambda item: (
            -item[0],
            item[1]["path"].lower(),
        )
    )

    return [
        result
        for _, result in ranked_results[:limit]
    ]


def read_okf_concept(path: str) -> str:
    """
    Read one OKF concept using its bundle-relative path.
    """

    try:
        normalized_path = _normalize_path(path)
    except ValueError as exc:
        return f"Error: {exc}"

    if not normalized_path:
        return "Error: An OKF concept path is required."

    catalog = refresh_okf_catalog()
    concept = catalog["filesByPath"].get(normalized_path.lower())

    if concept is None:
        return (
            f"Error: No OKF document was found at "
            f"'{normalized_path}'."
        )

    source_information = [
        f"Source path: {concept['path']}",
        f"Title: {concept['title']}",
        f"Type: {concept['type']}",
    ]

    if concept["description"]:
        source_information.append(
            f"Description: {concept['description']}"
        )

    if concept["tags"]:
        source_information.append(
            f"Tags: {', '.join(concept['tags'])}"
        )

    return (
        "\n".join(source_information)
        + "\n\n"
        + concept["content"]
    )


def list_okf_directory(path: str = "") -> dict[str, Any]:
    """
    List the immediate files and subdirectories inside one OKF directory.
    """

    try:
        normalized_path = _normalize_path(path)
    except ValueError as exc:
        return {
            "error": str(exc),
            "directory": path,
            "directories": [],
            "files": [],
        }

    catalog = refresh_okf_catalog()

    known_directories = {
        directory.lower()
        for directory in catalog["directories"]
    }

    if (
        normalized_path
        and normalized_path.lower() not in known_directories
    ):
        return {
            "error": f"OKF directory '{normalized_path}' was not found.",
            "directory": normalized_path,
            "directories": [],
            "files": [],
        }

    prefix = f"{normalized_path}/" if normalized_path else ""
    child_directories: set[str] = set()
    files: list[dict[str, Any]] = []

    for concept in catalog["concepts"]:
        concept_path = concept["path"]

        if not concept_path.lower().startswith(prefix.lower()):
            continue

        relative_path = concept_path[len(prefix) :]

        if "/" in relative_path:
            child_name = relative_path.split("/", 1)[0]
            child_path = f"{prefix}{child_name}".strip("/")
            child_directories.add(child_path)
            continue

        files.append(
            {
                "path": concept["path"],
                "title": concept["title"],
                "type": concept["type"],
                "description": concept["description"],
                "tags": concept["tags"],
                "isIndex": concept["isIndex"],
                "isLog": concept["isLog"],
            }
        )

    files.sort(key=lambda item: item["path"].lower())

    return {
        "directory": normalized_path,
        "directories": sorted(
            child_directories,
            key=str.lower,
        ),
        "files": files,
    }
