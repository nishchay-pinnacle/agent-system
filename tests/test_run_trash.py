"""Recoverable removal preserves whole runs and respects writer ownership."""

import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

import pytest
from test_execution import Script, answer, fake_workspace, join_workers
from test_runtime import execute, setup_run

from research_agent.agent import run_agent
from research_agent.conversation import Message, submit
from research_agent.dashboard import handler, state
from research_agent.models import Run
from research_agent.storage import (
    read_json,
    run_lock,
    save_json,
    save_run,
    trash_directory,
)
from research_agent.tools import ResearchTools
from research_agent.workspace import Workspace


def fixture_run(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    directory, run, model, pages = setup_run(root)
    save_run(directory, run)
    return root, directory, run, model, pages


def file_contents(directory):
    return {
        str(path.relative_to(directory)): path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file() and path.name != ".lock"
    }


def test_delete_restore_preserves_bytes_and_resumable_history(tmp_path):
    root, directory, run, model, pages = fixture_run(tmp_path)
    execute(directory, run, model, pages)
    before = file_contents(directory)
    manager = Workspace(root)
    manager.delete(run.run_id)
    trashed = tmp_path / "trash" / run.run_id
    assert not directory.exists()
    assert file_contents(trashed) == before
    assert not manager.workers
    manager.restore(run.run_id)
    assert not trashed.exists()
    assert file_contents(directory) == before
    assert not manager.workers and state(directory)["research_complete"] is True
    submit(directory, Message(id="after-restore", text="Explain saved work"))
    saved = Run.model_validate(read_json(directory, "run.json"))
    followup = Script(answer())
    run_agent(
        directory,
        saved,
        followup,
        ResearchTools(directory, saved.inputs, saved.settings, pages, saved),
    )
    assert len(followup.requests) == 1
    assert "Explain saved work" in str(followup.requests[0])
    assert "finish_research" in str(followup.requests[0]["input"])
    assert (directory / "profile.md").read_bytes() == before["profile.md"]


@pytest.mark.parametrize("version", [1, 2, 3])
def test_historical_runs_can_be_trashed_and_restored_without_migration(
    tmp_path, version
):
    root, directory, run, _, _ = fixture_run(tmp_path)
    save_json(directory, "run.json", {"version": version, "run_id": run.run_id})
    (directory / "profile.md").write_text("Historical evidence")
    (directory / "checkpoints.sqlite").write_bytes(b"untouched checkpoint fixture")
    before = file_contents(directory)
    manager = Workspace(root)
    manager.delete(run.run_id)
    manager.restore(run.run_id)
    assert file_contents(directory) == before
    assert not manager.workers


def test_active_starting_and_retiring_workers_and_other_process_locks_block_delete(
    tmp_path, monkeypatch
):
    root, directory, run, _, pages = fixture_run(tmp_path)
    entered, release = threading.Event(), threading.Event()

    class Blocking(Script):
        def generate(self, request):
            entered.set()
            assert release.wait(5)
            return super().generate(request)

    manager = fake_workspace(monkeypatch, root, Blocking(answer()), pages)
    manager.receive(run.run_id, Message(id="start", text="Explain"))
    assert entered.wait(5)
    try:
        with pytest.raises(RuntimeError, match="active"):
            manager.delete(run.run_id)
        assert directory.exists()
        manager.stop(run.run_id)
        with pytest.raises(RuntimeError, match="active"):
            manager.delete(run.run_id)
    finally:
        release.set()
        join_workers(manager, run.run_id)
    with run_lock(directory), pytest.raises(RuntimeError, match="owns"):
        manager.delete(run.run_id)
    manager.workers[run.run_id] = threading.Thread()  # Registered before Thread.start.
    with pytest.raises(RuntimeError, match="active"):
        manager.delete(run.run_id)
    manager.workers.clear()
    manager.delete(run.run_id)
    with pytest.raises((ValueError, OSError)):
        manager.receive(run.run_id, Message(id="late", text="Late message"))
    with pytest.raises((ValueError, OSError)):
        manager.resume(run.run_id)
    with pytest.raises((ValueError, OSError)):
        manager.stop(run.run_id)
    with pytest.raises((ValueError, OSError)):
        manager.approved(run.run_id)
    assert not directory.exists(), "Late requests must not recreate deleted directories"


def test_collisions_and_symlink_paths_preserve_data(tmp_path):
    root, directory, run, _, _ = fixture_run(tmp_path)
    manager = Workspace(root)
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "trash").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symlinks"):
        manager.delete(run.run_id)
    assert directory.exists() and not list(outside.iterdir())
    (tmp_path / "trash").unlink()  # Only the synthetic test link.
    with pytest.raises(ValueError):
        manager.delete("../outside")
    link = root / "linked"
    link.symlink_to(directory, target_is_directory=True)
    with pytest.raises(ValueError):
        manager.delete("linked")
    manager.delete(run.run_id)
    trashed = file_contents(trash_directory(root) / run.run_id)
    directory.mkdir()
    (directory / "run.json").write_text('{"existing":"do not overwrite"}')
    with pytest.raises(ValueError, match="already exists"):
        manager.restore(run.run_id)
    assert file_contents(trash_directory(root) / run.run_id) == trashed
    assert read_json(directory, "run.json") == {"existing": "do not overwrite"}
    with pytest.raises(ValueError, match="already exists"):
        manager.delete(run.run_id)
    assert read_json(directory, "run.json") == {"existing": "do not overwrite"}


def test_trash_http_confirmation_origin_access_and_restore(tmp_path, monkeypatch):
    root, directory, run, _, _ = fixture_run(tmp_path)
    monkeypatch.setattr(
        Workspace,
        "_launch_locked",
        lambda *args: pytest.fail("Trash must not execute research"),
    )
    with ThreadingHTTPServer(("127.0.0.1", 0), handler(root, run.run_id)) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = HTTPConnection("127.0.0.1", server.server_port)

        def request(path, body=None, origin=None, host=None):
            headers = {
                "Origin": origin or f"http://127.0.0.1:{server.server_port}",
                "Content-Type": "application/json",
            }
            if host:
                headers["Host"] = host
            connection.request(
                "POST" if body is not None else "GET",
                path,
                json.dumps(body) if body is not None else None,
                headers,
            )
            response = connection.getresponse()
            return response.status, response.read()

        try:
            assert request("/api/delete", {})[0] == 400
            assert request("/api/delete", {"confirm": "other"})[0] == 400
            assert (
                request("/api/delete", {"confirm": run.run_id}, "http://attacker.test")[
                    0
                ]
                == 403
            )
            with run_lock(directory):
                assert request("/api/delete", {"confirm": run.run_id})[0] == 409
            assert directory.exists()
            assert request("/api/delete", {"confirm": run.run_id})[0] == 204
            assert json.loads(request("/api/runs")[1])["runs"] == []
            assert request("/api/state")[0] == 400
            assert (
                request("/api/document?name=../trash/" + run.run_id + "/run.json")[0]
                == 400
            )
            assert request("/api/trash", host="attacker.test")[0] == 403
            trash = json.loads(request("/api/trash")[1])
            assert [entry["id"] for entry in trash["runs"]] == [run.run_id]
            assert request("/api/restore", {}, "http://attacker.test")[0] == 403
            assert request("/api/restore", {})[0] == 204
            assert json.loads(request("/api/runs")[1])["runs"] == [run.run_id]
            assert json.loads(request("/api/trash")[1])["runs"] == []
        finally:
            connection.close()
            server.shutdown()
            thread.join()
