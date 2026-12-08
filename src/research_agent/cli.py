"""Command-line arguments and provider logging configuration."""

import argparse
import logging
from pathlib import Path


def configure_logging() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    for name in ("httpx", "httpcore", "openai", "firecrawl", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        description="Run orientation and research, or resume a saved run"
    )
    actions = result.add_subparsers(dest="action", required=True)
    start = actions.add_parser("start", help="Run orientation then research")
    for name in ("company", "product", "company-url", "product-url"):
        start.add_argument(f"--{name}", required=True)
    start.add_argument("--instructions", default="")
    start.add_argument(
        "--orientation-only", action="store_true", help="Stop after orientation"
    )
    resume = actions.add_parser("resume", help="Resume a new-format run")
    resume.add_argument("--run-id", required=True)
    resume.add_argument(
        "--max-model-calls", type=int, help="Explicit new total model-call allowance"
    )
    resume.add_argument(
        "--max-input-bytes",
        type=int,
        help="Explicit new serialized-request UTF-8 byte limit",
    )
    resume.add_argument(
        "--page-budget",
        type=int,
        help="Explicit new total research page-fetch allowance",
    )
    dashboard = actions.add_parser("dashboard", help="Read-only localhost dashboard")
    dashboard.add_argument("--run-id")
    dashboard.add_argument("--port", type=int, default=8765)
    research = actions.add_parser(
        "research", help="Explicitly continue a completed orientation into research"
    )
    research.add_argument("--run-id", required=True)
    for command in (start, research):
        for flag, default, help_text in (
            (
                "model-calls",
                30,
                "Additional research model calls (cumulative ceiling 1000)",
            ),
            (
                "page-budget",
                20,
                "Research page-fetch attempts, including failures (1-10000)",
            ),
            (
                "max-input-bytes",
                1_000_000,
                "Application request-size limit in UTF-8 bytes; not a context guarantee",
            ),
            ("index-result-limit", 20, "Default research index query page size (1-50)"),
        ):
            command.add_argument(
                f"--{flag}",
                type=int,
                default=default
                if command is start or flag in {"index-result-limit", "max-input-bytes"}
                else None,
                required=command is research
                and flag not in {"index-result-limit", "max-input-bytes"},
                help=help_text + (f"; default {default}" if command is start else ""),
            )
    for command in (start, resume, research, dashboard):
        command.add_argument(
            "--data-dir",
            type=Path,
            default=None,
            help="Data root (default RESEARCH_DATA_DIR or ./data)",
        )
    return result
