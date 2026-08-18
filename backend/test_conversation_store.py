"""Isolated verification for the private conversation store."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path


def main() -> None:
    with tempfile.TemporaryDirectory() as temp_dir:
        database_path = Path(temp_dir) / "test-conversations.db"
        os.environ["CONVERSATION_DB_FILE"] = str(database_path)
        os.environ["CONVERSATION_LOGGING_ENABLED"] = "true"

        from conversation_store import (
            list_admin_feedback,
            list_feedback_for_review,
            log_conversation,
            review_feedback,
            save_feedback,
            set_admin_feedback_status,
        )

        conversation_id = log_conversation(
            session_id="browser-session-test",
            user_message=(
                "Email me at customer@example.com or +1 202 555 0123; "
                "api_key=secret-value"
            ),
            assistant_answer="Test answer",
            source_paths=["faq/contact-mark.md"],
            response_status="answered",
        )

        assert conversation_id is not None
        assert database_path.exists()

        feedback_saved = save_feedback(
            conversation_id=conversation_id,
            session_id="browser-session-test",
            rating="not_helpful",
        )
        assert feedback_saved

        wrong_session_rejected = save_feedback(
            conversation_id=conversation_id,
            session_id="different-browser-session",
            rating="helpful",
        )
        assert not wrong_session_rejected

        pending_items = list_feedback_for_review(status="pending")
        assert len(pending_items) == 1
        feedback_id = int(pending_items[0]["feedback_id"])
        assert pending_items[0]["question"].startswith("Email me at")

        review_saved = review_feedback(
            feedback_id=feedback_id,
            decision="needs_kb_update",
            reviewer_note="Add an approved answer; email reviewer@example.com",
        )
        assert review_saved
        assert not list_feedback_for_review(status="pending")

        reviewed_items = list_feedback_for_review(status="needs_kb_update")
        assert len(reviewed_items) == 1
        assert reviewed_items[0]["review_status"] == "needs_kb_update"
        assert "reviewer@example.com" not in str(
            reviewed_items[0]["reviewer_note"]
        )

        admin_items = list_admin_feedback(status="incorrect")
        assert len(admin_items) == 1
        assert admin_items[0]["admin_status"] == "incorrect"

        assert set_admin_feedback_status(
            feedback_id=feedback_id,
            status="pending",
        )
        admin_pending = list_admin_feedback(status="pending")
        assert len(admin_pending) == 1

        assert set_admin_feedback_status(
            feedback_id=feedback_id,
            status="incorrect",
            reviewer_note="Creator confirmed the answer is incorrect.",
        )

        with closing(sqlite3.connect(database_path)) as connection:
            row = connection.execute(
                """
                SELECT session_hash, user_message, source_paths, response_status
                FROM conversations
                """
            ).fetchone()
            feedback = connection.execute(
                """
                SELECT conversation_id, rating
                FROM conversation_feedback
                """
            ).fetchone()
            review = connection.execute(
                """
                SELECT feedback_id, decision
                FROM feedback_reviews
                """
            ).fetchone()

        assert row is not None
        session_hash, message, sources, status = row
        assert len(session_hash) == 64
        assert "customer@example.com" not in message
        assert "202 555 0123" not in message
        assert "secret-value" not in message
        assert "[REDACTED_EMAIL]" in message
        assert "faq/contact-mark.md" in sources
        assert status == "answered"
        assert feedback == (conversation_id, "not_helpful")
        assert review == (feedback_id, "needs_kb_update")

    print("Conversation store verification passed.")


if __name__ == "__main__":
    main()
