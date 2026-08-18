# Private conversation data

The backend stores its local SQLite conversation log in this directory by default.

- Database files are excluded from Git.
- Do not upload this directory to Google Drive or a public server backup.
- Customer questions and assistant responses are redacted for common email addresses, phone numbers, and secrets before storage.
- Anonymous session identifiers are stored only as SHA-256 hashes.
- Records older than the configured retention period are deleted during later writes.
- Helpful, not-helpful, and incorrect ratings are stored in a separate feedback table linked to the anonymous conversation.
- Not-helpful and incorrect answers enter a private human-review queue.
- Review decisions are `needs_kb_update`, `resolved`, or `dismissed`.
- Feedback and review decisions never edit or promote knowledge-base content automatically.

Default database location: `backend/data/conversations.db`

The semantic-search document cache is stored separately at
`backend/data/okf-embeddings.json`. It is rebuilt only for new or changed OKF
documents and is excluded from Git.

The parsed OKF catalog and document text are persisted at
`backend/data/okf-catalog.json`. The backend loads this snapshot immediately,
then checks Google Drive in the background. Unchanged files are reused by Drive
file ID and `modifiedTime`; only new, renamed, or modified files are read again.
This snapshot is also excluded from Git and can be rebuilt safely.

Run these commands from the `backend` folder:

```powershell
# Show feedback waiting for review.
.\.venv\Scripts\python.exe .\review_feedback.py list --status pending

# Mark an item for a future knowledge-base update.
.\.venv\Scripts\python.exe .\review_feedback.py decide 1 needs_kb_update --note "Add an approved FAQ answer."

# Mark an item handled without changing the knowledge base.
.\.venv\Scripts\python.exe .\review_feedback.py decide 1 resolved --note "Existing answer is correct."

# Export a private Markdown report.
.\.venv\Scripts\python.exe .\review_feedback.py export --status pending
```

The default exported report is `backend/data/feedback-review.md`. Keep it private.

## Step 6: controlled knowledge-base updates

Only feedback marked `needs_kb_update` can become a draft:

```powershell
# Create local OKF FAQ drafts.
.\.venv\Scripts\python.exe .\prepare_kb_updates.py draft
```

Drafts are written to `backend/data/kb-update-drafts/`. Open each draft and:

1. Verify the customer's question against reliable source documents.
2. Remove the `Previous Assistant Answer` section after understanding the problem.
3. Replace the `REQUIRED:` placeholders with a fact-checked answer and boundaries.
4. Confirm every `source_paths` entry exists in the Google Drive OKF bundle.
5. Change `type` to `Approved FAQ` and `status` to `approved`.
6. Add `reviewed_date: "YYYY-MM-DD"` and check every approval box.
7. Validate the file:

```powershell
.\.venv\Scripts\python.exe .\prepare_kb_updates.py validate .\data\kb-update-drafts\feedback-1-faq-draft.md
```

After validation succeeds, rename the file appropriately, manually upload it into the Google Drive knowledge base's `faq` folder, and add its link to `faq/index.md`. The service account remains read-only, so this tool cannot publish unapproved material. After confirming the assistant can retrieve the new FAQ, mark the review item `resolved` using `review_feedback.py`.
