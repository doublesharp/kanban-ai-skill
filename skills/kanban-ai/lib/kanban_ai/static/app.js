(() => {
  const STATUSES = ["backlog", "todo", "doing", "done"];
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (s) => String(s).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
  const escA = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const state = { cards: [], filters: readURL() };

  function readURL() {
    const p = new URLSearchParams(location.search);
    return {
      statuses: new Set(p.getAll("status").length ? p.getAll("status") : STATUSES),
      tag: p.get("tag") || "",
      assignee: p.get("assignee") || "",
      highOnly: p.get("priority") === "High",
      blockedOnly: p.get("blocked") === "true",
      q: p.get("q") || "",
    };
  }

  function writeURL() {
    const p = new URLSearchParams(), f = state.filters;
    for (const s of STATUSES) if (f.statuses.has(s)) p.append("status", s);
    if (f.tag) p.set("tag", f.tag);
    if (f.assignee) p.set("assignee", f.assignee);
    if (f.highOnly) p.set("priority", "High");
    if (f.blockedOnly) p.set("blocked", "true");
    if (f.q) p.set("q", f.q);
    const qs = p.toString();
    history.replaceState(null, "", qs ? "?" + qs : location.pathname);
  }

  function applyToInputs() {
    const f = state.filters;
    $$("input[data-status]").forEach((el) => { el.checked = f.statuses.has(el.dataset.status); });
    $("#priority-filter").checked = f.highOnly;
    $("#blocked-filter").checked = f.blockedOnly;
    $("#q").value = f.q;
    $("#tag-filter").value = f.tag;
    $("#assignee-filter").value = f.assignee;
  }

  function refreshDropdowns() {
    const tags = new Set(), assignees = new Set();
    for (const c of state.cards) {
      (c.tags || []).forEach((t) => tags.add(t));
      if (c.assignee) assignees.add(c.assignee);
    }
    fill("#tag-filter", [...tags].sort(), state.filters.tag);
    fill("#assignee-filter", [...assignees].sort(), state.filters.assignee);
  }

  function fill(sel, values, current) {
    $(sel).innerHTML = '<option value="">all</option>' +
      values.map((v) => `<option value="${escA(v)}"${v === current ? " selected" : ""}>${esc(v)}</option>`).join("");
  }

  function filtered() {
    const f = state.filters, q = f.q.trim().toLowerCase();
    return state.cards.filter((c) => {
      if (!f.statuses.has(c.status)) return false;
      if (f.tag && !(c.tags || []).includes(f.tag)) return false;
      if (f.assignee && c.assignee !== f.assignee) return false;
      if (f.highOnly && c.priority !== "High") return false;
      if (f.blockedOnly && !(c.blocked_by && c.blocked_by.length)) return false;
      if (q && !((c.title || "") + "\n" + (c.body || "")).toLowerCase().includes(q)) return false;
      return true;
    });
  }

  function render() {
    const cards = filtered();
    const groups = Object.fromEntries(STATUSES.map((s) => [s, []]));
    for (const c of cards) (groups[c.status] || (groups[c.status] = [])).push(c);
    for (const s of STATUSES) {
      const col = $(`.column[data-status="${s}"]`);
      $(".cards", col).innerHTML = groups[s].map(renderCard).join("");
      $("[data-count]", col).textContent = `(${groups[s].length})`;
    }
    $$(".card").forEach((el) => el.addEventListener("click", () => openPanel(el.dataset.id)));
  }

  function renderCard(c) {
    const high = c.priority === "High" ? '<span class="badge high">High</span>' : "";
    const bl = (c.blocked_by && c.blocked_by.length) ? `<span class="badge blocked">blocked by ${c.blocked_by.join(", ")}</span>` : "";
    const ar = c.archived ? '<span class="badge archived">archived</span>' : "";
    const tags = (c.tags || []).map((t) => `<span class="tag">${esc(t)}</span>`).join("");
    const meta = [c.assignee, c.due_date].filter(Boolean).map(esc).join(" · ");
    return `<div class="card" data-id="${escA(String(c.id))}">
      <div class="row"><span class="id">#${esc(String(c.id))}</span><span class="title">${esc(c.title)}</span></div>
      <div class="row">${high}${bl}${ar}</div>
      ${meta ? `<div class="meta">${meta}</div>` : ""}
      ${tags ? `<div class="tags">${tags}</div>` : ""}
    </div>`;
  }

  function openPanel(id) {
    const c = state.cards.find((x) => String(x.id) === String(id));
    if (!c) return;
    $("#panel-title").textContent = `#${c.id} ${c.title}`;
    $("#panel-meta").textContent = [
      c.status, c.priority, c.assignee, c.due_date,
      c.blocked_by && c.blocked_by.length ? "blocked by " + c.blocked_by.join(", ") : "",
      (c.tags || []).join(", "), c.archived ? "archived" : "",
    ].filter(Boolean).join(" · ");
    $("#panel-body").textContent = c.body || "(no body)";
    $("#panel").classList.remove("hidden");
  }

  async function loadCards() {
    try {
      state.cards = await (await fetch("/api/cards")).json();
      refreshDropdowns(); applyToInputs(); render();
    } catch (e) { console.error("load failed", e); }
  }

  function setLive(on) {
    const el = $("#live");
    el.textContent = on ? "Live" : "Disconnected";
    el.classList.toggle("connected", on);
    el.classList.toggle("disconnected", !on);
  }

  function startSSE() {
    let es;
    const open = () => {
      try {
        es = new EventSource("/api/events");
        es.onopen = () => setLive(true);
        es.onerror = () => { setLive(false); if (es) es.close(); setTimeout(open, 2000); };
        es.addEventListener("refresh", () => loadCards());
      } catch { setLive(false); setTimeout(open, 2000); }
    };
    open();
  }

  // Bind UI
  const onChange = () => { writeURL(); render(); };
  $$("input[data-status]").forEach((el) => el.addEventListener("change", () => {
    if (el.checked) state.filters.statuses.add(el.dataset.status);
    else state.filters.statuses.delete(el.dataset.status);
    onChange();
  }));
  $("#tag-filter").addEventListener("change", (e) => { state.filters.tag = e.target.value; onChange(); });
  $("#assignee-filter").addEventListener("change", (e) => { state.filters.assignee = e.target.value; onChange(); });
  $("#priority-filter").addEventListener("change", (e) => { state.filters.highOnly = e.target.checked; onChange(); });
  $("#blocked-filter").addEventListener("change", (e) => { state.filters.blockedOnly = e.target.checked; onChange(); });
  let qt;
  $("#q").addEventListener("input", (e) => {
    clearTimeout(qt);
    qt = setTimeout(() => { state.filters.q = e.target.value; onChange(); }, 100);
  });
  $("#panel-close").addEventListener("click", () => $("#panel").classList.add("hidden"));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("#panel").classList.add("hidden"); });

  loadCards();
  startSSE();
})();
