"""Isolated verification for controlled OKF update preparation."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path


def main() -> None:
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        os.environ["CONVERSATION_DB_FILE"] = str(temp_path / "test.db")
        os.environ["CONVERSATION_LOGGING_ENABLED"] = "true"

        from conversation_store import log_conversation, review_feedback, save_feedback
        from prepare_kb_updates import create_drafts, validate_approved_draft

        conversation_id = log_conversation(
            session_id="step-6-test",
            user_message="What warranty does Mark provide?",
            assistant_answer="Previous unverified answer",
            source_paths=["faq/process-and-maintainability.md"],
            response_status="answered",
        )
        assert conversation_id is not None
        assert save_feedback(
            conversation_id=conversation_id,
            session_id="step-6-test",
            rating="incorrect",
        )

        from conversation_store import list_feedback_for_review

        feedback_id = int(
            list_feedback_for_review(status="pending")[0]["feedback_id"]
        )
        assert review_feedback(
            feedback_id=feedback_id,
            decision="needs_kb_update",
            reviewer_note="Document only the verified support policy.",
        )

        created, skipped = create_drafts(temp_path / "drafts")
        assert len(created) == 1
        assert not skipped
        draft_path = created[0]
        draft = draft_path.read_text(encoding="utf-8")
        assert "status: draft" in draft
        assert "Previous unverified answer" in draft
        assert validate_approved_draft(draft_path)

        approved = draft.replace("type: Proposed FAQ", "type: Approved FAQ")
        approved = approved.replace("status: draft", "status: approved")
        approved = approved.replace(
            "created_date:",
            "reviewed_date: \"2026-08-18\"\ncreated_date:",
        )
        approved = approved.replace(
            "<!-- REQUIRED: Replace this comment with a fact-checked answer. -->",
            "Support terms are agreed for each project and must be confirmed with Mark.",
        )
        approved = approved.replace(
            "<!-- REQUIRED: State what the assistant must not infer or promise. -->",
            "Do not promise a warranty period that is not documented.",
        )
        approved = re.sub(
            r"\n## Previous Assistant Answer\n.*?(?=\n## Reviewer Finding\n)",
            "\n",
            approved,
            flags=re.DOTALL,
        )
        approved = approved.replace("- [ ]", "- [x]")
        draft_path.write_text(approved, encoding="utf-8")
        assert not validate_approved_draft(draft_path)

    print("Knowledge-base update preparation verification passed.")


if __name__ == "__main__":
    main()
