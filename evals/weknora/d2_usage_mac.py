"""Exercise live read-only term paths, private note dependencies and two-book scope in the Mac bundle."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import os
import traceback
from time import monotonic, sleep, time_ns
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs

from pressure_guard import TrialGuard


def verify(base, root, monitor):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    import chapter_catalog as catalog
    import compilation_status as panel
    import ordered_desk as ordered
    import research_desk as desk
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import digest, ensure
    from catalog.services.retrieval import definition_reading as usage

    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        ensure(c.fetchone()[0] == "on", "database")
    ensure(root.name == "Resources" and root.parent.parent.suffix == ".app" and all(
        Path(m.__file__).resolve().is_relative_to(root) for m in
        (ordered, catalog, desk, usage, panel, ordered.rp.rq)), "bundle")

    def check():
        monitor.check()
        if panel.request(base) != "release":
            raise InterruptedError

    check()
    people = get_user_model().objects.filter(is_active=True)
    admin = people.get(username="stl-test-admin")
    reader = people.get(username="stl-test-reader")
    raw = dict(op="researchDesk", discourse=True, section="atlas", usages=True, query="")
    manifest = catalog.read("discourse-1/chapter-catalog.json", catalog.MANIFEST)["editions"]
    metrics, kinds, durations, versions = Counter(), Counter(), [], {}
    collected = defaultdict(dict)
    real = usage.project
    authorize = catalog.authorized_volume

    def deny(eds, actor=admin, **kw):
        check()
        try:
            desk.serve(actor, dict(raw, editions=eds, **kw))
        except (ValueError, PermissionError):
            metrics.update(rejected=1)
        else:
            raise AssertionError

    with patch.object(catalog, "authorized_volume", side_effect=AssertionError):
        start = desk.serve(admin, dict(raw, editions=[]))
        ensure(not start["blocks"], "unbounded")
        eds = [b["id"] for b in start["shelf"]]
        ensure(len(set(eds)) == len(eds) == 58, "shelf")
        deny(eds[:1], reader)
        deny(eds[:3])
        deny(eds[:1], routes=True)
        deny(eds[:1], gaps=True)
        deny(eds[:1], usages="yes")
        deny(eds[:1]*2)
        deny(eds[:1], query="x"*501)
        with patch.object(ordered, "SHELF", "0"*64):
            deny(eds[:1])
    one = eds[:1]
    pre = catalog.allowed(admin, manifest, one)
    with patch.object(catalog, "allowed", side_effect=[pre, (pre[0],{})]):
        deny(one)
    with patch.object(catalog, "current_operator", side_effect=[admin, reader]):
        deny(one)

    def inspect(selected, needle=""):
        check()
        captured, opened = [], []
        def collect(records, books):
            view, mapping = real(records, books)
            captured.append((view, mapping, records, books))
            return view, mapping
        def load(item, *args):
            ensure(item["edition"] in selected, "out_of_scope")
            opened.append(item["edition"])
            return authorize(item,*args)
        before = monotonic()
        with patch.object(usage, "project", side_effect=collect), \
                patch.object(catalog, "authorized_volume", side_effect=load):
            result = desk.serve(admin, dict(raw, editions=selected, query=needle))
        elapsed = round(1000*(monotonic()-before))
        check()
        ensure(opened == selected and len(captured) == 1, "scope")
        view, forms, records, books = captured[0]
        expected = {uid for word, ids in forms.items() for uid in ids if needle in word}
        ensure(len(expected) == len(result["blocks"]) and expected == {b["id"] for b in result["blocks"]},
               "missing")
        if len(selected) > 1:
            return expected, forms, elapsed
        ed, = selected
        durations.append(elapsed)
        src = manifest[ed]["source"]
        pages = {}
        partial = set()
        for block in result["blocks"]:
            node = view.graph.nodes[block["id"]]
            word = node["term"]
            kinds[node["group"]] += 1
            collected[word].setdefault(ed,set()).add(node["id"])
            refs = defaultdict(list)
            for p in block["proofs"]:
                n = p["page"]
                if n not in pages:
                    check()
                    page = RevisionPage.objects.get(document_revision_id=src["rev"], page_number=n)
                    ensure(page.content_hash == digest(page.text), "checksum")
                    pages[n] = page.text
                url = urlsplit(p["url"])
                ensure(p["edition"] == ed and url.scheme == "https" and url.hostname == "books.winstonmo.com"
                       and url.path == "/reader/" + src["asset"] and
                       parse_qs(url.query) == dict(page=[str(n)], revision=[src["rev"]]), "link")
                a, b = p["start"], p["end"]
                ensure(0 <= a < b <= len(pages[n]) and pages[n][a:b] == p["exact"], "literal")
                refs[p["role"]].append(p["exact"])
                metrics.update(proofs=1)
            text = "".join(refs["原句"])
            exact = "".join(refs["原词"])
            marker = "".join(refs["用语提示"])
            ensure(marker and exact and marker in text and exact in text and usage.spelling(exact) == word and
                   str(len(forms[word]))+" 处" in block["text"], "wrong_span")
            ensure(view.graph.backlinks(node["evidence"][0]["ref"]["id"]), "missing_backlink")
            metrics.update(entries=1,cross_page=int(len(refs["原句"])>1),cross_term=int(len(refs["原词"])>1),
                           adjacent=int("上文" in refs or "下文" in refs),
                           cautions=int(bool(node["context_signals"])))
            partial.add(node["evidence"][0]["ref"]["id"])
        # Simulate removing all literal term anchors. Context-only dependencies must not keep a block alive.
        hidden, remnant = real(records, books, partial)
        ensure(not hidden.notes and not remnant and
               view.dependency_map() == real(records,books)[0].dependency_map(), "withdrawal")
        if records:
            some = records[0]["id"]
            md = view.markdown([some])
            ensure("^"+view.notes[some] in md and "私有" in md, "export")
        versions[ed] = digest(view.dependency_map())
        metrics.update(books=1,with_results=int(bool(expected)),withdrawn=len(partial),
                       removed=len(view.notes)-len(hidden.notes))
        return expected, forms, elapsed

    for i, ed in enumerate(eds,1):
        inspect([ed])
        if not i%4:
            print("through", i, metrics["entries"], flush=True)
        sleep(.15)
    shared = [word for word, by_ed in collected.items() if len(by_ed)>1]
    metrics.update(forms=len(collected), across=len(shared),
                   within=sum(any(len(nodes)>1 for nodes in book.values()) for book in collected.values()))
    chosen = sorted(shared or list(collected), key=digest)[0]
    selected = list(collected[chosen])[:2]
    if len(selected) == 1:
        selected.extend([k for k in eds if k not in selected][:1])
    expected = {uid for word, by_ed in collected.items() if chosen in word
                for ed, nodes in by_ed.items() if ed in selected for uid in nodes}
    observed, forms, latency = inspect(selected, chosen)
    ensure(observed == expected and len(forms[chosen]) == sum(len(collected[chosen].get(ed,())) for ed in selected),
           "pair_union")
    metrics.update(pair=len(observed))
    check()
    durations.sort()
    size = len(durations)
    receipt = dict(shelf=ordered.SHELF, counts=dict(metrics), types=dict(kinds), graph=digest(versions),
                   p50=durations[(size-1)//2], p95=durations[(95*size-1)//100],
                   maximum=durations[-1], pair_ms=latency)
    with (base/("usage-mac-" + str(time_ns()) + ".json")).open("x") as f:
        json.dump(receipt, f)
        print(Path(f.name).name, receipt, flush=True)


if __name__ == "__main__":
    base = Path.home()/".local/share/stl/weknora-standard/d2-20261225"
    try:
        with TrialGuard(base, "usage-mac") as guard:
            verify(base, Path(os.environ["ST"]).resolve(), guard)
    except Exception as exc:
        print(type(exc).__name__, [(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)
