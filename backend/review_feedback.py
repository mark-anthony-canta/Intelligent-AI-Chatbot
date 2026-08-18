"""Private command-line review queue for chatbot feedback."""

from __future__ import annotations

import argparse
from pathlib import Path

from conversation_store import list_feedback_for_review, review_feedback


REVIEW_STATUSES = (
    "pending",
    "needs_kb_update",
    "resolved",
    "dismissed",
    "all",
)
DECISIONS = ("needs_kb_update", "resolved", "dismissed")


def _print_items(items: list[dict[str, object]]) -> None:
    if not items:
        print("No feedback items matched this review status.")
        return

    for item in items:
        print(f"\nFeedback #{item['feedback_id']} — {item['rating']}")
        print(f"Review status: {item['review_status']}")
        print(f"Question: {item['question']}")
        print(f"Answer: {item['answer']}")
        sources = item["source_paths"] or []
        print(f"Sources: {', '.join(sources) if sources else 'None'}")
        if item["reviewer_note"]:
            print(f"Reviewer note: {item['reviewer_note']}")


def _markdown_report(items: list[dict[str, object]], status: str) -> str:
    lines = [
        "# Private chatbot feedback review",
        "",
        "> This report may contain customer conversation text. Keep it private.",
        "",
        f"Review filter: `{status}`",
        "",
    ]

    if not items:
        lines.append("No feedback items matched this review status.")
        return "\n".join(lines) + "\n"

    for item in items:
        lines.extend(
            [
                f"## Feedback #{item['feedback_id']} — {item['rating']}",
                "",
                f"- **Review status:** {item['review_status']}",
                f"- **Response status:** {item['response_status']}",
                f"- **Feedback date:** {item['feedback_created_at']}",
                "",
                "**Customer question**",
                "",
                str(item["question"]),
                "",
                "**Assistant answer**",
                "",
                str(item["answer"]),
                "",
                "**Knowledge sources**",
                "",
            ]
        )
        sources = item["source_paths"] or []
        lines.extend([f"- `{source}`" for source in sources] or ["- None"])
        if item["reviewer_note"]:
            lines.extend(
                ["", "**Reviewer note**", "", str(item["reviewer_note"])]
            )
        lines.append("")

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Review negative chatbot feedback locally.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_parser = subparsers.add_parser("list", help="List review items.")
    list_parser.add_argument("--status", choices=REVIEW_STATUSES, default="pending")
    list_parser.add_argument("--limit", type=int, default=20)

    decide_parser = subparsers.add_parser(
        "decide",
        help="Record a human review decision.",
    )
    decide_parser.add_argument("feedback_id", type=int)
    decide_parser.add_argument("decision", choices=DECISIONS)
    decide_parser.add_argument("--note", default=None)

    export_parser = subparsers.add_parser(
        "export",
        help="Export a private Markdown review report.",
    )
    export_parser.add_argument("--status", choices=REVIEW_STATUSES, default="pending")
    export_parser.add_argument("--limit", type=int, default=100)
    export_parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/feedback-review.md"),
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()

    if args.command == "list":
        _print_items(
            list_feedback_for_review(status=args.status, limit=args.limit)
        )
        return 0

    if args.command == "decide":
        saved = review_feedback(
            feedback_id=args.feedback_id,
            decision=args.decision,
            reviewer_note=args.note,
        )
        if not saved:
            print("The feedback item was not found or could not be reviewed.")
            return 1
        print(f"Feedback #{args.feedback_id} marked as {args.decision}.")
        return 0

    items = list_feedback_for_review(status=args.status, limit=args.limit)
    output_path = args.output.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        _markdown_report(items, args.status),
        encoding="utf-8",
    )
    print(f"Private review report written to: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
