# kanban-ai

A standalone, file-based **Agile-for-AI** kanban + planning plugin for [Claude Code](https://claude.com/claude-code).

Cards live as `.md` files in a `kanban/` directory. Plans live alongside as markdown. Five role-specialised subagent prompts (Product Owner, Architect, Implementer, Reviewer, Coordinator) coordinate work through the board itself — the cards are the only shared state. **Pure Python (stdlib only, 3.9+)** — no `pip install`, no database, no server.

The plugin handles:

1. **Planning** — capture a goal, decompose into a dependency-ordered set of cards (epic → story → task), draft from free-form requirements, ingest structured plans.
2. **Refinement** — INVEST checks, story splitting (10 patterns from Cohn's SPIDR + Lawrence's flowchart), Definition of Ready / Done, lint for placeholders.
3. **Execution** — pick up next-ready, atomic claim, move with blocker enforcement, stats / cycle-time / stalls reporting, multi-agent coordination via per-card fcntl locks.

## Install

Requires Claude Code **v1.0.33+** and Python **3.9+** (preinstalled on macOS and most Linux).

### From a marketplace

```
/plugin install kanban-ai@<marketplace-name>
```

### From a local clone

```bash
git clone https://github.com/doublesharp/kanban-ai-skill.git
claude --plugin-dir ./kanban-ai-skill
```

### Verify

Run `/help` inside Claude Code; you should see `kanban-ai:kanban-ai`. The skill is model-invoked — Claude uses it automatically when the conversation involves tasks, plans, or Agile artifacts.

## Usage at a glance

```
> draft a plan from this requirements doc
> ingest the plan into the board
> what cards are ready for me to pick up?
> claim card 3 and start working on it
> what's blocked?
> show board stats — anything stalled?
> spawn a reviewer to verify card 5 against acceptance
```

The skill ships a single `kanban` CLI invokable directly:

```bash
${CLAUDE_PLUGIN_ROOT}/skills/kanban-ai/kanban <subcommand> [args...]
```

All subcommands accept `--kanban DIR` (default `kanban`).

## CLI

### Planning

| Command | Purpose |
|---|---|
| `kanban plan draft <reqs.md> [--out FILE]` | Read free-form requirements, emit a plan-template skeleton with `<TBD>` placeholders. |
| `kanban plan ingest <plan.md> [--dry-run]` | Ingest a plan into cards. Idempotent. Resolves `Depends:` to `blocked_by`. |

### Reading

| Command | Purpose |
|---|---|
| `kanban board [--all] [--stalled] [--stalled-days N]` | Group cards by status; `--stalled` filters to long-running `doing` cards. |
| `kanban next [--assignee @me] [--tag T ...] [--all-tags] [--format human\|id\|path\|json]` | Highest-priority unblocked unassigned `todo` card. Tag filter for role-scoped pickup. |
| `kanban blocked` | Active cards still blocked by ≥1 unfinished blocker. |
| `kanban unblocks <id>\|--all` | "If I finish #X, what becomes ready?" |
| `kanban search <term> [--tag T] [--all]` | Substring search OR exact tag match. |
| `kanban tags [--all]` | Tag usage histogram. |
| `kanban list [--all] [--no-header]` | Pipe-delimited machine export. |
| `kanban stats [--all] [--format human\|json] [--stalled-days N]` | Counts, WIP, cycle time, throughput, by-type. |

### Writing

| Command | Purpose |
|---|---|
| `kanban create --title "..." [--type T] [--story-format F] [--priority P] [--tags a,b] [--blocked-by 1,2] [--parent-id N]` | Atomically create a card. Race-safe via fcntl. |
| `kanban claim <id> [--as @who]` | Atomic claim under per-card lock. Replaces hand-rolled read-check-write-reread. |
| `kanban move <id> <status> [--note "msg"] [--archive] [--by @who]` | Move with side-effects: blocker enforcement, timestamps, narrative append, per-card lock. |
| `kanban split <id> [--pattern P] [--into N] [--commit]` | Show splitting patterns + create child cards under `parent_id`. |
| `kanban validate [--quiet]` | Structural integrity checks. Exit 1 on errors. |
| `kanban lint [--card ID] [--plan FILE] [--all] [--quiet]` | INVEST + DoR/DoD + placeholder checks. Exit 1 on warnings (CI-friendly). |

### Roles (multi-agent dispatch)

| Command | Purpose |
|---|---|
| `kanban role list` | List the five role subagents. |
| `kanban role show <name>` | Print the full role prompt body. |
| `kanban role spawn <name> [--card ID] [--task "..."]` | Build a JSON envelope ready to pipe into the Claude Code Agent tool. |

### Web viewer

```bash
kanban serve --kanban kanban/
# → http://127.0.0.1:8765
```

Filters by status, tag, assignee, priority, blocked, free-text search. Live-refresh via SSE.

## Card Hierarchy

Cards carry a `type` field:

| Type    | Purpose                                                             |
|---------|---------------------------------------------------------------------|
| `epic`  | Large initiative; rolls up acceptance from children.                |
| `story` | User-visible value, suitable for splitting via patterns.            |
| `task`  | Technical step. Default if not specified.                           |
| `bug`   | Defect.                                                             |
| `spike` | Time-boxed research; outcome is knowledge, not code.                |

Cards optionally carry `parent_id` for hierarchy. Self-parents and cycles rejected.

## Story Formats

`kanban create` accepts `--story-format`:

- `connextra` — `As a [role], I want [goal], so that [benefit].` (UX work)
- `job` — `When [situation], I want to [motivation], so I can [outcome].` (discovery work, AI-friendly)
- `free` — no template (default; for tasks/bugs/spikes)

Setting either `connextra` or `job` also defaults `--type` to `story`.

## Story Splitting

10 patterns (Cohn's SPIDR + Lawrence's flow): `workflow`, `rules`, `happy`, `data`, `interfaces`, `performance`, `operations`, `criteria`, `spike`, `roles`. Full reference at [`skills/kanban-ai/references/splitting-patterns.md`](skills/kanban-ai/references/splitting-patterns.md).

```bash
kanban split 5                                # show all patterns
kanban split 5 --pattern workflow --into 3    # preview a 3-way split
kanban split 5 --pattern workflow --into 3 --commit  # actually create children
```

## Plan Templates

Common shapes (feature, migration, refactor, bug-fix, spike) at [`skills/kanban-ai/references/plan-templates.md`](skills/kanban-ai/references/plan-templates.md). Copy, fill bracketed bits, lint, ingest.

## Multi-Agent Workflow

A typical run with five role subagents sharing the board:

```
1. coordinator   → board health summary
2. product-owner → refine new backlog cards (acceptance, INVEST, promote to todo)
3. architect     → split anything > 1 day, verify dep graph
4. implementer × N (parallel) → kanban next → claim → doing → done
5. reviewer (after each done) → verify against acceptance
6. coordinator   → final sweep
```

Each role's prompt is at [`skills/kanban-ai/prompts/<role>.md`](skills/kanban-ai/prompts/). Spawn via:

```bash
kanban role spawn implementer --card 11 --task "implement the signup endpoint"
# pipe stdout JSON into Claude Code's Agent tool
```

The board is the **only** shared state. Cards are the durable artifacts. Per-card `fcntl` locks prevent races on `claim` / `move`. Process-wide ID lock prevents collisions on `create` / `plan ingest`.

## Card Fields

| Field         | Required | Description                                                                  |
|---------------|----------|------------------------------------------------------------------------------|
| `id`          | yes      | Positive integer. Unique across active + archived. Allocated under fcntl.    |
| `status`      | yes      | `backlog` · `todo` · `doing` · `done`                                        |
| `type`        | no       | `epic` · `story` · `task` (default) · `bug` · `spike`                        |
| `parent_id`   | no       | Positive integer; cycles + self-parents rejected.                            |
| `priority`    | no       | `High` or `Normal` (default).                                                |
| `blocked_by`  | no       | List of card IDs that must be `done` before this card may move to `doing`.   |
| `assignee`    | no       | Owner. The multi-agent claim field.                                          |
| `due_date`    | no       | `YYYY-MM-DD`.                                                                |
| `tags`        | no       | List of labels.                                                              |
| `started_at`  | auto     | ISO-8601 UTC, set by `kanban move` on first entry to `doing`.                |
| `done_at`     | auto     | ISO-8601 UTC, set on entry to `done`.                                        |
| `plan_id`     | auto     | Identifies the source plan.                                                  |
| `plan_task`   | auto     | Task number within the plan.                                                 |

## Tests

```bash
python3 runtests.py
```

Stdlib-only test suite. Covers parser, card validation, store with concurrency, plan ingest, every CLI subcommand, web server endpoints, role prompt files, lint rules, stats math, story splitting, claim races. No third-party deps.

## Design Decisions

- **Strict YAML subset.** Strings containing newlines or carriage returns are rejected — frontmatter injection impossible by construction.
- **Atomic writes.** Tempfile + `os.replace` everywhere. Concurrent ID allocation serialised via `fcntl.flock` on a sentinel. Per-card lock prevents move-vs-move races.
- **No archive status.** Archiving is a folder convention; `status: done` stays. CLI refuses to mutate archived cards to non-done.
- **Cards are the source of truth.** Plans seed cards but never own state. Edit cards via `kanban move` / `kanban claim`, not by hand.
- **Roles, not chat.** Coordination via shared board (MetaGPT-style structured output) rather than agent-to-agent natural language (ChatDev-style). Avoids context drift.
- **Stdlib only.** No `pip install`. Cross-platform without GNU/BSD coreutils tax.

## Plugin Structure

```
kanban-ai-skill/
├── .claude-plugin/plugin.json
├── skills/kanban-ai/
│   ├── SKILL.md                 # Skill definition (Claude reads this)
│   ├── kanban                   # CLI entrypoint (Python shebang)
│   ├── lib/kanban_ai/           # Python package
│   │   ├── parse.py / card.py / store.py / _time.py
│   │   ├── plan.py / draft.py
│   │   ├── cli.py / server.py
│   │   ├── stats.py / lint.py / split.py / roles.py
│   │   └── static/              # Web viewer HTML/CSS/JS
│   ├── prompts/                 # Five role subagent definitions
│   │   ├── product-owner.md / architect.md / implementer.md
│   │   └── reviewer.md / coordinator.md
│   └── references/              # Reference docs Claude reads
│       ├── splitting-patterns.md
│       └── plan-templates.md
├── tests/                       # 287 stdlib-only tests
├── runtests.py
├── examples/                    # Worked plan example
└── README.md / CHANGELOG.md / LICENSE
```

## License

Apache-2.0

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## Credits

The Agile patterns this skill encodes draw on:

- Bill Wake's [INVEST](https://agilealliance.org/glossary/invest/) criteria.
- Mike Cohn's [SPIDR](https://www.mountaingoatsoftware.com/blog/five-simple-but-powerful-ways-to-split-user-stories) story-splitting techniques.
- Richard Lawrence's [story-splitting flowchart](https://www.humanizingwork.com/the-humanizing-work-guide-to-splitting-user-stories/).
- Alan Klement's [Job Stories](https://www.intercom.com/blog/accidentally-invented-job-stories/) format.
- Connextra's classic User Story format.
- Multi-agent role decomposition inspired by [MetaGPT](https://github.com/FoundationAgents/MetaGPT) and [ChatDev](https://aclanthology.org/2024.acl-long.810.pdf).
