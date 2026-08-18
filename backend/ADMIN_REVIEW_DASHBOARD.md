# Creator feedback dashboard

## Open the dashboard

Start the backend and frontend, then open:

```text
http://localhost:5173/admin/reviews
```

The private login token is stored in:

```text
backend/.env.admin
```

Copy only the value after `ADMIN_REVIEW_TOKEN=` into the login screen. The
file is excluded from Git. Do not put this token in the frontend environment,
Google Drive, screenshots, or public documentation.

## Status rules

- Customers can select only `Helpful` or `Not helpful`.
- A `Not helpful` answer appears as `Pending`.
- Only the creator dashboard can mark an answer `Incorrect`.
- `Resolved` means the issue was handled.
- `Dismissed` means no action is required.
- Resetting an item returns it to `Pending`.

The dashboard also shows each redacted customer question, assistant answer,
knowledge source paths, timestamps, and a private reviewer note.
