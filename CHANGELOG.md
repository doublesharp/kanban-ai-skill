# Changelog

All notable changes to this project are documented here.

## 1.0.0 — 2026-05-03

Initial release.

### Foundation

- Pure Python (stdlib only, 3.9+) — no `pip install`, no database, no server.
- Strict YAML frontmatter parser/emitter that rejects values containing newlines or carriage returns (frontmatter injection impossible by construction).
- Atomic writes (tempfile + `fsync` + `os.replace`).
- Process-safe ID allocation via `fcntl.flock` on a sentinel file.
- Per-card `fcntl` lock around read-modify-write sequences (`claim`, `move`).
- Local read-only web viewer with Server-Sent Events for live refresh.

### CLI surface (17 subcommands)

- `kanban plan draft <reqs.md>` — turn free-form requirements into a plan-template skeleton.
- `kanban plan ingest <plan.md>` — idempotent ingest of structured plans into cards; resolves `Depends:` to `blocked_by`.
- `kanban board [--all] [--stalled]` — group cards by status; stalled-WIP filter.
- `kanban next [--assignee] [--tag] [--all-tags] [--format]` — highest-priority unblocked unassigned `todo` card; tag filter for role-scoped pickup.
- `kanban blocked` — active cards still blocked by ≥1 unfinished blocker.
- `kanban unblocks <id>|--all` — inverse blocker view.
- `kanban search <term> [--tag]` — substring or exact tag match.
- `kanban tags` — tag usage histogram.
- `kanban list` — pipe-delimited machine export.
- `kanban stats` — counts, WIP, cycle time (median/p90), throughput, by-type.
- `kanban create [--story-format connextra|job|free]` — atomic card creation with optional story templates.
- `kanban claim <id> [--as @who]` — atomic claim under per-card lock.
- `kanban move <id> <status>` — move with side-effects: blocker enforcement, `started_at`/`done_at` stamping, narrative append.
- `kanban split <id> [--pattern P] [--into N] [--commit]` — story-splitting helper with 10 patterns.
- `kanban validate` — structural integrity checks.
- `kanban lint` — INVEST + DoR/DoD + placeholder advisory checks.
- `kanban role list/show/spawn` — list, inspect, and dispatch the five role subagents.
- `kanban serve` — local web viewer.

### Agile-for-AI features

- Card hierarchy: `type: epic|story|task|bug|spike` and `parent_id`.
- Story formats: User Story (Connextra) and Job Story (Klement) templates.
- Ten story-splitting patterns combining Mike Cohn's SPIDR with Richard Lawrence's flowchart.
- INVEST checks (Bill Wake) wired into `kanban lint`.
- Definition of Ready / Definition of Done conventions baked into the lint and the role prompts.
- Five role subagent prompts (`prompts/`): Product Owner, Architect, Implementer, Reviewer, Coordinator. Claude-Code-Agent-tool–compatible YAML frontmatter; `kanban role spawn` builds the dispatch envelope.
- Plan templates for common shapes: feature, migration, refactor, bug-fix, spike (`references/plan-templates.md`).

### Tests

- 287 stdlib-only unit + integration tests across 18 test files. Cover concurrency (threaded ID allocation, threaded claims, threaded moves), frontmatter injection guards, cycle detection, full plan ingest round-trip, and every CLI exit-code contract.
- One-command runner: `python3 runtests.py`.
