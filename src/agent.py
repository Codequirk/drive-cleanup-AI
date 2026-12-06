import os
import requests
import json
from groq import Groq
from .drive_fetch import trash_file
from dotenv import load_dotenv

load_dotenv()
GRAPHQL_URL = "http://127.0.0.1:8000/graphql"
MODEL = "qwen/qwen3.6-27b"


def query_graphql(query: str) -> dict:
    """Tool: sends a GraphQL query to our own server and returns the result."""
    response = requests.post(GRAPHQL_URL, json={"query": query})
    return response.json()


def confirm_and_trash(file_ids: list, reason: str) -> dict:
    """
    Tool: proposes trashing specific files. The actual confirmation happens
    HERE, in real Python code with a real input() call — not something we're
    trusting the model to respect. The LLM can call this function, but it
    cannot make files disappear without a human physically typing 'yes'.
    """
    print(f"\n  Agent wants to trash {len(file_ids)} file(s). Reason: {reason}")
    for fid in file_ids:
        print(f"    - {fid}")

    confirm = input("  Confirm? (yes/no): ").strip().lower()
    if confirm != "yes":
        return {"status": "cancelled", "message": "User declined — no files were touched."}

    results = [trash_file(fid) for fid in file_ids]
    succeeded = [r for r in results if r["success"]]
    failed = [r for r in results if not r["success"]]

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
            "description": (
                "Query the Drive file index via GraphQL. Available fields: "
                "duplicateGroups (name, size, copies, ids), "
                "largestFiles(limit) (id, name, size, mimeType, modifiedTime), "
                "allFiles (id, name, size, mimeType, modifiedTime)."
            ),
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
            "description": "Propose trashing specific files by ID, with a reason. Requires user confirmation before anything is actually deleted.",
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


def run_agent(question: str, client: Groq) -> str:
    messages = [
        {
            "role": "system",
            "content": (
                "You are a Google Drive cleanup assistant. You have access to a "
                "GraphQL API over the user's Drive file index via query_graphql, Available fields: "
                "duplicateGroups (name, size, copies, ids), "
                "largestFiles(limit) (id, name, size, mimeType, modifiedTime, ownedByMe, shared), "
                "allFiles (id, name, size, mimeType, modifiedTime, ownedByMe, shared). "
                "ALWAYS request only the specific fields you need — never fetch all fields "
                "for all files at once, the dataset is too large for that.and "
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
            args = json.loads(tool_call.function.arguments)

            if tool_call.function.name == "confirm_and_trash":
                result = confirm_and_trash(**args)
            else:
                print(f"  Querying: {args['query'].strip()[:80]}...")
                result = query_graphql(args["query"])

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