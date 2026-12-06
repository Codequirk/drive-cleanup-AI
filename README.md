# Drive Cleanup AI

An AI agent that helps you clean up your Google Drive. It indexes your Drive's file metadata into a local SQLite database, exposes it through a GraphQL API, and lets an LLM agent (running on Groq) answer questions like *"What duplicate files can I safely delete?"* and propose moving files to Trash. Nothing is trashed until you type `yes`.

## How it works

```
Google Drive API ──► drive_fetch.py ──► SQLite (data/drive_index.db)
                                              │
                                              ▼
                                     graphql_server.py  (Strawberry + Uvicorn)
                                              │
                                              ▼
              you ◄──► agent.py (Groq LLM + tools: query_graphql, confirm_and_trash)
```

| File | What it does |
|---|---|
| `src/auth.py` | Google OAuth: reads `credentials.json`, caches the token in `token.json` |
| `src/drive_fetch.py` | Pages through all Drive files and upserts their metadata into SQLite; also has `trash_file()` |
| `src/database.py` | SQLite schema, batched upserts, and duplicate detection done in SQL (by MD5 checksum, falling back to name + size for Google Docs/Sheets/Forms) |
| `src/duplicate_detector.py` | Prints a duplicate report and how much space you could reclaim |
| `src/graphql_server.py` | GraphQL API with `allFiles`, `largestFiles(limit)` and `duplicateGroups` |
| `src/agent.py` | Interactive chat agent that queries the API and proposes deletions |

### Safety

- The agent can only **propose** deletions. Confirmation happens in Python with a real `input()` prompt, so the model can't skip it.
- Files are moved to **Trash** (recoverable for 30 days), never permanently deleted.
- Before you're even asked to confirm, the code rejects proposals that include unknown file IDs, files you don't own, or **every** copy of a duplicate (one copy is always kept).
- Failures are reported for each file, so one bad file doesn't stop the rest of the batch.

## Setup

**Requirements:** Python 3.10+, a Google Cloud project with the Drive API enabled, and a [Groq API key](https://console.groq.com/).

1. **Install dependencies**
   ```bash
   python -m venv venv
   venv\Scripts\activate        # Windows  (macOS/Linux: source venv/bin/activate)
   pip install -r requirements.txt
   ```

2. **Google credentials:** in Google Cloud Console, create an OAuth client ID of type *Desktop app*, download it, and save it as `credentials.json` in the project root.

3. **Groq key:** create a `.env` file in the project root:
   ```
   GROQ_API_KEY=your_key_here
   # Optional: if port 8001 is taken, pick another and use it in the uvicorn command too
   # GRAPHQL_PORT=8002
   # Optional: if the Groq model gets retired, pick a current one from https://console.groq.com/docs/models
   # GROQ_MODEL=openai/gpt-oss-120b
   ```

`credentials.json`, `token.json`, `.env` and `data/` are git-ignored. Never commit them.

## Usage

Run every command from the project root.

```bash
# 1. Index your Drive (a browser window opens for Google sign-in the first time)
python -m src.drive_fetch

# 2. (Optional) Print a duplicate report
python -m src.duplicate_detector

# 3. Start the GraphQL server (leave it running)
uvicorn src.graphql_server:app --port 8001

# 4. In a second terminal, start the agent
python -m src.agent
```

You can also explore the API in your browser at http://127.0.0.1:8001/graphql:

```graphql
{
  duplicateGroups { name size copies ids }
  largestFiles(limit: 5) { name size mimeType }
}
```

Re-run `python -m src.drive_fetch` whenever your Drive changes. It also drops files you've trashed or deleted since the last run, and picks up files you've restored from Trash.

### Example prompts

- *What duplicate files can I safely delete?*
- *What are my 10 largest files?*
- *Trash the duplicate "Untitled form" files, keep one copy.*

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests use a temporary database and a fake Drive API, so they never touch your real Drive or index.

## Tech stack

Python · Google Drive API v3 · SQLite · Strawberry GraphQL · Uvicorn · Groq (LLM tool calling) · pytest
