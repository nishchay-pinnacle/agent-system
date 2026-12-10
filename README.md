# Local product research workspace

One research agent builds evidence-grounded campaign product understanding for an
informed client interview and later search-market research. It chooses research
order, depth, and the structure of `profile.md`, explaining consequential uncertainty.
There is no separate subject-matter stage, mandatory question index, or orientation
handoff for new runs.

## Launch

Requires Python 3.13, Node.js for frontend tests, and uv.

```bash
uv sync
cp .env.example .env
# Set OPENAI_MODEL explicitly and configure provider keys before executing research.
uv run python -m research_agent.main dashboard
```

Open [the local workspace](http://127.0.0.1:8765). Select an existing run, or choose
**New research** with company/product names and URLs, model, and budgets. Chat holds
messages and expandable activity; Knowledge holds documents, source evidence, and
prior document versions. Runs remain independent even when grouped under one company.
Starting/resuming research makes paid provider calls. Viewing saved work does not.

Use the sidebar icon beside the company heading to hide/show the entire sidebar;
the choice persists in this browser. **Delete run** asks for confirmation and moves
an inactive run into `data/trash/` (beside `runs/` for a custom data root). All documents,
sources, conversations, and checkpoints are preserved. Open **Trash** in the sidebar
and choose **Restore** to bring it back without starting execution. Stop active runs
and wait before deleting; runs locked by another process cannot be moved. Historical
view-only runs can also be moved to Trash and restored. There is no permanent-delete action.

CLI execution uses the same runtime:

```bash
uv run python -m research_agent.main start \
  --company Example --product Widget \
  --company-url https://example.com/ --product-url https://example.com/widget \
  --model-calls 30 --page-budget 20

uv run python -m research_agent.main resume --run-id orientation_YOUR_RUN_ID
# Explicitly increase total ceilings for saved work:
uv run python -m research_agent.main resume --run-id orientation_YOUR_RUN_ID \
  --max-model-calls 50 --page-budget 35 --max-input-bytes 1500000
```

`--data-dir` is supported on all commands; dashboard also accepts `--port` and
`--run-id`. Technical `orientation_` IDs remain unchanged. The old `research` command
and `--orientation-only` option are retired; new runs have one continuous workflow.

## Research tools and completion

- `read_page`: read a public HTML URL, including external pages; reuse cached
  evidence with stable source IDs. Failed captures are preserved and recoverable.
- `build_site_index`, `query_site_index`: optional company-site discovery and local
  filtering/pagination. Index entries are leads, not evidence. Missing indexes return
  guidance to build one or read a URL directly.
- `list_documents`, `read_document`, `write_document`: discover durable material,
  read documents or saved source evidence, and replace `profile.md` or Markdown
  files inside `artifacts/`. Writes validate citations and preserve prior versions.
- `wait_for_operator`: ask for needed operator input and pause. Ordinary answers
  can end with assistant text alone, without a tool call.
- `request_continuation`: ask for explicit additional model calls/page attempts.
- `finish_research`: identify saved `profile.md`, explain why it serves the purpose,
  and record consequential unresolved gaps. Completion binds to that profile revision.

The agent may write a provisional profile before retrieval or mapping. Optional notes
or interview questions can live under `artifacts/`; no extra document is required.
Documents are durable working material, not automatically injected memory: the agent
can discover/read them explicitly. All conversation history remains retained.

Substantive factual claims should cite saved `[S1]` references. Instructions distinguish
documented behavior, vendor claims, customer-specific accounts, and inference. Public
HTML URLs need not already be indexed or linked. Public-address and redirect checks,
source/capture hashes, HTML cleaning, and safe rendering remain enforced. There is no
general web search, PDF/media processing, or additional retrieval provider.

Finishing requires a nonempty saved profile, valid source references, and a nonempty
explanation. It does not require fixed headings, a citation count, a site index, or
closure of every uncertainty. Exhaustion/failure remains incomplete, not successful.

## Communication and execution

Messages are saved before acknowledgement and included in order at the next model
request boundary. A message submitted during a call has not reached that call.
Retry IDs survive refresh, and successful sends do not erase newer drafts. Activity
and citations remain available while polling; full document bodies load on opening.

**Send** starts execution from idle, waiting, stopped, or completed states, using the
saved conversation and research. While working, messages enter the next model request.
There is no separate Resume/Follow up button. Ask “continue researching” to continue,
or “explain what you found; don't continue researching” for an answer-only turn.
The CLI `resume` command remains available.

Execution shows **Working**, **Waiting for your reply**, or **Idle**, with stopping,
interrupted, and error details when relevant. Research completion is separate: asking
a question keeps the profile completed. Editing the profile makes the earlier completion
apply only to its prior revision until explicitly finished again. A text-only answer
ends execution without marking unfinished research complete. Progress text accompanies
a tool action to continue work; explicit completion shows its summary and gaps in Chat.

**Stop** prevents the next model/tool action and interrupts budget waiting. It cannot
cancel an in-flight provider call. Earlier queued messages remain saved but do not
restart execution; a genuinely new message sent afterward starts again once the
worker safely exits. Duplicate message retries never start another execution.
Browser refresh/closure does not own workers, and server restart starts no paid work.
Send a new message or use CLI resume to continue interrupted work explicitly.

Continuation decisions appear in Chat. Approvals add to call/page ceilings; CLI
resume overrides set total ceilings. Byte and output limits are separate. The
request-size limit counts complete compact UTF-8 JSON, including tools, all history,
and opaque reasoning; it is not a guarantee of fitting a model context. No history
compaction, truncation, or tokenizer reserve is applied.

## Configuration

| Setting | Default | Purpose |
| --- | --- | --- |
| `OPENAI_MODEL` | required | Exact Responses API model; no fallback |
| `OPENAI_API_KEY`, `FIRECRAWL_API_KEY` | required to execute | Provider credentials |
| `RESEARCH_DATA_DIR` | `data` | Data root |
| `RESEARCH_MAX_MODEL_CALLS` | 30 | Unified model-call ceiling; `start --model-calls` overrides |
| `start --page-budget` | 20 | Unified external page-fetch attempts |
| `RESEARCH_MAX_INPUT_BYTES` | 1000000 | Complete request byte limit; CLI override available |
| `RESEARCH_OUTPUT_TOKENS` | 16000 | Per-response output ceiling |
| `RESEARCH_TIMEOUT_SECONDS` | 120 | Provider timeout |
| `RESEARCH_MAP_LIMIT` | 5000 | Maximum mapping results |
| `--index-result-limit` | 20 | Local index query page size |

Logical model/fetch attempts reserve budget before the call, including failures.
Cached evidence reads do not consume page attempts. Mapping has separate usage
accounting and does not scrape pages. OpenAI retries once; Firecrawl permits two
SDK attempts per logical request. Usage totals use reported provider tokens only.

## Persistence and compatibility

New runs use **version 4**, stage `product_research`, under `data/runs/<run_id>/`.
Versions 1–3 are **view-only**: profiles, sources, conversation, and historical
`questions.json` remain readable. They cannot resume with changed tools/instructions.
No old checkpoints, sources, or conversations are migrated or reset. Older
installations may contain `data/jobs/`; preserve it. Current code uses `data/runs/`.

`system.md` and `user.json` freeze the run instructions/inputs. Existing version-4
runs keep their original prompts, including any older communication instructions.
The new Send/Stop and text-only execution support also works with their checkpoints,
but create a fresh run to test the updated agent instructions. No prompts are overwritten.
New interaction checkpoints carry forward history; outstanding interrupted calls receive
an explicit interruption result before new operator instructions are considered. `checkpoints.sqlite`
stores transcript references. Required response/tool/budget records still live under
`debug/`; they are not disposable diagnostics. Per-call and per-turn request copies
remain intentionally unconsolidated. `conversation/inbox.sqlite` records durable
message receipt/inclusion; interaction checkpoints retain full previous history.

Sources and captures remain immutable under `sources/`, with `source_index.json`
providing stable IDs. Optional `site_index.json` supplies discovery. Replacing a
document archives its prior content hash under `versions/`; nested artifact paths
are encoded without flattening collisions. `research/completion.json` records the
profile hash, explanation, unresolved gaps, and interaction number. Its old revisions
are preserved too. Existing historical version paths remain readable.

## Code layout

| Module | Ownership |
| --- | --- |
| `agent.py` | Single model/tool loop and checkpoint recovery |
| `lifecycle.py` | Frozen instructions and budget continuation |
| `requests.py`, `providers.py` | Full-history requests, tool schemas, SDK boundaries |
| `tools.py`, `sources.py`, `artifacts.py` | Dispatch; retrieval/integrity; documents/completion |
| `models.py`, `storage.py`, `urls.py` | Schemas; atomic storage/versioning/locks; URL validation |
| `conversation.py`, `workspace.py` | Durable messages; local worker lifecycle |
| `events.py`, `terminal.py` | Sanitized recording; CLI presentation |
| `dashboard.py` | Local HTTP API, explicit file access, safe Markdown |
| `static/dashboard.js` | Run/view selection and one polling loop |
| `static/chat.js` | Messages, activity, drafts, execution controls |
| `static/knowledge.js` | Documents, citations, filtering, versions |
| `static/navigation.js` | Run sidebar and research setup |

Fortanix reference Markdown is under `examples/reference/fortanix/`, not executable
source. No framework, bundler, database service, or external queue is required.

## Verification

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src/research_agent
uv run pytest
node tests/dashboard_polling.cjs
node tests/workspace_messages.cjs
node tests/dashboard_navigation.cjs
```

Tests use fake providers and temporary storage, with real SQLite checkpoints. Live
paid research is separate and requires explicit authorization.

Model estimates and retries: the header shows reported tokens and estimated USD.
Provider attempts and retry failures remain visible in chat activity. `src/research_agent/costs.py` contains exact
model IDs and standard USD-per-million rates. New response records freeze their
applied rates; historical responses are estimated read-only using current rates
with that provenance retained in the API. When no estimate is available, the header
says so. Cached input
is subtracted from ordinary input; reasoning output is not charged twice.
Timeouts without usage contribute $0 by product policy, not a billing guarantee.
Estimates exclude Firecrawl, cache-write surcharges and nonstandard service tiers.

Each logical call allows two provider attempts total (SDK retries disabled).
Only transient transport, timeout, rate-limit and server errors retry, with at
most five seconds of interruptible backoff. Stop prevents a subsequent attempt.
Failures preserve progress; Send or explicit CLI resume can start a new sequence.
Restart alone never does. Calls remains the logical allowance counter; attempts
are recorded separately under `debug/call-NNNN.attempt-N.json`.

Attach client material with **Attach files**, optionally add a message, then Send.
Selection alone does not upload or start work. Attachment-only sends are supported;
ask explicitly if you want the profile updated. Unsent file drafts are kept locally
in this browser (IndexedDB); failed or uncertain sends retain their retry identity.
Uploads stay with the run through restart and Trash/Restore. Knowledge shows the
original filename, type, citation ID and optional agent-assigned display title.

Local extraction supports UTF-8 `.txt`/`.md`, text-based `.pdf`, and `.docx` (pypdf
and python-docx). Limits: 5 files/message, 5 MiB/file, 1,000,000 extracted characters/file,
300 PDF pages, and 20 MiB expanded DOCX content/PDF page stream. No silent truncation,
OCR, audio, spreadsheets, or cloud import. Encrypted/unreadable and textless PDFs
are rejected. PDF page markers and DOCX explicit page breaks are retained; extraction
limitations (including omitted images and DOCX headers/comments) appear in Knowledge.
`read_document` returns bounded character ranges (12,000 default, 24,000 maximum)
with continuation positions; full source bodies are fetched only when opened.
`read_page` remains public HTML-only. Existing frozen run prompts are unchanged;
new runs get the upload guidance, and attachment messages include reading references.
