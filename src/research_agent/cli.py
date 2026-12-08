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
        description="Run product research or resume saved work"
    )
    actions = result.add_subparsers(dest="action", required=True)
    start = actions.add_parser("start", help="Start continuous product research")
    for name in ("company", "product", "company-url", "product-url"):
        start.add_argument(f"--{name}", required=True)
    start.add_argument("--instructions", default="")
    start.add_argument(
        "--model-calls",
        type=int,
        help="Total model-call allowance (default RESEARCH_MAX_MODEL_CALLS or 30)",
    )
    start.add_argument(
        "--page-budget",
        type=int,
        default=20,
        help="Total external page-fetch attempts, including failures (default 20)",
    )
    start.add_argument(
        "--max-input-bytes",
        type=int,
        help="Complete UTF-8 request byte limit (default RESEARCH_MAX_INPUT_BYTES or 1000000)",
    )
    start.add_argument("--index-result-limit", type=int, default=20)
    resume = actions.add_parser(
        "resume", help="Resume a version-4 product-research run"
    )
    resume.add_argument("--run-id", required=True)
    resume.add_argument(
        "--max-model-calls", type=int, help="Explicit new total model-call allowance"
    )
    resume.add_argument(
        "--max-input-bytes",
        type=int,
        help="Explicit new complete UTF-8 request byte limit",
    )
    resume.add_argument(
        "--page-budget", type=int, help="Explicit new total page-fetch allowance"
    )
    dashboard = actions.add_parser("dashboard", help="Local Chat/Knowledge workspace")
    dashboard.add_argument("--run-id")
    dashboard.add_argument("--port", type=int, default=8765)
    for command in (start, resume, dashboard):
        command.add_argument(
            "--data-dir",
            type=Path,
            default=None,
            help="Data root (default RESEARCH_DATA_DIR or ./data)",
        )
    return result
