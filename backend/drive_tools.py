"""
drive_tools.py
--------------
Google Drive knowledge-base tools using OAuth 2.0 user authentication.

Features:
- Recursive Google Drive folder traversal
- Fast cached lookups by file ID and path
- Timed catalog refresh
- Extracted-content caching
- PDF, DOCX, Markdown, text, YAML, Google Docs, Sheets, and Slides
- Read-only Google Drive access

First-time setup:
1. Create a Google OAuth Desktop client in Google Cloud.
2. Download the client JSON file.
3. Rename it to oauth-client.json.
4. Put it in backend/credentials/oauth-client.json.
5. Set GOOGLE_DRIVE_FOLDER_ID in backend/.env.
6. Run: python test_drive.py
7. Sign in to Google in the browser window that opens.

After successful authorization, this module creates:

    backend/credentials/token.json

The saved token is reused and refreshed automatically.
"""

import io
import os
import time
from functools import lru_cache
from pathlib import Path
from threading import RLock

import docx
from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from pypdf import PdfReader


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

DRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "").strip()

OAUTH_CLIENT_FILE = os.getenv(
    "GOOGLE_OAUTH_CLIENT_FILE",
    "credentials/oauth-client.json",
).strip()

OAUTH_TOKEN_FILE = os.getenv(
    "GOOGLE_OAUTH_TOKEN_FILE",
    "credentials/token.json",
).strip()

MAX_FILE_CHARS = max(
    1,
    int(os.getenv("MAX_FILE_CHARS", "120000")),
)

# How long the recursive Drive folder listing remains cached.
OKF_CATALOG_CACHE_SECONDS = max(
    0,
    int(os.getenv("OKF_CATALOG_CACHE_SECONDS", "300")),
)

# How long extracted document text remains cached.
DRIVE_CONTENT_CACHE_SECONDS = max(
    0,
    int(os.getenv("DRIVE_CONTENT_CACHE_SECONDS", "300")),
)

# Allows the authenticated file owner to download files Google has classified
# as potentially abusive. Disable this unless you intentionally need it.
GOOGLE_DRIVE_ACKNOWLEDGE_ABUSE = (
    os.getenv("GOOGLE_DRIVE_ACKNOWLEDGE_ABUSE", "true")
    .strip()
    .lower()
    in {"1", "true", "yes", "on"}
)

# Read-only access prevents the chatbot from creating, editing, or deleting
# files in Google Drive.
SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]


# ---------------------------------------------------------------------------
# Supported Google Drive file types
# ---------------------------------------------------------------------------

FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"
GOOGLE_DOC_MIME_TYPE = "application/vnd.google-apps.document"
GOOGLE_SHEET_MIME_TYPE = "application/vnd.google-apps.spreadsheet"
GOOGLE_SLIDES_MIME_TYPE = "application/vnd.google-apps.presentation"

DOCX_MIME_TYPE = (
    "application/vnd.openxmlformats-officedocument."
    "wordprocessingml.document"
)

TEXT_MIME_TYPES = {
    "text/plain",
    "text/markdown",
    "text/x-markdown",
    "text/yaml",
    "application/yaml",
    "application/x-yaml",
}

TEXT_FILE_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".yaml",
    ".yml",
}

SUPPORTED_MIME_TYPES = {
    "application/pdf",
    DOCX_MIME_TYPE,
    GOOGLE_DOC_MIME_TYPE,
    GOOGLE_SHEET_MIME_TYPE,
    GOOGLE_SLIDES_MIME_TYPE,
    *TEXT_MIME_TYPES,
}


# ---------------------------------------------------------------------------
# Drive catalog and content caches
# ---------------------------------------------------------------------------

_cache_lock = RLock()

_catalog_initialized = False
_catalog_expires_at = 0.0

_cached_drive_files: list[dict] = []
_files_by_id: dict[str, dict] = {}
_files_by_path: dict[str, dict] = {}

# Each entry contains:
# {
#     "modifiedTime": str | None,
#     "expiresAt": float,
#     "text": str,
# }
_content_cache: dict[str, dict] = {}


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def _resolve_backend_path(value: str) -> Path:
    """Resolve a path relative to the backend directory when necessary."""
    path = Path(value)

    if not path.is_absolute():
        path = BASE_DIR / path

    return path.resolve()


def _oauth_client_path() -> Path:
    """Return the resolved OAuth client credential path."""
    return _resolve_backend_path(OAUTH_CLIENT_FILE)


def _oauth_token_path() -> Path:
    """Return the resolved saved OAuth token path."""
    return _resolve_backend_path(OAUTH_TOKEN_FILE)


def _normalize_drive_path(value: str) -> str:
    """
    Normalize a Drive path for lookup.

    Drive paths are stored with forward slashes and without leading or trailing
    slashes. Case folding provides user-friendly case-insensitive lookup.
    """
    return value.replace("\\", "/").strip("/").casefold()


def _file_extension(name: str) -> str:
    """Return a lowercase file extension."""
    return Path(name).suffix.lower()


# ---------------------------------------------------------------------------
# Google OAuth authentication
# ---------------------------------------------------------------------------


def _load_saved_credentials() -> Credentials | None:
    """Load token.json when it exists and contains the required scopes."""
    token_path = _oauth_token_path()

    if not token_path.exists():
        return None

    try:
        credentials = Credentials.from_authorized_user_file(
            str(token_path),
            SCOPES,
        )
    except Exception as exc:
        raise RuntimeError(
            "The saved Google OAuth token could not be read. "
            f"Delete '{token_path}' and run python test_drive.py again. "
            f"Original error: {exc}"
        ) from exc

    # If SCOPES changes, the old token might no longer be sufficient.
    if not credentials.has_scopes(SCOPES):
        return None

    return credentials


def _save_credentials(credentials: Credentials) -> None:
    """Save OAuth credentials for reuse in later backend sessions."""
    token_path = _oauth_token_path()
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(credentials.to_json(), encoding="utf-8")


def _create_credentials() -> Credentials:
    """
    Return valid Google OAuth credentials.

    Existing credentials are reused. Expired credentials are refreshed when a
    refresh token is available. Otherwise, browser-based authorization starts.
    """
    credentials = _load_saved_credentials()

    if credentials and credentials.valid:
        return credentials

    if credentials and credentials.expired and credentials.refresh_token:
        try:
            credentials.refresh(Request())
            _save_credentials(credentials)
            return credentials
        except Exception:
            # Continue to a new browser login when refresh fails.
            credentials = None

    client_path = _oauth_client_path()

    if not client_path.exists():
        raise RuntimeError(
            "Google OAuth client file was not found at "
            f"'{client_path}'.\n\n"
            "Create an OAuth 2.0 Client ID with application type 'Desktop app' "
            "in Google Cloud, download its JSON file, rename it to "
            "'oauth-client.json', and place it in backend/credentials/."
        )

    try:
        flow = InstalledAppFlow.from_client_secrets_file(
            str(client_path),
            SCOPES,
        )

        credentials = flow.run_local_server(
            host="localhost",
            port=0,
            open_browser=True,
            authorization_prompt_message=(
                "Opening your browser for Google Drive authorization..."
            ),
            success_message=(
                "Google Drive authorization completed. "
                "You can close this browser window and return to the terminal."
            ),
        )
    except Exception as exc:
        raise RuntimeError(
            "Google OAuth authorization failed. Make sure the OAuth client is "
            "a Desktop app credential and that your Google account is allowed "
            f"to use the OAuth app. Original error: {exc}"
        ) from exc

    _save_credentials(credentials)
    return credentials


@lru_cache(maxsize=1)
def get_drive_service():
    """Create and cache an authenticated Google Drive API client."""
    if not DRIVE_FOLDER_ID:
        raise RuntimeError(
            "GOOGLE_DRIVE_FOLDER_ID is missing from backend/.env"
        )

    credentials = _create_credentials()

    return build(
        "drive",
        "v3",
        credentials=credentials,
        cache_discovery=False,
    )


# ---------------------------------------------------------------------------
# Supported-file checks
# ---------------------------------------------------------------------------


def _is_supported_file(name: str, mime_type: str) -> bool:
    """
    Return True when the file can be read by this backend.

    The filename fallback is useful because Drive may classify uploaded
    Markdown or YAML files as application/octet-stream.
    """
    if mime_type in SUPPORTED_MIME_TYPES:
        return True

    return _file_extension(name) in TEXT_FILE_EXTENSIONS


def _is_text_file(name: str, mime_type: str) -> bool:
    """Return True for plain-text, Markdown, and YAML documents."""
    if mime_type in TEXT_MIME_TYPES:
        return True

    return _file_extension(name) in TEXT_FILE_EXTENSIONS


# ---------------------------------------------------------------------------
# Drive folder traversal
# ---------------------------------------------------------------------------


def _list_children(folder_id: str) -> list[dict]:
    """Return all direct children of one Google Drive folder."""
    service = get_drive_service()
    items: list[dict] = []
    page_token = None

    while True:
        response = (
            service.files()
            .list(
                q=f"'{folder_id}' in parents and trashed = false",
                fields=(
                    "nextPageToken, "
                    "files(id,name,mimeType,modifiedTime,size)"
                ),
                pageToken=page_token,
                pageSize=1000,
                includeItemsFromAllDrives=True,
                supportsAllDrives=True,
            )
            .execute()
        )

        items.extend(response.get("files", []))
        page_token = response.get("nextPageToken")

        if not page_token:
            break

    return items


def _scan_drive_files() -> list[dict]:
    """
    Perform a complete recursive scan of the configured Drive folder.

    This function always contacts Google Drive. Call list_drive_files() for the
    cached version used by the chatbot.
    """
    results: list[dict] = []
    visited_folders: set[str] = set()

    def walk(folder_id: str, current_path: str = "") -> None:
        if folder_id in visited_folders:
            return

        visited_folders.add(folder_id)

        for item in _list_children(folder_id):
            file_id = item["id"]
            name = item["name"]
            mime_type = item["mimeType"]

            if mime_type == FOLDER_MIME_TYPE:
                walk(
                    file_id,
                    f"{current_path}{name}/",
                )
                continue

            if not _is_supported_file(name, mime_type):
                continue

            results.append(
                {
                    "id": file_id,
                    "name": name,
                    "path": f"{current_path}{name}",
                    "mimeType": mime_type,
                    "modifiedTime": item.get("modifiedTime"),
                    "size": item.get("size"),
                }
            )

    walk(DRIVE_FOLDER_ID)
    results.sort(key=lambda item: item["path"].casefold())

    return results


def _prune_content_cache() -> None:
    """
    Remove cached content for deleted or modified Drive files.

    The caller must already hold _cache_lock.
    """
    current_versions = {
        file_id: item.get("modifiedTime")
        for file_id, item in _files_by_id.items()
    }

    stale_file_ids = []

    for file_id, cached in _content_cache.items():
        current_modified_time = current_versions.get(file_id)

        if (
            file_id not in current_versions
            or cached.get("modifiedTime") != current_modified_time
        ):
            stale_file_ids.append(file_id)

    for file_id in stale_file_ids:
        _content_cache.pop(file_id, None)


def _ensure_drive_catalog(force_refresh: bool = False) -> None:
    """
    Ensure the Drive catalog is available and has not expired.

    Only one thread performs the recursive Drive scan at a time.
    """
    global _catalog_initialized
    global _catalog_expires_at
    global _cached_drive_files
    global _files_by_id
    global _files_by_path

    now = time.monotonic()

    with _cache_lock:
        cache_is_fresh = (
            _catalog_initialized
            and now < _catalog_expires_at
        )

        if cache_is_fresh and not force_refresh:
            return

        results = _scan_drive_files()

        _cached_drive_files = results
        _files_by_id = {
            item["id"]: item
            for item in results
        }
        _files_by_path = {
            _normalize_drive_path(item["path"]): item
            for item in results
        }

        _catalog_initialized = True
        _catalog_expires_at = (
            time.monotonic() + OKF_CATALOG_CACHE_SECONDS
        )

        _prune_content_cache()


def list_drive_files() -> list[dict]:
    """
    List readable files in the configured Drive knowledge folder.

    Results are cached to avoid recursively scanning the entire Drive folder
    every time Gemini wants to read another document.
    """
    _ensure_drive_catalog()

    with _cache_lock:
        return [
            dict(item)
            for item in _cached_drive_files
        ]


def refresh_drive_catalog() -> list[dict]:
    """
    Force an immediate Drive folder rescan.

    This can be called after files are uploaded, renamed, moved, or deleted.
    """
    _ensure_drive_catalog(force_refresh=True)

    with _cache_lock:
        return [
            dict(item)
            for item in _cached_drive_files
        ]


def clear_drive_caches() -> None:
    """
    Clear the catalog and extracted-content caches.

    The next list or read operation performs a fresh Google Drive scan.
    """
    global _catalog_initialized
    global _catalog_expires_at
    global _cached_drive_files
    global _files_by_id
    global _files_by_path

    with _cache_lock:
        _catalog_initialized = False
        _catalog_expires_at = 0.0
        _cached_drive_files = []
        _files_by_id = {}
        _files_by_path = {}
        _content_cache.clear()


def _find_allowed_file(file_id: str) -> dict | None:
    """
    Find an allowed file using the cached ID lookup.

    A file is readable only when it was found under the configured knowledge
    folder. This prevents the agent from reading arbitrary Drive files.
    """
    _ensure_drive_catalog()

    with _cache_lock:
        item = _files_by_id.get(file_id)

        if item is None:
            return None

        return dict(item)


def find_drive_file_by_path(path: str) -> dict | None:
    """
    Find an allowed Drive file using its path inside the knowledge folder.

    This helper is useful for OKF links such as:

        projects/ai-lead-generation-agent.md
    """
    _ensure_drive_catalog()
    normalized_path = _normalize_drive_path(path)

    with _cache_lock:
        item = _files_by_path.get(normalized_path)

        if item is None:
            return None

        return dict(item)


# ---------------------------------------------------------------------------
# Download and export helpers
# ---------------------------------------------------------------------------


def _download_binary(file_id: str) -> bytes:
    """Download a normal Drive file such as PDF, text, Markdown, or DOCX."""
    service = get_drive_service()

    request = service.files().get_media(
        fileId=file_id,
        supportsAllDrives=True,
        acknowledgeAbuse=GOOGLE_DRIVE_ACKNOWLEDGE_ABUSE,
    )

    buffer = io.BytesIO()
    downloader = MediaIoBaseDownload(buffer, request)

    done = False

    while not done:
        _, done = downloader.next_chunk()

    return buffer.getvalue()


def _export_google_file(file_id: str, mime_type: str) -> str:
    """Export Google Docs, Sheets, or Slides into text-readable formats."""
    service = get_drive_service()

    export_mime = {
        GOOGLE_DOC_MIME_TYPE: "text/plain",
        GOOGLE_SHEET_MIME_TYPE: "text/csv",
        GOOGLE_SLIDES_MIME_TYPE: "text/plain",
    }.get(mime_type)

    if not export_mime:
        raise ValueError(
            f"No text export format is configured for MIME type '{mime_type}'."
        )

    data = (
        service.files()
        .export_media(
            fileId=file_id,
            mimeType=export_mime,
        )
        .execute()
    )

    return data.decode("utf-8", errors="ignore")


# ---------------------------------------------------------------------------
# File content readers
# ---------------------------------------------------------------------------


def _read_pdf(data: bytes) -> str:
    """Extract text from a PDF stored in memory."""
    reader = PdfReader(io.BytesIO(data))

    return "\n".join(
        page.extract_text() or ""
        for page in reader.pages
    )


def _read_docx(data: bytes) -> str:
    """Extract paragraph and table text from a DOCX stored in memory."""
    document = docx.Document(io.BytesIO(data))
    parts: list[str] = []

    for paragraph in document.paragraphs:
        text = paragraph.text.strip()

        if text:
            parts.append(text)

    for table in document.tables:
        for row in table.rows:
            row_text = "\t".join(
                cell.text.strip()
                for cell in row.cells
            )

            if row_text.strip():
                parts.append(row_text)

    return "\n".join(parts)


def _extract_file_text(file_info: dict) -> str:
    """Download or export one Drive file and return its readable text."""
    file_id = file_info["id"]
    name = file_info["name"]
    mime_type = file_info["mimeType"]

    if mime_type in {
        GOOGLE_DOC_MIME_TYPE,
        GOOGLE_SHEET_MIME_TYPE,
        GOOGLE_SLIDES_MIME_TYPE,
    }:
        return _export_google_file(file_id, mime_type)

    data = _download_binary(file_id)

    if mime_type == "application/pdf":
        return _read_pdf(data)

    if mime_type == DOCX_MIME_TYPE:
        return _read_docx(data)

    if _is_text_file(name, mime_type):
        return data.decode("utf-8", errors="ignore")

    raise ValueError(
        f"Unsupported file type for '{name}': {mime_type}"
    )


# ---------------------------------------------------------------------------
# Extracted-content cache
# ---------------------------------------------------------------------------


def _get_cached_text(file_info: dict) -> str | None:
    """Return unexpired cached text when the Drive version still matches."""
    if DRIVE_CONTENT_CACHE_SECONDS <= 0:
        return None

    file_id = file_info["id"]
    modified_time = file_info.get("modifiedTime")
    now = time.monotonic()

    with _cache_lock:
        cached = _content_cache.get(file_id)

        if cached is None:
            return None

        cache_is_valid = (
            cached.get("modifiedTime") == modified_time
            and now < cached.get("expiresAt", 0.0)
        )

        if not cache_is_valid:
            _content_cache.pop(file_id, None)
            return None

        return cached["text"]


def _store_cached_text(file_info: dict, text: str) -> None:
    """Store extracted document text in the timed content cache."""
    if DRIVE_CONTENT_CACHE_SECONDS <= 0:
        return

    file_id = file_info["id"]

    with _cache_lock:
        _content_cache[file_id] = {
            "modifiedTime": file_info.get("modifiedTime"),
            "expiresAt": (
                time.monotonic() + DRIVE_CONTENT_CACHE_SECONDS
            ),
            "text": text,
        }


# ---------------------------------------------------------------------------
# Gemini tool: read one allowed Drive file
# ---------------------------------------------------------------------------


def read_drive_file(file_id: str) -> str:
    """
    Read one file from the configured Google Drive knowledge folder.

    The file ID should come from list_drive_files(). Files outside the
    configured folder tree are rejected even if a valid Drive ID is supplied.
    """
    file_info = _find_allowed_file(file_id)

    if not file_info:
        return (
            "Error: This file is not inside the configured Google Drive "
            "knowledge folder."
        )

    name = file_info["name"]

    try:
        text = _get_cached_text(file_info)

        if text is None:
            text = _extract_file_text(file_info).strip()

            if not text:
                return f"File '{name}' contains no readable text."

            if len(text) > MAX_FILE_CHARS:
                text = (
                    text[:MAX_FILE_CHARS]
                    + "\n\n"
                    "[Content truncated by the server "
                    "MAX_FILE_CHARS limit.]"
                )

            _store_cached_text(file_info, text)

        return (
            f"FILE NAME: {name}\n"
            f"FILE PATH: {file_info['path']}\n"
            f"DRIVE FILE ID: {file_id}\n\n"
            f"{text}"
        )

    except Exception as exc:
        return f"Error reading '{name}': {exc}"


def read_drive_file_by_path(path: str) -> str:
    """
    Read a Drive file using its path inside the knowledge folder.

    This is useful for resolving links between OKF Markdown concepts.
    """
    file_info = find_drive_file_by_path(path)

    if not file_info:
        return (
            "Error: No supported file exists at the requested "
            f"knowledge-base path '{path}'."
        )

    return read_drive_file(file_info["id"])