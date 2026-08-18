PRIVATE GOOGLE OAUTH FILES GO IN THIS DIRECTORY.

Expected local files:
    backend/credentials/oauth-client.json
    backend/credentials/token.json

Both JSON files are ignored by Git and must never be committed or uploaded to
GitHub. The backend requests read-only Google Drive access.

Setup summary:
1. Create a Google OAuth Desktop client.
2. Download and rename the client file to oauth-client.json.
3. Run backend/test_drive.py locally to authorize your Google account.
4. The authorization flow creates token.json automatically.

For deployment, store both files using the hosting provider's private secret or
file-storage mechanism. Do not place their JSON contents in frontend variables.
