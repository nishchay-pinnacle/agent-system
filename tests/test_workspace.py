"""Real inbox/checkpoints with fake providers, no paid research."""

from pathlib import Path

import pytest
from test_research import ResearchModel, enter, prepared_run
from test_runtime import FakeModel, execute, setup_run

from research_agent.agent import run_agent
from research_agent.conversation import Message, messages, submit
from research_agent.dashboard import artifact_names, state
from research_agent.models import Run
from research_agent.storage import read_json, save_run, write_text
from research_agent.tools import ResearchTools


def test_message_during_call_is_ordered_and_replayed_after_failure(
    tmp_path: Path,
) -> None:
    directory, run, _, pages = setup_run(tmp_path)

    class Interrupted(FakeModel):
        def generate(self, request):
            response = super().generate(request)
            if len(self.requests) == 1:
                submit(directory, Message(id="one", text="First direction"))
                submit(directory, Message(id="two", text="Second direction"))
                assert "First direction" not in str(request)
            if len(self.requests) == 2:
                assert str(request).index("First direction") < str(request).index(
                    "Second direction"
                )
                raise RuntimeError("Interrupted provider")
            return response

    with pytest.raises(RuntimeError):
        execute(directory, run, Interrupted(run.inputs), pages)
    submit(directory, Message(id="one", text="First direction"))
    assert len(messages(directory)) == 2
    reopened = Run.model_validate(read_json(directory, "run.json"))
    model = FakeModel(run.inputs)
    execute(directory, reopened, model, pages)
    assert str(model.requests[0]).count("First direction") == 1
    assert str(model.requests[-1]).count("Second direction") == 1
    assert all(m["request"] == 2 for m in messages(directory))
    with pytest.raises(ValueError, match="different text"):
        submit(directory, Message(id="one", text="Changed"))


def test_progress_wait_and_fresh_resume(tmp_path: Path) -> None:
    directory, run, _, pages = setup_run(tmp_path)

    class Talking(FakeModel):
        def generate(self, request):
            if not self.requests:
                self.requests.append(request)
                return {
                    "status": "completed",
                    "output": [
                        {
                            "type": "function_call",
                            "name": "list_documents",
                            "arguments": "{}",
                            "call_id": "progress",
                        },
                        {
                            "type": "message",
                            "id": "msg_fake",
                            "status": "completed",
                            "role": "assistant",
                            "content": [
                                {
                                    "type": "output_text",
                                    "annotations": [],
                                    "text": "Investigating",
                                }
                            ],
                        },
                    ],
                }
            if len(self.requests) == 1:
                self.requests.append(request)
                return {
                    "status": "completed",
                    "output": [
                        {
                            "type": "function_call",
                            "name": "wait_for_operator",
                            "arguments": '{"question":"Which region?"}',
                            "call_id": "ask",
                        }
                    ],
                }
            pytest.fail("Must wait")

    execute(directory, run, Talking(run.inputs), pages)
    assert run.status == "waiting" and not pages.scraped
    submit(directory, Message(id="answer", text="Europe"))
    reopened = Run.model_validate(read_json(directory, "run.json"))
    model = ResearchModel([("wait_for_operator", {"question": "Thanks"})])
    run_agent(
        directory,
        reopened,
        model,
        ResearchTools(directory, reopened.inputs, reopened.settings, pages),
    )
    assert "Europe" in str(model.requests[0])
    assert "Investigating" in str(model.requests[0])
    assert reopened.interaction == 1 and reopened.status == "waiting"


def test_completed_followup_answer_then_research_preserves_outputs(
    tmp_path: Path,
) -> None:
    directory, run, pages = prepared_run(tmp_path)
    tools = enter(directory, run, pages)
    run_agent(
        directory, run, ResearchModel([("finish_research", {"reason": "Done"})]), tools
    )
    old = (directory / "profile.md").read_bytes()
    completion = (directory / "research/completion.json").read_bytes()
    submit(directory, Message(id="question", text="Explain what you found"))

    class Answer:
        def generate(self, request):
            assert "Explain what you found" in str(request)
            return {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "id": "msg_fake",
                        "status": "completed",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "annotations": [],
                                "text": "The evidence is in [S1].",
                            }
                        ],
                    },
                    {
                        "type": "function_call",
                        "name": "wait_for_operator",
                        "arguments": '{"question":"Anything else?"}',
                        "call_id": "answer-wait",
                    },
                ],
            }

    run_agent(directory, run, Answer(), tools)
    assert run.status == "waiting" and run.interaction == 1
    assert (directory / "research/completion.json").read_bytes() == completion
    assert (directory / "profile.md").read_bytes() == old
    submit(directory, Message(id="followup", text="Update the profile"))
    # Continue the same history; ResearchModel numbers steps from earlier research calls.
    model = ResearchModel(
        [
            ("finish_research", {"reason": "Done"}),
            ("write_document", {"content": "# Updated [S1]"}),
            (
                "finish_research",
                {"reason": "Follow-up done"},
            ),
        ]
    )
    run_agent(directory, run, model, tools)
    assert run.status == "complete"
    versions = [
        name
        for name in artifact_names(directory)
        if name.startswith("versions/profile.md/")
    ]
    assert any((directory / name).read_bytes() == old for name in versions)
    assert "content" not in state(directory, bodies=False)["sources"][0]
    assert any(
        path.read_bytes() == completion
        for path in (directory / "versions/research_completion.json").iterdir()
    )
    assert read_json(directory, "research/completion.json")["interaction"] == 2


def test_stop_after_inflight_call_and_resume(tmp_path: Path) -> None:
    directory, run, _, pages = setup_run(tmp_path)

    class Stop(FakeModel):
        def generate(self, request):
            write_text(directory, "conversation/stop", "")
            return super().generate(request)

    execute(directory, run, Stop(run.inputs), pages)
    assert run.status == "stopped" and not pages.scraped
    assert run.model_calls == 1
    (directory / "conversation/stop").unlink()
    reopened = Run.model_validate(read_json(directory, "run.json"))
    execute(directory, reopened, FakeModel(run.inputs), pages)
    assert reopened.status == "complete" and reopened.model_calls == 5
    save_run(directory, reopened)


def test_worker_exclusion_stop_and_restart_do_not_start_paid_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    from research_agent import workspace

    directory, run, _, pages = setup_run(tmp_path)
    save_run(directory, run)
    entered, release = threading.Event(), threading.Event()

    class Blocking(FakeModel):
        def generate(self, request):
            entered.set()
            assert release.wait(5)
            return super().generate(request)

    model = Blocking(run.inputs)
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fake")
    monkeypatch.setattr(workspace, "OpenAIModel", lambda *args: model)
    monkeypatch.setattr(workspace, "FirecrawlPages", lambda *args: pages)
    manager = workspace.Workspace(tmp_path)
    manager.resume(run.run_id)
    assert entered.wait(5)
    try:
        with pytest.raises(ValueError, match="already executing"):
            manager.resume(run.run_id)
        manager.stop(run.run_id)
    finally:
        worker = manager.workers[run.run_id]
        release.set()
        worker.join(5)
    assert not manager.active(run.run_id)
    assert read_json(directory, "run.json")["status"] == "stopped"
    fresh = workspace.Workspace(tmp_path)
    assert not fresh.active(run.run_id) and len(model.requests) == 1
    assert not pages.scraped


def test_http_messages_documents_and_local_access_without_binding(
    tmp_path: Path,
) -> None:
    import io
    import json
    from http.server import ThreadingHTTPServer

    from research_agent.dashboard import handler

    directory, run, model, pages = setup_run(tmp_path)
    execute(directory, run, model, pages)
    old_profile = (directory / "profile.md").read_text()
    write_text(directory, "profile.md", "# Updated profile [S1]")
    prior_profile = next(
        name
        for name in artifact_names(directory)
        if name.startswith("versions/profile.md/")
    )
    from urllib.parse import quote

    from research_agent.storage import version_directory

    nested = "artifacts/customer/interview.md"
    write_text(directory, nested, "# Earlier interview [S1]")
    write_text(directory, nested, "# Current interview [S1]")
    prior_nested = next(
        name
        for name in artifact_names(directory)
        if name.startswith(version_directory(nested) + "/")
    )
    handler_type = handler(tmp_path, run.run_id)

    class Connection:
        def __init__(self, request: bytes) -> None:
            self.input = io.BytesIO(request)
            self.output = bytearray()

        def makefile(self, *args):
            return self.input

        def sendall(self, content):
            self.output.extend(content)

    with ThreadingHTTPServer(
        ("127.0.0.1", 8765), handler_type, bind_and_activate=False
    ) as server:
        server.server_port = 8765

        def request(path, body=None, origin="http://127.0.0.1:8765"):
            encoded = json.dumps(body).encode() if body is not None else b""
            method = "POST" if body is not None else "GET"
            header = f"{method} {path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\nOrigin: {origin}\r\nContent-Type: application/json\r\nContent-Length: {len(encoded)}\r\n\r\n"
            connection = Connection(header.encode() + encoded)
            handler_type(connection, ("127.0.0.1", 1), server)
            return bytes(connection.output)

        assert b"204 No Content" in request(
            "/api/message", {"id": "one", "text": "Hello"}
        )
        assert b"204 No Content" in request(
            "/api/message", {"id": "one", "text": "Hello"}
        )
        assert len(messages(directory)) == 1
        assert b"403 Forbidden" in request(
            "/api/message", {"id": "two", "text": "No"}, "http://attacker.test"
        )
        assert b"HTTP/1.0 400 " in request(
            "/api/document?name=debug/call-0001.request.json"
        )
        result = request("/api/state").split(b"\r\n\r\n", 1)[1]
        snapshot = json.loads(result)
        assert snapshot["messages"][0]["request"] is None
        assert snapshot["execution_compatible"] is True
        assert nested in snapshot["artifacts"] and prior_nested in snapshot["artifacts"]
        nested_body = json.loads(
            request("/api/document?name=" + quote(prior_nested, safe="")).split(
                b"\r\n\r\n", 1
            )[1]
        )
        assert nested_body["content"] == "# Earlier interview [S1]"
        assert "<h1>Earlier interview [S1]</h1>" in nested_body["html"]
        assert "content" not in snapshot["sources"][0]
        previous = json.loads(
            request("/api/document?name=" + prior_profile).split(b"\r\n\r\n", 1)[1]
        )
        assert previous["content"] == old_profile
        assert "<h1>" in previous["html"] and "[S1]" in previous["html"]
        assert b"200 OK" in request("/dashboard.js")
        assert b"200 OK" in request("/dashboard.css")
        source = snapshot["sources"][0]["reference"]
        assert b"200 OK" in request("/api/document?name=" + source)
        (directory / source).write_text("Corrupt")
        assert b"HTTP/1.0 400 " in request("/api/document?name=" + source)


@pytest.mark.parametrize("after_work", [False, True])
@pytest.mark.parametrize("boundary", ["return", "retirement"])
def test_reply_at_waiting_exit_reaches_next_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after_work: bool, boundary: str
) -> None:
    """Exercise real checkpoints on both sides of the worker's final inbox check."""
    import threading

    from research_agent import workspace

    directory, run, _, pages = setup_run(tmp_path)
    save_run(directory, run)
    waiting, release, delivered, finished = (threading.Event() for _ in range(4))
    baseline_calls = 3 if after_work else 0

    class Talking(FakeModel):
        def generate(self, request):
            if len(self.requests) < baseline_calls:
                return super().generate(request)
            self.requests.append(request)
            if len(self.requests) == baseline_calls + 2:
                assert str(request).count("Europe please") == 1
                delivered.set()
            assert len(self.requests) <= baseline_calls + 2
            return {
                "status": "completed",
                "output": [
                    {
                        "type": "function_call",
                        "name": "wait_for_operator",
                        "arguments": '{"question":"Which region?"}',
                        "call_id": f"wait-{len(self.requests)}",
                    }
                ],
            }

    model = Talking(run.inputs)
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fake")
    monkeypatch.setattr(workspace, "OpenAIModel", lambda *args: model)
    monkeypatch.setattr(workspace, "FirecrawlPages", lambda *args: pages)
    original_run, original_event = workspace.run_agent, workspace.Activity.event

    def pause_once():
        if not waiting.is_set():
            waiting.set()
            assert release.wait(5)

    def wrapped_run(*args, **kwargs):
        original_run(*args, **kwargs)
        if boundary == "return" and args[1].status == "waiting":
            pause_once()

    def wrapped_event(self, kind, name, details=None):
        original_event(self, kind, name, details)
        if kind == "Execution" and name == "waiting":
            if boundary == "retirement":
                pause_once()
            if delivered.is_set():
                finished.set()

    monkeypatch.setattr(workspace, "run_agent", wrapped_run)
    monkeypatch.setattr(workspace.Activity, "event", wrapped_event)
    manager = workspace.Workspace(tmp_path)
    manager.resume(run.run_id)
    assert waiting.wait(5)
    assert manager.active(run.run_id)
    first_worker = manager.workers[run.run_id]
    try:
        manager.receive(run.run_id, Message(id="reply", text="Europe please"))
        manager.receive(run.run_id, Message(id="reply", text="Europe please"))
    finally:
        release.set()
    assert delivered.wait(5), "Reply stranded during worker exit"
    assert finished.wait(5)
    first_worker.join(5)
    with manager.lock:
        successor = manager.workers.get(run.run_id)
    if successor:
        successor.join(5)
    assert not manager.active(run.run_id)
    assert len(messages(directory)) == 1
    assert messages(directory)[0]["request"] == baseline_calls + 2
    assert len(model.requests) == baseline_calls + 2
    assert read_json(directory, "run.json")["stage"] == "product_research"


@pytest.mark.parametrize("status", ["stopped", "complete", "incomplete"])
def test_message_preserves_manual_resume(tmp_path: Path, status: str) -> None:
    from research_agent.workspace import Workspace

    directory, run, _, _ = setup_run(tmp_path)
    run.status = status
    save_run(directory, run)
    manager = Workspace(tmp_path)
    manager.receive(run.run_id, Message(id="later", text="Follow up later"))
    assert messages(directory)[0]["request"] is None
    assert not manager.workers
    assert read_json(directory, "run.json")["status"] == status
