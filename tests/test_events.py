"""Activity can be recorded without terminal presentation."""

import json
from pathlib import Path

import pytest

from research_agent.events import Activity


def test_recording_without_terminal_preserves_order_and_redaction(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    activity = Activity(tmp_path, present=None)
    activity.event(
        "Tool",
        "read_page",
        {"url": "https://example.com/", "nested": [{"api_key": "private"}]},
    )
    activity.event("Paused", "Awaiting dashboard continuation approval")
    records = [
        json.loads(line)
        for line in (tmp_path / "events.jsonl").read_text().splitlines()
    ]
    assert [(r["kind"], r["name"]) for r in records] == [
        ("Tool", "read_page"),
        ("Paused", "Awaiting dashboard continuation approval"),
    ]
    assert records[0]["details"] == {
        "url": "https://example.com/",
        "nested": [{"api_key": "[redacted]"}],
    }
    assert records[1]["details"] == {}
    assert all(set(r) == {"time", "kind", "name", "details"} for r in records)
    assert not capsys.readouterr().out
