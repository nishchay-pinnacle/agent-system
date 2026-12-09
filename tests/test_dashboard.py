"""Dashboard snapshots, incremental activity, and safe read-only artifact access."""

import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from test_runtime import execute, setup_run

from research_agent.dashboard import events, handler, state
from research_agent.events import Activity
from research_agent.storage import save_json


def test_state_events_and_legacy_fields(tmp_path: Path) -> None:
    directory, run, model, pages = setup_run(tmp_path)
    execute(directory, run, model, pages)
    first = events(directory, 0)
    assert first["events"] and first["offset"] > 0
    Activity(directory).event(
        "Test", "New", {"nested": {"api_key": "sensitive", "text": "safe"}}
    )
    update = events(directory, first["offset"])
    assert len(update["events"]) == 1
    assert "sensitive" not in json.dumps(update)
    assert "[redacted]" in json.dumps(update)
    assert events(directory, update["offset"])["events"] == []
    snapshot = state(directory)
    assert snapshot["questions"] is None
    assert snapshot["sources"][0]["content"]
    assert snapshot["context"]["request_bytes"] > 0
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    save_json(legacy, "run.json", {"version": 1, "settings": {"input_allowance": 1000}})
    old = state(legacy)
    assert (
        old["questions"] is None and old["context"] is None and old["firecrawl"] is None
    )
    assert old["calls"] == []


def test_http_allowlist_and_rebinding(tmp_path: Path) -> None:
    directory, _, _, _ = setup_run(tmp_path)
    save_json(directory, "run.json", {"version": 1})
    with ThreadingHTTPServer(
        ("127.0.0.1", 0), handler(tmp_path, directory.name)
    ) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = HTTPConnection("127.0.0.1", server.server_port)
            for path, expected in [
                ("/", 200),
                ("/api/state?run=orientation_test", 200),
                ("/api/state?run=../outside", 400),
                ("/run.json", 404),
                ("/static/chat.js", 404),
                ("/package.json", 404),
                ("/../storage.py", 404),
                ("/api/state?run=.env", 400),
            ]:
                connection.request("GET", path)
                response = connection.getresponse()
                assert response.status == expected
                response.read()
            connection.request("GET", "/")
            response = connection.getresponse()
            assert b'<script type="module" src="/dashboard.js">' in response.read()
            for module in ("dashboard", "chat", "knowledge", "navigation"):
                connection.request("GET", f"/{module}.js")
                response = connection.getresponse()
                assert response.status == 200
                assert response.getheader("Content-Type") == "text/javascript"
                assert b"export function" in response.read()
            connection.request("GET", "/api/runs", headers={"Host": "attacker.test"})
            response = connection.getresponse()
            assert response.status == 403
            response.read()
            connection.request("POST", "/api/state")
            response = connection.getresponse()
            assert response.status == 501
            response.read()
            connection.close()
        finally:
            server.shutdown()
            thread.join()
    (directory / "profile.md").symlink_to(tmp_path / "private.txt")
    with pytest.raises(ValueError, match="no symlinks"):
        state(directory)


def test_markdown_profile_renders_structure_without_executable_html(
    tmp_path: Path,
) -> None:
    from bs4 import BeautifulSoup

    from research_agent.dashboard import render_profile

    content = """# Profile

**Strong** and *emphasis* [S1].

- First
- Second

| Feature | Evidence |
| --- | --- |
| Export | [S2] |

[Vendor](https://example.com/) [Bad](javascript:alert(1))
<script>alert('x')</script><img src=x onerror=alert(1)>

![Remote image](https://example.com/tracker)
"""
    rendered = render_profile(content)
    soup = BeautifulSoup(rendered, "html.parser")
    assert soup.find("h1").text == "Profile"
    assert soup.find("strong").text == "Strong" and soup.find("em").text == "emphasis"
    assert len(soup.find_all("li")) == 2
    assert soup.find("table") and soup.find("td").text == "Export"
    assert soup.find("a")["href"] == "https://example.com/"
    assert "[S1]" in soup.text and "[S2]" in soup.text
    assert not soup.find_all(["script", "img"])
    assert all(
        not str(a.get("href", "")).startswith("javascript:") for a in soup.find_all("a")
    )
    directory, _, _, _ = setup_run(tmp_path)
    save_json(directory, "run.json", {"version": 2})
    (directory / "profile.md").write_text(content)
    assert state(directory)["profile_html"] == rendered


def test_continuation_endpoint_checks_origin_request_and_allowances(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from research_agent.models import ContinuationRequest
    from research_agent.storage import read_json, save_run
    from research_agent.workspace import Workspace

    approvals = []
    monkeypatch.setattr(
        Workspace, "approved", lambda self, run_id: approvals.append(run_id)
    )
    directory, run, _, _ = setup_run(tmp_path)
    run.continuation = ContinuationRequest(
        request_id="request-1",
        reason="Need evidence",
        unresolved_questions=["Q1"],
        next_steps="Read saved sources",
        additional_calls=2,
        additional_pages=0,
    )
    save_run(directory, run)
    with ThreadingHTTPServer(
        ("127.0.0.1", 0), handler(tmp_path, directory.name)
    ) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = HTTPConnection("127.0.0.1", server.server_port)
            origin = f"http://127.0.0.1:{server.server_port}"
            decision = {
                "request_id": "request-1",
                "approve": True,
                "additional_calls": 2,
                "additional_pages": 0,
            }
            for change, request_origin, expected in [
                ({}, "http://attacker.test", 403),
                ({"request_id": "stale"}, origin, 400),
                ({"additional_calls": -1}, origin, 400),
                ({"additional_calls": 1000}, origin, 400),
                ({"additional_pages": 10000}, origin, 400),
                ({"additional_pages": 1}, origin, 204),
                ({}, origin, 204),
                ({}, origin, 204),
            ]:
                conn.request(
                    "POST",
                    "/api/continuation",
                    json.dumps({**decision, **change}),
                    {"Content-Type": "application/json", "Origin": request_origin},
                )
                response = conn.getresponse()
                assert response.status == expected
                response.read()
            assert read_json(directory, "continuation-decision.json") == decision
            assert approvals == [run.run_id] * 3
            # Dashboard only records the decision; the runner owns allowances.
            assert (
                read_json(directory, "run.json")["settings"]["max_model_calls"]
                == run.settings.max_model_calls
            )
            conn.close()
        finally:
            server.shutdown()
            thread.join()


def test_campaign_metadata_keeps_individual_and_legacy_runs(tmp_path: Path) -> None:
    from research_agent.dashboard import run_metadata

    for name, product in (
        ("orientation_one", "Product A"),
        ("orientation_two", "Product B"),
    ):
        directory = tmp_path / name
        directory.mkdir()
        save_json(
            directory,
            "run.json",
            {
                "version": 3,
                "status": "complete",
                "inputs": {"company": "Same company", "product": product},
            },
        )
        (directory / "events.jsonl").write_text('{"time":"2026-01-02T03:04:05Z"}\n')
    legacy = tmp_path / "orientation_old"
    legacy.mkdir()
    save_json(legacy, "run.json", {"version": 1})
    broken = tmp_path / "orientation_broken"
    broken.mkdir()
    (broken / "run.json").write_text("incomplete")
    metadata = run_metadata(tmp_path)
    assert len(metadata) == 4
    current = [row for row in metadata if row["company"] == "Same company"]
    assert {row["id"] for row in current} == {"orientation_one", "orientation_two"}
    assert {row["product"] for row in current} == {"Product A", "Product B"}
    assert current[0]["created"] == current[1]["created"] == 1767323045.0
    assert any(row["id"] == legacy.name for row in metadata)
    assert any(row["id"] == broken.name for row in metadata)


def test_assistant_markdown_is_sanitized_without_changing_saved_events(
    tmp_path: Path,
) -> None:
    from bs4 import BeautifulSoup

    Activity(tmp_path).event(
        "Assistant",
        "**Evidence** [S1] <script>alert(1)</script>\n\n[Bad](javascript:alert(1)) ![Tracking](https://example.com/tracker)",
    )
    saved = (tmp_path / "events.jsonl").read_bytes()
    record = events(tmp_path, 0)["events"][0]
    soup = BeautifulSoup(record["html"], "html.parser")
    assert soup.find("strong").text == "Evidence"
    assert "[S1]" in soup.get_text()
    assert not soup.find("script") and not soup.find("img") and not soup.find("a")
    assert (tmp_path / "events.jsonl").read_bytes() == saved
