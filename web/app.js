const $ = s => document.querySelector(s);
let token = localStorage.getItem("kbtoken"), me = null;

const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const can = p => me && me.permissions.includes(p);
const fmt = iso => (iso || "").replace("T", " ").slice(0, 16);

async function api(path, method = "GET", body) {
  const r = await fetch("/api" + path, {
    method, headers: {"Content-Type": "application/json", ...(token ? {Authorization: "Bearer " + token} : {})},
    body: body ? JSON.stringify(body) : undefined});
  const d = await r.json().catch(() => ({}));
  if (r.status === 401 && token) { signOut(); throw new Error("Session expired"); }
  if (!r.ok) throw new Error(d.error || r.statusText);
  return d;
}
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.remove("hidden"); setTimeout(() => t.classList.add("hidden"), 3200); }
async function act(fn) { try { await fn(); } catch (e) { toast("⚠ " + e.message); } }

// minimal, safe markdown renderer (escapes first)
function md(src) {
  const out = []; let list = false;
  for (const raw of esc(src).split("\n")) {
    let l = raw.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\*(.+?)\*/g, "<i>$1</i>").replace(/_\((.+?)\)_/g, "<i>($1)</i>");
    const li = /^\s*(-|\d+\.)\s+(.*)/.exec(l);
    if (li) { if (!list) { out.push("<ul>"); list = true; } out.push("<li>" + li[2] + "</li>"); continue; }
    if (list) { out.push("</ul>"); list = false; }
    if (/^### /.test(l)) out.push("<h3>" + l.slice(4) + "</h3>");
    else if (/^## /.test(l)) out.push("<h2>" + l.slice(3) + "</h2>");
    else if (/^# /.test(l)) out.push("<h1>" + l.slice(2) + "</h1>");
    else if (/^&gt; /.test(l)) out.push("<blockquote>" + l.slice(5) + "</blockquote>");
    else if (l.trim()) out.push("<p>" + l + "</p>");
  }
  if (list) out.push("</ul>");
  return '<div class="md">' + out.join("") + "</div>";
}

// ---------------------------------------------------------------- auth + shell
$("#loginForm").onsubmit = e => { e.preventDefault(); act(async () => {
  const d = await api("/login", "POST", {username: $("#u").value, password: $("#p").value});
  token = d.token; localStorage.setItem("kbtoken", token); $("#loginErr").textContent = ""; boot();
}).then(() => {}); };
document.querySelectorAll(".chips button").forEach(b => b.onclick = () => { $("#u").value = b.dataset.u; $("#p").value = "Passw0rd!demo"; });
$("#logout").onclick = async () => { try { await api("/logout", "POST"); } catch (e) {} signOut(); };
function signOut() { token = null; me = null; localStorage.removeItem("kbtoken"); $("#app").classList.add("hidden"); $("#login").classList.remove("hidden"); }

const VIEWS = [
  ["dashboard", "Dashboard", "dashboard", viewDashboard],
  ["desk", "Support Desk", "search", viewDesk],
  ["articles", "Articles", "articles:read", viewArticles],
  ["agent", "Agent", "agent:run", viewAgent],
  ["drafts", "Draft Review", "drafts:read", viewDrafts],
  ["activity", "Activity", "activity:read", viewActivity],
  ["users", "Users", "users:read", viewUsers],
];

async function boot() {
  if (!token) return signOut();
  try { me = await api("/me"); } catch (e) { return signOut(); }
  $("#login").classList.add("hidden"); $("#app").classList.remove("hidden");
  $("#who").textContent = `${me.full_name} · ${me.role}`;
  $("#nav").innerHTML = VIEWS.filter(v => can(v[2])).map(v => `<a data-v="${v[0]}">${v[1]}</a>`).join("");
  $("#nav").onclick = e => { if (e.target.dataset.v) location.hash = e.target.dataset.v; };
  route();
}
window.onhashchange = () => me && route();
function route() {
  const [name, arg] = (location.hash.slice(1) || "").split("/");
  const allowed = VIEWS.filter(v => can(v[2]));
  const v = allowed.find(v => v[0] === name) || allowed[0];
  document.querySelectorAll("nav a").forEach(a => a.classList.toggle("active", a.dataset.v === v[0]));
  act(() => v[3](arg));
}

// ---------------------------------------------------------------- dashboard
async function viewDashboard() {
  const d = await api("/dashboard"), s = d.stats;
  const stat = (n, l) => `<div class="stat"><b>${n}</b><span class="muted">${l}</span></div>`;
  $("#main").innerHTML = `
    <div class="grid">${stat(s.articles, "Articles")}${stat(s.stale_articles, "Not reviewed > 180 days")}${stat(s.contradictions, "Contradictions found")}
      ${stat(s.failed_searches, "Failed searches (90d)")}${stat(s.tickets, "Tickets (90d)")}${stat(s.pending_drafts, "Drafts awaiting SME")}</div>
    <div class="card"><div class="row"><h2 class="grow">Articles most likely to be outdated</h2>
      ${can("agent:run") ? '<button class="primary" onclick="location.hash=\'agent\'">Run agent →</button>' : ""}</div>
      <table><tr><th>Article</th><th>Risk</th><th>Why</th><th></th></tr>
      ${d.candidates.filter(c => c.score > 0).map(c => `<tr class="click" onclick="location.hash='articles/${c.article_id}'">
        <td><b>${esc(c.title)}</b><br><span class="muted">${esc(c.category)}</span></td>
        <td style="width:110px"><div class="bar"><i style="width:${Math.min(c.score, 100)}%"></i></div>${c.score}</td>
        <td>${c.reasons.map(esc).join("<br>")}</td>
        <td>${c.pending_draft ? '<span class="badge pending">draft pending</span>' : ""}</td></tr>`).join("")}</table></div>
    <div class="two">
      <div class="card"><h2>Content gaps (no article covers these)</h2>
        ${d.gaps.length ? d.gaps.map(g => `<p><b>${esc(g.theme)}</b> <span class="badge">${g.count}</span><br><span class="muted">${g.samples.map(esc).join(" · ")}</span></p>`).join("") : '<p class="muted">None detected.</p>'}</div>
      <div class="card"><h2>Top failed searches</h2>
        <table>${d.top_failed.map(f => `<tr><td>${esc(f.query)}</td><td>${f.count}</td></tr>`).join("")}</table></div>
    </div>`;
}

// ---------------------------------------------------------------- support desk
async function viewDesk() {
  $("#main").innerHTML = `
    <div class="card"><h2>Search the knowledge base</h2>
      <form id="sf" class="row"><input class="grow" id="q" placeholder="e.g. refund after 30 days" required><button class="primary">Search</button></form>
      <div id="res"></div></div>
    <div class="two">
      ${can("tickets:create") ? `<form id="tf" class="card"><h2>Log a resolved ticket</h2>
        <label>Subject<input id="ts" required></label><label>Customer question<textarea id="tb" style="min-height:70px"></textarea></label>
        <label>How you resolved it<textarea id="tr" style="min-height:70px"></textarea></label><button class="primary">Save ticket</button></form>` : ""}
      <div class="card"><h2>Recent tickets</h2><div id="tl"></div></div></div>`;
  $("#sf").onsubmit = e => { e.preventDefault(); act(async () => {
    const d = await api("/search?q=" + encodeURIComponent($("#q").value));
    $("#res").innerHTML = (d.results.length ? d.results.map(r => `<div class="card"><b>${esc(r.title)}</b> <span class="badge">${esc(r.category)}</span>
      ${r.age_days > 180 ? `<span class="badge pending">last reviewed ${r.age_days}d ago</span>` : ""}<p class="muted">${esc(r.snippet)}</p>
      <button onclick="location.hash='articles/${r.id}'">Open</button></div>`).join("") : '<p class="muted">No article found.</p>') +
      `<div class="row"><span>Did this answer your question?</span><button id="y">Yes</button><button id="n" class="bad">No — log as failed search</button></div>`;
    $("#y").onclick = () => act(async () => { await api(`/search/${d.search_id}/feedback`, "POST", {helpful: true}); toast("Thanks!"); });
    $("#n").onclick = () => act(async () => { await api(`/search/${d.search_id}/feedback`, "POST", {helpful: false}); toast("Logged. The agent will see this."); });
  }); };
  if ($("#tf")) $("#tf").onsubmit = e => { e.preventDefault(); act(async () => {
    await api("/tickets", "POST", {subject: $("#ts").value, body: $("#tb").value, resolution: $("#tr").value}); toast("Ticket saved"); viewDesk(); }); };
  const t = await api("/tickets");
  $("#tl").innerHTML = `<table>${t.slice(0, 12).map(x => `<tr><td>#${x.id}</td><td>${esc(x.subject)}</td><td class="muted">${fmt(x.created_at)}</td></tr>`).join("")}</table>`;
}

// ---------------------------------------------------------------- articles
async function viewArticles(id) {
  if (id) return articleDetail(id);
  const rows = await api("/articles");
  $("#main").innerHTML = `<div class="card"><div class="row"><h2 class="grow">Articles</h2>
    ${can("articles:write") ? '<button onclick="newArticle()">+ New article</button>' : ""}</div>
    <table><tr><th>Title</th><th>Category</th><th>Version</th><th>Last reviewed</th><th></th></tr>
    ${rows.map(r => `<tr class="click" onclick="location.hash='articles/${r.id}'"><td><b>${esc(r.title)}</b></td><td>${esc(r.category)}</td><td>v${r.version}</td>
      <td>${r.age_days}d ago ${r.age_days > 180 ? '<span class="badge pending">stale</span>' : ""}</td>
      <td>${r.pending_drafts ? '<span class="badge pending">draft pending</span>' : ""}</td></tr>`).join("")}</table></div>`;
}
async function articleDetail(id) {
  const a = await api("/articles/" + id);
  $("#main").innerHTML = `<p><a href="#articles">← All articles</a></p><div class="card"><div class="row"><h2 class="grow">${esc(a.title)}</h2>
    ${can("articles:write") ? '<button id="ed">Edit</button>' : ""}</div>
    <p class="muted">${esc(a.category)} · v${a.version} · last reviewed ${a.age_days} days ago</p><div id="ab">${md(a.body)}</div></div>
    <div class="card"><h3>Version history</h3><table>${a.versions.map(v => `<tr><td>v${v.version}</td><td>${esc(v.note || "")}</td><td>${esc(v.changed_by || "system")}</td><td class="muted">${fmt(v.created_at)}</td></tr>`).join("")}</table></div>`;
  if ($("#ed")) $("#ed").onclick = () => { $("#ab").innerHTML = `<label>Title<input id="et" value="${esc(a.title)}"></label><textarea id="eb" style="min-height:260px">${esc(a.body)}</textarea>
    <button class="primary" id="sv">Save new version</button>`;
    $("#sv").onclick = () => act(async () => { await api("/articles/" + id, "PUT", {title: $("#et").value, body: $("#eb").value}); toast("Saved"); articleDetail(id); }); };
}
window.newArticle = () => {
  $("#main").innerHTML = `<form id="nf" class="card"><h2>New article</h2><label>Title<input id="nt" required></label><label>Category<input id="nc" required></label>
    <label>Body (markdown)<textarea id="nb" required></textarea></label><button class="primary">Publish</button></form>`;
  $("#nf").onsubmit = e => { e.preventDefault(); act(async () => { const r = await api("/articles", "POST", {title: $("#nt").value, category: $("#nc").value, body: $("#nb").value}); location.hash = "articles/" + r.id; }); };
};

// ---------------------------------------------------------------- agent
function stepsHtml(steps) {
  return `<div class="steps">${steps.map(s => `<div><code>${esc(s.tool)}</code> <span class="muted">${esc(JSON.stringify(s.input))}</span><br>${esc(s.output)}</div>`).join("")}</div>`;
}
async function viewAgent() {
  const runs = await api("/agent/runs");
  $("#main").innerHTML = `<div class="card"><h2>Knowledge Quality Agent</h2>
    <p class="muted">Reviews recent tickets and failed searches, finds outdated or contradictory articles and drafts updates with supporting examples. It never publishes — an SME approves every draft.</p>
    <div class="row"><label>Look back (days)<input id="ad" type="number" value="90" min="7" max="365" style="width:110px"></label>
    <label>Max drafts<input id="am" type="number" value="3" min="1" max="10" style="width:110px"></label>
    <button class="primary" id="go">Run agent</button></div><div id="out"></div></div>
    <div class="card"><h3>Previous runs</h3>${runs.map(r => `<details><summary>#${r.id} · ${fmt(r.created_at)} · ${esc(r.by || "")} — ${esc(r.summary)}</summary>${stepsHtml(r.steps)}</details>`).join("") || '<p class="muted">No runs yet.</p>'}</div>`;
  $("#go").onclick = () => act(async () => {
    $("#go").disabled = true;
    try { const r = await api("/agent/run", "POST", {days: +$("#ad").value, max_drafts: +$("#am").value});
      $("#out").innerHTML = `<h3>Result</h3><p><b>${esc(r.summary)}</b></p>${stepsHtml(r.steps)}${can("drafts:read") ? '<button class="primary" onclick="location.hash=\'drafts\'">Review drafts →</button>' : ""}`;
    } finally { $("#go").disabled = false; }
  });
}

// ---------------------------------------------------------------- drafts
async function viewDrafts(id) {
  if (id) return draftDetail(id);
  const rows = await api("/drafts");
  $("#main").innerHTML = `<div class="card"><h2>Draft review queue</h2><table><tr><th>#</th><th>Article</th><th>Priority</th><th>Status</th><th>Created</th></tr>
    ${rows.map(d => `<tr class="click" onclick="location.hash='drafts/${d.id}'"><td>${d.id}</td><td><b>${esc(d.article_title)}</b><br><span class="muted">${esc(d.rationale)}</span></td>
    <td>${d.priority}</td><td><span class="badge ${d.status}">${d.status}</span></td><td class="muted">${fmt(d.created_at)}</td></tr>`).join("") || '<tr><td class="muted">No drafts yet. Run the agent.</td></tr>'}</table></div>`;
}
async function draftDetail(id) {
  const d = await api("/drafts/" + id), ev = d.evidence, pend = d.status === "pending";
  $("#main").innerHTML = `<p><a href="#drafts">← Queue</a></p>
    <div class="card"><div class="row"><h2 class="grow">${esc(d.article_title)} <span class="badge ${d.status}">${d.status}</span></h2><span class="badge">generator: ${esc(d.generator)}</span></div>
    <p>${esc(d.rationale)}</p>${d.outdated ? '<p class="err">The article changed after this draft was created — it can no longer be approved.</p>' : ""}</div>
    <div class="two"><div class="card"><h3>Supporting examples</h3>
      ${(ev.tickets || []).map(t => `<p><b>#${t.id} ${esc(t.subject)}</b><br><span class="muted">${esc(t.resolution)}</span></p>`).join("") || '<p class="muted">None</p>'}</div>
    <div class="card"><h3>Failed searches &amp; conflicts</h3>
      ${(ev.failed_searches || []).map(f => `<p>“${esc(f.query)}” <span class="badge">${f.count}</span></p>`).join("")}
      ${(ev.contradictions || []).map(c => `<p class="err">Conflicts with <b>${esc(c.other_title)}</b>:<br>“${esc(c.mine)}” vs “${esc(c.theirs)}”</p>`).join("")}</div></div>
    <div class="card"><h3>Proposed changes</h3><div class="diff">${d.diff.map(l => `<div class="${l.t === "eq" ? "" : l.t}">${l.t === "add" ? "+ " : l.t === "del" ? "− " : "  "}${esc(l.x)}</div>`).join("")}</div></div>
    ${pend && can("drafts:review") ? `<div class="card"><h3>Decision</h3>
      <label>Edit proposed text before approving (optional)<textarea id="pb" style="min-height:220px">${esc(d.proposed_body)}</textarea></label>
      <label>Comment (required to reject)<input id="pc"></label>
      <div class="row"><button class="ok" id="ap">Approve &amp; publish</button><button class="bad" id="rj">Reject</button></div></div>` :
      d.review_comment ? `<div class="card"><h3>Review</h3><p>${esc(d.review_comment)}</p></div>` : ""}`;
  if ($("#ap")) {
    $("#ap").onclick = () => act(async () => { await api(`/drafts/${id}/approve`, "POST", {body: $("#pb").value, comment: $("#pc").value}); toast("Published new version"); location.hash = "drafts"; });
    $("#rj").onclick = () => act(async () => { await api(`/drafts/${id}/reject`, "POST", {comment: $("#pc").value}); toast("Draft rejected"); location.hash = "drafts"; });
  }
}

// ---------------------------------------------------------------- activity + users
async function viewActivity() {
  const rows = await api("/activity");
  $("#main").innerHTML = `<div class="card"><h2>Activity log</h2><table><tr><th>When (UTC)</th><th>Who</th><th>Action</th><th>Detail</th></tr>
    ${rows.map(r => `<tr><td class="muted">${fmt(r.created_at)}</td><td>${esc(r.actor)}</td><td><span class="badge">${esc(r.action)}</span></td><td>${esc(r.detail)}</td></tr>`).join("")}</table></div>`;
}
async function viewUsers() {
  const rows = await api("/users");
  $("#main").innerHTML = `<div class="card"><h2>Users &amp; roles</h2><table><tr><th>User</th><th>Name</th><th>Role</th></tr>
    ${rows.map(u => `<tr><td>${esc(u.username)}</td><td>${esc(u.full_name)}</td><td><span class="badge">${esc(u.role)}</span></td></tr>`).join("")}</table></div>`;
}

boot();
