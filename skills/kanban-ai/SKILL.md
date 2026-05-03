---
name: kanban-ai
description: Plan, decompose, and run multi-step work as Markdown kanban cards using Agile artifacts (epics, stories, tasks) and a multi-agent role workflow. Use this skill when the user asks to break a goal into a plan, write user stories or job stories, split an oversized story, assign work to specialised agents (product owner, architect, implementer, reviewer, coordinator), check board health, or coordinate multiple AI agents on the same backlog.
---

# Kanban AI Skill

A standalone, file-based system for **planning** Agile work and **running** it as a kanban board, designed for **multi-agent AI coordination**. Cards are markdown files in `kanban/`; plans are markdown files alongside; role prompts spawn specialised subagents that share the board.

The skill does three things:

1. **Plan** — turn a goal into a small, dependency-ordered set of cards (`kanban plan ingest`) with a guided conversation.
2. **Refine** — apply Agile artifacts: epics → stories → tasks, story formats (User Story / Job Story), story splitting patterns, INVEST + Definition of Ready / Done.
3. **Run** — pick up, claim, move, validate cards (`kanban next`, `kanban move`, `kanban validate`, `kanban stats`, `kanban lint`) using **role-specialised subagents** that coordinate via the board.

It runs entirely on Python 3.9+ stdlib. No `pip install` required.

---

## Invocation

The skill ships a single CLI: `kanban`. Invoke it via:

```
${CLAUDE_PLUGIN_ROOT}/skills/kanban-ai/kanban <subcommand> [args...]
```

Resolve the path once per session via `${CLAUDE_PLUGIN_ROOT}` (set by Claude Code for installed plugins). All subcommands accept `--kanban DIR` (default `kanban`).

---

## Role Subagents

The skill ships five specialised role subagents under [`prompts/`](prompts/). Each is a Claude Code subagent definition (markdown + YAML frontmatter) that an orchestrator (or the user) can spawn to do role-scoped work on the board.

| Role               | When to invoke                                                                                          | Tools                                  |
|--------------------|---------------------------------------------------------------------------------------------------------|----------------------------------------|
| **product-owner**  | Refine raw backlog cards (acceptance criteria, INVEST, prioritisation); promote to `todo`.              | Read, Edit, Write, Bash, Grep, Glob    |
| **architect**      | Review a fresh plan; identify risks; split oversized stories; check the dependency graph for cycles.    | Read, Edit, Bash, Grep, Glob           |
| **implementer**    | Pick up `kanban next`, claim, build → test → commit → done. The only role that writes production code.  | Read, Write, Edit, Bash, Glob, Grep    |
| **reviewer**       | Verify a `done` card against acceptance criteria + DoD evidence; request changes if needed.             | Read, Bash, Grep, Glob                 |
| **coordinator**    | Periodic board sweep: `validate`, `stats`, surface stalls and `needs-human` cards.                      | Read, Bash, Grep, Glob                 |

Inspect the prompt for any role:

```bash
kanban role list                      # one line per role
kanban role show implementer          # full prompt body to stdout
```

Build a Claude-Code-Agent-tool envelope (JSON: `{description, subagent_type, prompt}`) ready to dispatch:

```bash
kanban role spawn implementer --card 11 --task "implement the signup endpoint"
```

The orchestrator pipes the JSON into the Agent tool. The role prompts contain everything the subagent needs — they reference exact `kanban` CLI commands, the claim protocol, blocker rules, narrative discipline, and per-role Definition of Done.

A typical dispatch loop:

```
1. coordinator   → board health summary
2. product-owner → refine new backlog cards (sets acceptance, promotes to todo)
3. architect     → split anything > 1 day; verify dep graph
4. implementer × N (parallel) → next_ready loop
5. reviewer (after each done) → verify against acceptance
6. coordinator   → final sweep
```

---

## Status Enum

`backlog` · `todo` · `doing` · `done`

There is **no `archive` status**. Archiving is a folder convention only: `kanban move <id> done --archive` moves the file into `kanban/archived/` while leaving `status: done`. Archived cards cannot be moved back to non-`done` (the `move` command refuses).

### `backlog` vs `todo`

- **`backlog`** — captured, not yet refined. INVEST criteria not yet met. Not eligible to be picked up.
- **`todo`** — refined and ready (DoR met). Clear scope, criteria, known blockers. Eligible to be returned by `kanban next`.

The product-owner role's job is to move cards from backlog to todo by ratifying acceptance criteria and INVEST.

---

## Card Types (Hierarchy)

Cards carry a `type` field that defines their level in the work hierarchy:

| Type    | What it represents                                                       |
|---------|--------------------------------------------------------------------------|
| `epic`  | Large initiative spanning multiple stories; rolls up acceptance from children. |
| `story` | User-visible value, suitable for splitting via patterns. Default for product work. |
| `task`  | Technical step. **Default if not specified.** Suitable for plan-ingested cards. |
| `bug`   | Defect requiring repair. Treated as story for splitting purposes.         |
| `spike` | Time-boxed research; outcome is knowledge, not code.                      |

Cards optionally carry `parent_id: <int>` to link them to a parent card (story under epic, task under story). Self-parenting and cycles are rejected at write time. Use `kanban list` to see types; the Store provides `children_of(parent_id)` and `descendants_of(parent_id)` for hierarchy walks.

This hierarchy intentionally matches the Atlassian default (Epic → Story → Task) — three levels are enough to organise multi-week initiatives without bureaucracy.

---

## Card Fields

| Field        | Required | Description                                                                 |
|--------------|----------|-----------------------------------------------------------------------------|
| `id`         | yes      | Positive integer, unique across active + archived. Allocated under fcntl lock. |
| `status`     | yes      | One of the enum values above.                                               |
| `type`       | no       | epic / story / task / bug / spike. Default `task`.                          |
| `parent_id`  | no       | Positive integer pointing at the parent card. No self-parents.              |
| `priority`   | no       | `High` or `Normal` (default).                                               |
| `blocked_by` | no       | List of card IDs that must reach `done` before this card may move to `doing`. |
| `assignee`   | no       | Owner. Used as the multi-agent **claim** field.                             |
| `due_date`   | no       | `YYYY-MM-DD`.                                                               |
| `tags`       | no       | List of labels.                                                             |
| `started_at` | auto     | ISO-8601 UTC, set on first entry to `doing`.                                |
| `done_at`    | auto     | ISO-8601 UTC, set on entry to `done`.                                       |
| `plan_id`    | auto     | Set by `kanban plan ingest`; identifies the source plan.                    |
| `plan_task`  | auto     | Set by `kanban plan ingest`; the task number within the plan.               |

All string fields are validated for newlines/CR before write — frontmatter injection is impossible.

---

## Story Formats

When creating a card with `kanban create`, you can prepend a story-format template:

| Format     | Body prefix                                                              | When to use                                                                       |
|------------|--------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| `connextra` | `As a [role], I want [goal], so that [benefit].`                         | Product UX work where persona drives behaviour. The classic Cohn / Mountain Goat format. |
| `job`       | `When [situation], I want to [motivation], so I can [outcome].`          | Discovery work where context/situation matters more than persona (Klement / Intercom). Better fit for AI-consumable cards because the situation is concrete. |
| `free`      | (no prefix; default)                                                     | Tasks, bugs, spikes — anything not user-facing.                                    |

```bash
kanban create --title "Sign up with passkey" --story-format job --type story --tags auth
```

`--story-format connextra|job` also defaults `--type` to `story` (override with explicit `--type`).

---

## Story Splitting Patterns

When a story is too big (Small / Estimable INVEST flag from `kanban lint`), split it. The skill ships ten patterns combining Mike Cohn's SPIDR with Richard Lawrence's flowchart:

| Pattern        | One-line                                                  |
|----------------|-----------------------------------------------------------|
| `workflow`     | Split by step in a process.                               |
| `rules`        | Split by business rule / policy variation.                |
| `happy`        | Happy path first; sad / edge paths as separate cards.     |
| `data`         | Split by data type / variation.                           |
| `interfaces`   | Split by input channel (CLI / web / API / mobile).        |
| `performance`  | Defer optimisation as a follow-up card.                   |
| `operations`   | CRUD splits (create now, edit later).                     |
| `criteria`     | Split by acceptance criterion bullet.                     |
| `spike`        | Separate the research card from the implementation card.  |
| `roles`        | Split by user role (admin first, then everyone else).     |

Full reference (when-to-use, how-to-apply, worked example for each): [`references/splitting-patterns.md`](references/splitting-patterns.md).

```bash
# Show all patterns:
kanban split 5

# Show a specific pattern + starter template for 3 children:
kanban split 5 --pattern workflow --into 3

# Actually create the children:
kanban split 5 --pattern workflow --into 3 --commit
```

`--commit` allocates IDs under `id_lock`, sets `parent_id = 5`, status=backlog, type=task. Children get `<parent title> — part 1`, `… part 2`, etc.

---

## INVEST + Definition of Ready / Done

The skill encodes Bill Wake's INVEST criteria in the `kanban lint` rules:

| Letter | Criterion       | What `lint` checks                                                  |
|--------|-----------------|---------------------------------------------------------------------|
| **I**  | Independent     | `blocked_by` length ≤ 3 (else suggest grouping into a story).        |
| **N**  | Negotiable      | Discipline (no automated check).                                    |
| **V**  | Valuable        | (Discipline; covered by acceptance criteria.)                       |
| **E**  | Estimable       | Body ≥ 80 chars OR has an acceptance section.                       |
| **S**  | Small           | Body ≤ 4000 chars and ≤ 8 acceptance bullets.                       |
| **T**  | Testable        | A `**Acceptance:**` line or `## Acceptance` section is present.     |

### Definition of Ready (DoR) — promotion `backlog` → `todo`

A card is ready when `kanban lint --card <id>` returns 0 warnings AND:

- Acceptance criteria are present (testable bullets).
- Blockers are identified and either present in the plan or unblocked.
- Story format and type are appropriate (story has user-visible value; task has technical scope).
- Files or affected areas are listed.

### Definition of Done (DoD) — promotion `doing` → `done`

A card is done when its narrative entry establishes:

- **Spec compliance** — every acceptance bullet is met.
- **Verification** — exact command run, exact output, present in narrative (lint flags `done` cards lacking `verified` / `passed` / `PR #` / `commit` / `tested` keywords).
- **Commit reference** — SHA or PR number recorded.
- **Concerns** — anything left for follow-up. If non-empty, open a child card via `kanban create --type task --parent-id <id>` rather than burying it in narrative.

`kanban lint` warns on missing acceptance, missing verification on `done`, INVEST flags, and forbidden placeholders (`TBD`, `TODO`, `fill in`, `handle edge cases`, `as needed`, `similar to task`, `placeholder`).

---

## Subcommands

All subcommands accept `--kanban DIR` (default `kanban`). Run `kanban <cmd> --help` for full flags.

### Planning

| Command | Purpose |
|---|---|
| `kanban plan draft <requirements.md> [--out FILE]` | Read a free-form requirements doc and emit a plan-template skeleton with `<TBD>` placeholders. Closes the manual requirements→plan translation gap. |
| `kanban plan ingest <plan.md> [--dry-run] [--by @who]` | Ingest a structured plan into cards. Idempotent. Resolves `Depends:` to `blocked_by`. |

Plan templates for common shapes (feature, migration, refactor, bug-fix, spike) live at [`references/plan-templates.md`](references/plan-templates.md).

### Reading the board

| Command | Purpose |
|---|---|
| `kanban board [--all] [--stalled] [--stalled-days N]` | Group cards by status; with `--stalled`, show only `doing` cards started ≥ N days ago (default 1). |
| `kanban next [--assignee @me] [--tag T ...] [--all-tags] [--format human\|id\|path\|json]` | Highest-priority unblocked unassigned `todo` card. `--tag` filters by tag (repeatable; OR by default, AND with `--all-tags`). |
| `kanban blocked` | Active cards still blocked by ≥1 unfinished blocker; resolves blocker statuses. |
| `kanban unblocks <id>\|--all` | "If I finish #X, what becomes ready?" |
| `kanban search <term> [--tag T] [--all]` | Substring search OR exact case-insensitive tag match. |
| `kanban tags [--all]` | Tag usage histogram. |
| `kanban list [--all] [--no-header]` | Pipe-delimited machine export. |
| `kanban stats [--all] [--format human\|json] [--stalled-days N]` | Counts, WIP, cycle time, throughput, by-type. |

### Writing the board

| Command | Purpose |
|---|---|
| `kanban create --title "..." [--type T] [--story-format F] [--status S] [--priority P] [--assignee A] [--tags a,b] [--blocked-by 1,2] [--parent-id N] [--due D]` | Atomically create one card. |
| `kanban claim <id> [--as @who]` | Atomic claim under per-card lock. Sets `assignee` if unset (or matches). Exit 1 if already claimed by someone else. Replaces hand-rolled read-check-write-reread. |
| `kanban move <id> <status> [--note "msg"] [--archive] [--by @who]` | Move with side-effects under per-card lock: blocker enforcement, `started_at`/`done_at` stamping, narrative append. |
| `kanban split <id> [--pattern P] [--into N] [--commit]` | Show splitting patterns + create child cards. |
| `kanban validate [--quiet]` | Structural integrity: duplicate IDs, cycles, dangling blockers, archived-not-done. Exit 1 on any error. |
| `kanban lint [--card ID] [--plan FILE] [--all] [--quiet]` | Quality checks: INVEST, DoR/DoD, placeholders. Exit 1 on any warning (CI-friendly). |

### Roles (multi-agent dispatch)

| Command | Purpose |
|---|---|
| `kanban role list` | List the five role subagents and their descriptions. |
| `kanban role show <name>` | Print the full role prompt body. |
| `kanban role spawn <name> [--card ID] [--task "..."]` | Build a JSON envelope `{description, subagent_type, prompt}` ready to pipe into the Claude Code Agent tool. |

### Web viewer

| Command | Purpose |
|---|---|
| `kanban serve [--port 8765] [--host 127.0.0.1] [--include-archived]` | Local read-only web viewer. Filters by status, tag, assignee, priority, blocked, search. Live-refresh via SSE. |

---

## The Agile-for-AI Workflow

The skill is designed so a single human (or a meta-agent) can run a real Agile process by **dispatching role subagents that share the board**. The board is the only shared state; cards are the only durable artifacts.

### 1. Plan (Coordinator + you)

Use the planning workflow below to capture the goal and write a plan markdown. Ingest it:

```bash
kanban plan ingest kanban/plans/2026-05-03-feature.md
```

Cards land in `backlog`.

### 2. Refine (Product Owner)

Spawn the product-owner subagent to ratify acceptance, set INVEST-clean criteria, promote ready cards `backlog → todo`:

```bash
kanban role spawn product-owner --task "refine the new plan's backlog cards"
# pipe stdout into the Agent tool
```

The subagent runs `kanban lint`, edits cards to add acceptance, promotes via `kanban move <id> todo`.

### 3. Architect (Architect)

Optional but recommended for plans of 5+ cards. Spawn the architect to review the dependency graph, split oversized stories, identify risks:

```bash
kanban role spawn architect --task "review the new plan; split anything > 1 day"
```

Uses `kanban split` and `kanban unblocks --all` to find structural problems.

### 4. Run loop (Implementer × N + Reviewer)

Multiple implementers in parallel, each picks up the next card:

```bash
id=$(kanban next --assignee @me --format id)
[ -z "$id" ] && exit 0    # nothing ready
# ...claim by editing assignee, then:
kanban move "$id" doing --by @me
# ... do the work ...
kanban move "$id" done --note "shipped in commit abc1234" --by @me --archive
```

Spawn an implementer per card via `kanban role spawn implementer --card <id>`.

After each `done`, spawn a reviewer:

```bash
kanban role spawn reviewer --card <id> --task "verify against acceptance"
```

### 5. Health check (Coordinator)

Periodically:

```bash
kanban role spawn coordinator --task "board sweep; report stalls and needs-human"
```

Coordinator runs `kanban validate`, `kanban stats`, and `kanban search --tag needs-human`, then returns a one-paragraph summary.

---

## Multi-Agent Coordination Rules

When multiple agents share the board:

1. **`assignee` is the claim.** Use `kanban claim <id> --as @your-agent-id` — atomic under a per-card fcntl lock. Exit 0 means you own it; exit 1 means someone else got there first (back off, pick another card via `kanban next`). Only then `kanban move <id> doing`.

   The hand-rolled "read-check-write-reread" pattern is no longer needed.

2. **Per-card lock.** `kanban move` takes a per-card fcntl lock for the read-modify-write window. Two simultaneous moves on the same card serialise; the loser does not silently overwrite.

3. **ID lock.** `kanban create` and `kanban plan ingest` take a process-wide ID lock so concurrent allocators get distinct ids.

4. **Stay in your lane.** Each role has a Definition of Done. If you find work that belongs to another role, surface it via narrative and tag (`needs-design`, `needs-decision`, `needs-credentials`); don't silently extend scope.

5. **Cards are the source of truth.** Use `kanban` CLI commands. Never hand-edit `status`, `started_at`, `done_at`, or `blocked_by` (you may edit `assignee` only as part of the claim step).

6. **Loop guard.** If a card flips to handoff (`doing` → `todo` with `needs-*` tag) twice in a row, the **plan** is wrong, not the card. Re-run the architect on it.

---

## The Planning Workflow (Step-by-Step)

Work that takes more than a single card should start with a plan. The planning loop is a guided conversation, then a one-shot ingest.

### Step 1 — Capture the goal

Ask the user **one question at a time**. Don't dump a checklist.

- "What's the outcome — what does done look like, in one or two sentences?"
- "What's driving this now (deadline, incident, stakeholder ask)?"
- "What constraints matter — tech stack, areas off-limits, anything load-bearing?"

When you have enough, restate the goal back in one sentence and wait for confirmation.

### Step 2 — Scope check

- Does this cover **independent subsystems** that could ship separately? If yes, propose splitting into multiple plans.
- Is there a smaller version that delivers value in days instead of weeks? Surface it as Option A; the full version as Option B. Present 2–3 with a recommendation.

### Step 3 — Decompose into tasks

A good task list:

- Each task can be merged independently and ships value on its own.
- Each task names the **files it touches** and a one-line **acceptance criterion**.
- Dependencies are explicit (`Depends: 1, 2`), not implied by ordering.
- No placeholder text (`TBD`, `TODO`, `fill in`, `handle edge cases`, `similar to task N` are forbidden — `kanban lint` will catch them).

Aim for 3–10 tasks. Fewer suggests it could be one card; more suggests the goal is two plans.

### Step 4 — Write the plan

Save to `kanban/plans/<YYYY-MM-DD>-<slug>.md`:

```markdown
---
plan_id: 2026-05-03-user-auth      # required, unique
goal: One-sentence outcome
priority_default: Normal
tags_default: [auth, backend]
assignee_default: "@claude"        # optional
---

# Plan Title

## Goal
One sentence.

## Architecture
Two or three sentences about the approach.

## Tech Stack
Languages, frameworks, libraries that matter.

## Tasks

### 1. Short task title
**Priority:** High
**Files:** path/a.py, path/b.py
**Acceptance:** measurable criterion in one line.

Optional free-form description.

### 2. Next task
**Depends:** 1
**Files:** path/c.py
**Acceptance:** ...
```

See [`examples/plan-docs-search.md`](../../examples/plan-docs-search.md) for a full worked example.

### Step 5 — Self-review (lint the plan)

```bash
kanban lint --plan kanban/plans/2026-05-03-feature.md
```

Fix every warning before ingesting. The lint enforces:

- Spec coverage (every requirement maps to ≥1 task).
- No placeholders.
- INVEST-Small heuristic on task description length.
- No duplicate task numbers.

### Step 6 — Ingest

```bash
kanban plan ingest kanban/plans/2026-05-03-feature.md --dry-run
kanban plan ingest kanban/plans/2026-05-03-feature.md
```

The script is **idempotent** — re-running picks up newly added tasks without duplicating existing ones.

### Step 7 — Promote (Product Owner role)

Cards land in `backlog`. Spawn the product-owner subagent or do it manually:

```bash
kanban move 1 todo
```

This staging step is deliberate: it forces a second pass after seeing the cards in context.

---

## Narrative Record (Required)

Cards are durable source material. Do not rewrite or delete prior narrative.

`kanban move` automatically appends a transition line. The narrative-append logic preserves Narrative as a contiguous, ordered log even when downstream sections (`## Concerns`, `## Lint`) follow it.

For substantive thinking — decisions, dead ends, discoveries — open the card and append your own entry to `## Narrative` with an ISO-8601 datetime:

```markdown
## Narrative
- 2026-05-03T14:21:00Z: Discovered the auth flow needs device-based MFA; switching to WebAuthn. (by @claude)
- 2026-05-03T16:08:00Z: Implemented signup. Verified `python3 runtests.py` -> 142 passed. Commit a1b2c3d. (by @claude)
```

---

## Anti-Patterns to Avoid

- **Implementation before plan.** Multi-step work without a plan accumulates implicit decisions. Capture the goal first, even briefly.
- **Placeholders in cards.** "Add appropriate error handling" is not a card. `kanban lint` catches this.
- **`done` without verification.** Always record what proved it works and where. `kanban lint` warns when narrative on a `done` card lacks evidence keywords.
- **Burying follow-ups in narrative.** If something is left undone, open a child card via `kanban create --parent-id <id>`. Cards are findable; narrative entries are not.
- **Skipping the claim step in multi-agent runs.** Two agents both pulling `kanban next` and starting work without setting `assignee` will collide on the move-to-doing step.
- **Treating `archive` as a status.** It is a folder convention only — archived cards keep `status: done`. The CLI refuses to mutate archived cards to non-done.
- **Editing card files by hand for state changes.** Always use `kanban move` so the timestamps, lock, and narrative get stamped.
- **Bypassing blocker enforcement.** If `kanban move` exits 2, the blocker exists for a reason. Fix the upstream or escalate via narrative + `needs-decision` tag.
- **Cross-role scope creep.** Implementers don't refine acceptance; architects don't write code; reviewers don't promote backlog cards. Stay in lane.

---

## Local Web Viewer

```bash
kanban serve --kanban kanban/
# → http://127.0.0.1:8765
```

Filters by status, tag, assignee, priority, blocked, free-text search. Live-updates via Server-Sent Events as cards change on disk. Read-only. Stdlib Python — no install step.

`--host 0.0.0.0` exposes on LAN; default is loopback.
