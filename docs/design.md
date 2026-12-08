# Company research design

One agent runs orientation and research using the existing model → tool LangGraph
loop in `agent.py`. `main.py` coordinates commands; `lifecycle.py` handles frozen
instructions, automatic/explicit handoff, and continuation decisions. `requests.py`
assembles full history; `providers.py` owns SDK calls. `tools.py` dispatches to
`Sources` and `ResearchArtifacts`. Shared schemas live in `models.py`, filesystem
operations in `storage.py`, and URL validation in `urls.py`. `events.py` sanitizes
and records activity; `terminal.py` renders it. Skills hold research judgment.

## Evidence and questions

Successful captures retain hash-based internal filenames and existing integrity
checks. `source_index.json` assigns contiguous stable IDs S1, S2, … to canonical
requested URLs. The index is saved before returning evidence. A replay after a
partial write reuses existing capture/metadata and assigns or reuses the short ID.
Failed and blocked captures never receive source IDs. Structural blocked-page
checks combine title and short main-content signals, including pages without h1.

`QuestionIndex` stores a nullable active question and ordered questions. Only an
open question may be active. Full replacements permit reprioritizing, merging,
adding, and reopening; existing IDs retain source assessment history. Omitting an
existing ID is rejected before saving or finishing. A merged record stays in the
index with status `merged`, a `merged_into` target, and closure reason. Targets must
exist, be distinct, and not themselves be merged (no chains/cycles). Finishing
requires all surviving questions to be answered or deferred. The optional merge
field defaults to null when absent; no files are migrated. Assessments
are deduplicated by source ID. A correction from unproductive to useful moves that
assessment to the end, resetting the streak; useful evidence cannot be overwritten
as an unproductive reread. Unmentioned questions do not acquire assessments. The
model decides relevance, usefulness, inference, and exhausted public leads; code
does not add semantic scoring or attempt to prove claims.

Each question's consecutive false assessments derive its unproductive-page count.
Skills permit deferral after three, or earlier with an explanation of exhausted
leads. Every deferral needs a closure reason. The active question does not gate
updates or answers for other questions. Answers and profiles share one citation
validator that resolves short IDs and verifies source hashes. Legacy path citation
validation remains for defense against malformed local links; new prompts use IDs.

`finish_research` validates the final profile and index before writes, rejects open
questions, saves profile and questions, and writes the completion marker last.
Those writes are individually atomic, not one transaction. A crash between writes
leaves an incomplete run; replay idempotently writes the supplied final artifacts.
Completed-run validation rechecks citations, questions, source integrity, and index.

## History, limits, and recovery

Version-3 runs retain every tool call/result and model item. Checkpoints store only
transcript file references. Orientation's initial profile no longer compacts history.
The version-3 research transition snapshots the completed checkpoint's history and
research instructions, then activates research. Its initial history contains all
orientation references plus a short transition message. No full profile/question
snapshot is injected on each request. Research uses its existing separate SQLite
file and the same run ID; filenames retain stage prefixes and cumulative call IDs.
A prepared transition resumes idempotently. Active research does not reset budgets.

The complete assembled request is serialized with `json.dumps(ensure_ascii=False,
separators=(",", ":"))` and measured as UTF-8 bytes. This includes every instruction,
message, tool call/result, definition, and encrypted reasoning payload. No token
estimation, output-space reserve, or reasoning reserve is added. The default
`max_input_bytes` is 1,000,000. `debug/context.json` records `request_bytes` and
`max_input_bytes`; the dashboard displays “Request size / byte limit”. This is an
application payload-size limit, not a model context guarantee. API response usage
remains the only source of token metrics. Over-limit requests stop before reserving
a model call; provider context-limit failures follow the existing incomplete-run
error path with history and progress preserved.

Model and page reservations are durable before provider calls. Existing saved
responses/results/captures are reused after interruption. Crashes between a paid
call and its durable result can still repeat calls; SQLite cannot provide external
exactly-once execution. Existing SDK timeouts/retries remain bounded. Budget/context
exhaustion, corruption, and provider errors preserve incomplete work. Correctable
tool input errors return to the model within the remaining allowance.

Per-turn response, tool-result, and budget files under `debug/` are durable
conversation records. Per-call requests duplicate turn requests; per-call responses
also supply usage and provider metadata. No transcript or diagnostic paths are
relocated. Current commands use `data/runs/`; existing `data/jobs/` is unreferenced
by this code and remains untouched.

Legacy run versions are rejected before parsing their old settings or executing
frozen prompts. No data migration, reset, or token-to-byte reinterpretation occurs.
The dashboard reads raw saved metadata so legacy artifacts remain viewable.

## Local workspace

`workspace.py` owns a thread per active run. Threads acquire the existing run lock;
process restart starts no workers. UI start/resume use the same providers, runtime,
and stage lifecycle as the CLI. Worker presence is process-local, so interrupted
work cannot remain falsely marked as running. Browser lifetime does not own workers.

`conversation/inbox.sqlite` serializes submissions with unique client message IDs.
Messages are committed before acknowledgement. At each model boundary, ordered
message files absent from checkpoint history are appended. Request-history sidecars
preserve that exact selection when replaying a saved response. Inclusion is recorded
against the reserved call, not as provider acknowledgement. Failed calls retain the
messages on retry. Stop is checked before model and tool actions and during
continuation waiting; it does not cancel an in-flight external call.

Assistant text and zero/one tool calls are supported. Ordinary progress text keeps
the loop running. `wait_for_operator` ends an execution with waiting status. A new
message resumes that wait with the previous full history. Message receipt and worker
retirement share a lock: a reply at the waiting/exit boundary is either drained by
the current worker (including after handoff) or starts a successor after the run
lock is released. Stopped and completed runs still require explicit resume. Completed research uses
explicit follow-up sessions, retaining original completion records and separate
checkpoints. Answer-only follow-ups wait without requiring artifacts. Research
follow-ups still require the existing finish validation. Content-addressed versions
are written before profile/question/completion replacements; no old runs are reset.

The localhost API validates Host on reads and Host plus exact Origin on writes.
Only explicit readable artifacts are served. Markdown rendering keeps raw HTML
disabled, removes images and restricts links. Source bodies require matching hashes.
Status polling excludes document bodies; document fetches validate selection against
the artifact allowlist. HTML, CSS, and JavaScript are separate static files.

The browser retains its serialized one-second polling scheduler, incremental event
cursor and generation checks, including A → B → A switches. Conversation entries
are appended without replacing expanded entries. Drafts and retry IDs are stored
per run in localStorage. A successful send removes a persisted draft only if it
still matches the sent text. Scroll positions and expanded activity survive run
switching and browser refresh. Source/document fetches also reject stale selections.

Company navigation is a projection of existing run metadata, not a new campaign
entity. Runs, products, conversations, and evidence remain separate. The API adds
small navigation metadata and safely rendered assistant Markdown without changing
saved events. Knowledge filters metadata locally and fetches document bodies only
when opened or changed; the composer stays inside Chat.

## Existing scope

HTML cleaning, URL authorization, source hash validation, atomic writes, local run
locking, provider boundaries, and activity accounting are reused. Search is local any-
term substring matching ranked by matched-term count then URL, with required phrase,
whole-URL filter, and pagination. It never fetches its results. Company scope and
linked-resource restrictions remain unchanged. No subagents, external search,
PDF/media support, services, queues, migrations, or new execution framework.
