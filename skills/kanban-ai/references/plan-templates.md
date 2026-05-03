# Plan Templates

Skeletons for common work shapes. Copy one, fill in the bracketed bits, then
run `kanban lint --plan <file>` and `kanban plan ingest <file>`.

These are starting points, not gospel. Delete tasks that don't apply, add
ones that do. Every `<TBD>` and bracketed placeholder must be replaced before
ingest — `kanban lint` will catch leftovers.

---

## 1. New Feature (API + UI + Tests)

For a user-visible feature that touches backend, frontend, and tests.

```markdown
---
plan_id: <YYYY-MM-DD>-<slug>
goal: <one-sentence outcome>
priority_default: Normal
tags_default: [feature]
---

# <Feature Name>

## Goal
<one sentence>

## Architecture
<two or three sentences: where this lives, what it touches, what's deliberately out of scope>

## Tech Stack
<key languages, frameworks, libraries>

## Tasks

### 1. Data model & migration
**Files:** <models/...>, <migrations/...>
**Acceptance:** migration applies cleanly on a fresh DB and a populated DB; new fields present.

### 2. Backend endpoint
**Depends:** 1
**Files:** <api/...>, <tests/test_<endpoint>.py>
**Acceptance:** endpoint returns expected shape on happy path; rejects malformed input with 400.

### 3. Backend unit + integration tests
**Depends:** 2
**Files:** <tests/...>
**Acceptance:** test coverage for happy path, validation errors, and one auth/permission case.

### 4. Frontend component
**Depends:** 2
**Files:** <ui/...>
**Acceptance:** component renders on the new route; form submits and shows result.

### 5. Frontend tests
**Depends:** 4
**Files:** <ui/tests/...>
**Acceptance:** unit test for happy path; one e2e test through the new flow.

### 6. Documentation
**Depends:** 5
**Files:** README.md, docs/<...>
**Acceptance:** new endpoint documented; migration noted in changelog.
```

---

## 2. Migration

For replacing one implementation with another while keeping the system live.

```markdown
---
plan_id: <YYYY-MM-DD>-<slug>
goal: <replace X with Y>
priority_default: Normal
tags_default: [migration]
---

# Migrate <X> → <Y>

## Goal
Replace <X> with <Y>, with no downtime, no data loss, and no behaviour change visible to users.

## Architecture
<approach: feature flag? dual-write? read-from-both?>

## Tech Stack
<languages, libraries>

## Tasks

### 1. Add the new system in parallel (no traffic)
**Files:** <new code>, <feature flag>
**Acceptance:** new code compiles and is reachable behind a flag; existing tests still pass.

### 2. Backfill / dual-write
**Depends:** 1
**Files:** <writers>, <backfill script>
**Acceptance:** both systems hold consistent state on every write; backfill completes without errors.

### 3. Cutover read traffic
**Depends:** 2
**Files:** <readers>, <flag>
**Acceptance:** all reads go to <Y>; <X> still receives writes; metrics show no error rate regression.

### 4. Cutover write traffic
**Depends:** 3
**Files:** <writers>, <flag>
**Acceptance:** all writes go to <Y> only; <X> is read-only; one full business day passes with no incidents.

### 5. Remove <X>
**Depends:** 4
**Priority:** Normal
**Files:** <delete code>, <delete data>
**Acceptance:** no references to <X> in code or config; storage reclaimed; flag deleted.
```

---

## 3. Refactor

For improving internal structure without changing behaviour.

```markdown
---
plan_id: <YYYY-MM-DD>-<slug>
goal: <internal change>
priority_default: Normal
tags_default: [refactor]
---

# Refactor <area>

## Goal
<one sentence; emphasise the reason for refactoring, not just "clean it up">

## Architecture
<the target shape; what's wrong with the current shape>

## Tasks

### 1. Cover the existing behaviour with tests (characterisation)
**Files:** <tests/...>
**Acceptance:** every entry point in the area under test has a test; coverage ≥ <N>%; full suite passes.

### 2. Extract <component>
**Depends:** 1
**Files:** <new file>, <old file>
**Acceptance:** new module compiles in isolation; old code still works through a thin shim; tests pass.

### 3. Migrate callers to <new API>
**Depends:** 2
**Files:** <call sites>
**Acceptance:** zero callers of the old API remain (grep returns empty); tests pass.

### 4. Delete the shim
**Depends:** 3
**Files:** <old file>
**Acceptance:** dead code removed; tests still pass.
```

---

## 4. Bug Fix

For a non-trivial bug requiring investigation, fix, and regression test.

```markdown
---
plan_id: <YYYY-MM-DD>-<slug>
goal: <fix bug>
priority_default: High
tags_default: [bug]
---

# Fix: <one-line summary>

## Goal
Resolve <issue> so that <observed-bad> becomes <expected-good>.

## Symptom
<one paragraph: what the user sees, with link to bug report or stack trace>

## Tasks

### 1. Reproduce
**Files:** <tests/test_repro_<bug>.py>
**Acceptance:** new test reliably fails for the reason in the bug report; runs in <60s.

### 2. Root cause
**Depends:** 1
**Files:** (none — investigative; output is the narrative entry)
**Acceptance:** narrative entry names the line(s) responsible and explains the failure mode in one paragraph.

### 3. Fix + regression test green
**Depends:** 2
**Files:** <fix location>, <test from #1>
**Acceptance:** test from #1 passes; full suite passes; manual repro in dev no longer triggers.

### 4. Backport / release notes
**Depends:** 3
**Files:** <changelog>, <branches>
**Acceptance:** changelog updated; relevant release branches receive the fix; ticket closed.
```

---

## 5. Spike (Time-Boxed Research)

For exploratory work whose outcome is knowledge.

```markdown
---
plan_id: <YYYY-MM-DD>-spike-<slug>
goal: <answer the question>
priority_default: Normal
tags_default: [spike]
---

# Spike: <question>

## Goal
Answer: <specific question, e.g. "Can we use library X for use case Y?">

## Time Box
<N hours / days> — when this expires, the spike ends regardless of conclusion.

## Tasks

### 1. Build a minimal prototype
**Files:** <throwaway directory>
**Acceptance:** prototype runs end-to-end on the chosen happy path; code is throwaway.

### 2. Measure / evaluate
**Depends:** 1
**Files:** (none — output is data)
**Acceptance:** measurements collected for <metrics>; comparison against the alternative captured in narrative.

### 3. Recommendation + follow-up cards
**Depends:** 2
**Files:** kanban/spike-<slug>-findings.md
**Acceptance:** one-page recommendation written; if recommendation is "go", follow-up implementation cards opened in the backlog (each with `parent_id` linking back to the spike's epic).
```

---

## When To Roll Your Own

These templates aren't a constraint — they're a head start. If your work doesn't fit any of them (e.g. an incident retrospective, a one-off operational change, a research project), write the plan from scratch. The required shape is just:

- `plan_id` (frontmatter)
- a body
- one or more `### N. <title>` task headings with `**Files:**` and `**Acceptance:**`

`kanban lint --plan <file>` will tell you if anything's missing.
