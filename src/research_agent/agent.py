"""One tool-calling agent; LangGraph checkpoints contain only transcript references."""

import json
from pathlib import Path
from typing import TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from pydantic import TypeAdapter, ValidationError

from research_agent.conversation import (
    Stopped,
    check_stop,
    include_pending,
    mark_included,
    pending,
)
from research_agent.errors import ToolInputError
from research_agent.events import Activity
from research_agent.lifecycle import activate_research, await_continuation
from research_agent.models import (
    ContinuationArgs,
    ContinuationRequest,
    Run,
)
from research_agent.providers import Model
from research_agent.requests import JSON_ITEMS, assemble_request
from research_agent.storage import (
    JSON_OBJECT,
    RESEARCH_START,
    local_path,
    read_json,
    save_json,
    save_run,
)
from research_agent.tools import ResearchTools


class State(TypedDict):
    history: list[str]
    turn: int


def run_agent(
    directory: Path,
    run: Run,
    model: Model,
    tools: ResearchTools,
    display: Activity | None = None,
) -> None:
    if run.version != 3:
        raise ValueError("Legacy runs cannot resume under new schemas; start a new run")
    display = display or Activity(directory)
    research = None
    if run.stage == "research" or local_path(directory, RESEARCH_START).exists():
        research = activate_research(directory, run)
        save_json(
            directory,
            "research/user.json",
            {"items": [{"role": "user", "content": research.receipt}]},
        )
    if run.waiting and not pending(directory):
        return
    if (run.waiting or run.status == "complete") and pending(directory):
        if run.status == "complete" and run.stage == "research":
            run.followup = True
        previous = (
            f"conversation/{run.stage}-session-{run.interaction}/checkpoints.sqlite"
            if run.interaction
            else (
                "research/checkpoints.sqlite"
                if run.stage == "research"
                else "checkpoints.sqlite"
            )
        )
        with SqliteSaver.from_conn_string(
            str(local_path(directory, previous))
        ) as saver:
            saved = saver.get({"configurable": {"thread_id": run.run_id}})
        if saved is None:
            raise ValueError("Missing prior conversation checkpoint")
        run.interaction += 1
        save_json(
            directory,
            f"conversation/{run.stage}-session-{run.interaction}/start.json",
            {"history": saved["channel_values"]["history"]},
        )
        run.waiting = False
        run.status = "incomplete"
        save_run(directory, run)
    tools.sources.run, tools.sources.settings = run, run.settings
    prefix = "research-" if run.stage == "research" else ""
    transcripts = (
        f"conversation/{run.stage}-session-{run.interaction}"
        if run.interaction
        else "debug"
    )

    def model_node(state: State) -> State:
        check_stop(directory)
        turn = state["turn"]
        history = list(state["history"])
        response_name = f"{transcripts}/{prefix}turn-{turn:04d}.response.json"
        request_name = f"{transcripts}/{prefix}turn-{turn:04d}.request.json"
        if not local_path(directory, response_name).exists():
            if run.continuation is not None and run.continuation.status == "pending":
                if (
                    run.continuation.origin == "runtime"
                    and run.model_calls < run.settings.max_model_calls
                ):
                    # Existing CLI resume overrides remain an explicit approval path.
                    run.continuation.status = "applied"
                    save_run(directory, run)
                elif (
                    run.continuation.origin == "model"
                    or local_path(directory, "continuation-decision.json").exists()
                ):
                    await_continuation(
                        directory,
                        run,
                        tools,
                        display,
                        run.continuation.request_id,
                        run.continuation,
                    )
            budget_name = f"{transcripts}/{prefix}turn-{turn:04d}.budget.json"
            budget = {
                "stage": run.stage,
                "model_calls_used": run.model_calls,
                "max_model_calls": run.settings.max_model_calls,
                "calls_remaining_including_this_response": max(
                    0, run.settings.max_model_calls - run.model_calls
                ),
                "research_pages_used": run.research_page_attempts,
                "research_page_budget": run.research_page_budget,
                "max_input_bytes": run.settings.max_input_bytes,
                "max_output_tokens_per_response": run.settings.output_tokens,
            }
            save_json(
                directory,
                budget_name,
                {
                    "items": [
                        {
                            "role": "developer",
                            "content": "Current application allowances: "
                            + json.dumps(budget)
                            + ". These are soft planning limits but enforced until the user approves more. "
                            "Use the last available call to finish if justified, or request_continuation with a reason and next steps. "
                            "You may request earlier. Exhaustion does not mean completion. The byte limit is not a model context guarantee.",
                        }
                    ]
                },
            )
            history = include_pending(directory, history)
            history.append(budget_name)
            request = assemble_request(directory, run, history, research)
            # Count the complete application request, including opaque reasoning,
            # using compact UTF-8 JSON. This is not a model context estimate.
            request_bytes = len(
                json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode(
                    "utf-8"
                )
            )
            save_json(
                directory,
                "debug/context.json",
                {
                    "request_bytes": request_bytes,
                    "max_input_bytes": run.settings.max_input_bytes,
                },
            )
            if request_bytes > run.settings.max_input_bytes:
                raise ValueError(
                    f"Complete model input is {request_bytes} UTF-8 bytes; max_input_bytes is {run.settings.max_input_bytes}. Nothing truncated. Run incomplete; resume with --max-input-bytes to raise the application size limit. This does not guarantee the request fits the model context."
                )
            if run.model_calls >= run.settings.max_model_calls:
                if run.continuation is None or run.continuation.status == "applied":
                    run.continuation = ContinuationRequest(
                        request_id=f"{prefix}exhausted-{run.model_calls}",
                        origin="runtime",
                        reason="Model-call allowance exhausted before completion.",
                        unresolved_questions=[],
                        next_steps="Resume saved research after approval.",
                        additional_calls=10,
                        additional_pages=0,
                    )
                save_run(directory, run)
                raise ValueError(
                    f"Model-call limit exhausted; {run.stage} incomplete. Resume with a higher --max-model-calls to continue explicitly."
                )
            save_json(directory, request_name + ".history.json", {"history": history})
            save_json(directory, request_name, request)
            run.model_calls += 1
            save_json(
                directory, f"debug/call-{run.model_calls:04d}.request.json", request
            )
            save_run(directory, run)
            mark_included(directory, history, run.model_calls)
            display.model_call(run.model_calls, run.settings.model)
            response = model.generate(request)
            save_json(
                directory, f"debug/call-{run.model_calls:04d}.response.json", response
            )
            display.model_result(response.get("usage"))
            if response.get("status") != "completed":
                details = response.get("incomplete_details")
                if (
                    isinstance(details, dict)
                    and details.get("reason") == "max_output_tokens"
                ):
                    raise ValueError(
                        f"Model response exceeded the per-response output limit ({run.settings.output_tokens:,} tokens); "
                        "partial response saved, tool not executed. Increase this run's saved output_tokens "
                        "setting before resuming. This is not the model-call limit; "
                        f"{max(0, run.settings.max_model_calls - run.model_calls)} calls remain."
                    )
                raise ValueError(
                    "Model response incomplete; response retained, resume retries within the call limit"
                )
            output = JSON_ITEMS.validate_python(response.get("output"))
            calls = [item for item in output if item.get("type") == "function_call"]
            if len(calls) > 1:
                raise ValueError(
                    "Expected at most one stage tool call; response retained"
                )
            save_json(directory, response_name, {"items": output})
            for item in output:
                content = item.get("content")
                if item.get("type") == "message" and isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and part.get("type") == "output_text":
                            display.event("Assistant", str(part.get("text", "")))
        else:
            display.event("Model", "Reusing saved response")
            if local_path(directory, request_name + ".history.json").exists():
                history = TypeAdapter(list[str]).validate_python(
                    read_json(directory, request_name + ".history.json")["history"]
                )
            budget_name = f"{transcripts}/{prefix}turn-{turn:04d}.budget.json"
            if (
                local_path(directory, budget_name).exists()
                and budget_name not in history
            ):
                history.append(budget_name)
        return {"history": history + [response_name], "turn": turn}

    def tool_node(state: State) -> State:
        check_stop(directory)
        output = JSON_ITEMS.validate_python(
            read_json(directory, state["history"][-1])["items"]
        )
        call = next(
            (item for item in output if item.get("type") == "function_call"), None
        )
        if call is None:
            return {"history": state["history"], "turn": state["turn"] + 1}
        name, arguments, call_id = (
            call.get("name"),
            call.get("arguments"),
            call.get("call_id"),
        )
        if not all(isinstance(v, str) for v in (name, arguments, call_id)):
            raise ValueError("Malformed function call")
        result_name = f"{transcripts}/{prefix}turn-{state['turn']:04d}.tool.json"
        if not local_path(directory, result_name).exists():
            display.tool_call(str(name), str(arguments))
            try:
                result = tools.execute(str(name), str(arguments))
                if name == "request_continuation":
                    await_continuation(
                        directory,
                        run,
                        tools,
                        display,
                        str(call_id),
                        ContinuationArgs.model_validate(result),
                    )
                    result = {
                        "approved": True,
                        "max_model_calls": run.settings.max_model_calls,
                        "research_page_budget": run.research_page_budget,
                    }
            except ToolInputError as exc:
                result = {
                    "error": str(exc),
                    "action": "Correct the arguments or fulfill the prerequisite, then retry.",
                }
            if name == "wait_for_operator" and result.get("waiting"):
                run.waiting = True
                display.event("Assistant", str(result["question"]))
            display.tool_result(str(name), result)
            save_json(
                directory,
                result_name,
                {
                    "items": [
                        {
                            "type": "function_call_output",
                            "call_id": call_id,
                            "output": json.dumps(result, ensure_ascii=False),
                        }
                    ]
                },
            )
        else:
            display.event("Tool", str(name), {"Status": "Reusing saved result"})
            saved_items = JSON_ITEMS.validate_python(
                read_json(directory, result_name)["items"]
            )
            result = JSON_OBJECT.validate_json(str(saved_items[0]["output"]))
        if result.get("waiting"):
            run.waiting = True
        return {"history": state["history"] + [result_name], "turn": state["turn"] + 1}

    def route(state: State) -> str:
        if run.waiting:
            return END
        if run.followup:
            latest = read_json(directory, state["history"][-1])
            items = JSON_ITEMS.validate_python(latest["items"])
            output = items[0].get("output") if items else None
            result = (
                JSON_OBJECT.validate_json(output) if isinstance(output, str) else {}
            )
            return END if result.get("finished") else "model"
        return END if tools.artifacts.complete() else "model"

    graph = StateGraph(State)
    graph.add_node("model", model_node)
    graph.add_node("tool", tool_node)
    graph.add_edge(START, "model")
    graph.add_edge("model", "tool")
    graph.add_conditional_edges("tool", route, {END: END, "model": "model"})
    config: RunnableConfig = {
        "configurable": {"thread_id": run.run_id},
        "recursion_limit": 2010,  # Settings caps total model calls at 1000.,
    }
    run.status, run.error = "incomplete", None
    save_run(directory, run)
    try:
        tools.sources.validate_artifacts()
        checkpoint_path = local_path(
            directory,
            f"conversation/{run.stage}-session-{run.interaction}/checkpoints.sqlite"
            if run.interaction
            else "research/checkpoints.sqlite"
            if research is not None
            else "checkpoints.sqlite",
        )
        with SqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
            compiled = graph.compile(checkpointer=saver)
            snapshot = compiled.get_state(config)
            if snapshot.values and not snapshot.next:
                last_items = JSON_ITEMS.validate_python(
                    read_json(directory, snapshot.values["history"][-1])["items"]
                )
                last_output = last_items[0].get("output") if last_items else None
                last_result = (
                    JSON_OBJECT.validate_json(last_output)
                    if isinstance(last_output, str)
                    else {}
                )
                run.waiting = bool(last_result.get("waiting"))
                if not run.waiting and not tools.artifacts.complete():
                    raise ValueError(
                        "Completed checkpoint has missing artifacts; restore run files"
                    )
            else:
                initial: State | None = (
                    None
                    if snapshot.values
                    else {
                        "history": TypeAdapter(list[str]).validate_python(
                            read_json(
                                directory,
                                f"conversation/{run.stage}-session-{run.interaction}/start.json",
                            )["history"]
                        )
                        if run.interaction
                        else research.history + ["research/user.json"]
                        if research is not None
                        else ["user.json"],
                        "turn": 0,
                    }
                )
                compiled.invoke(initial, config=config)
        if not run.waiting and not run.interaction and not tools.artifacts.complete():
            raise ValueError(
                f"{run.stage.capitalize()} did not produce all required outputs"
            )
    except Stopped:
        run.status = "stopped"
        save_run(directory, run)
        return
    except Exception as exc:
        # Our boundary errors carry safe context; unexpected error messages may contain data.
        run.error = (
            str(exc)
            if isinstance(exc, (ValueError, RuntimeError))
            and not isinstance(exc, ValidationError)
            else type(exc).__name__
        )
        save_json(
            directory,
            f"debug/{prefix}failure-{run.model_calls:04d}.json",
            {"error": run.error, "type": type(exc).__name__},
        )
        save_run(directory, run)
        raise
    run.status = "waiting" if run.waiting else "complete"
    save_run(directory, run)
