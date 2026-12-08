"""Real inbox/checkpoints with fake providers, no paid research."""

from pathlib import Path

import pytest
from test_orientation import FakeModel, execute, setup_run
from test_research import ResearchModel, enter, oriented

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
                        }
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
    directory, run, pages = oriented(tmp_path)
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
            (
                "finish_research",
                {"reason": "Follow-up done", "profile": "# Updated [S1]"},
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
        release.set()
        manager.workers[run.run_id].join(5)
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
        assert "content" not in snapshot["sources"][0]
        assert b"200 OK" in request("/dashboard.js")
        assert b"200 OK" in request("/dashboard.css")
        source = snapshot["sources"][0]["reference"]
        assert b"200 OK" in request("/api/document?name=" + source)
        (directory / source).write_text("Corrupt")
        assert b"HTTP/1.0 400 " in request("/api/document?name=" + source)
