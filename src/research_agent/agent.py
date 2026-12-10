"""One tool-calling agent; LangGraph checkpoints contain only transcript references."""

import json
import time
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
from research_agent.costs import estimate
from research_agent.errors import ToolInputError
from research_agent.events import Activity
from research_agent.lifecycle import await_continuation
from research_agent.models import (
    ContinuationArgs,
    ContinuationRequest,
    Run,
)
from research_agent.providers import Model, ProviderFailure
from research_agent.requests import JSON_ITEMS, assemble_request
from research_agent.storage import (
    JSON_OBJECT,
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
    if run.version != 4 or run.stage != "product_research":
        raise ValueError(
            "Historical workflow is view-only; start a new product-research run"
        )
    retry_previous = bool(run.error)
    display = display or Activity(directory)
    if run.waiting and not pending(directory):
        return
    if pending(directory):
        previous = (
            f"conversation/{run.stage}-session-{run.interaction}/checkpoints.sqlite"
            if run.interaction
            else "checkpoints.sqlite"
        )
        if local_path(directory, previous).exists():
            with SqliteSaver.from_conn_string(
                str(local_path(directory, previous))
            ) as saver:
                saved = saver.get({"configurable": {"thread_id": run.run_id}})
            if saved is not None:
                history = TypeAdapter(list[str]).validate_python(
                    saved["channel_values"]["history"]
                )
                turn = saved["channel_values"]["turn"]
                prefix = (
                    f"conversation/{run.stage}-session-{run.interaction}"
                    if run.interaction
                    else "debug"
                )
                # A process may stop after saving a response/result but before its
                # checkpoint commits. Preserve those records without replaying work.
                request_history = f"{prefix}/turn-{turn:04d}.request.json.history.json"
                if local_path(directory, request_history).exists():
                    history = TypeAdapter(list[str]).validate_python(
                        read_json(directory, request_history)["history"]
                    )
                for suffix in ("response", "tool"):
                    reference = f"{prefix}/turn-{turn:04d}.{suffix}.json"
                    if (
                        local_path(directory, reference).exists()
                        and reference not in history
                    ):
                        history.append(reference)
                run.interaction += 1
                prefix = f"conversation/{run.stage}-session-{run.interaction}"
                # Resolve outstanding calls explicitly before including new direction.
                # In particular, never execute a pre-Stop action ahead of that message.
                outstanding: dict[str, str] = {}
                for reference in history:
                    for item in JSON_ITEMS.validate_python(
                        read_json(directory, reference)["items"]
                    ):
                        call_id = str(item.get("call_id", ""))
                        if item.get("type") == "function_call":
                            outstanding[call_id] = str(item.get("name"))
                        elif item.get("type") == "function_call_output":
                            outstanding.pop(call_id, None)
                if outstanding:
                    reference = f"{prefix}/interrupted-tools.json"
                    save_json(
                        directory,
                        reference,
                        {
                            "items": [
                                {
                                    "type": "function_call_output",
                                    "call_id": call_id,
                                    "output": json.dumps(
                                        {
                                            "interrupted": True,
                                            "action": "Unfinished action was not replayed. Consider the new operator instructions before choosing further work.",
                                        }
                                    ),
                                }
                                for call_id in outstanding
                            ]
                        },
                    )
                    history.append(reference)
                save_json(directory, f"{prefix}/start.json", {"history": history})
                run.followup = local_path(
                    directory, "research/completion.json"
                ).exists()
                run.waiting = False
                run.status = "incomplete"
                save_run(directory, run)
    tools.sources.run, tools.sources.settings = run, run.settings
    transcripts = (
        f"conversation/{run.stage}-session-{run.interaction}"
        if run.interaction
        else "debug"
    )

    def model_node(state: State) -> State:
        check_stop(directory)
        turn = state["turn"]
        history = list(state["history"])
        response_name = f"{transcripts}/turn-{turn:04d}.response.json"
        request_name = f"{transcripts}/turn-{turn:04d}.request.json"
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
            budget_name = f"{transcripts}/turn-{turn:04d}.budget.json"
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
            request = assemble_request(directory, run, history)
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
            reserved = (
                local_path(directory, request_name + ".call.json").exists()
                and not retry_previous
            )
            if run.model_calls >= run.settings.max_model_calls and not reserved:
                if run.continuation is None or run.continuation.status == "applied":
                    run.continuation = ContinuationRequest(
                        request_id=f"exhausted-{run.model_calls}",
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
            if reserved:
                request = read_json(directory, request_name)
            save_json(directory, request_name + ".history.json", {"history": history})
            save_json(directory, request_name, request)
            reservation = request_name + ".call.json"
            if local_path(directory, reservation).exists() and not retry_previous:
                number = int(str(read_json(directory, reservation)["number"]))
            else:
                number = run.model_calls + 1
                save_json(directory, reservation, {"number": number})
            run.model_calls = max(run.model_calls, number)
            save_json(
                directory, f"debug/call-{run.model_calls:04d}.request.json", request
            )
            save_run(directory, run)
            check_stop(directory)
            mark_included(directory, history, run.model_calls)
            raw_name = f"debug/call-{number:04d}.response.json"
            if local_path(directory, raw_name).exists():
                response = read_json(directory, raw_name)
            else:
                for attempt in (1, 2):
                    attempt_name = f"debug/call-{number:04d}.attempt-{attempt}.json"
                    if local_path(directory, attempt_name).exists():
                        if attempt == 1 and (
                            read_json(directory, attempt_name).get("retryable") is True
                            or read_json(directory, attempt_name).get("status")
                            == "timed out"
                        ):
                            continue
                        raise RuntimeError(
                            "Interrupted or failed attempt sequence. Progress saved. Send a new message to retry."
                        )
                    check_stop(directory)
                    save_json(
                        directory,
                        attempt_name,
                        {"status": "started", "call": number, "attempt": attempt},
                    )
                    display.event(
                        "Model call",
                        f"{number} · Attempt {attempt}/2",
                        {"Model": run.settings.model},
                    )
                    try:
                        response = model.generate(request)
                    except ProviderFailure as exc:
                        save_json(
                            directory,
                            attempt_name,
                            {
                                "status": exc.kind,
                                "call": number,
                                "attempt": attempt,
                                "retryable": exc.retryable,
                            },
                        )
                        if attempt == 2 or not exc.retryable:
                            message = (
                                (
                                    "Both attempts failed"
                                    if attempt == 2
                                    else "Attempt failed"
                                )
                                + f" ({exc.kind}) · Progress saved. Send a message to retry. Input was not truncated."
                            )
                            display.event("Model error", message)
                            raise RuntimeError(message) from exc
                        display.event(
                            "Model retry",
                            f"Attempt 1 {exc.kind} · Retrying, attempt 2/2",
                        )
                        deadline = time.monotonic() + min(5.0, max(0.0, exc.delay))
                        while time.monotonic() < deadline:
                            check_stop(directory)
                            time.sleep(min(0.05, max(0, deadline - time.monotonic())))
                        check_stop(directory)
                        continue
                    response["cost_estimate"] = estimate(
                        run.settings.model, response.get("usage")
                    )
                    save_json(directory, raw_name, response)
                    save_json(
                        directory,
                        attempt_name,
                        {"status": "response", "call": number, "attempt": attempt},
                    )
                    display.event(
                        "Model cost",
                        f"Call {number} · Attempt {attempt}/2",
                        response["cost_estimate"]
                        if isinstance(response["cost_estimate"], dict)
                        else {},
                    )
                    break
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
                raise ValueError("Expected at most one tool call; response retained")
            assistant_text: list[str] = []
            for item in output:
                content = item.get("content")
                if item.get("type") == "message" and isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and part.get("type") == "output_text":
                            assistant_text.append(str(part.get("text", "")))
            if not calls and not any(text.strip() for text in assistant_text):
                raise ValueError(
                    "Expected assistant text or a tool call; response retained"
                )
            save_json(directory, response_name, {"items": output})
            for text in assistant_text:
                display.event("Assistant", text)
        else:
            display.event("Model", "Reusing saved response")
            if local_path(directory, request_name + ".history.json").exists():
                history = TypeAdapter(list[str]).validate_python(
                    read_json(directory, request_name + ".history.json")["history"]
                )
            budget_name = f"{transcripts}/turn-{turn:04d}.budget.json"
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
        result_name = f"{transcripts}/turn-{state['turn']:04d}.tool.json"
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
            if result.get("finished"):
                summary = str(result.get("summary", "Research complete."))
                gaps = result.get("unresolved_gaps")
                if isinstance(gaps, list) and gaps:
                    summary += "\n\nUnresolved gaps and limitations:\n" + "\n".join(
                        f"- {gap}" for gap in gaps
                    )
                display.event("Assistant", summary)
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
        # Only the current interaction's explicit finish can stop this loop.
        latest = read_json(directory, state["history"][-1])
        items = JSON_ITEMS.validate_python(latest["items"])
        output = items[0].get("output") if items else None
        result = JSON_OBJECT.validate_json(output) if isinstance(output, str) else {}
        return (
            END
            if result.get("finished")
            or not any(
                item.get("type") in {"function_call", "function_call_output"}
                for item in items
            )
            else "model"
        )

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
                if last_result.get("finished") and not tools.artifacts.complete():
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
                        else ["user.json"],
                        "turn": 0,
                    }
                )
                compiled.invoke(initial, config=config)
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
            f"debug/failure-{run.model_calls:04d}.json",
            {"error": run.error, "type": type(exc).__name__},
        )
        save_run(directory, run)
        raise
    run.status = (
        "waiting"
        if run.waiting
        else "complete"
        if tools.artifacts.complete()
        else "idle"
    )
    save_run(directory, run)
