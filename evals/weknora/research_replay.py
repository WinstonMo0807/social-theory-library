"""Isolated metadata replay. No claim, source, permission or user record is written."""
import json
from pathlib import Path
import re
import sqlite3
from contextlib import closing
from time import monotonic
from catalog.services.knowledge_sources import digest


def register(directory, items, check, *, stop_at=None):
    """Crash-safe local mirror of edition identities only. One commit per edition."""
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir() or directory.stat().st_mode & 0o077:
        raise ValueError("private trial directory required")
    path = directory / "catalogue.sqlite3"
    if path.is_symlink():
        raise ValueError("no symlink")
    inserted = 0
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS shelf (edition TEXT PRIMARY KEY, work TEXT, title TEXT, stamp TEXT)")
        for n, item in enumerate(items):
            check()
            if n == stop_at:
                raise InterruptedError("fixture checkpoint")
            values = (item["edition"], item["work"],item["title"],digest(item))
            with db:
                inserted += db.execute("INSERT OR IGNORE INTO shelf VALUES (?,?,?,?)",values).rowcount
                if db.execute("SELECT * FROM shelf WHERE edition=?", values[:1]).fetchone() != values:
                    raise ValueError("edition conflict: pin a new run")
        saved = db.execute("SELECT edition, stamp FROM shelf ORDER BY edition").fetchall()
        if saved != sorted((row["edition"],digest(row)) for row in items):
            raise ValueError("scope mismatch")
    return {"size":len(saved),"added":inserted,"snapshot":digest(saved)}


def mentions(text, works):
    """An explicit title gives a bibliographic lead, never an intellectual relation."""
    titles = {}
    for item in works:
        titles.setdefault(item["title"],set()).add(item["work"])
    output = []
    for m in re.finditer(r"《([^《》\n]{1,160})》",text):
        hits = sorted(titles.get(m.group(1),()))
        output.append({"title":m.group(1),"start":m.start(),"end":m.end(),"works":hits,
                       "kind":"title_only" if len(hits)==1 else "ambiguous" if hits else "unresolved"})
    return output


def ingest_prose(body, entries):
    """Keep original bytes. Extract explicit citation markers, never invent an author."""
    markers = []
    for match in re.finditer(r"\[\[([A-Za-z0-9_-]{1,64})\]\]",body):
        key = match.group(1)
        markers.append({"key":key,"start":match.start(),"end":match.end(),
                        "status":"located" if key in entries else "missing"})
    return {"body_hash":digest(body),"markers":markers,"review":"unreviewed","author":None}


def evidence_groups(grades, alternatives):
    """Unknown judgements remain unknown. A counterexample can be a direct answer."""
    if not alternatives or any(not group for group in alternatives):
        return None
    possible = False
    for group in alternatives:
        scores = [grades.get(key) for key in group]
        if all(n == 3 for n in scores):
            return True
        if all(n in (None,3) for n in scores):
            possible = True
    return None if possible else False
