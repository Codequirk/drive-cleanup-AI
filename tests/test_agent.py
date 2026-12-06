import json

import pytest

from conftest import make_file
from src import agent


@pytest.fixture
def files(db):
    db.upsert_files([
        make_file("a", name="photo.jpg", md5="abc"),
        make_file("b", name="photo (1).jpg", md5="abc"),
        make_file("shared", name="theirs.pdf", owned=False),
        make_file("single", name="big.zip", size=10_000),
    ])
    return db


def test_trashing_all_copies_is_rejected(files):
    problems = agent.validate_trash_request(["a", "b"])
    assert len(problems) == 1
    assert "Keep at least one" in problems[0]


def test_trashing_all_but_one_copy_is_allowed(files):
    assert agent.validate_trash_request(["b"]) == []


def test_single_file_can_be_trashed(files):
    assert agent.validate_trash_request(["single"]) == []


def test_unknown_id_is_rejected(files):
    assert "not found" in agent.validate_trash_request(["made-up"])[0]


def test_file_not_owned_is_rejected(files):
    assert "don't own" in agent.validate_trash_request(["shared"])[0]


def test_rejected_request_never_asks_or_trashes(files, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("should not prompt"))
    monkeypatch.setattr(agent, "trash_file", lambda _: pytest.fail("should not trash"))
    assert agent.confirm_and_trash(["a", "b"], "test")["status"] == "rejected"


def test_declining_touches_nothing(files, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "no")
    monkeypatch.setattr(agent, "trash_file", lambda _: pytest.fail("should not trash"))
    assert agent.confirm_and_trash(["b"], "test")["status"] == "cancelled"
    assert "b" in files.get_all_ids()


def test_confirmed_trash_removes_from_index(files, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    monkeypatch.setattr(agent, "trash_file", lambda fid: {"file_id": fid, "success": True})
    result = agent.confirm_and_trash(["b"], "duplicate")
    assert result["status"] == "success"
    assert "b" not in files.get_all_ids()


def test_failed_trash_stays_in_index(files, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    monkeypatch.setattr(agent, "trash_file",
                        lambda fid: {"file_id": fid, "success": False, "error": "Forbidden"})
    result = agent.confirm_and_trash(["b"], "duplicate")
    assert result["status"] == "partial_success"
    assert "b" in files.get_all_ids()


def test_run_tool_handles_bad_json():
    assert "not valid JSON" in agent.run_tool("query_graphql", "{oops")["error"]


def test_run_tool_handles_missing_argument():
    assert "Missing required argument" in agent.run_tool("query_graphql", "{}")["error"]


def test_run_tool_handles_unknown_tool():
    assert "Unknown tool" in agent.run_tool("rm_rf", json.dumps({}))["error"]


def test_query_graphql_when_server_is_down(monkeypatch):
    monkeypatch.setattr(agent, "GRAPHQL_URL", "http://127.0.0.1:9/graphql")
    assert "Can't reach the GraphQL server" in agent.query_graphql("{ allFiles { id } }")["error"]


def test_oversized_query_result_is_refused(monkeypatch):
    monkeypatch.setattr(agent, "query_graphql",
                        lambda q: {"data": {"allFiles": [{"id": "x" * 100}] * 500}})
    result = agent.run_tool("query_graphql", json.dumps({"query": "{ allFiles { id } }"}))
    assert "too large" in result["error"]


def test_rate_limit_is_retried(monkeypatch):
    import groq, httpx
    calls = []

    class FakeCompletions:
        def create(self, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                response = httpx.Response(429, headers={"retry-after": "0"},
                                          request=httpx.Request("POST", "http://x"))
                raise groq.RateLimitError("rate limited", response=response, body=None)
            return "ok"

    class FakeClient:
        chat = type("Chat", (), {"completions": FakeCompletions()})()

    monkeypatch.setattr(agent.time, "sleep", lambda s: None)
    assert agent.call_model(FakeClient(), []) == "ok"
    assert len(calls) == 2
    assert calls[0]["max_tokens"] == agent.MAX_OUTPUT_TOKENS
