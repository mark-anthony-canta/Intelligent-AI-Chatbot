"""Prepare and validate human-approved OKF updates from reviewed feedback."""

from __future__ import annotations

import argparse
import json
import re
from datetime import date
from pathlib import Path

import yaml

from conversation_store import list_feedback_for_review


DEFAULT_DRAFT_DIRECTORY = Path("data/kb-update-drafts")
REQUIRED_PLACEHOLDER = "REQUIRED:"


def _yaml_string(value: object) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _blockquote(value: object) -> str:
    lines = str(value).strip().splitlines() or [""]
    return "\n".join(f"> {line}" for line in lines)


def build_draft(item: dict[str, object]) -> str:
    """Create an intentionally unapproved OKF FAQ proposal."""

    feedback_id = int(item["feedback_id"])
    question = str(item["question"]).strip()
    previous_answer = str(item["answer"]).strip()
    reviewer_note = str(item["reviewer_note"] or "No reviewer note supplied.")
    source_paths = [str(path) for path in item["source_paths"] or []]
    title_question = re.sub(r"\s+", " ", question)[:70]

    lines = [
        "---",
        "type: Proposed FAQ",
        f"title: {_yaml_string(f'Feedback {feedback_id}: {title_question}')}",
        "description: Human-review draft created from negative chatbot feedback.",
        "tags:",
        "- FAQ",
        "- feedback-review",
        "status: draft",
        f"source_feedback_id: {feedback_id}",
        f"created_date: {_yaml_string(date.today().isoformat())}",
        "source_paths:",
    ]
    lines.extend([f"- {_yaml_string(path)}" for path in source_paths] or ["- null"])
    lines.extend(
        [
            "---",
            "",
            "# Proposed FAQ Update",
            "",
            "## Customer Question Variants",
            "",
            f"- {question}",
            "",
            "## Previous Assistant Answer",
            "",
            "> Review this answer as evidence of the problem only. Do not approve it without verification.",
            "",
            _blockquote(previous_answer),
            "",
            "## Reviewer Finding",
            "",
            reviewer_note,
            "",
            "## Approved Answer",
            "",
            f"<!-- {REQUIRED_PLACEHOLDER} Replace this comment with a fact-checked answer. -->",
            "",
            "## Answer Boundaries",
            "",
            f"<!-- {REQUIRED_PLACEHOLDER} State what the assistant must not infer or promise. -->",
            "",
            "## Sources",
            "",
        ]
    )
    lines.extend(
        [f"- `{path}`" for path in source_paths]
        or [f"<!-- {REQUIRED_PLACEHOLDER} Add at least one verified OKF source path. -->"]
    )
    lines.extend(
        [
            "",
            "## Approval Checklist",
            "",
            "- [ ] The answer was checked against the listed source files.",
            "- [ ] Unsupported claims were removed.",
            "- [ ] The `Previous Assistant Answer` section was removed.",
            "- [ ] Private customer information was removed.",
            "- [ ] `type` was changed to `Approved FAQ`.",
            "- [ ] `status` was changed to `approved`.",
            "- [ ] `reviewed_date` was added to the YAML frontmatter.",
            "",
        ]
    )
    return "\n".join(lines)


def create_drafts(
    output_directory: Path = DEFAULT_DRAFT_DIRECTORY,
    *,
    overwrite: bool = False,
) -> tuple[list[Path], list[Path]]:
    """Create one draft per item explicitly marked needs_kb_update."""

    items = list_feedback_for_review(status="needs_kb_update", limit=500)
    output_directory.mkdir(parents=True, exist_ok=True)
    created: list[Path] = []
    skipped: list[Path] = []

    for item in items:
        feedback_id = int(item["feedback_id"])
        path = output_directory / f"feedback-{feedback_id}-faq-draft.md"

        if path.exists() and not overwrite:
            skipped.append(path)
            continue

        path.write_text(build_draft(item), encoding="utf-8")
        created.append(path)

    return created, skipped


def _parse_frontmatter(content: str) -> tuple[dict[str, object], str]:
    if not content.startswith("---\n"):
        raise ValueError("YAML frontmatter must start on the first line.")

    closing_index = content.find("\n---\n", 4)
    if closing_index < 0:
        raise ValueError("YAML frontmatter has no closing delimiter.")

    metadata = yaml.safe_load(content[4:closing_index])
    if not isinstance(metadata, dict):
        raise ValueError("YAML frontmatter must contain key-value fields.")
    return metadata, content[closing_index + 5 :]


def _section(body: str, heading: str) -> str:
    match = re.search(
        rf"^## {re.escape(heading)}\s*$\n(.*?)(?=^##\s|\Z)",
        body,
        flags=re.MULTILINE | re.DOTALL,
    )
    return match.group(1).strip() if match else ""


def validate_approved_draft(path: Path) -> list[str]:
    """Return validation errors; an empty list means upload-ready."""

    errors: list[str] = []

    try:
        content = path.read_text(encoding="utf-8")
        metadata, body = _parse_frontmatter(content)
    except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
        return [str(exc)]

    if metadata.get("type") != "Approved FAQ":
        errors.append("Frontmatter `type` must be `Approved FAQ`.")
    if metadata.get("status") != "approved":
        errors.append("Frontmatter `status` must be `approved`.")
    if not metadata.get("reviewed_date"):
        errors.append("Frontmatter must include `reviewed_date: YYYY-MM-DD`.")
    if not metadata.get("title"):
        errors.append("Frontmatter must include a title.")
    if not metadata.get("description"):
        errors.append("Frontmatter must include a description.")

    source_paths = metadata.get("source_paths")
    if not isinstance(source_paths, list) or not any(source_paths):
        errors.append("Frontmatter `source_paths` must list verified evidence.")

    approved_answer = _section(body, "Approved Answer")
    if not approved_answer or approved_answer.startswith("<!--"):
        errors.append("The `Approved Answer` section must contain a verified answer.")

    boundaries = _section(body, "Answer Boundaries")
    if not boundaries or boundaries.startswith("<!--"):
        errors.append("The `Answer Boundaries` section must be completed.")

    sources = _section(body, "Sources")
    if not sources or sources.startswith("<!--"):
        errors.append("The `Sources` section must list verified evidence.")

    if REQUIRED_PLACEHOLDER in content:
        errors.append("Remove all `REQUIRED:` placeholders.")
    if _section(body, "Previous Assistant Answer"):
        errors.append("Remove the `Previous Assistant Answer` section.")
    if "- [ ]" in content:
        errors.append("Complete every item in the Approval Checklist.")

    return errors


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prepare controlled OKF updates from reviewed feedback.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    draft_parser = subparsers.add_parser(
        "draft",
        help="Create draft FAQ files from needs_kb_update feedback.",
    )
    draft_parser.add_argument(
        "--output-directory",
        type=Path,
        default=DEFAULT_DRAFT_DIRECTORY,
    )
    draft_parser.add_argument("--overwrite", action="store_true")

    validate_parser = subparsers.add_parser(
        "validate",
        help="Check that an edited draft is ready for manual Drive upload.",
    )
    validate_parser.add_argument("file", type=Path)
    return parser


def main() -> int:
    args = build_parser().parse_args()

    if args.command == "draft":
        created, skipped = create_drafts(
            args.output_directory,
            overwrite=args.overwrite,
        )
        for path in created:
            print(f"Created draft: {path.resolve()}")
        for path in skipped:
            print(f"Skipped existing draft: {path.resolve()}")
        if not created and not skipped:
            print("No feedback is currently marked needs_kb_update.")
        return 0

    errors = validate_approved_draft(args.file)
    if errors:
        print(f"Not ready for upload: {args.file.resolve()}")
        for error in errors:
            print(f"- {error}")
        return 1

    print(f"Validated and ready for manual upload: {args.file.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
