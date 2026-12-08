# Company research agent

One local agent reads the starting company/product pages, saves a provisional
profile and a small question index, maps the site, then automatically continues
into HTML research. Questions are dynamically prioritized; a source can inform
any question, including inactive ones. All exchanges survive handoff and resume.

## Setup

Requires Python 3.13 and uv:

```bash
uv sync --locked
# Create a template only if .env does not already exist:
test -e .env || cp .env.example .env
```

Set `OPENAI_API_KEY`, `FIRECRAWL_API_KEY`, and `OPENAI_MODEL` in `.env`. The exact
model must support Responses API strict tools and encrypted reasoning replay.
There is no default model or fallback. Shell variables take precedence over `.env`.

## Start and resume

These commands use paid APIs when valid credentials are configured:

```bash
uv run python -m research_agent.main start \
  --company "Example Company" --product "Example Product" \
  --company-url "https://example.com/" \
  --product-url "https://example.com/product"

uv run python -m research_agent.main resume --run-id orientation_YOUR_RUN_ID
```

`start --orientation-only` stops after the initial profile, question index, and
site map. Identical starting URLs are read once. To explicitly continue a completed
version-3 orientation:

```bash
uv run python -m research_agent.main research --run-id orientation_YOUR_RUN_ID \
  --model-calls 30 --page-budget 20 --max-input-bytes 1000000
```

The model-call and page-budget flags are required for explicit research.
`--max-input-bytes` defaults to 1,000,000 on start and research. These flags
apply to research; orientation uses environment settings.
`--index-result-limit` defaults to 20. Model-call allowances are additional at
transition (maximum cumulative ceiling 1000); page budgets include failed fetches
but exclude cached reuse and SDK retries. Resume overrides are total ceilings:

```bash
uv run python -m research_agent.main resume --run-id orientation_YOUR_RUN_ID \
  --max-model-calls 60 --page-budget 30 --max-input-bytes 2000000
```

The complete assembled request—including instructions, all retained exchanges,
tool definitions, and encrypted reasoning—is serialized as compact JSON and
measured in UTF-8 bytes. `max_input_bytes` defaults to **1,000,000 bytes**; configure
orientation with `RESEARCH_MAX_INPUT_BYTES`, research with `--max-input-bytes`, and
resume with the same flag. This is an application size limit, **not a guarantee
that the request fits the model context**. There is no tokenizer or reasoning-token
reserve. Actual input/output token metrics still come from API responses.

All history is retained. Exceeding the byte limit or receiving a provider context-
limit error leaves the run incomplete with saved progress. No compaction, silent
truncation, or automatic deferral of questions occurs.

## Research behavior

`update_questions` saves the full ordered question index and active open question.
The active question guides source selection, not what may be learned. Record useful
evidence for every affected question, including clearly labeled, cited inference.
Question order expresses priority. Answers are documented, inferred, or mixed.
Updates cannot omit existing question IDs. To merge, retain the original question
with status `merged`, set `merged_into` to a distinct non-merged question, and give
a `closure_reason`. Its evidence remains saved; the surviving question must be
answered or deferred before completion.

Assess only relevant, successfully read sources. Three distinct consecutive pages
without progress permit `needs_interview`; useful evidence resets that question's
streak. Duplicate assessments and failed/blocked reads cannot inflate the count.
Earlier deferral requires explaining exhausted plausible public leads. Use
“unresolved through public research.” Later evidence can reopen or answer questions.
Interview questions are a subset of this index, not a separate artifact.

`query_site_index` matches any search term across URL/title/description, ranked by
number of matched terms then URL. `required_phrase` requires an exact substring;
`url_contains` filters the entire decoded URL. Empty search browses. Pagination
reports counts and saved-source status; querying never scrapes pages.

`read_page` returns complete cleaned HTML evidence and a stable run-local source ID
such as `S1`. Repeated reads reuse it. Cite claims as `[S1]` in profiles and answers.
Reads remain limited to indexed/linked company pages and resources directly linked
from company evidence. No external search, additional agents, or PDF/media work.

`finish_research` validates the supplied final profile, question index, and reason,
saves both artifacts, and then records completion. No open questions are allowed.
Reference checks establish source existence/integrity, not factual truth.

## Local dashboard

```bash
uv run python -m research_agent.main dashboard
# Optional: --run-id orientation_YOUR_RUN_ID --port 8765 --data-dir data
```

Open [localhost workspace](http://127.0.0.1:8765). The server owns local worker
threads, so closing or refreshing a browser does not stop research. Configure the
same provider credentials as the CLI before using **New research** or **Resume /
follow up**. These actions can make paid API calls. Select an existing run in the
sidebar; starting a run uses the existing company/product inputs and budgets.

The sidebar groups independent runs under their saved company names, with product
scope, dates, and status. “Research this company” prefills the existing company;
it creates a separate run. Technical IDs remain in the header and run tooltips.

**Chat** combines durable operator messages, assistant replies, and expandable
model/tool activity. Sending saves a message before acknowledgement. Active research
includes messages in order at the next model-call boundary; a request already in
flight cannot receive them. “Included in request” identifies a reserved model
attempt, not proof the provider processed it. Repeated submissions use the same
message ID. Drafts and uncertain submissions survive browser refresh locally.

Use **Resume / follow up** after stopping or completion. An agent's explicit
`wait_for_operator` pauses without completing research; sending an answer resumes
that wait. Progress-only text continues research. Completed research can answer
questions without scraping or rewriting artifacts, or perform requested follow-up
research in the same retained conversation. Existing research rules still apply.

**Stop** prevents another model/tool action at the next safe boundary. An ongoing
provider call may finish and be charged; its saved response is reused on resume.
Stop also exits continuation waiting. The server never launches work automatically
after application restart: interrupted work is shown as paused and requires Resume.
Only one execution holds a run's existing filesystem lock.

Execution controls sit beside the Chat composer; Knowledge keeps the full reading
area. Drafts, expanded activity, and reading position are retained per run. A send
acknowledgement clears only the draft that was sent, preserving newer typing.

Continuation requests appear in Chat with editable additional call/page allowances.
Approval does not change byte limits. If execution is inactive, approve then Resume.
CLI resume overrides remain available for total ceilings and the input byte limit.

**Knowledge** has a locally filtered artifact/source browser and a dedicated reading
pane. Prior artifact versions are available from the current document. Click a
citation to open its source. Full document bodies are fetched only when opened;
source hashes are checked. Open documents update when changed, preserving scroll.
Question/interview information is available in the saved question index. Additional
root Markdown and `artifacts/` Markdown/text/JSON documents are listed automatically.
Raw captures, credentials, instructions, checkpoints, and diagnostics are not served.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `OPENAI_MODEL` | required | Exact provider model |
| `OPENAI_API_KEY`, `FIRECRAWL_API_KEY` | required for research | Provider credentials |
| `RESEARCH_DATA_DIR` | `data` | Data root; CLI `--data-dir` overrides |
| `RESEARCH_MAX_MODEL_CALLS` | `12` | Orientation model-call ceiling |
| `RESEARCH_MAX_INPUT_BYTES` | `1000000` | Complete serialized-request UTF-8 byte limit |
| `RESEARCH_OUTPUT_TOKENS` | `16000` | Maximum output tokens |
| `RESEARCH_TIMEOUT_SECONDS` | `120` | Provider attempt timeout |
| `RESEARCH_MAP_LIMIT` | `5000` | Discovery entry limit |

Old token-limit and encoding settings are removed, not reinterpreted as bytes. OpenAI
retries once; Firecrawl permits two total attempts. No outer retry loop is added.
Logical reservations count failures, while SDK retries may incur extra charges.

## Saved artifacts and compatibility

Runs live in `data/runs/<run_id>/`:

- `run.json` (version 3), `profile.md`, `questions.json`, `source_index.json`, and
  `site_index.json`: state, findings, priorities, source IDs, and discovery leads.
- `sources/`: complete cleaned Markdown, captures, hashes, and failed captures.
- `events.jsonl`: sanitized activity events used for incremental dashboard polling.
- `debug/`: requests, responses, full tool results, usage, request byte size, failures.
  Turn response/tool/budget records are required conversation history referenced by
  checkpoints, not disposable logs. Per-call requests duplicate per-turn requests;
  call responses also retain provider metadata and usage. Paths remain unchanged.
- `checkpoints.sqlite`, `research/checkpoints.sqlite`: same run ID, transcript
  references rather than large payloads. Research starts with orientation history.
- `system.md`, `user.json`, `research/start.json`, `research/user.json`: frozen
  instructions and durable handoff references. `research/completion.json` records
  successful completion after final artifact writes.

Version-1/2 runs remain untouched and viewable with unavailable fields labeled, but
cannot resume under the new schemas or frozen prompts. Start a new run; there is
no automatic migration. `.env`, `.venv`, and `data/` are ignored. Run artifacts
contain private research/transcripts; only one writer may hold a run's local lock.

Older installations may contain `data/jobs/`. Current code uses `data/runs/`;
there is no automatic migration. Preserve older data.

Workspace additions are optional on version-3 runs: `interaction=0`, `waiting=false`,
and `followup=false` retain their old meaning when absent. `conversation/inbox.sqlite`
holds ordered, idempotent operator messages and their first request inclusion;
`conversation/operator-*.json` holds replayable user messages. Follow-up sessions
have separate checkpoints and full history references under `conversation/<stage>-session-N/`.
Existing `debug/` transcript references remain required and are never migrated.
`versions/` preserves prior profile, question, and completion content by hash.

## Code layout

| Module | Responsibility |
| --- | --- |
| `main.py`, `cli.py` | CLI orchestration, arguments, logging |
| `agent.py` | Model/tool loop and LangGraph checkpoints |
| `lifecycle.py` | Frozen instructions, stage transitions, continuation decisions |
| `requests.py`, `providers.py` | Full-history requests/tool schemas; SDK boundaries |
| `tools.py` | Stage-specific argument validation and dispatch |
| `sources.py` | Retrieval, caching, discovery, URL permissions, citation integrity |
| `artifacts.py` | Profiles, questions, completion validation and writes |
| `models.py`, `storage.py`, `urls.py` | Pydantic schemas; local files/locks/counters; URL validation |
| `events.py`, `terminal.py` | Shared sanitized activity and usage; terminal rendering |
| `dashboard.py`, `workspace.py`, `static/` | Local HTTP API, per-run workers, Chat/Knowledge frontend |
| `conversation.py` | Durable message inbox, delivery accounting, stop boundaries |

The frontend uses native ES modules: `dashboard.js` owns selection and polling,
`chat.js` owns conversation and execution controls, `knowledge.js` owns documents
and citations, and `navigation.js` owns the sidebar and research setup form.
Modules receive snapshots and callbacks; they do not share mutable application state.

Prompts and runtime skills remain under `src/research_agent/`. Fortanix reference
Markdown lives under `examples/reference/fortanix/` and is not loaded at runtime.
Full-history retention tests are in `tests/test_history.py`.

## Verification

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src/research_agent
uv run pytest
# Standalone scheduler regression (Node.js; no packages):
node tests/dashboard_polling.cjs
node tests/workspace_messages.cjs
node tests/dashboard_navigation.cjs
```

Tests use fake providers and temporary files with real SQLite persistence. They
make no paid calls. See [docs/design.md](docs/design.md) for recovery details.
