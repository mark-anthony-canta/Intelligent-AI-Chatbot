"""Offline verification for the persistent incremental OKF catalog."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import okf_tools


def _concept(file_id: str, path: str, modified_time: str) -> dict[str, object]:
    return {
        "id": file_id,
        "path": path,
        "parentPath": "faq",
        "name": Path(path).name,
        "title": "Existing FAQ",
        "type": "Approved FAQ",
        "description": "Existing description",
        "tags": ["FAQ"],
        "resource": None,
        "metadata": {"type": "Approved FAQ", "status": "approved"},
        "body": "Existing approved answer.",
        "content": "---\ntype: Approved FAQ\n---\nExisting approved answer.",
        "modifiedTime": modified_time,
        "isIndex": False,
        "isLog": False,
        "isConcept": True,
        "frontmatterError": None,
    }


def main() -> None:
    with tempfile.TemporaryDirectory() as temp_dir:
        snapshot_path = Path(temp_dir) / "okf-catalog.json"
        original_snapshot_file = okf_tools.OKF_CATALOG_SNAPSHOT_FILE
        original_list = okf_tools.list_drive_files
        original_read = okf_tools._read_cached_drive_file
        original_folder_id = os.environ.get("GOOGLE_DRIVE_FOLDER_ID")

        try:
            okf_tools.OKF_CATALOG_SNAPSHOT_FILE = str(snapshot_path)
            os.environ["GOOGLE_DRIVE_FOLDER_ID"] = "offline-test-folder"

            existing = _concept("unchanged-id", "faq/existing.md", "v1")
            previous = {
                "concepts": [existing],
                "filesByPath": {"faq/existing.md": existing},
                "directories": ["faq"],
                "errors": [],
                "builtAt": 1.0,
            }
            okf_tools._save_catalog_snapshot(previous)
            loaded = okf_tools._load_catalog_snapshot()
            assert loaded is not None
            assert loaded["concepts"][0]["content"].endswith(
                "Existing approved answer."
            )

            drive_files = [
                {
                    "id": "unchanged-id",
                    "path": "faq/existing.md",
                    "name": "existing.md",
                    "modifiedTime": "v1",
                },
                {
                    "id": "changed-id",
                    "path": "faq/changed.md",
                    "name": "changed.md",
                    "modifiedTime": "v2",
                },
            ]
            reads: list[str] = []
            okf_tools.list_drive_files = lambda: drive_files

            def fake_read(file_info: dict[str, object]) -> str:
                reads.append(str(file_info["id"]))
                return (
                    "---\n"
                    "type: Approved FAQ\n"
                    "title: Changed FAQ\n"
                    "status: approved\n"
                    "---\n"
                    "Changed approved answer."
                )

            okf_tools._read_cached_drive_file = fake_read
            refreshed = okf_tools._build_catalog(previous)

            assert reads == ["changed-id"]
            assert refreshed["reusedDocuments"] == 1
            assert refreshed["changedDocuments"] == 1
            assert len(refreshed["concepts"]) == 2
        finally:
            okf_tools.OKF_CATALOG_SNAPSHOT_FILE = original_snapshot_file
            okf_tools.list_drive_files = original_list
            okf_tools._read_cached_drive_file = original_read
            if original_folder_id is None:
                os.environ.pop("GOOGLE_DRIVE_FOLDER_ID", None)
            else:
                os.environ["GOOGLE_DRIVE_FOLDER_ID"] = original_folder_id

    print("Persistent OKF catalog verification passed.")


if __name__ == "__main__":
    main()
