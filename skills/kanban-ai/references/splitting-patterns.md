# Story-splitting patterns

Use these when a story is too large to ship in one slice. Each pattern keeps
both halves independently shippable. Try them in order — earlier ones apply
more often. Avoid horizontal splits (DB-only, UI-only) that ship no user
value alone.

---

## 1. Workflow steps

**When to use:** the story walks the user through a multi-step process you can
deliver one step at a time.

**How to apply:** list each step start-to-finish, then ship one (or a contiguous
subset) per card. Step 1 alone must leave the user functional even if later
steps are stubbed.

**Example:** "Place a takeout order" → (a) browse menu and add to cart, (b)
submit cart and pay, (c) receive confirmation email.

---

## 2. Business rule variations (Rules)

**When to use:** the story bundles many independent rules — pricing tiers,
eligibility checks, regional tax.

**How to apply:** ship the simplest rule first (flat price, US-only), then add
each variation as a follow-up. Pick the rule covering the largest population.

**Example:** "Calculate shipping cost" → (a) flat $5 domestic, (b) weight
tiers, (c) international with customs.

---

## 3. Happy / unhappy path

**When to use:** the success path is small but error and edge-case handling
balloons the story.

**How to apply:** ship the happy path first with crude failure handling
(generic 500, log-and-rethrow). Each unhappy branch becomes its own card.

**Example:** "Submit a form" → (a) happy path persists and redirects, (b)
network-failure retry, (c) inline validation errors.

---

## 4. Variations in data (Data)

**When to use:** the story handles many input shapes — file formats, payment
types, languages.

**How to apply:** support one representative variant first, then add a card
per variant. Pick the one covering most users.

**Example:** "Import contacts" → (a) CSV with US name/email columns, (b)
vCard, (c) Google OAuth import.

---

## 5. Data entry methods (Interfaces)

**When to use:** the same action is exposed through several interfaces — web
form, CLI, REST, mobile.

**How to apply:** build the action behind one interface end-to-end, then add
others reusing the core. Pick the cheapest interface first.

**Example:** "Create a kanban card" → (a) CLI `kanban create`, (b) web form,
(c) REST `POST /cards`. CLI alone proves the model.

---

## 6. Defer performance

**When to use:** a strict performance target drives most of the complexity
(caching, indexing, pagination).

**How to apply:** ship a correct-but-slow version first; file the speed-up as
a separate card with measured baseline and target.

**Example:** "Search 1M-card archive in <100ms" → (a) linear-scan grep
returning correct results, (b) inverted-index search hitting the target.

---

## 7. Operations (CRUD)

**When to use:** the story is "manage X" and implies create + read + update +
delete + list.

**How to apply:** ship read/list first (lowest risk), then create, update,
delete. Each operation is its own card.

**Example:** "Manage user accounts" → (a) list + view, (b) create, (c) edit,
(d) deactivate. Read-only ships fastest and informs the write paths.

---

## 8. Acceptance criteria

**When to use:** multiple acceptance criteria with no other natural seam;
each AC is its own slice.

**How to apply:** turn each acceptance bullet into a child card. Drop ACs not
truly needed for v1 — splitting often reveals gold-plating.

**Example:** "Comment on a card" with ACs post / edit own / delete own /
@-mention / markdown → five cards in priority order.

---

## 9. Spike

**When to use:** the story can't be sized because too much is unknown
(third-party API, performance, library choice).

**How to apply:** create a time-boxed research spike (type=spike) whose
output is a written recommendation or measured benchmark. Re-estimate the
original story after.

**Example:** "Send transactional email via SES" → spike "evaluate SES vs
Postmark vs SendGrid" (2 days, deliverable: comparison doc).

---

## 10. Roles

**When to use:** the story serves several user roles (admin/editor/viewer;
doctor/nurse/patient) and each role's experience is independent.

**How to apply:** split one card per role. Ship the role with the most users
or on the critical path first.

**Example:** "View patient chart" → (a) doctor (full record + edit
diagnoses), (b) nurse (read + add vitals), (c) patient (read own record).

---

## Sources

- Humanizing Work, *The Humanizing Work Guide to Splitting User Stories* — https://www.humanizingwork.com/the-humanizing-work-guide-to-splitting-user-stories/
- Mike Cohn, *Five Simple but Powerful Ways to Split User Stories* (SPIDR) — https://www.mountaingoatsoftware.com/blog/five-simple-but-powerful-ways-to-split-user-stories
- Agile Alliance glossary, *INVEST* — https://agilealliance.org/glossary/invest/
