# ScopeHub product brief

ScopeHub is a desktop workspace where people and AI investigate markets together: they compute, challenge
assumptions, decide and perform authorized operations. Stocks and futures come first. It runs on Windows (primary)
and Ubuntu as a Tauri v2 application with a Rust core, a React UI and Python workers. It ships with no bundled data,
AI or financial service: users connect their own files, APIs and models.

The contracts (`engineering-contract-v1.json`, `contracts/*.json`) are the detailed specification. This page holds
what they do not: the owner's decisions, the interface standard and the ordered backlog. Full history before
2026-12-10 is in Git tag `archive/governance-2026-12-10`.

## Owner decisions

What the owner has decided, in force since the date shown. This is the only list. It wins over every contract,
older decision record, backlog entry and test that says otherwise: correct those, do not follow them. An issue names
the decisions it relies on. A new owner decision changes this list first, and stops open issues that name the old one.

| No. | Decision | Since |
| --- | --- | --- |
| D-01 | The interface follows the [interface standard](#interface-standard) below. | 2026-12-25 |
| D-02 | TradingView Desktop and Supercharts are the reference for layout, shared chart controls and hierarchy. Users should not have to relearn them. ScopeHub is not a 1:1 copy, and its data and AI features may differ where their purpose calls for it. | 2026-12-21 |
| D-03 | Only the central workspace is composable. The top menu, both sidebars and the bottom bar stay in place. | 2026-12-21 |
| D-04 | Change things where they are: drag, edit the object directly or ask the AI. | 2026-12-01, 2026-12-23 |
| D-05 | There is one AI conversation. It opens directly in a sidebar. | 2026-12-21 |
| D-06 | With a connected model, ordinary input goes to the model. A message alone changes nothing: a change is previewed, then applied by the user, and can be undone. A text-only answer is not an action. | 2026-12-20, 2026-12-21 |
| D-07 | `Decision notes` and `Private records` are removed as features. The need stays: conversations, memory and strategies are kept on the user's computer. | 2026-12-24 |
| D-08 | Conversations are saved locally by default. The user can delete them. | 2026-12-25 |
| D-09 | Offline, the app shows visible local controls and shortcuts and invites the user to connect a model for free conversation. | 2026-12-21 |
| D-10 | Rising is green and falling is red by default. A setting swaps them, and the user can ask the AI to. The choice persists on reopen. | 2026-12-25 |
| D-11 | The default interface is for people. Prototype, debugging and test material stay out of it. The labeled offline sample chart is not such material: it stays an explicit choice of the user. | 2026-12-20, 2026-12-23 |
| D-12 | A block keeps its identity. Changing a title or the layout never loses or moves a selected issuer, including after a cold restart. | 2026-12-20 |
| D-13 | Most of the interface that exists today is wrong. Redesign it from these decisions instead of patching it. The only approved design is the look of D-14. | 2026-12-24, 2026-12-26 |
| D-14 | The look follows the eleven approved pictures in [the new look](design/new-look/README.md): black or white cards on a gray ground, TradingView's green and red as default bar colors, and springs when something opens, closes or switches. Motion is lively by default. Settings, Appearance holds the choice of motion and the credit of the chart library. The charts carry no mark. | 2026-12-26 |

### Refused

The owner rejected these or a decision above rules them out. Do not build, restore or test for them. A review of an
issue or a candidate answers for each line. What the code still contains is not evidence that it is wanted.

| No. | Refused | Because of |
| --- | --- | --- |
| R-01 | An `Edit layout` button, a separate layout editor or a layout mode | D-04 |
| R-02 | An `Ask AI` button, an `AI workbench` button or a second AI conversation | D-05 |
| R-03 | `Decision notes` and `Private records` entries, screens or replacements under another name | D-07 |
| R-04 | Moving, replacing or removing the top menu, the sidebars or the bottom bar, by hand or by AI. Opening, closing and resizing a sidebar in its place stays | D-03 |
| R-05 | Prototype entries, block IDs, raw JSON and simulated disconnect or revoke controls in the default interface | D-11 |
| R-06 | The notes and announcements demonstration as a panel or entry for people | D-11 |
| R-07 | Local regular expressions, word lists or punctuation rules that intercept input meant for a connected model | D-06 |
| R-08 | A message that changes the workspace without preview and Apply | D-06 |
| R-09 | A 1:1 copy of TradingView | D-02 |

`Decision notes` and `Private records` still exist in the code, protocol, tables, backup format and checks until
backlog item 1 is delivered. Removing them deletes no saved user data. That needs a separate owner decision.

The owner's earlier words are kept verbatim in `contracts/owner-direction-v1.json`, with a mark where a decision
above has replaced them.

## Interface standard

The owner's idea decides what to build. Habits and standards decide how it appears.

1. **Human habits come first.** Put a function where people already look for it.
2. **Then the standards of the field.** Follow its usual charts, colors, terms and controls. Where regions differ
   and the behavior can be adjusted, start with the world convention and offer the setting.
3. **Character comes within these.** A departure from a habit needs a stated benefit to the user.

For whoever designs, builds or reviews a screen:

- See how established products solve the same screen and name them. Mark your own judgment as such.
- When a request breaks a habit, say so and show the usual way before building.
- Someone who did not make it completes the ordinary task first. A function they cannot find, a control in an odd
  place or a term they do not understand is a defect, not a preference.

## Backlog

Ordered by the next slices. Each item becomes a Forgejo issue with acceptance before the factory builds it. The
bracketed IDs are tasks in `project/backlog.json`, which keeps their full acceptance verbatim: draft each issue from
that acceptance, cut down to one observable slice, and keep its cases unless the owner drops them. Where a task
carries `owner_changes`, those replace the cases they name.

1. Remove the entries and screens of Decision notes and Private records. Saved data stays untouched. (D-07, R-03)
2. Chart controls and the AI conversation follow D-02 and D-05. Find symbol, period, style, settings and the
   conversation in its sidebar at desktop and narrow widths, with keyboard access and a return path to the same
   view. [M2-043]
3. Direct chart editing by hand and by AI request, with visible change, undo and reopen.
4. A bounded per-workspace serial command queue with cooperative cancellation replaces the immediate `BUSY` refusal
   from `try_lock_owned()` in `apps/desktop/src-tauri/src/workspace.rs`. Committed mutations and revocations emit a
   `workspace_revision_changed` event, which replaces the competing component polls and the unbounded `BUSY` retry
   loop. Verify on Linux and Windows, at two or more real consumers, a definite pre-write refusal, a committed write
   whose reply or follow-up read is lost, a late or superseded response, cancellation, revocation, reconnect and a
   stale read; name who owns each request and how the last accepted state is recovered. It also covers the open
   defects marked *queue* below. [M2-047, M2-044]
5. Theme roles and dialog behavior reused in source settings. The workspace dialogs already use them (Forgejo #1).
   [M1-049]
6. User data sources: a saved data directory kept current across sessions, typed Parquet next to CSV, and "My data
   sources" settings for folders and third-party APIs. [M1-028, M1-029, M1-030]
7. A composable center (D-03): built-in widgets over interchangeable authorized sources, a chart-free view, and a
   native renderer chosen by prototype (ADR 0027). The first chart-free case starts from an empty center: show an
   issuer's disclosures published after a time the user sets. With synthetic data for issuer A, a cutoff of 09:00
   UTC and same-day disclosures for A at 08:55, B at 09:05 and A at 09:10, show only the 09:10 item; a refresh adds
   a new A item at 09:20. This is an acceptance case, not an entry in the product (R-06). Preview, apply, adjust,
   undo and reopen a scoped AI edit that puts the newest match first. Tell "no matches" apart from unavailable
   coverage after disconnecting and revoking the source, and recover the last accepted composition after an invalid
   draft or interrupted apply.
   [M2-003, M2-012, M2-013]
8. The first human-AI chart collaboration workflow with a mock model, then user-selected models and a voice session,
   and a versioned research method invoked in the active conversation. [M4-001, M4-002, M4-014]
9. A scoped local MCP server exposes the open workspace: an opted-in client reads the selected chart and, with a
   write grant, adds a reversible annotation that the UI attributes; denied, stale and revoked requests leave the
   workspace intact. Then observe Codex CLI and one desktop AI client doing this on the same chart, with undo.
   [M4-004, M4-005]
10. The integrated Ubuntu experience in the native window: the current market, local-data, workspace, indicator and
   AI journeys, moving from the chart to My data sources and an AI panel and back in light and dark themes. Compare
   shared layout, color and interaction with TradingView Desktop under matching conditions. [M1-012]
11. Physical Windows use of the chart and workspace on the owner's desktop, only after item 10 (the owner's
    direction of 2026-11-18). The hosted Windows build stays part of every automated verification. [M1-011]
12. Installation, recovery and release packaging for Windows. [M5-001]

Later, only on the owner's request: an optional ScopeHub data or AI service, brokerage connectivity, CTP futures
market data, preset HTTP market API mappings and external evidence in research conversations. [M5-003, M2-004,
M1-015, M1-009, M4-003]

## Open defects

Three defects of the removed features end with backlog item 1 and need no repair: the note detail that gets `BUSY` after
a peer deletion [M2-045], the private-record draft that times out at 60 s [M2-046], and note approval responses that
arrive after the 5-second window. The queue in item 4 still has to handle a refused read after a peer's change.

- *queue* Two Linux workspace journeys time out on `instrument.search` and see `BUSY` after the chart opens when run
  concurrently. They pass sequentially.
- The frozen CSV chart reports the last bar start plus 1 ms as its coverage bound. Daily-close availability is
  unknown at that instant. Reject unknown availability at the first dated-evidence admission.
- Moving a complete profile directory makes it return `INTERNAL_ERROR` until it is moved back. A supported rebind
  must preserve the database and access boundaries.
- An indicator terminal-status read threw on `.status` after a committed preview. Capture the exact response
  before attributing it.
