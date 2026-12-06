"""The Knowledge Quality Agent.

The agent is a small tool-using loop. Its tools are *application* functions that read the database
(failed searches, tickets, articles) and write drafts. Draft wording comes from a rule-based generator
by default; if ANTHROPIC_API_KEY is set, Claude rewrites the draft (falls back to rules on any error).
Nothing is published by the agent: every draft waits for a subject expert to approve it.
"""
import json
import os
import re
import urllib.request
from collections import Counter, defaultdict

from . import db
from .nlp import stem_set, stems, sentences, relevance

UNIT_WORDS = {"day", "hour", "minute", "percent", "month", "year", "hr", "min", "business", "week"}
NUM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(business days?|days?|hours?|hrs?|minutes?|mins?|%|percent|months?|years?|weeks?)", re.I)
DRAFT_THRESHOLD = 20


# ---------------------------------------------------------------- tools
def _articles(conn, published_only=True):
    q = "SELECT * FROM articles" + (" WHERE status='published'" if published_only else "")
    return [dict(r) for r in conn.execute(q)]


def tool_get_failed_searches(conn, days=90):
    """Searches with zero results or marked 'did not find the answer', grouped by query."""
    rows = conn.execute(
        "SELECT query, COUNT(*) c FROM search_logs WHERE created_at>=? AND (results_count=0 OR helpful=0) "
        "GROUP BY lower(query) ORDER BY c DESC", (db.days_ago(days),)).fetchall()
    return [{"query": r["query"], "count": r["c"]} for r in rows]


def tool_get_recent_tickets(conn, days=90):
    rows = conn.execute("SELECT id,subject,body,resolution,created_at FROM tickets WHERE created_at>=? ORDER BY id", (db.days_ago(days),)).fetchall()
    return [dict(r) for r in rows]


def tool_find_contradictions(conn, article_id=None):
    """Find sentences in different articles about the same thing that quote different numbers."""
    facts = []
    for a in _articles(conn):
        for s in sentences(a["body"]):
            nums = {}
            for n, u in NUM_RE.findall(s):
                u = u.lower().rstrip("s")
                u = "day" if u == "business day" else u
                nums.setdefault(u, set()).add(n)
            if nums:
                key = {w for w in stems(s) if w not in UNIT_WORDS}
                facts.append((a, s, key, nums))
    found = []
    for i in range(len(facts)):
        for j in range(i + 1, len(facts)):
            a1, s1, k1, n1 = facts[i]
            a2, s2, k2, n2 = facts[j]
            if a1["id"] == a2["id"] or len(k1 & k2) < 3 or len(k1 & k2) / len(k1 | k2) < 0.35:
                continue
            if any(u in n2 and n1[u].isdisjoint(n2[u]) for u in n1):
                found.append({"a_id": a1["id"], "a_title": a1["title"], "a_text": s1,
                              "b_id": a2["id"], "b_title": a2["title"], "b_text": s2})
    if article_id is not None:
        out = []
        for f in found:
            if f["a_id"] == article_id:
                out.append({"other_id": f["b_id"], "other_title": f["b_title"], "mine": f["a_text"], "theirs": f["b_text"]})
            elif f["b_id"] == article_id:
                out.append({"other_id": f["a_id"], "other_title": f["a_title"], "mine": f["b_text"], "theirs": f["a_text"]})
        return out
    return found


def analyze(conn, days=90):
    """Score every published article by staleness, unanswered demand and contradictions."""
    arts = _articles(conn)
    meta = {a["id"]: (stem_set(a["title"]), stem_set(a["body"])) for a in arts}
    failed = tool_get_failed_searches(conn, days)
    tickets = tool_get_recent_tickets(conn, days)
    cands = {a["id"]: {"article_id": a["id"], "title": a["title"], "category": a["category"],
                       "age_days": db.age_days(a["last_reviewed"]), "failed_count": 0, "ticket_count": 0,
                       "failed": [], "tickets": []} for a in arts}
    gaps_items = []

    def attribute(text):
        scores = {aid: relevance(text, t, b) for aid, (t, b) in meta.items()}
        best = max(scores.values()) if scores else 0
        if best <= 0:
            return []
        return [aid for aid, s in scores.items() if s >= max(1, 0.7 * best)]

    for f in failed:
        hits = attribute(f["query"])
        if not hits:
            gaps_items.append(("search", f["query"], f["count"]))
        for aid in hits:
            cands[aid]["failed_count"] += f["count"]
            cands[aid]["failed"].append(f)
    for t in tickets:
        hits = attribute(t["subject"] + " " + t["body"])
        if not hits:
            gaps_items.append(("ticket", t["subject"], 1))
        for aid in hits:
            cands[aid]["ticket_count"] += 1
            cands[aid]["tickets"].append({"id": t["id"], "subject": t["subject"], "resolution": t["resolution"]})

    contradictions = tool_find_contradictions(conn)
    for c in cands.values():
        c["contradictions"] = tool_find_contradictions_for(contradictions, c["article_id"])
        age = c["age_days"]
        stale_pts = min(age / 365, 1) * 30 if age > 120 else 0
        c["score"] = round(stale_pts + min(c["failed_count"], 10) * 3 + min(c["ticket_count"], 10) * 3 +
                           (25 if c["contradictions"] else 0), 1)
        reasons = []
        if age > 120:
            reasons.append(f"not reviewed for {age} days")
        if c["failed_count"]:
            reasons.append(f"{c['failed_count']} failed/unhelpful searches relate to it")
        if c["ticket_count"]:
            reasons.append(f"{c['ticket_count']} recent tickets relate to it")
        if c["contradictions"]:
            reasons.append("contradicts " + ", ".join(sorted({x['other_title'] for x in c['contradictions']})))
        c["reasons"] = reasons
    ranked = sorted(cands.values(), key=lambda c: -c["score"])

    # content gaps: demand that no article covers
    words = Counter()
    for _, text, n in gaps_items:
        for w in stem_set(text):
            words[w] += n
    groups = defaultdict(lambda: {"count": 0, "samples": []})
    for kind, text, n in gaps_items:
        ss = stem_set(text)
        if not ss:
            continue
        label = max(ss, key=lambda w: (words[w], w))
        g = groups[label]
        g["count"] += n
        if text not in g["samples"]:
            g["samples"].append(text)
    gaps = sorted(({"theme": k, **v} for k, v in groups.items()), key=lambda g: -g["count"])
    return {"ranked": ranked, "gaps": gaps, "failed": failed, "tickets_reviewed": len(tickets)}


def tool_find_contradictions_for(all_found, article_id):
    out = []
    for f in all_found:
        if f["a_id"] == article_id:
            out.append({"other_id": f["b_id"], "other_title": f["b_title"], "mine": f["a_text"], "theirs": f["b_text"]})
        elif f["b_id"] == article_id:
            out.append({"other_id": f["a_id"], "other_title": f["a_title"], "mine": f["b_text"], "theirs": f["a_text"]})
    return out


# ---------------------------------------------------------------- drafting
def rule_draft(article, cand):
    parts = [article["body"].rstrip()]
    for c in cand["contradictions"]:
        parts.append(f"\n> **SME to verify:** this article says \"{c['mine']}\" but *{c['other_title']}* says \"{c['theirs']}\". "
                     "Confirm the correct value and align both articles.")
    seen, lines = set(), []
    for t in cand["tickets"]:
        if t["resolution"] and t["resolution"] not in seen:
            seen.add(t["resolution"])
            lines.append(f"- **{t['subject']}** — {t['resolution']} _(ticket #{t['id']})_")
        if len(lines) >= 6:
            break
    if lines:
        parts.append("\n## Common questions from support (proposed addition)\n" + "\n".join(lines))
    if cand["failed"]:
        parts.append("\n## Phrases agents search for (proposed keywords)\n" +
                     "\n".join(f"- {f['query']} ({f['count']} searches)" for f in cand["failed"][:6]))
    return "\n".join(parts) + "\n"


def llm_draft(article, cand):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    try:
        evidence = {"tickets": cand["tickets"][:8], "failed_searches": cand["failed"][:8],
                    "contradictions": cand["contradictions"], "days_since_review": cand["age_days"]}
        prompt = ("You maintain an internal support knowledge base. Revise the article below using ONLY the evidence given. "
                  "Keep the structure, keep markdown, add the new guidance and flag anything uncertain with 'SME to verify'. "
                  "Return only the revised article markdown.\n\n# ARTICLE\n" + article["body"] +
                  "\n\n# EVIDENCE (JSON)\n" + json.dumps(evidence))
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=json.dumps({"model": os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5"), "max_tokens": 2000,
                             "messages": [{"role": "user", "content": prompt}]}).encode(),
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=40) as r:
            text = json.loads(r.read())["content"][0]["text"].strip()
        return text + "\n" if text else None
    except Exception:
        return None


# ---------------------------------------------------------------- the agent loop
def run_agent(conn, user, days=90, max_drafts=3):
    steps = []

    def step(tool, inp, out):
        steps.append({"tool": tool, "input": inp, "output": out, "at": db.now()})

    a = analyze(conn, days)
    step("get_failed_searches", {"days": days}, f"{len(a['failed'])} distinct failed queries")
    step("get_recent_tickets", {"days": days}, f"{a['tickets_reviewed']} tickets reviewed")
    step("find_contradictions", {}, f"{sum(len(c['contradictions']) for c in a['ranked'])} conflicting statements across articles")
    top = [c for c in a["ranked"] if c["score"] > 0][:5]
    step("rank_articles", {}, "; ".join(f"{c['title']} ({c['score']})" for c in top) or "nothing above zero")

    run_id = conn.execute("INSERT INTO agent_runs(started_by,params,steps,summary,created_at) VALUES(?,?,?,?,?)",
                          (user["id"], json.dumps({"days": days, "max_drafts": max_drafts}), "[]", "", db.now())).lastrowid
    created = []
    for c in a["ranked"]:
        if len(created) >= max_drafts:
            break
        if c["score"] < DRAFT_THRESHOLD:
            break
        art = dict(conn.execute("SELECT * FROM articles WHERE id=?", (c["article_id"],)).fetchone())
        if conn.execute("SELECT 1 FROM drafts WHERE article_id=? AND status='pending'", (art["id"],)).fetchone():
            step("skip_article", {"article_id": art["id"]}, f"'{art['title']}' already has a pending draft")
            continue
        step("get_article", {"article_id": art["id"]}, f"loaded '{art['title']}' v{art['version']}")
        body = llm_draft(art, c)
        generator = "llm" if body else "rules"
        body = body or rule_draft(art, c)
        evidence = {"age_days": c["age_days"], "tickets": c["tickets"][:8], "failed_searches": c["failed"][:8],
                    "contradictions": c["contradictions"]}
        rationale = f"Priority score {c['score']}: " + "; ".join(c["reasons"]) + "."
        did = conn.execute(
            "INSERT INTO drafts(article_id,base_version,proposed_title,proposed_body,rationale,evidence,priority,generator,run_id,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (art["id"], art["version"], art["title"], body, rationale, json.dumps(evidence), c["score"], generator, run_id, db.now())).lastrowid
        db.log(conn, user, "draft_created", "draft", did, f"Agent drafted update for '{art['title']}'")
        created.append(did)
        step("create_draft", {"article_id": art["id"]}, f"draft #{did} created via {generator} (awaiting SME approval)")

    summary = (f"Reviewed {a['tickets_reviewed']} tickets and {len(a['failed'])} failed-search queries; "
               f"created {len(created)} draft(s) for SME approval; {len(a['gaps'])} content gap theme(s) found with no article.")
    conn.execute("UPDATE agent_runs SET steps=?, summary=? WHERE id=?", (json.dumps(steps), summary, run_id))
    db.log(conn, user, "agent_run", "agent_run", run_id, summary)
    conn.commit()
    return {"run_id": run_id, "summary": summary, "steps": steps, "draft_ids": created}
