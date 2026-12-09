"""Send/Stop contract with actual worker threads, inboxes and checkpoint recovery."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_runtime import setup_run

from research_agent import workspace
from research_agent.agent import run_agent
from research_agent.conversation import Message, messages, submit
from research_agent.dashboard import events, state
from research_agent.models import ContinuationRequest, Run
from research_agent.storage import read_json, save_json, save_run, write_text
from research_agent.tools import ResearchTools


def answer(text="Here is what we know; no further research is needed for this answer."):
    return {
        "status": "completed",
        "output": [
            {
                "type": "message",
                "id": "answer",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        ],
    }


def call(name, arguments, identifier="call"):
    return {
        "status": "completed",
        "output": [
            {
                "type": "function_call",
                "name": name,
                "arguments": json.dumps(arguments),
                "call_id": identifier,
            }
        ],
    }


class Script:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []

    def generate(self, request):
        self.requests.append(request)
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response


def fake_workspace(monkeypatch, root, model, pages):
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fake")
    monkeypatch.setattr(workspace, "OpenAIModel", lambda *args: model)
    monkeypatch.setattr(workspace, "FirecrawlPages", lambda *args: pages)
    return workspace.Workspace(root)


def join_workers(manager, run_id):
    # Workers may hand ownership to a successor while exiting. Bound every wait.
    for _ in range(5):
        with manager.lock:
            worker = manager.workers.get(run_id)
        if worker is None:
            return
        worker.join(5)
        assert not worker.is_alive(), "Worker failed to retire"
    pytest.fail("Unexpected worker restart loop")


@pytest.mark.parametrize(
    "status", ["idle", "stopped", "complete", "incomplete", "waiting"]
)
def test_send_starts_once_and_duplicate_receipt_does_not_restart(
    tmp_path, monkeypatch, status
):
    directory, run, _, pages = setup_run(tmp_path)
    run.status = status
    save_run(directory, run)
    if status == "stopped":
        write_text(directory, "conversation/stop", "")
    model = Script(answer())
    manager = fake_workspace(monkeypatch, tmp_path, model, pages)
    message = Message(id="one", text="Explain; do not research")
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(lambda _: manager.receive(run.run_id, message), range(8)))
    join_workers(manager, run.run_id)
    assert len(model.requests) == 1
    assert messages(directory)[0]["request"] == 1
    assert read_json(directory, "run.json")["status"] == "idle"
    assert state(directory)["research_complete"] is False
    assert not pages.scraped
    manager.receive(run.run_id, message)
    assert not manager.active(run.run_id) and len(model.requests) == 1
    assert not workspace.Workspace(tmp_path).active(run.run_id)


def test_text_turns_resume_full_history_and_frozen_instructions(tmp_path):
    directory, run, _, pages = setup_run(tmp_path)
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    model = Script(answer("First answer"), answer("Second answer"))
    frozen = (directory / "system.md").read_bytes()
    submit(directory, Message(id="one", text="First question"))
    run_agent(directory, run, model, tools)
    assert run.status == "idle" and not tools.artifacts.complete()
    submit(directory, Message(id="two", text="Second question"))
    reopened = Run.model_validate(read_json(directory, "run.json"))
    run_agent(directory, reopened, model, tools)
    assert reopened.status == "idle" and reopened.interaction == 1
    assert str(model.requests[1]).count("First question") == 1
    assert "First answer" in str(model.requests[1]) and "Second question" in str(
        model.requests[1]
    )
    assert (directory / "system.md").read_bytes() == frozen
    # A CLI resume without new input doesn't replay an ended conversational turn.
    run_agent(directory, reopened, Script(), tools)


def test_finish_summary_and_revision_completion_survive_chat(tmp_path):
    directory, run, _, pages = setup_run(tmp_path)
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    tools.artifacts.write_document("profile.md", "# Product\nEvidence is limited.")
    model = Script(
        call(
            "finish_research",
            {
                "profile": "profile.md",
                "reason": "Enough context to conduct the interview.",
                "unresolved_gaps": ["Buyer and pricing remain unknown"],
            },
        ),
        answer(),
        call(
            "write_document",
            {"path": "profile.md", "content": "# Revised understanding"},
        ),
        answer(),
    )
    run_agent(directory, run, model, tools)
    completion = (directory / "research/completion.json").read_bytes()
    assistant = [
        e["name"] for e in events(directory, 0)["events"] if e["kind"] == "Assistant"
    ]
    assert len(model.requests) == 1
    assert "Enough context" in assistant[-1] and "Buyer and pricing" in assistant[-1]
    submit(directory, Message(id="question", text="Explain this without researching"))
    run_agent(directory, run, model, tools)
    assert state(directory)["research_complete"] is True
    assert (directory / "research/completion.json").read_bytes() == completion
    submit(directory, Message(id="edit", text="Revise your understanding"))
    run_agent(directory, run, model, tools)
    assert run.status == "idle" and state(directory)["research_complete"] is False
    assert (directory / "research/completion.json").read_bytes() == completion
    assert len(list((directory / "versions/profile.md").iterdir())) == 1


@pytest.mark.parametrize("after_stop", [False, True])
def test_stop_wins_queued_messages_but_new_send_wakes_after_retirement(
    tmp_path, monkeypatch, after_stop
):
    directory, run, _, pages = setup_run(tmp_path)
    save_run(directory, run)
    entered, release = threading.Event(), threading.Event()
    active_calls = 0
    max_active = 0

    class Blocking(Script):
        def generate(self, request):
            nonlocal active_calls, max_active
            active_calls += 1
            max_active = max(max_active, active_calls)
            try:
                if not self.requests:
                    entered.set()
                    assert release.wait(5)
                return super().generate(request)
            finally:
                active_calls -= 1

    model = Blocking(call("read_page", {"url": run.inputs.company_url}), answer())
    manager = fake_workspace(monkeypatch, tmp_path, model, pages)
    manager.receive(run.run_id, Message(id="start", text="Research"))
    assert entered.wait(5)
    manager.receive(run.run_id, Message(id="queued", text="Earlier queued direction"))
    manager.stop(run.run_id)
    if after_stop:
        manager.receive(
            run.run_id, Message(id="new", text="Explain; don't continue researching")
        )
    release.set()
    join_workers(manager, run.run_id)
    assert max_active == 1 and not pages.scraped, "Pre-Stop tool must not run"
    assert len(model.requests) == (2 if after_stop else 1)
    if after_stop:
        request = str(model.requests[1])
        assert (
            "Earlier queued direction" in request
            and "don't continue researching" in request
        )
        assert "interrupted" in request
        assert read_json(directory, "run.json")["status"] == "idle"
    else:
        assert read_json(directory, "run.json")["status"] == "stopped"
        assert messages(directory)[1]["request"] is None
        manager.receive(
            run.run_id, Message(id="queued", text="Earlier queued direction")
        )
        assert not manager.active(run.run_id)
        fresh = fake_workspace(monkeypatch, tmp_path, model, pages)
        assert not fresh.active(run.run_id) and len(model.requests) == 1
        fresh.receive(run.run_id, Message(id="new", text="Explain saved work"))
        join_workers(fresh, run.run_id)
        assert len(model.requests) == 2 and not pages.scraped


@pytest.mark.parametrize("ending", ["text", "wait", "finish", "failure"])
def test_new_message_at_worker_retirement_is_delivered_once(
    tmp_path, monkeypatch, ending
):
    directory, run, _, pages = setup_run(tmp_path)
    save_run(directory, run)
    write_text(directory, "profile.md", "# Provisional understanding")
    response = {
        "text": answer(),
        "wait": call("wait_for_operator", {"question": "Which region?"}),
        "finish": call(
            "finish_research",
            {
                "profile": "profile.md",
                "reason": "Ready for interview",
                "unresolved_gaps": [],
            },
        ),
        "failure": RuntimeError("Simulated outage"),
    }[ending]
    model = Script(response, answer())
    manager = fake_workspace(monkeypatch, tmp_path, model, pages)
    retiring, release = threading.Event(), threading.Event()
    original = workspace.Activity.event

    def pause(self, kind, name, details=None):
        original(self, kind, name, details)
        if not retiring.is_set() and (
            kind == "Error" or kind == "Execution" and name != "Started"
        ):
            retiring.set()
            assert release.wait(5)

    monkeypatch.setattr(workspace.Activity, "event", pause)
    manager.receive(run.run_id, Message(id="start", text="Begin"))
    assert retiring.wait(5)
    message = Message(id="next", text="A new direction at retirement")
    manager.receive(run.run_id, message)
    manager.receive(run.run_id, message)
    release.set()
    join_workers(manager, run.run_id)
    assert len(model.requests) == 2
    assert str(model.requests[1]).count(message.text) == 1
    assert "Begin" in str(model.requests[1])
    assert messages(directory)[1]["request"] == 2
    assert not pages.scraped


def test_send_cannot_approve_budget_and_explicit_approval_wakes(tmp_path, monkeypatch):
    directory, run, _, pages = setup_run(tmp_path, max_model_calls=1)
    save_run(directory, run)
    model = Script(answer(), answer())
    manager = fake_workspace(monkeypatch, tmp_path, model, pages)
    manager.receive(run.run_id, Message(id="first", text="Explain"))
    join_workers(manager, run.run_id)
    manager.receive(run.run_id, Message(id="second", text="Keep going"))
    join_workers(manager, run.run_id)
    saved = Run.model_validate(read_json(directory, "run.json"))
    assert saved.continuation.status == "pending" and saved.model_calls == 1
    assert len(model.requests) == 1
    assert messages(directory)[1]["request"] is None
    save_json(
        directory,
        "continuation-decision.json",
        {
            "request_id": saved.continuation.request_id,
            "approve": True,
            "additional_calls": 2,
            "additional_pages": 0,
        },
    )
    manager.approved(run.run_id)
    join_workers(manager, run.run_id)
    assert len(model.requests) == 2
    assert read_json(directory, "run.json")["settings"]["max_model_calls"] == 3


def test_pending_model_allowance_cannot_be_bypassed_by_new_session(
    tmp_path, monkeypatch
):
    directory, run, _, pages = setup_run(tmp_path)
    run.continuation = ContinuationRequest(
        request_id="ask",
        reason="Need more pages",
        unresolved_questions=[],
        next_steps="Read docs",
        additional_calls=2,
        additional_pages=1,
    )
    save_run(directory, run)
    model = Script(answer())
    manager = fake_workspace(monkeypatch, tmp_path, model, pages)
    paused = threading.Event()
    original = workspace.Activity.event

    def observe(self, kind, name, details=None):
        original(self, kind, name, details)
        if kind == "Paused":
            paused.set()

    monkeypatch.setattr(workspace.Activity, "event", observe)
    manager.receive(run.run_id, Message(id="new", text="Please just answer"))
    assert paused.wait(5)
    manager.stop(run.run_id)
    join_workers(manager, run.run_id)
    saved = Run.model_validate(read_json(directory, "run.json"))
    assert not model.requests and saved.settings.max_model_calls == 30
    assert saved.continuation.status == "pending"


def test_more_than_one_tool_and_empty_response_are_rejected(tmp_path):
    directory, run, _, pages = setup_run(tmp_path)
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    output = call("read_page", {"url": run.inputs.company_url})
    output["output"] *= 2
    with pytest.raises(ValueError, match="at most one"):
        run_agent(directory, run, Script(output), tools)
    with pytest.raises(ValueError, match="assistant text"):
        run_agent(directory, run, Script({"status": "completed", "output": []}), tools)
    assert not pages.scraped


@pytest.mark.parametrize("new_after_stop", [False, True])
def test_stop_at_retirement_clears_earlier_wake(tmp_path, monkeypatch, new_after_stop):
    directory, run, _, pages = setup_run(tmp_path)
    save_run(directory, run)
    model = Script(answer(), answer())
    manager = fake_workspace(monkeypatch, tmp_path, model, pages)
    retiring, release = threading.Event(), threading.Event()
    original = workspace.Activity.event

    def pause(self, kind, name, details=None):
        original(self, kind, name, details)
        if kind == "Execution" and name == "idle" and not retiring.is_set():
            retiring.set()
            assert release.wait(5)

    monkeypatch.setattr(workspace.Activity, "event", pause)
    manager.receive(run.run_id, Message(id="start", text="Explain"))
    assert retiring.wait(5)
    manager.receive(run.run_id, Message(id="queued", text="Continue researching"))
    manager.stop(run.run_id)
    if new_after_stop:
        manager.receive(run.run_id, Message(id="new", text="Only answer my question"))
    release.set()
    join_workers(manager, run.run_id)
    assert len(model.requests) == (2 if new_after_stop else 1)
    assert not pages.scraped
    if not new_after_stop:
        assert messages(directory)[1]["request"] is None
        assert (directory / "conversation/stop").exists()


def test_allowance_approval_during_retirement_without_pending_message(
    tmp_path, monkeypatch
):
    directory, run, _, pages = setup_run(tmp_path, max_model_calls=1)
    save_run(directory, run)
    model = Script(call("list_documents", {}), answer())
    manager = fake_workspace(monkeypatch, tmp_path, model, pages)
    retiring, release = threading.Event(), threading.Event()
    original = workspace.Activity.event

    def pause(self, kind, name, details=None):
        original(self, kind, name, details)
        if kind == "Error" and not retiring.is_set():
            retiring.set()
            assert release.wait(5)

    monkeypatch.setattr(workspace.Activity, "event", pause)
    manager.receive(run.run_id, Message(id="start", text="Research"))
    assert retiring.wait(5)
    assert all(message["request"] is not None for message in messages(directory))
    saved = Run.model_validate(read_json(directory, "run.json"))
    save_json(
        directory,
        "continuation-decision.json",
        {
            "request_id": saved.continuation.request_id,
            "approve": True,
            "additional_calls": 2,
            "additional_pages": 0,
        },
    )
    manager.approved(run.run_id)
    release.set()
    join_workers(manager, run.run_id)
    assert len(model.requests) == 2
    assert read_json(directory, "run.json")["status"] == "idle"


def test_new_send_after_stop_can_continue_research_without_replaying_old_action(
    tmp_path, monkeypatch
):
    directory, run, _, pages = setup_run(tmp_path)
    save_run(directory, run)

    class StopModel(Script):
        def generate(self, request):
            write_text(directory, "conversation/stop", "")
            return super().generate(request)

    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    run_agent(
        directory,
        run,
        StopModel(call("read_page", {"url": run.inputs.company_url})),
        tools,
    )
    assert run.status == "stopped"
    model = Script(
        call("read_page", {"url": run.inputs.product_url}, "new-read"),
        call(
            "write_document",
            {"path": "profile.md", "content": "# Product findings [S1]"},
            "write",
        ),
        call(
            "finish_research",
            {
                "profile": "profile.md",
                "reason": "Ready to interview",
                "unresolved_gaps": ["Pricing"],
            },
            "finish",
        ),
    )
    manager = fake_workspace(monkeypatch, tmp_path, model, pages)
    manager.receive(
        run.run_id, Message(id="continue", text="Continue researching the product page")
    )
    join_workers(manager, run.run_id)
    assert pages.scraped == [run.inputs.product_url]
    assert "Continue researching" in str(model.requests[0])
    assert "interrupted" in str(model.requests[0])
    assert state(directory)["research_complete"] is True
    assert read_json(directory, "run.json")["model_calls"] == 4
