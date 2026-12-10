"""USD estimates from reported usage; rates are frozen in each saved response."""

from pathlib import Path

from pydantic import JsonValue

from research_agent.storage import local_path, read_json

# Standard API USD/million, verified against the official model page 2026-12-08.
# https://developers.openai.com/api/docs/models/gpt-6.1-sol
PRICING = {"gpt-6.1-sol": (2.0, 0.10, 10.0)}


def estimate(model: str, usage: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(usage, dict):
        return {"status": "Usage unavailable"}
    incoming, outgoing = usage.get("input_tokens"), usage.get("output_tokens")
    details = usage.get("input_tokens_details")
    cached = details.get("cached_tokens", 0) if isinstance(details, dict) else 0
    if not all(type(v) is int for v in (incoming, outgoing, cached)):
        return {"status": "Usage unavailable"}
    assert (
        isinstance(incoming, int)
        and isinstance(outgoing, int)
        and isinstance(cached, int)
    )
    if not 0 <= cached <= incoming or outgoing < 0:
        return {"status": "Usage unavailable"}
    if model not in PRICING:
        return {"status": "Pricing unavailable"}
    input_rate, cache_rate, output_rate = PRICING[model]
    if model == "gpt-6.1-sol" and incoming > 272_000:
        input_rate, cache_rate, output_rate = (
            input_rate * 2,
            cache_rate * 2,
            output_rate * 1.5,
        )
    return {
        "status": "Estimated",
        "model": model,
        "rates": {
            "input": input_rate,
            "cached_input": cache_rate,
            "output": output_rate,
        },
        "usd": (
            (incoming - cached) * input_rate
            + cached * cache_rate
            + outgoing * output_rate
        )
        / 1_000_000,
    }


def totals(directory: Path) -> dict[str, JsonValue]:
    total = 0.0
    missing: set[str] = set()
    historical = 0
    for path in sorted(local_path(directory, "debug").glob("call-*.response.json")):
        response = read_json(directory, f"debug/{path.name}")
        cost = response.get("cost_estimate")
        if not isinstance(cost, dict):
            request = path.name.replace(".response.json", ".request.json")
            model = (
                read_json(directory, f"debug/{request}").get("model")
                if local_path(directory, f"debug/{request}").exists()
                else None
            )
            cost = estimate(str(model), response.get("usage"))
            historical += 1
        amount = cost.get("usd")
        if isinstance(amount, (int, float)):
            total += amount
        else:
            missing.add(str(cost.get("status", "Usage unavailable")))
    responses = {
        p.name.split(".")[0]
        for p in local_path(directory, "debug").glob("call-*.response.json")
    }
    attempts = [
        read_json(directory, f"debug/{p.name}")
        for p in local_path(directory, "debug").glob("call-*.attempt-*.json")
    ]
    for attempt in attempts:
        if attempt.get("status") not in {"response", "timed out"}:
            missing.add("Usage unavailable")
    accounted = responses | {f"call-{int(str(a['call'])):04d}" for a in attempts}
    if int(str(read_json(directory, "run.json").get("model_calls", 0))) > len(
        accounted
    ):
        missing.add("Usage unavailable")
    return {
        "usd": total,
        "missing": [str(item) for item in sorted(missing)],
        "historical_repriced": historical,
        "attempts": len(attempts),
        "timeouts": sum(a.get("status") == "timed out" for a in attempts),
    }
