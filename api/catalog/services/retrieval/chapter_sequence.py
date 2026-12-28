"""Close direct reading runs over subordinate sections, preserving gaps and uncertainty."""
from . import continuous_reading as cr
from ..academic_reading import digest, ensure

VERSION = "sequence-1"


def groups(atlas):
    """Each run has one physical home. Never infer ancestry from proximity or title text."""
    runs = atlas["runs"]
    indices = {r["group"]:i for i,r in enumerate(runs) if r["group"] is not None}
    ensure(len(indices) == len(runs)-sum(r["group"] is None for r in runs), "duplicate_run")
    units, owners, cursor = [], {}, 0
    for i, run in enumerate(runs):
        ensure(run["first"] == cursor < run["stop"], "missing_run")
        cursor = run["stop"]
        here = run["group"]
        if here is None:
            ensure(i == 0 and run["kind"] == "unassigned", "missing_heading")
        ancestor = run.get("parent")
        path = []
        while ancestor in indices:
            parent = indices[ancestor]
            ensure(parent < i and parent not in path, "invalid_ancestry")
            path.append(parent)
            ancestor = runs[parent].get("parent")
        chapter = next((p for p in path if runs[p]["kind"] == "chapter"), None)
        # A nested chapter retains its own place. Do not silently certify either boundary.
        if run["kind"] == "section" and chapter is not None and units[-1]["root"] == chapter:
            unit = units[-1]
        else:
            unit = dict(root=i, group=here, kind=run["kind"], first=run["first"],
                        start=run["start"], runs=[], gaps=[], flags=set(), slots=0)
            units.append(unit)
            if run["kind"] == "section":
                unit["flags"].add("detached_section")
            if run["kind"] == "chapter" and chapter is not None:
                unit["flags"].add("nested_chapter")
            if ancestor in atlas.get("unplaced", []):
                unit["flags"].add("unplaced_parent")
        if chapter is not None and unit["root"] != chapter:
            # A child after a different heading must not pull intervening text into a chapter.
            owners[chapter]["flags"].add("separate_descendant")
        owners[i] = unit
        unit["runs"].append(i)
        unit.update(stop=cursor, end=run["end"])
        unit["flags"].update(run["flags"])
        unit["slots"] += run["slots"]
        unit["gaps"].extend(run["gaps"])
        if run["gaps"]:
            unit["flags"].add("image_gap")
    for unit in units:
        ensure(unit["runs"] == list(range(unit["root"], unit["runs"][-1]+1)), "split_chapter")
        unit["flags"] = sorted(unit["flags"])
        unit["id"] = digest([VERSION, atlas["snapshot"], unit])
    return units


def prepare(book, plan, atlas, unit, model, check):
    ensure(book.snapshot == atlas["snapshot"] and digest(plan) == atlas["plan"] and
           unit in groups(atlas), "stale_scope")
    for index in unit["runs"]:
        check()
        run = atlas["runs"][index]
        rows = list(cr.lines(book,plan,run,check))
        counts = cr.reconcile(book,plan,run,rows,check)
        packets = list(cr.packets(book,rows))
        requests = [cr.request(book,rows,a,b,model)[0] for a,b in packets]
        ensure(sum(b-a for a,b in packets) == len(rows) and len(requests)==len(set(requests)), "packet_loss")
        row = dict(index=index, run=run, route=digest([vars(r) for r in rows]), lines=len(rows),
                   requests=requests, windows=len(counts), source_slots=sum(counts.values()))
        yield row, rows, packets
