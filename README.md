# 📚 Knowledge Ops — Knowledge Base Maintenance & Answer Quality Agent
Problem Statement Q35 · Full Stack + Agentic AI

A working web app where an **AI agent finds outdated / contradictory / missing knowledge-base content from ticket themes and failed searches, and prepares revised article drafts with supporting examples for a subject expert (SME) to approve.**

## Run it in VS Code (2 minutes, no installs)
Requirements: **Python 3.8+** only. There are no packages to install.

```bash
python run.py          # Windows: py run.py
```
Open **http://127.0.0.1:8000**. A demo database is created and seeded on first start.

In VS Code: open this folder → press **F5** (uses `.vscode/launch.json`) or run the command above in the terminal.

| Username | Role | Password |
|---|---|---|
| `agent1` | Support agent | `Passw0rd!demo` |
| `manager1` | Support manager | `Passw0rd!demo` |
| `sme1` | Subject expert | `Passw0rd!demo` |
| `admin` | Admin | `Passw0rd!demo` |

(Demo-only credentials for seeded data. Reset the data by deleting `data/kb.sqlite3`.)

### 3-minute demo script
1. Sign in as **manager1** → *Dashboard* shows articles ranked by "likely outdated" risk, contradictions, content gaps, top failed searches.
2. *Agent* → **Run agent**. Watch the tool-call trace (get_failed_searches → get_recent_tickets → find_contradictions → rank_articles → get_article → create_draft).
3. Sign out, sign in as **sme1** → *Draft Review* → open a draft: see rationale, supporting ticket examples, failed searches, the conflicting statement, and a line-by-line diff. Edit the text if you like → **Approve & publish** (new article version) or **Reject** (comment required).
4. Sign in as **agent1** → *Support Desk*: search "refund policy" (answer is now updated), search "quantum teleporter" → no result; click **No — log as failed search**. Log a resolved ticket. These feed the next agent run.
5. *Activity* (manager) shows the full audit trail.

## 1. Problem & users
Hundreds of internal articles go stale, contradict each other or can't be found, so agents answer inconsistently and keep re-asking questions that an article should answer.

| Role | Can do |
|---|---|
| **Support agent** | Search articles, mark searches as failed, log resolved tickets, read articles |
| **Support manager** | Dashboard, run the agent, view drafts, activity log |
| **SME (expert)** | Review drafts (approve/edit/reject), edit/create articles, dashboard |
| **Admin** | Everything + user list |

Permissions are enforced **in the backend** (HTTP 403), not just hidden in the UI.

## 2. Solution & features
- **Knowledge base**: articles with versions, review dates, categories, edit history.
- **Support desk**: ranked search; "Didn't find it" feedback creates failed-search data; ticket logging with resolutions.
- **Quality analysis**: each article scored = staleness (no review for >120 days) + demand (failed searches and tickets that relate to it) + contradictions (different numbers for the same fact in different articles, e.g. refund 14 vs 30 days; P1 response 4h vs 1h). Also reports **content gaps** (demand no article covers).
- **Agent**: tool-using loop that turns the analysis into drafts: adds a "Common questions" section built from real ticket resolutions, adds search keywords, and flags contradictions for the SME. Optional LLM rewrite (Claude) if `ANTHROPIC_API_KEY` is set; otherwise deterministic rules, so the demo works offline.
- **Human-in-the-loop**: agent never publishes. Approve → new version + review date reset. Stale drafts (article changed since) can't be approved. No duplicate pending drafts per article.
- **Audit**: every login, run, draft, approval, edit is logged.

## 3. Application flow
```mermaid
flowchart LR
  A[Support agent searches] -->|failed / unhelpful| L[(search_logs)]
  B[Support agent logs ticket] --> T[(tickets)]
  L & T --> G[Manager runs Agent]
  G --> R[Rank articles + contradictions + gaps]
  R --> D[Draft + evidence + diff]
  D --> Q{SME reviews}
  Q -->|Approve / edit| P[New article version published]
  Q -->|Reject + comment| X[Draft closed]
  P --> A
```

## 4. Architecture
```mermaid
flowchart TB
  UI["Browser SPA (HTML/CSS/vanilla JS)"] -- "REST JSON + Bearer token" --> API
  subgraph Server["Python server (stdlib http.server)"]
    API["API + RBAC + validation (app.py)"]
    AG["Agent: tools + loop (agent.py)"]
    NLP["Search & text scoring (nlp.py)"]
    API --> AG --> NLP
  end
  API --> DB[("SQLite: users, sessions, articles, versions, tickets, search_logs, drafts, agent_runs, activity_log")]
  AG --> DB
  AG -. optional .-> LLM["Claude API (if ANTHROPIC_API_KEY)"]
```
```
web/      index.html · app.js · style.css      frontend
server/   app.py  agent.py  nlp.py  db.py  seed.py   backend
tests/    test_api.py                          API + agent + RBAC tests
```

## 5. Tech choices
- **Python stdlib + SQLite** — zero installs, one command, runs anywhere (also easy to explain line by line). SQLite is a real relational DB with constraints and transactions; swap to Postgres by changing `db.py`.
- **Vanilla JS SPA** — no build step; HTML is always escaped (XSS-safe markdown renderer).
- **Rule-based agent + optional LLM** — deterministic and testable; LLM only improves wording and always goes through SME approval.
- **Security**: PBKDF2 password hashes, random session tokens, server-side RBAC, parameterised SQL only, no secrets in repo (API key read from environment).

## 6. Testing
```bash
python -m unittest discover -s tests -v
```
Covers: login failures, 401/403 role enforcement, search + failed-search logging, contradiction detection, agent run, no-duplicate drafts, diff, approve/reject rules, version bump, audit log.

## 7. Deployment plan
Single process serves API + frontend, so one free service is enough.
- **Render (free web service)** — `render.yaml` / `Dockerfile` included. Start command `python run.py`, env `HOST=0.0.0.0`. Free disks are ephemeral: SQLite re-seeds on restart (fine for demo). For persistence use a Render disk or switch `db.py` to Neon/Supabase Postgres.
- Steps: push to GitHub → Render "New Web Service" → connect repo → deploy → open URL.
- Config: `PORT` (set by host), `HOST=0.0.0.0`, `KB_DB` (DB path), optional `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`.
- Docker: `docker build -t kbops . && docker run -p 8000:8000 kbops`.

## 8. Limitations / next steps
Keyword search (embeddings would improve it), simple session tokens without expiry, English only, contradiction detector handles numeric facts only, new-article drafting for content gaps, email notifications to SMEs.

## 9. How AI tools were used
Claude was used to scaffold the project structure, write the first versions of modules and tests, and draft this README. All code was reviewed and run locally; tests pass. Be ready to explain: scoring formula (`agent.analyze`), contradiction detection (`tool_find_contradictions`), RBAC (`PERMS` + `route`), approval rules (`approve`).
