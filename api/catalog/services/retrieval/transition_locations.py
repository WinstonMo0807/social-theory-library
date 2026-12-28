"""Revision-scoped adjacent-sentence locations. No text corpus or predicted edges."""
from ..academic_reading import digest, ensure
from . import argument_transitions as at

VERSION = "transition-locations-1"


def compact(row):
    return [[s["page_number"],s["start"],s["end"]] for s in row.proof["segments"]]


def build(book, plan, atlas, queue, check):
    records = []
    for index, rows in at.locate(book,plan,atlas,queue,check):
        for p in at.pairs(rows,book,check):
            i = p["index"]
            ends = [compact(row) for row in rows[i-1:i+1]]
            records.append([p["id"],index,i,p["kind"],ends,p["signals"],p["flags"]])
    ensure(len({r[0] for r in records})==len(records), "duplicate")
    return dict(version=VERSION, snapshot=book.snapshot, atlas=digest(atlas), records=records)


def validate(book, atlas, table):
    ensure(table["snapshot"] == book.snapshot == atlas["snapshot"] and
           table["atlas"] == digest(atlas) and table["version"] == VERSION and
           atlas["edition"] == book.source["edition"], "stale_locations")


def bind(book, atlas, record):
    uid, r, i, kind, pair, signals, flags = record
    ensure(type(r) is int and 0<=r<len(atlas["runs"]) and type(i) is int and i>0, "range")
    run = atlas["runs"][r]
    ensure(book.snapshot == atlas["snapshot"] and len(pair)==2, "stale_pair")
    left, right = [book.evidence(spans) for spans in pair]
    ensure(uid == digest([at.VERSION,book.snapshot,left["id"],right["id"]]) and
           at.marker("".join(book.verify(right)))==kind and kind in at.MARK, "wrong_marker")
    full = pair[0]+pair[1]
    n, a, _ = full[0]
    last, _, b = full[-1]
    ensure(tuple(run["start"]) <= (n,a) < (last,b) <= tuple(run["end"]), "heading_crossed")
    for (_,_,stop), (p,start,_) in zip(full,full[1:]):
        ensure((p==n and start==stop) or (p==n+1 and stop==len(book.pages[n-1].text) and start==0),
               "nonadjacent")
        n = p
    return left, right


def matches(book, atlas, table, query, category, check, selected=()):
    """Match only in each body. Never splice the two sentences into one citation."""
    validate(book,atlas,table)
    ensure(type(query) is str and "\x00" not in query and len(query)<=500 and
           category in ("all","review",*at.MARK),"filter")
    known = set(selected)
    records = table["records"]
    ensure(known <= {r[0] for r in records},"missing_pair")
    for i, record in enumerate(records):
        if i%64==0:
            check()
        if category=="review" and record[0] not in known:
            continue
        if category not in ("all","review") and category!=record[3]:
            continue
        left,right = bind(book,atlas,record)
        if query and not any(query in "".join(book.verify(ref)) for ref in (left,right)):
            continue
        yield record,left,right
