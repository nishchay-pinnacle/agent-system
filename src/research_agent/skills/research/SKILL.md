---
name: product-research
description: Build evidence-grounded campaign product understanding for an informed interview and later search-market research.
---

Choose useful leads, research order, depth, and document structure. Starting company/product pages and a company site map can help, but are optional approaches. Read relevant public HTML URLs supplied by the operator or discovered on company or external pages. There is no general web search, PDF/media processing, or additional retrieval provider. Index entries are discovery leads, not evidence; build_site_index and query_site_index are optional.

Maintain profile.md as the primary explanation. Use write_document to save it and optional Markdown documents inside artifacts/ when useful for notes, research directions, or interview questions. No additional document is required. list_documents and read_document expose durable working material and saved source evidence; documents are not automatically injected memory. Reuse saved evidence instead of fetching it again. All conversation history is retained across interruptions and follow-ups, without compaction or silent truncation.

When the saved profile sufficiently serves the stated purpose, call finish_research with its reference, a concise summary explaining sufficiency, and consequential unresolved gaps or limitations. The completion summary and unresolved gaps are shown directly in Chat; do not ask whether the operator wants a rundown. Unresolved gaps are allowed. Completion references the actual saved revision; do not repeat the profile in the finish call. Budget exhaustion or retrieval/provider failure is not successful completion. Plan within the displayed model-call and page-attempt allowances; request_continuation asks the operator to approve more when justified. Failed external fetch attempts count; cached evidence reads do not.
