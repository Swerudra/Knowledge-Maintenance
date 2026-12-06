"""Tiny text utilities (no external dependencies): tokenising, stemming, search scoring."""
import re
from collections import Counter

STOP = set("""a an the and or of to in on for with is are was were be been it this that these those i we you they my our
your their at by from as how do does did can could should would will not no yes what when where why which who whom if then
than so but about into over under up down out new please need want get got have has had cannot dont also any all""".split())


def stem(w):
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            if suf == "s" and w.endswith("ss"):
                return w
            return w[: -len(suf)]
    return w


def tokens(text):
    return [t for t in re.findall(r"[a-z][a-z0-9']+", (text or "").lower()) if t not in STOP and len(t) > 2]


def stems(text):
    return [stem(t) for t in tokens(text)]


def stem_set(text):
    return set(stems(text))


def sentences(text):
    parts = re.split(r"(?<=[.!?])\s+|\n+", text or "")
    return [p.strip(" -*#>\t") for p in parts if p.strip(" -*#>\t")]


def search_articles(rows, query):
    """rows: iterable of dict-like articles. Returns ranked results needing >=60% of query terms to match."""
    qs = list(dict.fromkeys(stems(query)))
    if not qs:
        return []
    out = []
    for r in rows:
        title = stem_set(r["title"])
        body = Counter(stems(r["body"]))
        matched, score = 0, 0
        for s in qs:
            sc = (3 if s in title else 0) + min(body[s], 3)
            if sc:
                matched += 1
                score += sc
        if matched / len(qs) >= 0.6:
            snippet = ""
            for sent in sentences(r["body"]):
                if stem_set(sent) & set(qs):
                    snippet = sent[:220]
                    break
            out.append({"id": r["id"], "title": r["title"], "category": r["category"], "score": score,
                        "snippet": snippet, "last_reviewed": r["last_reviewed"]})
    out.sort(key=lambda x: -x["score"])
    return out


def relevance(text, article_title_stems, article_body_stems):
    """Softer article<->text matcher used by the agent to attribute tickets / failed searches to articles."""
    q = stem_set(text)
    if not q:
        return 0
    t = q & article_title_stems
    b = q & article_body_stems
    if not t and len(b) < 2:
        return 0
    return 3 * len(t) + len(b)
