import pytest
from test_execution import Script, answer
from test_runtime import setup_run

from research_agent.agent import run_agent
from research_agent.costs import estimate, totals
from research_agent.providers import ProviderFailure
from research_agent.storage import read_json, write_text
from research_agent.tools import ResearchTools


def test_prices():
    usage = {
        "input_tokens": 1000,
        "output_tokens": 200,
        "input_tokens_details": {"cached_tokens": 400},
        "output_tokens_details": {"reasoning_tokens": 100},
    }
    cost = estimate("gpt-6.1-sol", usage)
    assert cost["usd"] == pytest.approx(0.00324)
    assert cost["rates"] == {"input": 2, "cached_input": 0.1, "output": 10}
    assert estimate("unknown", usage)["status"] == "Pricing unavailable"
    assert estimate("gpt-6.1-sol", None)["status"] == "Usage unavailable"


def test_timeout_success_and_reopen(tmp_path):
    directory, run, _, pages = setup_run(tmp_path)
    response = answer()
    response["usage"] = {"input_tokens": 100, "output_tokens": 20}
    model = Script(ProviderFailure("timed out", True, 0), response)
    run.settings.model = "gpt-6.1-sol"
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    run_agent(directory, run, model, tools)
    assert len(model.requests) == 2
    assert model.requests[0] == model.requests[1]
    assert run.model_calls == 1
    before = totals(directory)
    assert before["attempts"] == 2 and before["timeouts"] == 1
    assert before["usd"] == pytest.approx(0.0004)
    run_agent(directory, run, Script(), tools)
    assert totals(directory) == before
    assert read_json(directory, "debug/call-0001.response.json")["cost_estimate"][
        "rates"
    ]


@pytest.mark.parametrize("retryable,count", [(True, 2), (False, 1)])
def test_failure_bounds(tmp_path, retryable, count):
    directory, run, _, pages = setup_run(tmp_path)
    model = Script(
        *[ProviderFailure("connection failed", retryable, 0) for _ in range(3)]
    )
    with pytest.raises(RuntimeError, match="Progress saved"):
        run_agent(
            directory,
            run,
            model,
            ResearchTools(directory, run.inputs, run.settings, pages, run),
        )
    assert len(model.requests) == count
    assert run.model_calls == 1
    assert run.status != "complete"


def test_stop_prevents_retry(tmp_path):
    directory, run, _, pages = setup_run(tmp_path)

    class StopModel:
        calls = 0

        def generate(self, request):
            self.calls += 1
            write_text(directory, "conversation/stop", "")
            raise ProviderFailure("timed out", True, 1)

    model = StopModel()
    run_agent(
        directory,
        run,
        model,
        ResearchTools(directory, run.inputs, run.settings, pages, run),
    )
    assert model.calls == 1
    assert run.status == "stopped"
    assert totals(directory)["usd"] == 0


def test_incomplete_usage_saved(tmp_path):
    directory, run, _, pages = setup_run(tmp_path)
    run.settings.model = "gpt-6.1-sol"
    model = Script(
        {"status": "incomplete", "usage": {"input_tokens": 100, "output_tokens": 20}}
    )
    with pytest.raises(ValueError, match="incomplete"):
        run_agent(
            directory,
            run,
            model,
            ResearchTools(directory, run.inputs, run.settings, pages, run),
        )
    assert totals(directory)["usd"] == pytest.approx(0.0004)
    assert len(model.requests) == 1


def test_frozen_cost_followup_and_historical_readonly(tmp_path, monkeypatch):
    from research_agent import costs
    from research_agent.conversation import Message, submit
    from research_agent.storage import save_json

    directory, run, _, pages = setup_run(tmp_path)
    run.settings.model = "gpt-6.1-sol"
    response = answer()
    response["usage"] = {"input_tokens": 100, "output_tokens": 20}
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    run_agent(directory, run, Script(response), tools)
    monkeypatch.setitem(costs.PRICING, "gpt-6.1-sol", (4, 0.2, 20))
    assert totals(directory)["usd"] == pytest.approx(0.0004)
    submit(directory, Message(id="followup", text="Explain only"))
    run_agent(directory, run, Script(dict(response)), tools)
    assert totals(directory)["usd"] == pytest.approx(0.0012)
    saved = read_json(directory, "debug/call-0001.response.json")
    saved.pop("cost_estimate")
    save_json(directory, "debug/call-0001.response.json", saved)
    before = (directory / "debug/call-0001.response.json").read_bytes()
    assert totals(directory)["historical_repriced"] == 1
    assert totals(directory)["usd"] == pytest.approx(0.0016)
    assert (directory / "debug/call-0001.response.json").read_bytes() == before
