"""Local operator-only survey. Commit one edition, or one explicit annotation, per request."""
from collections import deque
from contextlib import closing
import json
import os
import sqlite3
import stat
import time
from uuid import UUID

from catalog.services.academic_reading import authorized_volume, digest, ensure
from catalog.services.retrieval.academic_exact import live_scope
from catalog.services.retrieval import word_survey as survey
from chapter_catalog import current_operator
from compilation_status import request as action, verify_directory
from context_desk import BASE, access
from reading_conditions import metrics

ROOT = BASE / "word-surveys"
LIMIT = 8
REASONS = {"direct": ("definition", "argument", "evidence"),
           "indirect": ("context", "comparison", "reference"),
           "exclude": ("different_sense", "incidental", "different_object"),
           "open": ("attribution", "scope", "source")}


# The local bridge serializes calls. Keep the budget across successive "step"
# requests even though each edition has its own transaction.
_previous = None


def failure(exc):
    # Only display fixed messages. Exceptions can contain file names and submitted text.
    code = str(exc)
    if code in {"held","swap","headroom","counter_reset"}:
        return "排查已按资源或人工保护暂停。本次未完成的版次不会计为已查。"
    if code in {"bad_terms","duplicate_search_form","missing_question"}:
        return "请核对研究问题及词形长度，去掉重复项。忽略空白时也不能重复。"
    if code in {"wrong_counts","missing_hit","wrong_cache","progress_gap","private_survey_unavailable"}:
        return "本机进度无法核实，已停止排查。请保留原记录待查。"
    if code in {"stale_review","unknown_hit"}:
        return "这处判断或所读版本已变化，本次判断没有写入。"
    return "请检查原文版本、访问范围及本机服务。"


class Monitor:
    """Observe actual pressure, not the stock of earlier swap. No scheduler writes."""
    def __init__(self):
        self.samples = deque()
        self.minimum = self.first = None

    def __call__(self, force=False):
        import operations_host as host
        now = time.monotonic()
        if not force and self.samples and now - self.samples[-1][0] < .4:
            return
        ensure(action(BASE) == "release" and host.sysctl("kern.memorystatus_vm_pressure_level") == "1",
               "held")
        m = metrics(host)
        mib = 2**20
        if self.samples:
            ensure(m["written"] >= self.samples[-1][1], "counter_reset")
        else:
            self.first, self.minimum = m["written"], m["stock"]
        self.minimum = min(self.minimum, m["stock"])
        ensure(m["room"] >= (2048 if self.samples else 4096) * mib, "headroom")
        while len(self.samples) > 1 and self.samples[1][0] <= now - 8:
            self.samples.popleft()
        self.samples.append((now, m["written"]))
        ensure(m["written"] - self.samples[0][1] < 64 * mib
               and m["written"] - self.first < 1024 * mib
               and m["stock"] - self.minimum < 1024 * mib, "swap")


def open_cache(seal):
    verify_directory(BASE)
    ROOT.mkdir(mode=0o700, exist_ok=True)
    verify_directory(ROOT)
    path = ROOT / (seal + ".sqlite3")
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        m = os.fstat(fd)
        ensure(stat.S_ISREG(m.st_mode) and m.st_uid == os.getuid() and not m.st_mode & 0o077
               and m.st_nlink == 1 and os.path.samestat(m, path.lstat()), "private_cache")
    finally:
        os.close(fd)
    return sqlite3.connect(path, timeout=1)


def initialize(db, seal):
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("BEGIN IMMEDIATE")
    db.execute("CREATE TABLE IF NOT EXISTS identity (stamp TEXT PRIMARY KEY)")
    db.execute("INSERT OR IGNORE INTO identity VALUES (?)", (seal,))
    ensure(db.execute("SELECT stamp FROM identity").fetchall() == [(seal,)], "wrong_cache")
    db.execute("""CREATE TABLE IF NOT EXISTS completed (
        ed TEXT PRIMARY KEY, snapshot TEXT, pages INTEGER, blank INTEGER,
        variants TEXT, crossing INTEGER, total INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS matches (
        ed TEXT, num INTEGER, form INTEGER, p INTEGER, a INTEGER, q INTEGER, b INTEGER,
        PRIMARY KEY (ed,num)) WITHOUT ROWID""")
    db.execute("""CREATE TABLE IF NOT EXISTS reviews (
        ed TEXT, num INTEGER, version INTEGER, proof TEXT, grade TEXT, reason TEXT,
        PRIMARY KEY (ed,num,version)) WITHOUT ROWID""")


def scan(db, book, terms, spacing, check):
    ed = book.source["edition"]
    variants, crossing, total = [0] * len(terms), 0, 0
    for pos in survey.locate(book, terms, spacing, check):
        db.execute("INSERT INTO matches VALUES (?,?,?,?,?,?,?)", (ed, total, *pos))
        total += 1
        variants[pos[0]] += 1
        crossing += pos[1] != pos[3]
    db.execute("INSERT INTO completed VALUES (?,?,?,?,?,?,?)",
               (ed, book.snapshot, len(book.pages), sum(not p.text.strip() for p in book.pages),
                json.dumps(variants), crossing, total))


def progress(db, ids, width, *, verify_all=False):
    counts = {ed: dict(pages=pages, blank=blank, variants=json.loads(raw), crossing=cross,
                       total=total, reviewed=0, grades={})
              for ed, pages, blank, raw, cross, total in db.execute(
                  "SELECT ed,pages,blank,variants,crossing,total FROM completed")}
    ensure(set(counts) == set(ids[:len(counts)]), "progress_gap")
    # A readable summary alone cannot stand in for the actual position list.
    if verify_all:
        actual = dict(db.execute("SELECT ed,count(*) FROM matches GROUP BY ed"))
        ensure(actual == {ed:r["total"] for ed,r in counts.items() if r["total"]}, "wrong_counts")
    for ed, grade, n in db.execute("""SELECT ed,grade,count(*) FROM reviews AS r
            WHERE version=(SELECT max(version) FROM reviews WHERE ed=r.ed AND num=r.num)
            GROUP BY ed,grade"""):
        counts[ed]["grades"][grade] = n
        counts[ed]["reviewed"] += n
    for row in counts.values():
        ensure(len(row["variants"]) == width and sum(row["variants"]) == row["total"]
               and 0 <= row["reviewed"] <= row["total"], "wrong_counts")
    return [dict(id=ed, **counts[ed]) for ed in ids[:len(counts)]]


def excerpt(book, ref):
    for s in ref["segments"]:
        n, a, b = s["page_number"], s["start"], s["end"]
        page = book.pages[n - 1]
        ensure(b - a <= 32_768, "excerpt_limit")
        yield dict(id=page.key, label=page.label or "", start=a, end=b,
                   before=page.text[max(0, a - 84):a], exact=page.text[a:b], after=page.text[b:b + 84],
                   target=dict(asset=ref["asset"], revision=ref["rev"], page=n))


def review(db, book, terms, spacing, seal, cursor, decision):
    ed = book.source["edition"]
    row = db.execute("SELECT snapshot,total FROM completed WHERE ed=?", (ed,)).fetchone()
    ensure(row and book.snapshot == row[0] and type(cursor) is int and 0 <= cursor < row[1]
           and cursor % LIMIT == 0, "stale_page")
    rows = db.execute("""SELECT num,form,p,a,q,b FROM matches WHERE ed=? AND num>=?
                         ORDER BY num LIMIT ?""", (ed, cursor, LIMIT)).fetchall()
    ensure([r[0] for r in rows] == list(range(cursor, min(row[1], cursor + LIMIT))), "missing_hit")
    hits, changed, size = [], False, 0
    for num, *pos in rows:
        ref = survey.proof(book, terms, spacing, pos)
        version, bound, grade, reason = db.execute("""SELECT version,proof,grade,reason FROM reviews
            WHERE ed=? AND num=? ORDER BY version DESC LIMIT 1""", (ed,num)).fetchone() or (
                0, ref["id"], "", "")
        ensure(bound == ref["id"] and (not version or reason in REASONS[grade]), "review_mismatch")
        uid = digest([seal, ed, num, pos, bound])
        if decision is not None and decision.get("id") == uid:
            ensure(set(decision) == {"id","version","grade","reason"}
                   and type(decision["version"]) is int and decision["version"] == version
                   and decision["reason"] in REASONS.get(decision["grade"], ()), "stale_review")
            grade, reason = decision["grade"], decision["reason"]
            version += 1
            db.execute("INSERT INTO reviews VALUES (?,?,?,?,?,?)", (ed,num,version,bound,grade,reason))
            changed = True
        parts = list(excerpt(book, ref))
        size += sum(len(p["exact"]) for p in parts)
        ensure(size <= 256_000, "reply_limit")
        hits.append(dict(id=uid, proof=bound, num=num, form=pos[0], parts=parts,
                         version=version, grade=grade, reason=reason))
    ensure(changed == (decision is not None), "unknown_hit")
    return hits


def serve(user, request, *, monitor=None):
    access(user)
    global _previous
    ensure(set(request) == {"op","survey"} and request["op"] == "researchDesk", "unexpected_action")
    data = request["survey"]
    ensure(type(data) is dict, "bad_request")
    mode = data["mode"]
    fields = {"mode","question","terms","spacing","editions"}
    if mode != "status":
        fields.add("seal")
    if mode in ("read","save"):
        fields.update(("edition","cursor"))
    if mode == "save":
        fields.add("decision")
        ensure(type(data["decision"]) is dict, "bad_review")
    ensure(mode in ("status","step","read","save") and set(data) == fields, "bad_action")
    prior, _previous = _previous, None
    check = monitor or Monitor()
    if monitor is None and mode == "step" and prior and prior[:2] == (str(user.pk), data["seal"]):
        check = prior[2]
    check(True)
    selected = data["editions"]
    ensure(type(selected) is list and 1 <= len(selected) <= 6000 and all(
        type(v) is str and str(UUID(v)) == v for v in selected), "explicit_scope_required")
    def scope():
        return live_scope(current_operator(user), selected)
    frozen = scope()
    actor, statuses, items = frozen
    ids = [v["edition"] for v in items]
    terms, spacing = data["terms"], data["spacing"]
    seal = survey.plan(actor, items, data["question"], terms, spacing)
    if mode != "status":
        ensure(data["seal"] == seal, "scope_changed")
    check(True)
    hits = []
    try:
        with closing(open_cache(seal)) as db, db:
            initialize(db, seal)
            done = progress(db, ids, len(terms), verify_all=mode == "status")
            if mode == "step" and len(done) < len(items):
                book = authorized_volume(items[len(done)], statuses, check, raw_only=True)
                scan(db, book, terms, spacing, check)
            elif mode in ("read","save"):
                ensure(data["edition"] in ids[:len(done)], "unscanned")
                book = authorized_volume(items[ids.index(data["edition"])], statuses, check, raw_only=True)
                hits = review(db, book, terms, spacing, seal, data["cursor"], data.get("decision"))
            if mode in ("save","step"):
                done = progress(db, ids, len(terms), verify_all=mode == "step" and len(done)+1 >= len(ids))
            check(True)
            ensure(scope() == frozen, "access_changed")
            check(True)
    except sqlite3.Error as exc:
        raise ValueError("private_survey_unavailable") from exc
    if mode == "step" and monitor is None and len(done) < len(items):
        _previous = (actor, seal, check)
    return dict(seal=seal, done=done, hits=hits, total=len(items), limit=LIMIT)
