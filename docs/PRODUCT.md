# ScopeHub product brief

ScopeHub is a desktop workspace where people and AI investigate markets together: they compute, challenge
assumptions, decide and perform authorized operations. Stocks and futures come first. It runs on Windows (primary)
and Ubuntu as a Tauri v2 application with a Rust core, a React UI and Python workers. It ships with no bundled data,
AI or financial service: users connect their own files, APIs and models.

The contracts (`engineering-contract-v1.json`, `contracts/*.json`) are the detailed specification. This page holds
what they do not: the owner's direction and the ordered backlog. Full history before 2026-12-10 is in Git tag
`archive/governance-2026-12-10`.

## Owner UX direction

From the owner's native Ubuntu trial (2026-12-01). The owner's earlier direction is kept verbatim in
`contracts/owner-direction-v1.json`; TradingView Desktop and Supercharts are the visual and interaction reference.

- Shared chart controls (symbol, period, chart style, drawing, settings) should match TradingView Desktop in
  placement, colors and behavior. Users should not have to relearn them. ScopeHub's own data and AI features may
  differ where their purpose calls for it, but follow the same hierarchy.
- Change things where they are: drag or edit the chart object directly instead of hunting in a separate layout
  editor.
- Saying or typing "make rising candles red and falling candles green" should visibly change the chart, support
  undo, and persist on reopen. A text-only answer is not an action.
- The purposes of Decision notes, Private records and Ask AI were unclear in the trial. Each entry needs an obvious
  purpose at first sight.

## Backlog

Ordered by the next slices. Each item becomes a Forgejo issue with acceptance before the factory builds it. The
bracketed IDs are tasks in `project/backlog.json`, which keeps their full acceptance verbatim: draft each issue from
that acceptance, cut down to one observable slice, and keep its cases unless the owner drops them.

1. Chart controls and the AI entry follow the owner UX direction above. Find symbol, period, style, settings and
   Ask AI at desktop and narrow widths, with keyboard access and a return path to the same view. [M2-043]
2. Direct chart editing by hand and by AI request, with visible change, undo and reopen.
3. A bounded per-workspace serial command queue with cooperative cancellation replaces the immediate `BUSY` refusal
   from `try_lock_owned()` in `apps/desktop/src-tauri/src/workspace.rs`. Committed mutations and revocations emit a
   `workspace_revision_changed` event, which replaces the competing component polls and the unbounded `BUSY` retry
   loop. Verify on Linux and Windows, at two or more real consumers, a definite pre-write refusal, a committed write
   whose reply or follow-up read is lost, a late or superseded response, cancellation, revocation, reconnect and a
   stale read; name who owns each request and how the last accepted state is recovered. It also covers the open
   defects marked *queue* below. [M2-047, M2-044, M2-045, M2-046]
4. Theme roles and dialog behavior reused in source settings and the layout editor. The workspace dialogs already
   use them (Forgejo #1). [M1-049]
5. User data sources: a saved data directory kept current across sessions, typed Parquet next to CSV, and "My data
   sources" settings for folders and third-party APIs. [M1-028, M1-029, M1-030]
6. A composable workbench: built-in widgets over interchangeable authorized sources, a chart-free view, and a native
   renderer chosen by prototype (ADR 0027). The first chart-free case starts from a blank workbench: place a
   selected local note beside its issuer's disclosures published after the note's review time. With a synthetic
   note on issuer A reviewed at 09:00 UTC and same-day disclosures for A at 08:55, B at 09:05 and A at 09:10, show
   only the 09:10 item; a refresh adds a new A item at 09:20. Preview, apply, adjust, undo and reopen a scoped AI
   edit that puts the newest match first. Tell "no matches" apart from unavailable coverage after disconnecting and
   revoking the source, and recover the last accepted composition after an invalid draft or interrupted apply.
   [M2-003, M2-012, M2-013]
7. The first human-AI chart collaboration workflow with a mock model, then user-selected models and a voice session,
   and a versioned research method invoked in the active conversation. [M4-001, M4-002, M4-014]
8. A scoped local MCP server exposes the open workspace: an opted-in client reads the selected chart and, with a
   write grant, adds a reversible annotation that the UI attributes; denied, stale and revoked requests leave the
   workspace intact. Then observe Codex CLI and one desktop AI client doing this on the same chart, with undo.
   [M4-004, M4-005]
9. The integrated Ubuntu experience in the native window: the current market, local-data, workspace, indicator and
   AI journeys, moving from the chart to My data sources and an AI panel and back in light and dark themes. Compare
   shared layout, color and interaction with TradingView Desktop under matching conditions, and review the
   TradingView mark at the chart's lower left against the chart library's attribution requirements. [M1-012]
10. Physical Windows use of the chart and workspace on the owner's desktop, only after item 9 (the owner's
    direction of 2026-11-18). The hosted Windows build stays part of every automated verification. [M1-011]
11. Installation, recovery and release packaging for Windows. [M5-001]

Later, only on the owner's request: an optional ScopeHub data or AI service, brokerage connectivity, CTP futures
market data, preset HTTP market API mappings and external evidence in research conversations. [M5-003, M2-004,
M1-015, M1-009, M4-003]

## Open defects

- *queue* After a peer deletion, the observing window's first detail read gets a retryable `BUSY` and does not
  retry (Windows).
- *queue* Two Linux workspace journeys time out on `instrument.search` and see `BUSY` after the chart opens when run
  concurrently. They pass sequentially.
- *queue* Note approval responses arrive after the 5-second observation window under contention (Windows).
- A private-record changed-target draft case times out at 60 s, leaving the correction form open (Windows).
- The frozen CSV chart reports the last bar start plus 1 ms as its coverage bound. Daily-close availability is
  unknown at that instant. Reject unknown availability at the first dated-evidence admission.
- Moving a complete profile directory makes it return `INTERNAL_ERROR` until it is moved back. A supported rebind
  must preserve the database and access boundaries.
- An indicator terminal-status read threw on `.status` after a committed preview. Capture the exact response
  before attributing it.
