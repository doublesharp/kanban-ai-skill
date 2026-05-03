---
plan_id: 2026-05-03-docs-search
goal: Add full-text search to the documentation site
priority_default: Normal
tags_default: [search, docs]
assignee_default: "@claude"
---

# Documentation Search

## Goal
Let visitors find any page on the docs site by typing a keyword and clicking
through to a ranked list of matches.

## Architecture
A static index built at docs-publish time (no runtime database). The browser
fetches the index and runs the search client-side. Results page lists the top
ten matches with a snippet showing the matched terms in context.

## Tech Stack
Whatever the docs site already uses (the index format and search library are
deliberately a Spike, since "best small JS search lib" changes year-to-year).

## Tasks

### 1. Spike: choose an index format and search library
**Type:** spike
**Priority:** High
**Files:** notes/search-spike.md
**Acceptance:** A one-page recommendation comparing at least three options on
index size, query latency on a 500-page corpus, and CDN-friendliness.
Recommendation is committed; follow-up implementation cards are opened with
`parent_id` linking back to this spike.

Time-boxed at half a day. Output is knowledge, not production code.

### 2. Build the search index at publish time
**Depends:** 1
**Priority:** High
**Files:** scripts/build_search_index.<ext>, ci/publish.yml
**Acceptance:** Running the publish pipeline emits a single
`docs/search-index.json` artifact under 1 MB compressed for the current corpus.
CI fails if the file is missing or larger than 5 MB.

When [a docs page is added or edited], I want to [the index to update
automatically on the next publish], so I can [trust search results stay fresh].

### 3. Search input in the navigation bar
**Depends:** 1
**Tags:** search, docs, ui
**Files:** layouts/header.html, assets/css/search.css
**Acceptance:** A search input appears in the top nav on every page (desktop
and mobile). Pressing `/` focuses it. Pressing `Esc` clears focus.

As a [docs visitor], I want to [start a search from any page without
navigating], so that [I find what I need in one keystroke].

### 4. Results page
**Depends:** 2, 3
**Files:** layouts/search.html, assets/js/search.js
**Acceptance:** Submitting the search input navigates to `/search?q=<term>` and
shows up to 10 ranked results. Each result shows page title, breadcrumb path,
and a 2–3 line snippet with the matched term highlighted. Empty result set
shows a "no matches" message and a link to the docs home.

### 5. Keyboard navigation through results
**Depends:** 4
**Tags:** search, docs, a11y
**Files:** assets/js/search.js
**Acceptance:** On the results page, `↓`/`↑` move focus between results,
`Enter` opens the focused result. Focus is visible (outline). Screen readers
announce the result count and the focused item.

### 6. Analytics: log queries with no results
**Depends:** 4
**Priority:** Normal
**Files:** assets/js/search.js, ci/analytics-config.json
**Acceptance:** Every empty-result query is sent to the analytics pipeline
with the query string and the page count of the corpus at that moment. PII
(query strings that look like emails or tokens) is redacted before send.

### 7. Document the feature for content authors
**Depends:** 4
**Files:** docs/contributing/search.md, README.md
**Acceptance:** A new contributor reading `docs/contributing/search.md` can
correctly answer: how is the index built, how do I exclude a page, what makes
a page rank higher.
