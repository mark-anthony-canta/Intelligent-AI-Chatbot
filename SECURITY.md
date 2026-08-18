# Security policy

## Reporting a vulnerability

Please report security issues privately to the repository owner. Do not open a
public issue containing API keys, OAuth tokens, customer conversations, Google
Drive file contents, or other sensitive information.

## Secrets and private data

This repository must never contain:

- `backend/.env` or `backend/.env.admin`
- `frontend/.env`
- Google OAuth client files, access tokens, or refresh tokens
- Gemini API keys or admin-review tokens
- SQLite databases, conversation exports, or review drafts
- generated OKF catalogs, embeddings, or private knowledge-base exports

Use the committed `.env.example` files as templates and keep real values only
in local environment files or a hosting provider's secret manager.

Before publishing changes, run:

```powershell
pwsh -File scripts/check-repository-safety.ps1
```
