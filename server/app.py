"""HTTP server + REST API (Python standard library only)."""
import difflib
import json
import mimetypes
import os
import re
import secrets
import sys
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from . import db, seed, agent
from .nlp import search_articles

WEB_DIR = os.path.join(db.ROOT, "web")

PERMS = {
    "support_agent": {"articles:read", "search", "tickets:create", "tickets:read"},
    "manager": {"articles:read", "search", "tickets:create", "tickets:read", "dashboard", "agent:run", "drafts:read", "activity:read"},
    "sme": {"articles:read", "articles:write", "search", "tickets:read", "dashboard", "drafts:read", "drafts:review"},
}
PERMS["admin"] = set().union(*PERMS.values()) | {"users:read"}

ROUTES = []


class ApiError(Exception):
    def __init__(self, status, msg):
        self.status, self.msg = status, msg


def route(method, pattern, perm=None, auth=True):
    def deco(fn):
        ROUTES.append((method, re.compile("^" + pattern + "$"), perm, auth, fn))
        return fn
    return deco


class Ctx:
    def __init__(self, conn, user, params, query, body):
        self.conn, self.user, self.params, self.query, self.body = conn, user, params, query, body


def need(ctx, *fields):
    for f in fields:
        v = ctx.body.get(f)
        if v is None or (isinstance(v, str) and not v.strip()):
            raise ApiError(400, f"'{f}' is required")


# ------------------------------------------------------------------ auth
@route("POST", "/api/login", auth=False)
def login(ctx):
    need(ctx, "username", "password")
    u = ctx.conn.execute("SELECT * FROM users WHERE username=?", (ctx.body["username"].strip(),)).fetchone()
    if not u or not hmac.compare_digest(db.hash_pw(ctx.body["password"], u["pw_salt"])[1], u["pw_hash"]):
        raise ApiError(401, "Invalid username or password")
    token = secrets.token_hex(24)
    ctx.conn.execute("INSERT INTO sessions(token,user_id,created_at) VALUES(?,?,?)", (token, u["id"], db.now()))
    db.log(ctx.conn, dict(u), "login", "user", u["id"])
    return {"token": token, "user": user_view(u)}


def user_view(u):
    return {"id": u["id"], "username": u["username"], "full_name": u["full_name"], "role": u["role"],
            "permissions": sorted(PERMS[u["role"]])}


@route("POST", "/api/logout")
def logout(ctx):
    ctx.conn.execute("DELETE FROM sessions WHERE user_id=?", (ctx.user["id"],))
    return {"ok": True}


@route("GET", "/api/me")
def me(ctx):
    return user_view(ctx.user)


@route("GET", "/api/users", perm="users:read")
def users(ctx):
    return [{"id": r["id"], "username": r["username"], "full_name": r["full_name"], "role": r["role"]}
            for r in ctx.conn.execute("SELECT * FROM users ORDER BY id")]


# ------------------------------------------------------------------ articles
def article_row(r):
    d = dict(r)
    d["age_days"] = db.age_days(d["last_reviewed"])
    return d


@route("GET", "/api/articles", perm="articles:read")
def list_articles(ctx):
    q = (ctx.query.get("q") or "").strip().lower()
    cat = ctx.query.get("category")
    rows = [article_row(r) for r in ctx.conn.execute("SELECT * FROM articles ORDER BY title")]
    if q:
        rows = [r for r in rows if q in r["title"].lower() or q in r["body"].lower()]
    if cat:
        rows = [r for r in rows if r["category"] == cat]
    for r in rows:
        r["pending_drafts"] = ctx.conn.execute("SELECT COUNT(*) FROM drafts WHERE article_id=? AND status='pending'", (r["id"],)).fetchone()[0]
        del r["body"]
    return rows


@route("GET", r"/api/articles/(\d+)", perm="articles:read")
def get_article(ctx):
    r = ctx.conn.execute("SELECT * FROM articles WHERE id=?", (ctx.params[0],)).fetchone()
    if not r:
        raise ApiError(404, "Article not found")
    d = article_row(r)
    d["versions"] = [dict(v) for v in ctx.conn.execute(
        "SELECT v.id,v.version,v.note,v.created_at,u.username changed_by FROM article_versions v "
        "LEFT JOIN users u ON u.id=v.changed_by WHERE article_id=? ORDER BY version DESC", (r["id"],))]
    return d


@route("POST", "/api/articles", perm="articles:write")
def create_article(ctx):
    need(ctx, "title", "category", "body")
    ts = db.now()
    cur = ctx.conn.execute("INSERT INTO articles(title,category,body,status,version,last_reviewed,updated_at) VALUES(?,?,?,?,?,?,?)",
                           (ctx.body["title"].strip(), ctx.body["category"].strip(), ctx.body["body"], "published", 1, ts, ts))
    ctx.conn.execute("INSERT INTO article_versions(article_id,version,title,body,changed_by,note,created_at) VALUES(?,?,?,?,?,?,?)",
                     (cur.lastrowid, 1, ctx.body["title"], ctx.body["body"], ctx.user["id"], "Created", ts))
    db.log(ctx.conn, ctx.user, "article_created", "article", cur.lastrowid, ctx.body["title"])
    return {"id": cur.lastrowid}


@route("PUT", r"/api/articles/(\d+)", perm="articles:write")
def update_article(ctx):
    need(ctx, "title", "body")
    a = ctx.conn.execute("SELECT * FROM articles WHERE id=?", (ctx.params[0],)).fetchone()
    if not a:
        raise ApiError(404, "Article not found")
    ts, v = db.now(), a["version"] + 1
    ctx.conn.execute("UPDATE articles SET title=?,body=?,version=?,last_reviewed=?,updated_at=? WHERE id=?",
                     (ctx.body["title"], ctx.body["body"], v, ts, ts, a["id"]))
    ctx.conn.execute("INSERT INTO article_versions(article_id,version,title,body,changed_by,note,created_at) VALUES(?,?,?,?,?,?,?)",
                     (a["id"], v, ctx.body["title"], ctx.body["body"], ctx.user["id"], "Manual edit", ts))
    db.log(ctx.conn, ctx.user, "article_edited", "article", a["id"], f"v{v}")
    return {"id": a["id"], "version": v}


# ------------------------------------------------------------------ search + tickets (support desk)
@route("GET", "/api/search", perm="search")
def search(ctx):
    q = (ctx.query.get("q") or "").strip()
    if not q:
        raise ApiError(400, "Query is required")
    rows = ctx.conn.execute("SELECT * FROM articles WHERE status='published'").fetchall()
    results = search_articles(rows, q)
    for r in results:
        r["age_days"] = db.age_days(r["last_reviewed"])
    sid = ctx.conn.execute("INSERT INTO search_logs(query,results_count,user_id,created_at) VALUES(?,?,?,?)",
                           (q, len(results), ctx.user["id"], db.now())).lastrowid
    return {"search_id": sid, "results": results}


@route("POST", r"/api/search/(\d+)/feedback", perm="search")
def search_feedback(ctx):
    helpful = 1 if ctx.body.get("helpful") else 0
    ctx.conn.execute("UPDATE search_logs SET helpful=? WHERE id=?", (helpful, ctx.params[0]))
    return {"ok": True}


@route("POST", "/api/tickets", perm="tickets:create")
def create_ticket(ctx):
    need(ctx, "subject")
    cur = ctx.conn.execute("INSERT INTO tickets(subject,body,resolution,created_by,created_at) VALUES(?,?,?,?,?)",
                           (ctx.body["subject"].strip(), ctx.body.get("body", ""), ctx.body.get("resolution", ""), ctx.user["id"], db.now()))
    db.log(ctx.conn, ctx.user, "ticket_created", "ticket", cur.lastrowid, ctx.body["subject"])
    return {"id": cur.lastrowid}


@route("GET", "/api/tickets", perm="tickets:read")
def list_tickets(ctx):
    return [dict(r) for r in ctx.conn.execute("SELECT * FROM tickets ORDER BY id DESC LIMIT 50")]


# ------------------------------------------------------------------ dashboard + agent
@route("GET", "/api/dashboard", perm="dashboard")
def dashboard(ctx):
    days = int(ctx.query.get("days") or 90)
    a = agent.analyze(ctx.conn, days)
    c = ctx.conn
    stats = {
        "articles": c.execute("SELECT COUNT(*) FROM articles").fetchone()[0],
        "stale_articles": sum(1 for x in a["ranked"] if x["age_days"] > 180),
        "pending_drafts": c.execute("SELECT COUNT(*) FROM drafts WHERE status='pending'").fetchone()[0],
        "failed_searches": sum(f["count"] for f in a["failed"]),
        "tickets": a["tickets_reviewed"],
        "contradictions": len(agent.tool_find_contradictions(c)),
    }
    for x in a["ranked"]:
        x["pending_draft"] = c.execute("SELECT id FROM drafts WHERE article_id=? AND status='pending'", (x["article_id"],)).fetchone() is not None
        x["failed"], x["tickets"] = x["failed"][:5], [t["subject"] for t in x["tickets"][:3]]
    return {"stats": stats, "candidates": a["ranked"][:8], "gaps": a["gaps"][:6], "top_failed": a["failed"][:8]}


@route("POST", "/api/agent/run", perm="agent:run")
def agent_run(ctx):
    days = max(7, min(int(ctx.body.get("days") or 90), 365))
    n = max(1, min(int(ctx.body.get("max_drafts") or 3), 10))
    return agent.run_agent(ctx.conn, ctx.user, days, n)


@route("GET", "/api/agent/runs", perm="agent:run")
def agent_runs(ctx):
    rows = ctx.conn.execute("SELECT r.*,u.username FROM agent_runs r LEFT JOIN users u ON u.id=r.started_by ORDER BY r.id DESC LIMIT 10")
    return [{"id": r["id"], "summary": r["summary"], "created_at": r["created_at"], "by": r["username"],
             "steps": db.jloads(r["steps"], [])} for r in rows]


# ------------------------------------------------------------------ drafts
def draft_view(ctx, r, full=False):
    d = dict(r)
    d["evidence"] = db.jloads(d["evidence"], {})
    if not full:
        del d["proposed_body"]
    return d


@route("GET", "/api/drafts", perm="drafts:read")
def list_drafts(ctx):
    st = ctx.query.get("status")
    sql = ("SELECT d.*,a.title article_title FROM drafts d JOIN articles a ON a.id=d.article_id" +
           (" WHERE d.status=?" if st else "") + " ORDER BY d.status='pending' DESC, d.priority DESC, d.id DESC")
    return [draft_view(ctx, r) for r in ctx.conn.execute(sql, (st,) if st else ())]


@route("GET", r"/api/drafts/(\d+)", perm="drafts:read")
def get_draft(ctx):
    r = ctx.conn.execute("SELECT d.*,a.title article_title,a.body current_body,a.version current_version "
                         "FROM drafts d JOIN articles a ON a.id=d.article_id WHERE d.id=?", (ctx.params[0],)).fetchone()
    if not r:
        raise ApiError(404, "Draft not found")
    d = draft_view(ctx, r, full=True)
    old, new = r["current_body"].splitlines(), r["proposed_body"].splitlines()
    diff = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new).get_opcodes():
        if tag == "equal":
            diff += [{"t": "eq", "x": l} for l in old[i1:i2]]
        else:
            diff += [{"t": "del", "x": l} for l in old[i1:i2]] + [{"t": "add", "x": l} for l in new[j1:j2]]
    d["diff"] = diff
    d["outdated"] = r["current_version"] != r["base_version"]
    return d


def load_pending(ctx):
    d = ctx.conn.execute("SELECT * FROM drafts WHERE id=?", (ctx.params[0],)).fetchone()
    if not d:
        raise ApiError(404, "Draft not found")
    if d["status"] != "pending":
        raise ApiError(409, f"Draft already {d['status']}")
    return d


@route("POST", r"/api/drafts/(\d+)/approve", perm="drafts:review")
def approve(ctx):
    d = load_pending(ctx)
    art = ctx.conn.execute("SELECT * FROM articles WHERE id=?", (d["article_id"],)).fetchone()
    if art["version"] != d["base_version"]:
        raise ApiError(409, "Article changed since this draft was created. Reject it and re-run the agent.")
    body = ctx.body.get("body") or d["proposed_body"]
    ts, v = db.now(), art["version"] + 1
    ctx.conn.execute("UPDATE articles SET title=?,body=?,version=?,last_reviewed=?,updated_at=? WHERE id=?",
                     (d["proposed_title"], body, v, ts, ts, art["id"]))
    ctx.conn.execute("INSERT INTO article_versions(article_id,version,title,body,changed_by,note,created_at) VALUES(?,?,?,?,?,?,?)",
                     (art["id"], v, d["proposed_title"], body, ctx.user["id"], f"Approved draft #{d['id']}", ts))
    ctx.conn.execute("UPDATE drafts SET status='approved',reviewed_by=?,review_comment=?,reviewed_at=? WHERE id=?",
                     (ctx.user["id"], ctx.body.get("comment", ""), ts, d["id"]))
    db.log(ctx.conn, ctx.user, "draft_approved", "draft", d["id"], f"Published v{v} of '{art['title']}'")
    return {"ok": True, "article_version": v}


@route("POST", r"/api/drafts/(\d+)/reject", perm="drafts:review")
def reject(ctx):
    d = load_pending(ctx)
    need(ctx, "comment")
    ctx.conn.execute("UPDATE drafts SET status='rejected',reviewed_by=?,review_comment=?,reviewed_at=? WHERE id=?",
                     (ctx.user["id"], ctx.body["comment"], db.now(), d["id"]))
    db.log(ctx.conn, ctx.user, "draft_rejected", "draft", d["id"], ctx.body["comment"])
    return {"ok": True}


@route("GET", "/api/activity", perm="activity:read")
def activity(ctx):
    return [dict(r) for r in ctx.conn.execute("SELECT * FROM activity_log ORDER BY id DESC LIMIT 100")]


# ------------------------------------------------------------------ HTTP plumbing
class Handler(BaseHTTPRequestHandler):
    server_version = "KBOps/1.0"

    def log_message(self, fmt, *args):
        if os.environ.get("KB_QUIET") != "1":
            sys.stderr.write("%s %s\n" % (self.command, self.path))

    def send_json(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        u = urlparse(self.path)
        if not u.path.startswith("/api/"):
            return self.static(u.path) if self.command == "GET" else self.send_json(405, {"error": "Method not allowed"})
        conn = db.connect()
        try:
            for method, rx, perm, auth, fn in ROUTES:
                m = rx.match(u.path)
                if m and method == self.command:
                    user = None
                    if auth:
                        tok = (self.headers.get("Authorization") or "").replace("Bearer ", "")
                        row = conn.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=?", (tok,)).fetchone()
                        if not row:
                            raise ApiError(401, "Please sign in")
                        user = dict(row)
                        if perm and perm not in PERMS[user["role"]]:
                            raise ApiError(403, "Your role is not allowed to do this")
                    body = {}
                    n = int(self.headers.get("Content-Length") or 0)
                    if n:
                        try:
                            body = json.loads(self.rfile.read(n))
                        except ValueError:
                            raise ApiError(400, "Invalid JSON")
                    q = {k: v[0] for k, v in parse_qs(u.query).items()}
                    result = fn(Ctx(conn, user, m.groups(), q, body))
                    conn.commit()
                    return self.send_json(200, result)
            raise ApiError(404, "Not found")
        except ApiError as e:
            conn.rollback()
            self.send_json(e.status, {"error": e.msg})
        except Exception as e:  # pragma: no cover
            conn.rollback()
            self.send_json(500, {"error": f"Server error: {e}"})
        finally:
            conn.close()

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    def static(self, path):
        path = "/index.html" if path in ("/", "") else path
        full = os.path.realpath(os.path.join(WEB_DIR, path.lstrip("/")))
        if not full.startswith(os.path.realpath(WEB_DIR)) or not os.path.isfile(full):
            return self.send_json(404, {"error": "Not found"})
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(full)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def make_server(host="127.0.0.1", port=8000):
    db.init_db()
    c = db.connect()
    seed.seed(c)
    c.close()
    return ThreadingHTTPServer((host, port), Handler)


def main():
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    srv = make_server(host, port)
    print(f"Knowledge Ops running at http://{host}:{port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
