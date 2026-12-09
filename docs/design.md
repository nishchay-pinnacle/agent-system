# Product research design

Version-4 runs use one `product_research` workflow. The agent chooses its research
order, depth, and profile structure to support an informed client interview and later
search-market research. The application enforces budgets, persistence, and evidence
integrity, not question-management or semantic coverage gates. No separate subject-
matter stage or required additional artifact exists.

## Runtime and tools

`agent.py` retains the single model → tool LangGraph loop, at most one tool call per
response, and ordinary assistant text. Text-only answers end the conversational turn;
text alongside a tool action continues work. `requests.py` assembles full history and tool
schemas; `providers.py` wraps the existing SDKs. `lifecycle.py` freezes instructions
and applies explicit continuation decisions. The orientation handoff is removed.

`tools.py` dispatches read_page, build_site_index, query_site_index, list_documents,
read_document, write_document, wait_for_operator, request_continuation, and
finish_research. All are available from the first request. Invalid arguments return
recoverable tool results; missing indexes explain how to build one or read directly.

`Sources` accepts public HTML URLs without an index/link prerequisite. The provider
validates resolved addresses before fetching and validates the reported final URL;
retrieval still relies on the existing remote provider for transport. Unsupported
formats remain unavailable. HTML cleaning and hash validation are unchanged.
Failed captures are preserved without source IDs; provider failures return safe,
recoverable results. No general web search, PDF/media processing, or new provider.

Fetch reservations persist before external calls, including failures. Cached captures
and evidence are reused without spending another page attempt. Mapping retains its
separate usage count. Model-call and page ceilings are unified for the whole run;
continuation adds explicit approved allowances, while CLI resume overrides are total
ceilings. SDK retries can cause multiple external attempts per logical reservation.

## Documents and completion

`ResearchArtifacts` exposes only profile.md and Markdown files under artifacts/ for
writes. Canonical relative paths and the shared no-symlink local_path guard prevent
traversal and protected writes. read_document also accepts saved source references,
validated against source hashes. list_documents exposes paths and revisions so the
agent can discover durable material; documents are not automatically injected memory.

Every editable replacement archives the old content by SHA-256 before atomically
replacing the current document. Nested paths use URL encoding in version directories
to avoid underscore-flattening collisions. Historical profile/question/completion
version directories keep their existing names. Same-content retries add no versions.

finish_research identifies profile.md and records its actual SHA-256, a nonempty
explanation, unresolved gaps, and the interaction number. Validation checks a nonempty
profile and valid saved-source references, with no semantic evaluator, required
headings, fixed citation count, index prerequisite, or question-closure requirement.
Completion does not resubmit or rewrite the profile. Budget exhaustion and failure
leave unfinished research incomplete. Explicit finish returns a summary and gaps
that the runtime displays directly in Chat. Text-only answers end execution without
finishing research; earlier completion records cannot terminate a new interaction.

## Conversation, recovery, and compatibility

Version-4 checkpoints retain every conversation item via file references. Full compact
UTF-8 request size includes instructions, tools, history, and encrypted reasoning.
The byte ceiling is an application payload limit, not a model context guarantee.
There is no compaction, silent truncation, vector storage, or replacement memory.
Frozen system.md instructions are loaded on resume. Required debug/ transcript paths
and duplicated per-call/per-turn requests remain unchanged.

Saved responses/results/captures are replayed after interruption. A crash between an
external call and its persisted result can repeat that call: checkpoints cannot make
external execution exactly-once. Document writes and completion are individually
atomic; an interruption before a tool-result checkpoint safely repeats the write.
Completion records match the saved profile revision regardless of later conversations.
The interaction number records provenance, not validity. Editing profile.md leaves
the earlier completion and document version intact but marks current research incomplete.

conversation/inbox.sqlite commits messages before acknowledgement and deduplicates
client retry IDs. Ordered messages enter at the next eligible model boundary; a
request-history sidecar preserves the exact selection for saved-response replay.
Inclusion identifies a request attempt, not provider acknowledgement. Full history,
including messages from failed calls, remains available on resume.

wait_for_operator pauses only for needed operator input. A new message begins an
interaction checkpoint carrying forward full history after an ended turn or interruption.
Recovery includes saved response/result files not yet checkpointed; any outstanding
unexecuted tool call receives an explicit interruption result. This avoids replaying a
stale wait/finish or executing a pre-Stop action ahead of new instructions. With no new
message, CLI resume still recovers the existing checkpoint. Existing version-4 histories
need no reset or migration. Their frozen prompts remain unchanged; fresh runs get the
updated communication instructions.

workspace.py keeps one worker per run and the filesystem lock excludes other writers.
New Send requests wake every inactive executable run. Message receipt, Stop, and worker
retirement share a lock. An in-memory wake request transfers new pending messages to a
successor only after the old run lock releases; duplicate receipts cannot request wakes.
Stop clears earlier wake requests and persists a stop marker; only a subsequent new
message (or explicit CLI resume/allowance approval) can start again. Stop is checked
before model/tool actions and while awaiting continuation; it cannot cancel an in-flight
call. Browser refresh never starts work, and application restart reconstructs no wakes.

Execution labels are Working, Waiting for your reply, and Idle, with error/stopped/
interrupted details. Profile completion is separately derived from its saved hash.
Sending never approves continuation or increases ceilings. Explicit approval wakes an
inactive exhausted run; an active waiter consumes the same durable decision.

Versions 1–3 remain view-only. Entry points reject them before provider execution;
the dashboard reads raw historical metadata/artifacts, including questions.json.
No legacy execution engine is retained and no saved runs are migrated. Read-only
inbox access does not create or rewrite historical conversation storage. Existing
orientation_ IDs and data/runs paths remain; preserve any older data/jobs directory.

## Workspace

The existing Chat/Knowledge layout and four native ES modules remain. dashboard.js
owns selection and serialized polling; chat.js owns messages/activity/controls;
knowledge.js owns documents/citations/history; navigation.js owns setup and sidebar.
Setup has one model-call and one page allowance. Historical runs display a view-only
explanation. Artifact activity links use the saved document reference, including
nested Markdown documents; all editable documents expose revision history.

Host/Origin restrictions, explicit static-file allowlists, safe Markdown rendering,
source hash checks, and on-demand document bodies remain. Polling preserves the
composer, drafts, retry identity, expanded activity, and scroll-follow rules. Run and
document generations reject stale responses, including A → B → A switches. A successful
send clears a persisted draft only when it still equals the text sent.

The navigation module owns the persisted whole-sidebar toggle and confirmed Delete run/
Trash dialogs; the controller chooses the next run and rejects pre-deletion polling
responses. Workspace serializes removal with receipt/start/retirement and uses the
existing filesystem writer lock. Removal atomically moves the complete run directory
to the sibling trash/ directory; restore refuses collisions and launches no worker.
Historical formats are moved unchanged. Drafts remain keyed by the original run ID.
