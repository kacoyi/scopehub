# ScopeHub contributor guidance

ScopeHub is delivered through ai-factory v1 on the Forgejo mainline (ADR 0032). Each change starts from one Forgejo
issue that describes one observable product slice. Implement and test that slice only. Write repository content in
English and user-facing translations and their test expectations in the target language.

## Read first

- The assigned issue, then `docs/PRODUCT.md` for the product brief, the owner's decisions and known defects.
  `project/backlog.json` keeps the full acceptance behind each backlog item.
- The contracts for the area you touch: `engineering-contract-v1.json` and `contracts/*.json`. Wire definitions are in
  `contracts/schemas/protocol.schema.json`; after changing them run `pnpm generate` and add shared valid and invalid
  vectors. Decisions are in `contracts/decisions/`.
- `project/development.json#/modules` and `/data_ownership` for module ownership and public entries.

## Product boundaries

- The owner decisions, the refused list and the interface standard in `docs/PRODUCT.md` win over every contract and
  older decision record. Name the ones your change touches.
- Stocks and futures first. V1 has a fixed frame around a center that starts as a chart or empty. Users compose the
  center, reshape it with AI and reopen it with its data bindings (ADR 0027). Shared chart controls stay familiar to
  TradingView Desktop users.
- Follow `engineering-contract-v1.json#/domain` for instrument and dataset identity, bar invariants, units, timestamps,
  trading days, unknown volume, provenance and separate freshness, coverage and connection signals.
- No bundled data, AI or financial service. Real data and cloud models are user-configured. Owner files are
  development samples; use synthetic content in tests and CI.
- AI tools and user actions share the Rust operation registry (`contracts/contract.json`) with its grants,
  confirmation and replay. People own investment judgment; no trading, credential handling or generated Python
  execution unless the issue says so.
- Keep each user's private records local to their profile. Follow `contracts/worker-runtime-v1.json` for request
  ownership, cancellation, late replies, retries and errors.

## Architecture

- `crates/domain` holds invariants and exact decimal values, with no database, UI or Tauri dependency.
  `crates/application` authorizes and coordinates. `crates/persistence` writes transactionally through the single
  core writer. `apps/desktop/src-tauri` is the native host. `apps/desktop/ui` is React and TypeScript, with chart
  libraries confined to `src/chart-adapter`. `python/` holds stateless workers with no database access.
- `scripts/check_architecture.py` enforces these boundaries. Keep files under 800 lines and do not add methods to
  oversized traits. Do not answer a busy workspace with an immediate `BUSY` from `try_lock_owned()`.
- Persistent changes need a versioned, tested migration. Remove obsolete paths after a cutover.
- When you add a dependency, keep `THIRD_PARTY_NOTICES` and the lockfiles current.

## Verify before finishing

Use `uv sync --locked` and `pnpm install --frozen-lockfile` (Python 3.12, Node 24). Run what covers the code you
touched. `pnpm check` runs every command below except the Playwright flows, and `project/checks.json` lists every
product check and its command.

- `uv run python scripts/check_architecture.py` and `uv run python scripts/generate_contracts.py --check`
- Rust: `cargo fmt --all -- --check`, `uv run python scripts/rust_workspace.py test`,
  `uv run python scripts/rust_workspace.py clippy`
- Python: `uv run python -m mypy`, `uv run python -m scripts.python_suite`
- UI: `pnpm typecheck`, `pnpm build`, `pnpm check:contracts` and the Playwright configuration for the affected flow

Test the shortest real interaction with valid input and the rejected or interrupted case. Use independently
calculated expected values and check that the last accepted state survives. No hollow mocks, skipped bridge checks
or weakened assertions.

Do not change `AGENTS.md`, `.factory/`, `.github/`, `scripts/`, `contracts/schemas/`, `contracts/contract.json` or
`engineering-contract-v1.json` unless the issue asks for it; the factory protects those paths.
