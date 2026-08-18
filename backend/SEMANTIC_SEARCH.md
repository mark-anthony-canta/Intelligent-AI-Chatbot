# Semantic OKF search

The backend uses hybrid retrieval: existing keyword scores are combined with
Gemini embedding similarity. This lets differently worded questions retrieve
the same OKF concept while preserving exact keyword matches.

## Files

- Search implementation: `backend/okf_tools.py`
- Configuration example: `backend/.env.example`
- Local cache: `backend/data/okf-embeddings.json`
- Persistent catalog: `backend/data/okf-catalog.json`
- Offline test: `backend/test_semantic_search.py`

## Runtime behavior

1. The first search embeds all active Google Drive Markdown documents.
2. Document vectors are cached by model, dimensions, path, and content hash.
3. Later searches embed only the customer's query.
4. New or edited Drive files are embedded after the Drive catalog refreshes.
5. If the embedding API is unavailable, keyword search remains operational.

At backend startup, the last valid catalog is loaded before the background
worker checks Drive. Searches continue using that snapshot during refresh, and
the new catalog replaces it atomically after the refresh succeeds.

The cache is excluded from Git and can be deleted safely. It will be rebuilt
on the next semantic search.

## Configuration

```env
OKF_SEMANTIC_SEARCH_ENABLED=true
OKF_EMBEDDING_MODEL=gemini-embedding-001
OKF_EMBEDDING_DIMENSIONS=768
OKF_EMBEDDING_BATCH_SIZE=20
OKF_EMBEDDING_MAX_CHARS=12000
OKF_SEMANTIC_MIN_SCORE=0.60
OKF_SEMANTIC_SCORE_WEIGHT=50
OKF_APPROVED_FAQ_BONUS=20
OKF_EMBEDDING_CACHE_FILE=data/okf-embeddings.json
OKF_CATALOG_SNAPSHOT_FILE=data/okf-catalog.json
OKF_BACKGROUND_REFRESH_ENABLED=true
OKF_BACKGROUND_REFRESH_SECONDS=300
```

Restart the backend after changing these values.

## Knowledge-base requirement

Semantic search can match only information actually present in the active
Drive folder. For approved customer-answer behavior, upload the approved
`faq/` folder and the Step 2 response policy to the active OKF bundle.
