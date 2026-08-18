# Google Drive AI Portfolio Chatbot

A floating React chatbot backed by FastAPI, Gemini, and a private Google Drive
Open Knowledge Format (OKF) knowledge base.

## Features

- Floating chatbot widget with readable Markdown answers
- Knowledge-base-only answers with greetings handled separately
- Recursive Google Drive access for Markdown, YAML, text, PDF, DOCX, Google
  Docs, Sheets, and Slides
- Hybrid keyword and Gemini embedding search
- Persistent local catalog and embedding caches
- Helpful and not-helpful visitor feedback
- Creator-only review dashboard at `/admin/reviews`
- Background knowledge-base refresh

## Project structure

```text
backend/                 FastAPI API, Drive access, search, and feedback
backend/credentials/     Local OAuth files (ignored by Git)
backend/data/            Local caches and conversations (ignored by Git)
frontend/                React/Vite floating widget and admin dashboard
scripts/                 Repository safety checks
```

Generated knowledge-base deliverables, credentials, conversations, caches,
virtual environments, dependencies, and build outputs are intentionally not
included in the public repository.

## Requirements

- Python 3.11 or newer
- Node.js 20 or newer
- A Gemini API key
- A Google Cloud project with the Google Drive API enabled
- A Google OAuth Desktop client
- A Google Drive folder containing the knowledge base

## Backend setup

From the repository root:

```powershell
cd backend
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit the local file `backend/.env` and replace the placeholders. At minimum,
configure:

```env
GEMINI_API_KEY=replace_with_your_gemini_api_key
GOOGLE_DRIVE_FOLDER_ID=replace_with_your_google_drive_folder_id
GOOGLE_OAUTH_CLIENT_FILE=credentials/oauth-client.json
GOOGLE_OAUTH_TOKEN_FILE=credentials/token.json
FRONTEND_ORIGINS=http://localhost:5173
ADMIN_REVIEW_TOKEN=replace_with_a_long_random_admin_token
```

`backend/.env` is ignored by Git.

### Google Drive authorization

1. Enable the Google Drive API in Google Cloud.
2. Configure the OAuth consent screen for your account.
3. Create an OAuth client with application type **Desktop app**.
4. Download the client JSON as `backend/credentials/oauth-client.json`.
5. From `backend`, run `python test_drive.py` and authorize read-only access.
6. Confirm that `backend/credentials/token.json` was created.

Both credential files are ignored by Git. Never paste them into source code,
issues, logs, frontend variables, or commits.

Start the backend from `backend`:

```powershell
uvicorn main:app --reload --port 8000
```

Health check: `http://localhost:8000/api/health`

## Frontend setup

From the repository root:

```powershell
cd frontend
npm install
Copy-Item .env.example .env
npm run dev
```

The local `frontend/.env` should contain:

```env
VITE_API_URL=http://localhost:8000
VITE_CONTACT_URL=mailto:you@example.com
```

Only values intentionally safe for browsers may use the `VITE_` prefix.
Never place Gemini keys, Google credentials, OAuth tokens, or the admin-review
token in the frontend.

## Admin feedback review

The private review dashboard is available at:

```text
http://localhost:5173/admin/reviews
```

Enter the value configured as `ADMIN_REVIEW_TOKEN` in `backend/.env`. The token
is sent to the backend as an admin header and is not stored in frontend source.

## Private runtime files

These files are created or supplied locally and must remain untracked:

```text
backend/.env
backend/.env.admin
frontend/.env
backend/credentials/oauth-client.json
backend/credentials/token.json
backend/data/conversations.db
backend/data/okf-catalog.json
backend/data/okf-embeddings.json
```

Before every public push, run:

```powershell
pwsh -File scripts/check-repository-safety.ps1
```

The same safety check runs automatically in GitHub Actions.

## Production configuration

Configure secrets using the hosting provider's secret manager. Typical public
settings are:

```env
# Backend
FRONTEND_ORIGINS=https://your-domain.example

# Frontend build
VITE_API_URL=https://api.your-domain.example
```

Do not commit production `.env` files or credential JSON files.
