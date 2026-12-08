"""One local worker per run, owned by the dashboard process."""

import os
import threading
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from research_agent.agent import run_agent
from research_agent.conversation import Message, check_stop, pending, submit
from research_agent.events import Activity
from research_agent.lifecycle import begin_research, initialize_prompts
from research_agent.models import Inputs, Run, Settings, WorkflowIntent
from research_agent.providers import FirecrawlPages, OpenAIModel
from research_agent.storage import (
    local_path,
    read_json,
    run_directory,
    run_lock,
    save_run,
)
from research_agent.tools import ResearchTools


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inputs: Inputs
    settings: Settings
    workflow: WorkflowIntent


class Workspace:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.lock = threading.Lock()
        self.workers: dict[str, threading.Thread] = {}

    def active(self, run_id: str) -> bool:
        with self.lock:
            worker = self.workers.get(run_id)
            return worker is not None and worker.is_alive()

    def create(self, request: StartRequest) -> str:
        run = Run(
            run_id="orientation_" + uuid4().hex[:16],
            inputs=request.inputs,
            settings=request.settings,
            workflow_intent=request.workflow,
        )
        directory = run_directory(self.root, run.run_id)
        directory.mkdir(parents=True)
        initialize_prompts(directory, run)
        save_run(directory, run)
        self.resume(run.run_id)
        return run.run_id

    def resume(self, run_id: str) -> None:
        directory = run_directory(self.root, run_id)
        saved = read_json(directory, "run.json")
        if saved.get("version") != 3:
            raise ValueError("Legacy run is viewable but cannot execute")
        with self.lock:
            previous = self.workers.get(run_id)
            if previous is not None and previous.is_alive():
                raise ValueError("Run already executing")
            with run_lock(directory):
                local_path(directory, "conversation/stop").unlink(missing_ok=True)
            self._launch_locked(directory)

    def _launch_locked(self, directory: Path) -> None:
        worker = threading.Thread(target=self.execute, args=(directory,), daemon=True)
        self.workers[directory.name] = worker
        worker.start()

    def receive(self, run_id: str, message: Message) -> None:
        directory = run_directory(self.root, run_id)
        # Receipt and worker retirement share a lock: either the exiting worker
        # observes the message, or receipt launches its successor after retirement.
        with self.lock:
            submit(directory, message)
            saved = read_json(directory, "run.json")
            if (
                run_id not in self.workers
                and saved.get("status") == "waiting"
                and pending(directory)
                and not local_path(directory, "conversation/stop").exists()
            ):
                self._launch_locked(directory)

    def stop(self, run_id: str) -> None:
        directory = run_directory(self.root, run_id)
        path = local_path(directory, "conversation/stop")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    def execute(self, directory: Path) -> None:
        activity = Activity(directory)
        failed = False
        try:
            with run_lock(directory):
                run = Run.model_validate(read_json(directory, "run.json"))
                key, crawl = (
                    os.environ.get("OPENAI_API_KEY"),
                    os.environ.get("FIRECRAWL_API_KEY"),
                )
                if not key or not crawl:
                    raise ValueError(
                        "Configure OPENAI_API_KEY and FIRECRAWL_API_KEY before execution"
                    )
                model = OpenAIModel(key, run.settings.timeout_seconds)
                tools = ResearchTools(
                    directory,
                    run.inputs,
                    run.settings,
                    FirecrawlPages(crawl, run.settings),
                    run,
                )
                activity.event("Execution", "Started")
                while True:
                    run_agent(directory, run, model, tools, activity)
                    intent = run.workflow_intent
                    if (
                        run.stage == "orientation"
                        and run.status == "complete"
                        and intent
                        and intent.full_workflow
                    ):
                        check_stop(directory)
                        begin_research(
                            directory,
                            run,
                            tools,
                            model_calls=intent.model_calls,
                            page_budget=intent.page_budget,
                            max_input_bytes=intent.max_input_bytes,
                            index_result_limit=intent.index_result_limit,
                        )
                        continue
                    if run.status == "waiting" and pending(directory):
                        continue
                    break
                activity.event("Execution", run.status)
        except Exception as exc:
            failed = True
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
                if not failed:
                    saved = read_json(directory, "run.json")
                    if (
                        saved.get("status") == "waiting"
                        and not local_path(directory, "conversation/stop").exists()
                        and pending(directory)
                    ):
                        self._launch_locked(directory)
