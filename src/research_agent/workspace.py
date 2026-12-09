"""One local worker per run, owned by the dashboard process."""

import os
import threading
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from research_agent.agent import run_agent
from research_agent.conversation import Message, pending, submit
from research_agent.events import Activity
from research_agent.lifecycle import initialize_prompts
from research_agent.models import Inputs, Run, Settings
from research_agent.providers import FirecrawlPages, OpenAIModel
from research_agent.storage import (
    local_path,
    move_run,
    read_json,
    run_directory,
    run_lock,
    save_run,
    trash_directory,
)
from research_agent.tools import ResearchTools


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inputs: Inputs
    settings: Settings
    page_budget: int = Field(default=20, ge=1, le=10000)


class Workspace:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.lock = threading.Lock()
        self.workers: dict[str, threading.Thread] = {}
        # Explicit requests only; never reconstructed from the inbox on startup.
        self.wake: set[str] = set()

    def active(self, run_id: str) -> bool:
        with self.lock:
            worker = self.workers.get(run_id)
            return worker is not None and worker.is_alive()

    def delete(self, run_id: str) -> None:
        with self.lock:
            # Ownership includes startup and retirement, not just provider calls.
            if run_id in self.workers:
                raise RuntimeError("Run is active; stop it and wait before deleting")
            move_run(self.root, trash_directory(self.root), run_id)
            self.wake.discard(run_id)

    def restore(self, run_id: str) -> None:
        with self.lock:
            if run_id in self.workers:
                raise RuntimeError("Run is active")
            move_run(trash_directory(self.root), self.root, run_id)
            # Restoring only changes visibility. It must never start execution.

    def create(self, request: StartRequest) -> str:
        run = Run(
            run_id="orientation_" + uuid4().hex[:16],
            inputs=request.inputs,
            settings=request.settings,
            research_page_budget=request.page_budget,
        )
        directory = run_directory(self.root, run.run_id)
        directory.mkdir(parents=True)
        initialize_prompts(directory, run)
        save_run(directory, run)
        self.resume(run.run_id)
        return run.run_id

    def resume(self, run_id: str) -> None:
        directory = run_directory(self.root, run_id)
        with self.lock:
            saved = read_json(directory, "run.json")
            if saved.get("version") != 4 or saved.get("stage") != "product_research":
                raise ValueError("Legacy run is viewable but cannot execute")
            previous = self.workers.get(run_id)
            if previous is not None and previous.is_alive():
                raise ValueError("Run already executing")
            with run_lock(directory):
                local_path(directory, "conversation/stop").unlink(missing_ok=True)
            self._launch_locked(directory)

    def _launch_locked(self, directory: Path) -> None:
        self.wake.discard(directory.name)
        worker = threading.Thread(target=self.execute, args=(directory,), daemon=True)
        self.workers[directory.name] = worker
        worker.start()

    def receive(self, run_id: str, message: Message) -> None:
        directory = run_directory(self.root, run_id)
        # Receipt, deletion and worker retirement share a lock.
        with self.lock:
            if read_json(directory, "run.json").get("version") != 4:
                raise ValueError(
                    "Historical run is view-only; start a new product-research run"
                )
            if not submit(directory, message):
                return
            if run_id in self.workers:
                self.wake.add(run_id)
            else:
                local_path(directory, "conversation/stop").unlink(missing_ok=True)
                self._launch_locked(directory)

    def stop(self, run_id: str) -> None:
        directory = run_directory(self.root, run_id)
        with self.lock:
            if read_json(directory, "run.json").get("version") != 4:
                raise ValueError("Historical run is view-only")
            # Stop wins over all earlier sends, including a worker's retirement.
            self.wake.discard(run_id)
            path = local_path(directory, "conversation/stop")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()

    def approved(self, run_id: str) -> None:
        """An explicit allowance approval can wake an exhausted, inactive run."""
        directory = run_directory(self.root, run_id)
        with self.lock:
            if not local_path(directory, "run.json").is_file():
                raise ValueError("Unknown run")
            if run_id in self.workers:
                self.wake.add(run_id)
            else:
                local_path(directory, "conversation/stop").unlink(missing_ok=True)
                self._launch_locked(directory)

    def execute(self, directory: Path) -> None:
        activity = Activity(directory)
        try:
            with run_lock(directory):
                run = Run.model_validate(read_json(directory, "run.json"))
                try:
                    key, crawl = (
                        os.environ.get("OPENAI_API_KEY"),
                        os.environ.get("FIRECRAWL_API_KEY"),
                    )
                    if not key or not crawl:
                        run.error = "Configure OPENAI_API_KEY and FIRECRAWL_API_KEY before execution"
                        save_run(directory, run)
                        raise ValueError(run.error)
                    model = OpenAIModel(key, run.settings.timeout_seconds)
                    tools = ResearchTools(
                        directory,
                        run.inputs,
                        run.settings,
                        FirecrawlPages(crawl, run.settings),
                        run,
                    )
                    activity.event("Execution", "Started")
                    run_agent(directory, run, model, tools, activity)
                    activity.event("Execution", run.status)
                except Exception as exc:
                    # Persist startup/recovery failures while still owning the run.
                    # Runtime boundary errors already have a more useful safe detail.
                    if not run.error:
                        run.error = (
                            type(exc).__name__
                            + ": execution failed; inspect local configuration and saved records"
                        )
                        save_run(directory, run)
                    raise
        except Exception as exc:
            # Provider errors are wrapped; arbitrary exception text may contain credentials.
            activity.event(
                "Error",
                type(exc).__name__
                + ": execution stopped; inspect local configuration and saved run status",
            )
        finally:
            # The run lock has been released before a successor can start.
            with self.lock:
                self.workers.pop(directory.name, None)
                approval_pending = False
                decision_path = local_path(directory, "continuation-decision.json")
                if directory.name in self.wake and decision_path.exists():
                    continuation = read_json(directory, "run.json").get("continuation")
                    decision = read_json(directory, "continuation-decision.json")
                    approval_pending = bool(
                        isinstance(continuation, dict)
                        and continuation.get("status") == "pending"
                        and decision.get("approve")
                        and decision.get("request_id") == continuation.get("request_id")
                    )
                if directory.name in self.wake and (
                    pending(directory) or approval_pending
                ):
                    # A post-Stop send must wait for the previous writer to release
                    # its run lock. Pre-Stop sends were removed from wake by stop().
                    local_path(directory, "conversation/stop").unlink(missing_ok=True)
                    self._launch_locked(directory)
                self.wake.discard(directory.name)
