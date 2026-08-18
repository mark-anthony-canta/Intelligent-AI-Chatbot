"""Private, local conversation logging for knowledge-base improvement."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

CONVERSATION_LOGGING_ENABLED = (
    os.getenv("CONVERSATION_LOGGING_ENABLED", "true").strip().lower()
    in {"1", "true", "yes", "on"}
)
CONVERSATION_DB_FILE = os.getenv(
    "CONVERSATION_DB_FILE",
    "data/conversations.db",
).strip()
CONVERSATION_RETENTION_DAYS = max(
    1,
    int(os.getenv("CONVERSATION_RETENTION_DAYS", "90")),
)
CONVERSATION_MAX_TEXT_CHARS = max(
    500,
    int(os.getenv("CONVERSATION_MAX_TEXT_CHARS", "10000")),
)

EMAIL_PATTERN = re.compile(
    r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b",
    re.IGNORECASE,
)
PHONE_PATTERN = re.compile(
    r"(?<!\w)(?:\+?\d[\d\s().-]{6,}\d)(?!\w)",
)
SECRET_PATTERN = re.compile(
    r"(?i)\b(api[_ -]?key|access[_ -]?token|password|secret)\b"
    r"\s*[:=]\s*[^\s,;]+",
)

logger = logging.getLogger(__name__)
_write_lock = Lock()
_initialized = False

ALLOWED_FEEDBACK_RATINGS = {
    "helpful",
    "not_helpful",
    "incorrect",
}
ALLOWED_REVIEW_DECISIONS = {
    "needs_kb_update",
    "resolved",
    "dismissed",
}
ALLOWED_ADMIN_STATUSES = {
    "pending",
    "incorrect",
    "resolved",
    "dismissed",
}


def _database_path() -> Path:
    path = Path(CONVERSATION_DB_FILE)

    if not path.is_absolute():
        path = BASE_DIR / path

    return path.resolve()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _redact_text(value: str) -> str:
    """Remove common contact details and secrets before local storage."""

    redacted = EMAIL_PATTERN.sub("[REDACTED_EMAIL]", value)
    redacted = PHONE_PATTERN.sub("[REDACTED_PHONE]", redacted)
    redacted = SECRET_PATTERN.sub(
        lambda match: f"{match.group(1)}=[REDACTED_SECRET]",
        redacted,
    )
    return redacted[:CONVERSATION_MAX_TEXT_CHARS]


def _session_hash(session_id: str | None) -> str:
    normalized = (session_id or "anonymous-session").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _connect() -> sqlite3.Connection:
    path = _database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def _initialize_database(connection: sqlite3.Connection) -> None:
    global _initialized

    if _initialized:
        return

    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_hash TEXT NOT NULL,
            user_message TEXT NOT NULL,
            assistant_answer TEXT NOT NULL,
            source_paths TEXT NOT NULL DEFAULT '[]',
            response_status TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_conversations_created_at
        ON conversations(created_at);

        CREATE INDEX IF NOT EXISTS idx_conversations_status
        ON conversations(response_status);

        CREATE INDEX IF NOT EXISTS idx_conversations_session
        ON conversations(session_hash);

        CREATE TABLE IF NOT EXISTS conversation_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL UNIQUE,
            rating TEXT NOT NULL CHECK (
                rating IN ('helpful', 'not_helpful', 'incorrect')
            ),
            comment TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (conversation_id)
                REFERENCES conversations(id)
                ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_feedback_rating
        ON conversation_feedback(rating);

        CREATE TABLE IF NOT EXISTS feedback_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            feedback_id INTEGER NOT NULL UNIQUE,
            decision TEXT NOT NULL CHECK (
                decision IN ('needs_kb_update', 'resolved', 'dismissed')
            ),
            reviewer_note TEXT,
            reviewed_at TEXT NOT NULL,
            FOREIGN KEY (feedback_id)
                REFERENCES conversation_feedback(id)
                ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_feedback_reviews_decision
        ON feedback_reviews(decision);
        """
    )
    connection.commit()
    _initialized = True


def _purge_expired(connection: sqlite3.Connection) -> None:
    cutoff = _utc_now() - timedelta(days=CONVERSATION_RETENTION_DAYS)
    connection.execute(
        "DELETE FROM conversations WHERE created_at < ?",
        (cutoff.isoformat(),),
    )


def log_conversation(
    *,
    session_id: str | None,
    user_message: str,
    assistant_answer: str,
    source_paths: list[str] | None,
    response_status: str,
) -> int | None:
    """
    Store one redacted conversation turn.

    Logging failures are reported to the backend log but never break the chat.
    """

    if not CONVERSATION_LOGGING_ENABLED:
        return None

    try:
        with _write_lock:
            with closing(_connect()) as connection:
                _initialize_database(connection)
                _purge_expired(connection)
                cursor = connection.execute(
                    """
                    INSERT INTO conversations (
                        session_hash,
                        user_message,
                        assistant_answer,
                        source_paths,
                        response_status,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        _session_hash(session_id),
                        _redact_text(user_message),
                        _redact_text(assistant_answer),
                        json.dumps(source_paths or [], ensure_ascii=False),
                        response_status[:50],
                        _utc_now().isoformat(),
                    ),
                )
                connection.commit()
                return int(cursor.lastrowid)
    except Exception:
        logger.exception("Conversation logging failed.")
        return None


def save_feedback(
    *,
    conversation_id: int,
    session_id: str | None,
    rating: str,
    comment: str | None = None,
) -> bool:
    """Create or update feedback for a session-owned conversation."""

    if not CONVERSATION_LOGGING_ENABLED or not session_id:
        return False

    normalized_rating = rating.strip().lower()

    if normalized_rating not in ALLOWED_FEEDBACK_RATINGS:
        return False

    try:
        with _write_lock:
            with closing(_connect()) as connection:
                _initialize_database(connection)
                owner = connection.execute(
                    """
                    SELECT id
                    FROM conversations
                    WHERE id = ? AND session_hash = ?
                    """,
                    (conversation_id, _session_hash(session_id)),
                ).fetchone()

                if owner is None:
                    return False

                now = _utc_now().isoformat()
                redacted_comment = (
                    _redact_text(comment)
                    if comment and comment.strip()
                    else None
                )
                connection.execute(
                    """
                    INSERT INTO conversation_feedback (
                        conversation_id,
                        rating,
                        comment,
                        created_at,
                        updated_at
                    ) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(conversation_id) DO UPDATE SET
                        rating = excluded.rating,
                        comment = excluded.comment,
                        updated_at = excluded.updated_at
                    """,
                    (
                        conversation_id,
                        normalized_rating,
                        redacted_comment,
                        now,
                        now,
                    ),
                )
                connection.commit()
        return True
    except Exception:
        logger.exception("Conversation feedback could not be saved.")
        return False


def list_feedback_for_review(
    *,
    status: str = "pending",
    limit: int = 50,
) -> list[dict[str, object]]:
    """Return negative feedback and its human-review state."""

    normalized_status = status.strip().lower()
    valid_statuses = {"pending", "all", *ALLOWED_REVIEW_DECISIONS}

    if normalized_status not in valid_statuses:
        raise ValueError(f"Unsupported review status: {status}")

    bounded_limit = max(1, min(int(limit), 500))
    status_clause = ""
    parameters: list[object] = []

    if normalized_status == "pending":
        status_clause = "AND review.id IS NULL"
    elif normalized_status != "all":
        status_clause = "AND review.decision = ?"
        parameters.append(normalized_status)

    parameters.append(bounded_limit)

    with closing(_connect()) as connection:
        _initialize_database(connection)
        rows = connection.execute(
            f"""
            SELECT
                feedback.id,
                feedback.rating,
                feedback.created_at,
                conversation.user_message,
                conversation.assistant_answer,
                conversation.source_paths,
                conversation.response_status,
                COALESCE(review.decision, 'pending'),
                review.reviewer_note,
                review.reviewed_at
            FROM conversation_feedback AS feedback
            JOIN conversations AS conversation
                ON conversation.id = feedback.conversation_id
            LEFT JOIN feedback_reviews AS review
                ON review.feedback_id = feedback.id
            WHERE (
                feedback.rating IN ('not_helpful', 'incorrect')
                OR review.decision = 'needs_kb_update'
            )
            {status_clause}
            ORDER BY feedback.updated_at DESC
            LIMIT ?
            """,
            parameters,
        ).fetchall()

    results: list[dict[str, object]] = []

    for row in rows:
        try:
            source_paths = json.loads(row[5])
        except (TypeError, json.JSONDecodeError):
            source_paths = []

        results.append(
            {
                "feedback_id": row[0],
                "rating": row[1],
                "feedback_created_at": row[2],
                "question": row[3],
                "answer": row[4],
                "source_paths": source_paths,
                "response_status": row[6],
                "review_status": row[7],
                "reviewer_note": row[8],
                "reviewed_at": row[9],
            }
        )

    return results


def review_feedback(
    *,
    feedback_id: int,
    decision: str,
    reviewer_note: str | None = None,
) -> bool:
    """Record a human decision for one negative feedback item."""

    normalized_decision = decision.strip().lower()

    if normalized_decision not in ALLOWED_REVIEW_DECISIONS:
        return False

    try:
        with _write_lock:
            with closing(_connect()) as connection:
                _initialize_database(connection)
                feedback = connection.execute(
                    """
                    SELECT id
                    FROM conversation_feedback
                    WHERE id = ?
                    """,
                    (feedback_id,),
                ).fetchone()

                if feedback is None:
                    return False

                redacted_note = (
                    _redact_text(reviewer_note)
                    if reviewer_note and reviewer_note.strip()
                    else None
                )
                connection.execute(
                    """
                    INSERT INTO feedback_reviews (
                        feedback_id,
                        decision,
                        reviewer_note,
                        reviewed_at
                    ) VALUES (?, ?, ?, ?)
                    ON CONFLICT(feedback_id) DO UPDATE SET
                        decision = excluded.decision,
                        reviewer_note = excluded.reviewer_note,
                        reviewed_at = excluded.reviewed_at
                    """,
                    (
                        feedback_id,
                        normalized_decision,
                        redacted_note,
                        _utc_now().isoformat(),
                    ),
                )
                connection.commit()
        return True
    except Exception:
        logger.exception("Feedback review decision could not be saved.")
        return False


def list_admin_feedback(
    *,
    status: str = "all",
    limit: int = 200,
) -> list[dict[str, object]]:
    """Return feedback for the creator-only browser dashboard."""

    normalized_status = status.strip().lower()
    valid_statuses = {"all", "helpful", *ALLOWED_ADMIN_STATUSES}
    if normalized_status not in valid_statuses:
        raise ValueError(f"Unsupported admin status: {status}")

    bounded_limit = max(1, min(int(limit), 500))

    with closing(_connect()) as connection:
        _initialize_database(connection)
        rows = connection.execute(
            """
            SELECT
                feedback.id,
                feedback.rating,
                feedback.created_at,
                feedback.updated_at,
                conversation.user_message,
                conversation.assistant_answer,
                conversation.source_paths,
                conversation.response_status,
                review.decision,
                review.reviewer_note,
                review.reviewed_at
            FROM conversation_feedback AS feedback
            JOIN conversations AS conversation
                ON conversation.id = feedback.conversation_id
            LEFT JOIN feedback_reviews AS review
                ON review.feedback_id = feedback.id
            ORDER BY feedback.updated_at DESC
            LIMIT ?
            """,
            (bounded_limit,),
        ).fetchall()

    items: list[dict[str, object]] = []

    for row in rows:
        rating = row[1]
        decision = row[8]

        if decision == "needs_kb_update" or (
            rating == "incorrect" and decision is None
        ):
            admin_status = "incorrect"
        elif decision in {"resolved", "dismissed"}:
            admin_status = decision
        elif rating == "helpful":
            admin_status = "helpful"
        else:
            admin_status = "pending"

        if normalized_status != "all" and admin_status != normalized_status:
            continue

        try:
            source_paths = json.loads(row[6])
        except (TypeError, json.JSONDecodeError):
            source_paths = []

        items.append(
            {
                "feedback_id": row[0],
                "customer_rating": rating,
                "admin_status": admin_status,
                "question": row[4],
                "answer": row[5],
                "source_paths": source_paths,
                "response_status": row[7],
                "reviewer_note": row[9],
                "feedback_created_at": row[2],
                "feedback_updated_at": row[3],
                "reviewed_at": row[10],
            }
        )

    return items


def set_admin_feedback_status(
    *,
    feedback_id: int,
    status: str,
    reviewer_note: str | None = None,
) -> bool:
    """Set a creator-only status, including creator-only Incorrect."""

    normalized_status = status.strip().lower()
    if normalized_status not in ALLOWED_ADMIN_STATUSES:
        return False

    if normalized_status != "pending":
        decision = (
            "needs_kb_update"
            if normalized_status == "incorrect"
            else normalized_status
        )
        return review_feedback(
            feedback_id=feedback_id,
            decision=decision,
            reviewer_note=reviewer_note,
        )

    try:
        with _write_lock:
            with closing(_connect()) as connection:
                _initialize_database(connection)
                feedback = connection.execute(
                    "SELECT rating FROM conversation_feedback WHERE id = ?",
                    (feedback_id,),
                ).fetchone()
                if feedback is None:
                    return False

                # Convert legacy customer-submitted Incorrect ratings into the
                # current public Not helpful rating when reset to Pending.
                if feedback[0] == "incorrect":
                    connection.execute(
                        """
                        UPDATE conversation_feedback
                        SET rating = 'not_helpful', updated_at = ?
                        WHERE id = ?
                        """,
                        (_utc_now().isoformat(), feedback_id),
                    )
                connection.execute(
                    "DELETE FROM feedback_reviews WHERE feedback_id = ?",
                    (feedback_id,),
                )
                connection.commit()
        return True
    except Exception:
        logger.exception("Admin feedback status could not be reset.")
        return False
