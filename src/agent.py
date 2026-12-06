import os
import requests
import json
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
MODEL = os.environ.get("GROQ_MODEL", "qwen/qwen3.8-27b")


# One description of the API, used in both the system prompt and the tool
# definition, so the two can't drift apart.
GRAPHQL_FIELDS = (
    "duplicateGroups (name, names, size, copies, ids), "
    "largestFiles(limit) (id, name, size, mimeType, modifiedTime, ownedByMe, shared), "
    "allFiles (id, name, size, mimeType, modifiedTime, ownedByMe, shared). "
    "Duplicates are matched by file checksum, so copies may have different names."
)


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
            print(f"  Querying: {args['query'].strip()[:80]}...")
            return query_graphql(args["query"])
        return {"error": f"Unknown tool '{name}'. Use query_graphql or confirm_and_trash."}
    except KeyError as e:
        return {"error": f"Missing required argument {e} for tool '{name}'."}


def run_agent(question: str, client: Groq) -> str:
    messages = [
        {
            "role": "system",
            "content": (
                "You are a Google Drive cleanup assistant. You have access to a "
                "GraphQL API over the user's Drive file index via query_graphql. Available fields: "
                + GRAPHQL_FIELDS + " "
                "ALWAYS request only the specific fields you need — never fetch all fields "
                "for all files at once, the dataset is too large for that. You also have "
                "a confirm_and_trash tool to propose deleting files (moved to Trash, "
                "recoverable for 30 days — never permanent). Always explain WHY you're "
                "recommending something (e.g. 'these 2 files are identical copies'). "
                "You may call confirm_and_trash to PROPOSE a deletion, but the user "
                "must explicitly confirm before anything happens — never assume it "
                "succeeded without checking the tool's returned status."
            ),
        },
        {"role": "user", "content": question},
    ]

    for _ in range(4):
        response = client.chat.completions.create(
            model=MODEL, messages=messages, tools=TOOLS, tool_choice="auto"
        )
        msg = response.choices[0].message
        messages.append(msg)

        if not msg.tool_calls:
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

    while True:
        question = input("You: ").strip()
        if question.lower() in ("quit", "exit"):
            break
        answer = run_agent(question, client)
        print(f"\nAgent: {answer}\n")


if __name__ == "__main__":
    main()