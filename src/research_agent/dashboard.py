"""Localhost dashboard with saved continuation decisions; no provider calls."""

import hashlib
import json
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from bs4 import BeautifulSoup
from markdown_it import MarkdownIt
from pydantic import JsonValue

from research_agent.artifacts import profile_is_complete
from research_agent.conversation import Message, messages
from research_agent.costs import totals
from research_agent.evidence import validate_upload
from research_agent.models import ContinuationDecision, Run
from research_agent.storage import (
    JSON_OBJECT,
    local_path,
    read_json,
    run_directory,
    save_json,
    trash_directory,
)
from research_agent.uploads import UploadError
from research_agent.workspace import StartRequest, Workspace


def render_profile(content: str) -> str:
    # CommonMark escapes raw HTML and rejects unsafe link schemes. Tables are
    # already supported by the installed parser; no frontend dependency needed.
    rendered = MarkdownIt("commonmark", {"html": False}).enable("table").render(content)
    soup = BeautifulSoup(rendered, "html.parser")
    for image in soup.find_all("img"):
        image.replace_with(str(image.get("alt", "")))
    for link in soup.find_all("a", href=True):
        href = str(link["href"])
        if urlsplit(href).scheme not in {"http", "https", "mailto"}:
            link.unwrap()
        else:
            link["rel"] = "noopener noreferrer"
            link["target"] = "_blank"
    return str(soup)


def state(directory: Path, *, bodies: bool = True) -> dict[str, JsonValue]:
    def optional(name: str) -> dict[str, JsonValue] | None:
        return (
            read_json(directory, name) if local_path(directory, name).exists() else None
        )

    calls: list[JsonValue] = []
    for path in sorted(local_path(directory, "debug").glob("call-*.response.json")):
        calls.append(read_json(directory, f"debug/{path.name}").get("usage"))
    sources: list[JsonValue] = []
    index = optional("source_index.json") or {}
    for path in sorted(local_path(directory, "sources").glob("s_*.json")):
        if path.name.endswith(".capture.json") or ".failed-" in path.name:
            continue
        metadata = read_json(directory, f"sources/{path.name}")
        reference = f"sources/{path.stem}.md"
        if not local_path(directory, reference).exists():
            continue
        sources.append(
            {
                "id": next(
                    (
                        k
                        for k, v in index.items()
                        if v == metadata.get("identity", metadata.get("requested_url"))
                    ),
                    path.stem,
                ),
                "url": metadata.get("requested_url"),
                "kind": metadata.get("kind", "web"),
                "original_filename": metadata.get("original_filename"),
                "file_type": metadata.get("file_type"),
                "limitations": metadata.get("limitations", []),
                "title": metadata.get("title"),
                "reference": reference,
                **(
                    {"content": local_path(directory, reference).read_text()}
                    if bodies
                    else {}
                ),
            }
        )
    profile = local_path(directory, "profile.md")
    profile_text = profile.read_text() if bodies and profile.exists() else None
    return {
        "run": read_json(directory, "run.json"),
        "research_complete": profile_is_complete(directory),
        "model_cost": totals(directory),
        "questions": optional("questions.json") if bodies else None,
        "context": optional("debug/context.json"),
        "firecrawl": optional("debug/firecrawl-counts.json"),
        "calls": calls,
        "profile": profile_text,
        "profile_html": render_profile(profile_text)
        if profile_text is not None
        else None,
        "sources": sources,
    }


def artifact_names(directory: Path) -> list[str]:
    # Only readable research documents, never raw captures, prompts or diagnostics.
    names = [
        p.name
        for p in directory.iterdir()
        if p.is_file()
        and not p.is_symlink()
        and (p.suffix == ".md" and p.name != "system.md" or p.name == "questions.json")
    ]
    for folder in ("artifacts", "versions"):
        names.extend(
            str(p.relative_to(directory))
            for p in local_path(directory, folder).rglob("*")
            if p.is_file()
            and not p.is_symlink()
            and (folder == "versions" or p.suffix in {".md", ".txt", ".json"})
        )
    names.extend(
        str(p.relative_to(directory))
        for p in local_path(directory, "sources").glob("s_*.md")
        if p.is_file() and not p.is_symlink()
    )
    return sorted(names)


def events(directory: Path, offset: int) -> dict[str, JsonValue]:
    path = local_path(directory, "events.jsonl")
    if not path.exists():
        return {"events": [], "offset": 0}
    result: list[JsonValue] = []
    with path.open("rb") as handle:
        handle.seek(min(max(0, offset), path.stat().st_size))
        while line := handle.readline():
            if not line.endswith(b"\n"):
                handle.seek(-len(line), 1)
                break
            record = json.loads(line)
            if record.get("kind") == "Assistant":
                record["html"] = render_profile(str(record.get("name", "")))
            result.append(record)
        return {"events": result, "offset": handle.tell()}


def run_metadata(root: Path) -> list[dict[str, JsonValue]]:
    result: list[dict[str, JsonValue]] = []
    if not root.exists():
        return result
    for path in sorted(root.iterdir()):
        if not path.is_dir() or path.is_symlink() or not (path / "run.json").is_file():
            continue
        try:
            saved = read_json(path, "run.json")
            inputs = saved.get("inputs")
            inputs = inputs if isinstance(inputs, dict) else {}
            stamp = path.stat()
            created = getattr(stamp, "st_birthtime", stamp.st_mtime)
            event_path = local_path(path, "events.jsonl")
            if event_path.is_file():
                # The first event survives file copies and later run.json rewrites.
                with event_path.open() as handle:
                    first = handle.readline()
                try:
                    created = datetime.fromisoformat(
                        json.loads(first)["time"]
                    ).timestamp()
                except (ValueError, KeyError, TypeError):
                    pass
            result.append(
                {
                    "id": path.name,
                    "company": inputs.get("company") or "Older research",
                    "product": inputs.get("product") or "Research run",
                    "company_url": inputs.get("company_url"),
                    "status": saved.get("status") or "Unknown",
                    "created": created,
                }
            )
        except (ValueError, OSError):
            result.append(
                {
                    "id": path.name,
                    "company": "Unavailable metadata",
                    "product": "Saved run",
                    "status": "unavailable",
                }
            )
    return result


def handler(root: Path, selected: str | None) -> type[BaseHTTPRequestHandler]:
    workspace = Workspace(root)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            if urlsplit(self.path).path not in {
                "/api/continuation",
                "/api/message",
                "/api/start",
                "/api/resume",
                "/api/stop",
                "/api/delete",
                "/api/restore",
            }:
                self.send_error(501)
                return
            assert isinstance(self.server, ThreadingHTTPServer)
            host = self.headers.get("Host", "")
            if (
                host
                not in {
                    f"127.0.0.1:{self.server.server_port}",
                    f"localhost:{self.server.server_port}",
                }
                or self.headers.get("Origin") != f"http://{host}"
            ):
                self.send_error(403)
                return
            try:
                if self.headers.get("Content-Type") != "application/json":
                    raise ValueError("Expected JSON")
                length = int(self.headers.get("Content-Length", "0"))
                if (
                    not 0
                    < length
                    <= (
                        36_000_000
                        if urlsplit(self.path).path == "/api/message"
                        else 32768
                    )
                ):
                    raise ValueError("Invalid body size")
                query = parse_qs(urlsplit(self.path).query)
                raw = self.rfile.read(length)
                action = urlsplit(self.path).path
                if action == "/api/start":
                    run_id = workspace.create(StartRequest.model_validate_json(raw))
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"run_id": run_id}).encode())
                    return
                run_id = query.get("run", [selected or ""])[0]
                directory = run_directory(root, run_id)
                if action in {"/api/delete", "/api/restore"}:
                    body = JSON_OBJECT.validate_json(raw)
                    if action == "/api/delete":
                        if body != {"confirm": run_id}:
                            raise ValueError("Explicit run confirmation required")
                        workspace.delete(run_id)
                    else:
                        if body:
                            raise ValueError("Unexpected restore arguments")
                        workspace.restore(run_id)
                    self.send_response(204)
                    self.end_headers()
                    return
                if not local_path(directory, "run.json").is_file():
                    raise ValueError("Unknown run")
                if read_json(directory, "run.json").get("version") != 4:
                    raise ValueError("Historical run is view-only")
                if action != "/api/continuation":
                    if action == "/api/message":
                        workspace.receive(run_id, Message.model_validate_json(raw))
                    elif action == "/api/resume":
                        workspace.resume(run_id)
                    else:
                        workspace.stop(run_id)
                    self.send_response(204)
                    self.end_headers()
                    return
                decision = ContinuationDecision.model_validate_json(raw)
                # Serialize decision writes with removal; never recreate a trashed run.
                with workspace.lock:
                    run = Run.model_validate(read_json(directory, "run.json"))
                    pending = run.continuation
                    if (
                        pending is None
                        or pending.status != "pending"
                        or pending.request_id != decision.request_id
                    ):
                        raise ValueError("No matching pending request")
                    if decision.approve and (
                        run.settings.max_model_calls + decision.additional_calls > 1000
                        or run.research_page_budget + decision.additional_pages > 10000
                    ):
                        raise ValueError("Allowance exceeds supported limits")
                    save_json(
                        directory, "continuation-decision.json", decision.model_dump()
                    )
                if decision.approve:
                    workspace.approved(run_id)
            except UploadError as exc:
                error_body = json.dumps({"error": str(exc)}).encode()
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(error_body)))
                self.end_headers()
                self.wfile.write(error_body)
                return
            except RuntimeError:
                self.send_error(409, "Run is active or locked; stop it and wait")
                return
            except (ValueError, OSError):
                self.send_error(400, "Invalid or unavailable run action")
                return
            self.send_response(204)
            self.end_headers()

        def do_GET(self) -> None:
            # Reject DNS rebinding and cross-origin reads; bind only IPv4 localhost.
            assert isinstance(self.server, ThreadingHTTPServer)
            if self.headers.get("Host") not in {
                f"127.0.0.1:{self.server.server_port}",
                f"localhost:{self.server.server_port}",
            }:
                self.send_error(403)
                return
            parsed = urlsplit(self.path)
            query = parse_qs(parsed.query)
            try:
                if parsed.path in {
                    "/dashboard.js",
                    "/chat.js",
                    "/knowledge.js",
                    "/navigation.js",
                    "/dashboard.css",
                }:
                    body = (
                        files("research_agent")
                        .joinpath("static" + parsed.path)
                        .read_bytes()
                    )
                    content_type = (
                        "text/javascript" if parsed.path.endswith(".js") else "text/css"
                    )
                elif parsed.path == "/":
                    body = (
                        files("research_agent")
                        .joinpath("static/dashboard.html")
                        .read_bytes()
                    )
                    content_type = "text/html; charset=utf-8"
                else:
                    data: object
                    if parsed.path == "/api/runs":
                        data = {
                            "selected": selected,
                            "metadata": [
                                {**entry, "active": workspace.active(str(entry["id"]))}
                                for entry in run_metadata(root)
                            ],
                            "runs": sorted(
                                p.name
                                for p in root.iterdir()
                                if p.is_dir()
                                and not p.is_symlink()
                                and (p / "run.json").is_file()
                            )
                            if root.exists()
                            else [],
                        }
                    elif parsed.path == "/api/trash":
                        data = {"runs": run_metadata(trash_directory(root))}
                    elif parsed.path in {"/api/state", "/api/events", "/api/document"}:
                        directory = run_directory(
                            root, query.get("run", [selected or ""])[0]
                        )
                        if parsed.path == "/api/events":
                            data = events(directory, int(query.get("offset", ["0"])[0]))
                        elif parsed.path == "/api/document":
                            name = query.get("name", [""])[0]
                            if name not in artifact_names(directory):
                                raise ValueError("Unknown document")
                            text = local_path(directory, name).read_text()
                            if name.startswith("sources/"):
                                metadata = read_json(
                                    directory, name.removesuffix(".md") + ".json"
                                )
                                if metadata.get("kind") == "upload":
                                    validate_upload(
                                        directory, str(metadata["identity"])
                                    )
                                if hashlib.sha256(
                                    text.encode()
                                ).hexdigest() != metadata.get("cleaned_sha256"):
                                    raise ValueError("Source integrity check failed")
                            plain_upload = (
                                name.startswith("sources/")
                                and metadata.get("kind") == "upload"
                                and metadata.get("file_type") != "md"
                            )
                            data = {
                                "name": name,
                                "content": text,
                                "html": render_profile(text)
                                if not plain_upload
                                and (
                                    name.endswith(".md")
                                    or name.startswith("versions/")
                                    and unquote(name.split("/")[1]).endswith(".md")
                                )
                                else None,
                            }
                        else:
                            data = state(directory, bodies=False)
                            saved_run = read_json(directory, "run.json")
                            data["execution_compatible"] = (
                                saved_run.get("version") == 4
                                and saved_run.get("stage") == "product_research"
                            )
                            data["compatibility_message"] = (
                                ""
                                if data["execution_compatible"]
                                else "This historical run is view-only. Start a new product-research run; its saved evidence and conversation are preserved."
                            )
                            data["messages"] = list(messages(directory))
                            data["active"] = workspace.active(directory.name)
                            data["stopping"] = local_path(
                                directory, "conversation/stop"
                            ).exists()
                            data["artifacts"] = list(artifact_names(directory))
                            data["revisions"] = {
                                name: str(
                                    local_path(directory, name).stat().st_mtime_ns
                                )
                                for name in artifact_names(directory)
                            }
                    else:
                        self.send_error(404)
                        return
                    body = json.dumps(data, ensure_ascii=False).encode()
                    content_type = "application/json"
            except (ValueError, OSError):
                self.send_error(400, "Invalid or unavailable run artifact")
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'none'; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

    return Handler


def serve(root: Path, run_id: str | None = None, port: int = 8765) -> None:
    if run_id:
        run_directory(root, run_id)
    with ThreadingHTTPServer(("127.0.0.1", port), handler(root, run_id)) as server:
        print(f"Dashboard: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
