"""Terminal rendering for sanitized activity events."""

import json
from collections.abc import Mapping


def preview(value: object) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    # Keep page/profile bodies readable without dumping full documents into terminal.
    text = " ".join(text.split())
    return (
        text
        if len(text) <= 240
        else text[:240] + f"… ({len(text):,} characters; full content saved)"
    )


def terminal_event(kind: str, name: str, details: Mapping[str, object]) -> None:
    print(f"\n{kind} · {name}", flush=True)
    for key, value in details.items():
        print(f"  {key}: {preview(value)}", flush=True)
