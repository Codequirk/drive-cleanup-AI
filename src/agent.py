import os
import requests
import json
import time
import groq
from groq import Groq
from .drive_fetch import trash_file
from .database import get_files_by_ids, get_copy_ids, delete_files
from dotenv import load_dotenv

load_dotenv()
# Port 8001 by default (8000 is often taken by other dev servers).
# Override with GRAPHQL_PORT in .env if 8001 is busy too.
GRAPHQL_PORT = os.environ.get("GRAPHQL_PORT", "8001")
GRAPHQL_URL = f"http://127.0.0.1:{GRAPHQL_PORT}/graphql"
# Groq retires models regularly: override with GROQ_MODEL in .env.
# See available ones at https://console.groq.com/docs/models
MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
# Groq's free tier allows ~1000 output tokens per minute per model. Capping
# each reply below that keeps a single request from being rejected outright.
MAX_OUTPUT_TOKENS = int(os.environ.get("GROQ_MAX_TOKENS", "700"))
RATE_LIMIT_RETRIES = 3
# Reasoning models "think" before answering, and that thinking counts toward
# the output limit above. "low" leaves room for the actual answer.
REASONING_EFFORT = os.environ.get("GROQ_REASONING_EFFORT", "low")


# One description of the API, used in both the system prompt and the tool
# definition, so the two can't drift apart.
GRAPHQL_FIELDS = (
    "duplicateGroups (name, names, size, copies, ids, ownedByMe; names and ownedByMe "
    "have one entry per copy, in the same order as ids), "
    "largestFiles(limit) (id, name, size, mimeType, modifiedTime, ownedByMe, shared), "
    "allFiles (id, name, size, mimeType, modifiedTime, ownedByMe, shared). "
    "Duplicates are matched by file checksum, so copies may have different names. "
    "Only files with ownedByMe=true can be trashed; files others shared with the "
    "user can't be. Avoid allFiles: it returns every file and is usually too large."
)

# Results bigger than this are refused, and the model is asked to narrow the
# query. Groq's free tier allows ~7000 input tokens per minute, and every
# tool result is re-sent on each following call. ~4 chars per token.
MAX_TOOL_RESULT_CHARS = 10_000


def query_graphql(query: str) -> dict:
    """Tool: sends a GraphQL query to our own server and returns the result.
    Errors come back as a result instead of crashing, so the agent can tell
    the user what went wrong."""
    try:
        response = requests.post(GRAPHQL_URL, json={"query": query}, timeout=30)
        response.raise_for_status()
        return response.json()
    except requests.ConnectionError:
        return {"error": f"Can't reach the GraphQL server at {GRAPHQL_URL}. "
                         f"Start it with: uvicorn src.graphql_server:app --port {GRAPHQL_PORT}"}
    except requests.RequestException as e:
        return {"error": f"GraphQL request failed: {e}"}
    except ValueError:
        return {"error": "GraphQL server returned a response that isn't JSON."}


def validate_trash_request(file_ids: list) -> list:
    """
    Safety rules enforced in code, not left to the model:
      1. every id must exist in our index (no made-up ids),
      2. you must own the file (we never trash files others shared with you),
      3. never trash every copy of a duplicate: at least one copy is kept.
    Returns a list of human-readable problems; empty means the request is OK.
    """
    problems = []
    files = get_files_by_ids(file_ids)
    requested = set(file_ids)

    for fid in file_ids:
        f = files.get(fid)
        if f is None:
            problems.append(f"{fid}: not found in the index (unknown or already trashed).")
        elif not f["owned_by_me"]:
            problems.append(f"{fid} ('{f['name']}'): you don't own this file, so it won't be trashed.")

    checked = set()
    for fid, f in files.items():
        if fid in checked:
            continue
        copies = get_copy_ids(fid)  # same checksum (or name + size)
        checked.update(copies)
        if len(copies) > 1 and requested.issuperset(copies):
            problems.append(
                f"'{f['name']}': all {len(copies)} copies were selected. Keep at least one."
            )

    return problems


def confirm_and_trash(file_ids: list, reason: str) -> dict:
    """
    Tool: proposes trashing specific files. The actual confirmation happens
    HERE, in real Python code with a real input() call — not something we're
    trusting the model to respect. The LLM can call this function, but it
    cannot make files disappear without a human physically typing 'yes'.
    """
    file_ids = list(dict.fromkeys(file_ids))  # drop repeated ids, keep order
    problems = validate_trash_request(file_ids)
    if problems:
        # Rejected in code, before the user is even asked. The agent gets the
        # reasons back so it can explain them or propose a corrected list.
        return {"status": "rejected", "problems": problems,
                "message": "Nothing was trashed. Fix the problems and propose again."}

    files = get_files_by_ids(file_ids)
    print(f"\n  Agent wants to move {len(file_ids)} file(s) to Trash. Reason: {reason}")
    for fid in file_ids:
        print(f"    - {files[fid]['name']} ({files[fid]['size']} bytes)  id={fid}")
    print("  (Trashed files can be restored from Google Drive's Trash for 30 days.)")

    confirm = input("  Confirm? (yes/no): ").strip().lower()
    if confirm != "yes":
        return {"status": "cancelled", "message": "User declined — no files were touched."}

    results = [trash_file(fid) for fid in file_ids]
    succeeded = [r for r in results if r["success"]]
    failed = [r for r in results if not r["success"]]

    # Keep the local index in sync so the agent doesn't keep suggesting
    # files that are already in Trash. This only edits our SQLite index.
    delete_files([r["file_id"] for r in succeeded])

    return {
        "status": "partial_success" if failed else "success",
        "trashed_count": len(succeeded),
        "failed": failed,  # includes WHY each one failed, so the agent can explain it to you
        "message": f"Trashed {len(succeeded)}/{len(file_ids)} file(s)."
    }

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "query_graphql",
            "description": "Query the Drive file index via GraphQL. Available fields: " + GRAPHQL_FIELDS,
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "A valid GraphQL query string."}
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "confirm_and_trash",
            "description": (
                "Propose moving specific files to Trash by ID, with a reason. Only files "
                "you own can be trashed, and at least one copy of each duplicate must be "
                "kept; otherwise the request is rejected with the reasons. Requires user "
                "confirmation before anything is moved."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "file_ids": {"type": "array", "items": {"type": "string"}},
                    "reason": {"type": "string"},
                },
                "required": ["file_ids", "reason"],
            },
        },
    },
]


def run_tool(name: str, raw_arguments: str) -> dict:
    """Runs one tool call from the model. Bad JSON, missing arguments or an
    unknown tool name come back to the model as an error it can correct,
    instead of crashing the chat."""
    try:
        args = json.loads(raw_arguments or "{}")
    except json.JSONDecodeError as e:
        return {"error": f"Tool arguments were not valid JSON: {e}"}

    try:
        if name == "confirm_and_trash":
            return confirm_and_trash(args["file_ids"], args.get("reason", "(no reason given)"))
        if name == "query_graphql":
            print(f"  Querying: {' '.join(args['query'].split())[:80]}...")
            result = query_graphql(args["query"])
            size = len(json.dumps(result))
            if size > MAX_TOOL_RESULT_CHARS:
                return {"error": f"Result too large ({size} characters) for the model's "
                                 "limits. Request fewer fields, or use duplicateGroups or "
                                 "largestFiles(limit) instead of allFiles."}
            return result
        return {"error": f"Unknown tool '{name}'. Use query_graphql or confirm_and_trash."}
    except KeyError as e:
        return {"error": f"Missing required argument {e} for tool '{name}'."}


def call_model(client: Groq, messages: list):
    """One model call. On a Groq rate limit, waits as long as Groq asks
    (capped at 60s) and retries, instead of crashing the chat."""
    for attempt in range(RATE_LIMIT_RETRIES + 1):
        try:
            return client.chat.completions.create(
                model=MODEL, messages=messages, tools=TOOLS, tool_choice="auto",
                max_tokens=MAX_OUTPUT_TOKENS,
                **({"reasoning_effort": REASONING_EFFORT} if MODEL.startswith("openai/gpt-oss") else {}),
            )
        except groq.RateLimitError as e:
            if attempt == RATE_LIMIT_RETRIES:
                raise
            retry_after = e.response.headers.get("retry-after")
            wait = min(float(retry_after), 60) if retry_after else 20
            print(f"  (Groq free-tier rate limit hit, waiting {wait:.0f}s and retrying...)")
            time.sleep(wait)


SYSTEM_PROMPT = (
    "You are a Google Drive cleanup assistant. You have access to a "
    "GraphQL API over the user's Drive file index via query_graphql. Available fields: "
    + GRAPHQL_FIELDS + " "
    "ALWAYS request only the specific fields you need. You also have a "
    "confirm_and_trash tool that moves files to Trash (recoverable for 30 days, "
    "never permanent). Always explain WHY you recommend something (e.g. 'these "
    "2 files are identical copies'). "
    "When the user asks to trash files, call confirm_and_trash directly: the tool "
    "itself shows the files and asks the user yes/no, so do NOT ask for "
    "confirmation in chat first. Never assume it succeeded without checking the "
    "returned status; if it was rejected, explain the reasons. "
    "Keep replies SHORT (under ~150 words): summarise with counts, total size and "
    "a few example names. Don't print file IDs or long tables unless asked."
)

# Past turns kept for context, so follow-ups like "yes, do that" or "the
# second one" work. Only the text of questions and answers is kept (not
# tool results), and only the last few, to stay within Groq's token limits.
HISTORY_MESSAGES = 8


def run_agent(question: str, client: Groq, history: list = None) -> str:
    history = history if history is not None else []
    messages = (
        [{"role": "system", "content": SYSTEM_PROMPT}]
        + history[-HISTORY_MESSAGES:]
        + [{"role": "user", "content": question}]
    )

    for _ in range(4):
        try:
            response = call_model(client, messages)
        except groq.RateLimitError:
            return ("Groq's free-tier rate limit is still exceeded. Wait a minute and "
                    "ask again (or set a smaller GROQ_MAX_TOKENS in .env).")
        except groq.APIError as e:
            return f"The Groq API returned an error: {e}"

        choice = response.choices[0]
        msg = choice.message
        messages.append(msg)

        if not msg.tool_calls:
            if choice.finish_reason == "length":
                return ((msg.content or "") + "\n\n(Answer cut short by the length "
                        "limit; ask for more detail on a specific part.)")
            return msg.content

        for tool_call in msg.tool_calls:
            result = run_tool(tool_call.function.name, tool_call.function.arguments)
            messages.append(
                {"role": "tool", "tool_call_id": tool_call.id, "content": json.dumps(result)}
            )

    return "Couldn't complete the analysis in time."


def main():
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise SystemExit("Set GROQ_API_KEY as an environment variable first.")

    client = Groq(api_key=api_key)

    print("Drive Cleanup Agent — ask about duplicates, storage, or request cleanup (type 'quit' to exit)\n")
    print("Try: 'What duplicate files can I safely delete?'")
    print("Try: 'Trash the duplicate Untitled form file, keep one copy'\n")
    history = []

    while True:
        question = input("You: ").strip()
        if question.lower() in ("quit", "exit"):
            break
        answer = run_agent(question, client, history)
        print(f"\nAgent: {answer}\n")
        history += [{"role": "user", "content": question},
                    {"role": "assistant", "content": answer or ""}]


if __name__ == "__main__":
    main()