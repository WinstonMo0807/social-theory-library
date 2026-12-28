"""Local contract checks for the Standard readback adapter. No network, account or service."""
from d2_companion_native import anchor_address, cut, select, check, safe


def verify():
    from catalog.services.academic_reading import Page, Volume, digest

    def refuse(operation):
        try:
            operation()
        except (RuntimeError, ValueError):
            return
        raise AssertionError("accepted_invalid_input")

    texts = ["甲🌿 乙", "条件。"]
    src = dict(work="work", edition="edition", asset="asset", rev="rev", revision="publication", pages=2)
    pages = [Page(n, str(n), str(n), text, digest(text)) for n, text in enumerate(texts, 1)]
    book = Volume(src, pages, [dict(page=1, start=0, order=1)])
    proof = book.evidence([(1, 0, 4), (2, 0, 2)])
    bare = Volume(src, pages, [])
    check(bare.snapshot != book.snapshot and bare.verify(proof) == book.verify(proof), "wrong_identity")
    header = dict(Edition="edition", Asset="asset", Revision="rev")
    refs, contents = {}, {}
    for key, n, a, b in [("x", 1, 0, 2), ("y", 1, 3, 4), ("z", 2, 0, 3)]:
        value = pages[n-1].text[a:b]
        stamp = digest(value)
        seg = dict(Page=n, Start=a, End=b, Checksum=stamp)
        evidence = dict(Anchor=key, Checksum=stamp, Segments=[seg])
        row = dict(content=value, content_hash=stamp, metadata=dict(Evidence=evidence))
        ref = anchor_address(header, row)
        check(ref["checksum"] == digest([value]) != stamp
              and ref["segments"][0]["content_hash"] == stamp, "wrong_hash_domain")
        refuse(lambda:anchor_address(header, dict(row, content_hash=digest([value]))))
        refuse(lambda:anchor_address(header, dict(row, content="异"*len(value))))
        refuse(lambda:anchor_address(header, dict(row, metadata=dict(Evidence=dict(evidence, Segments=[seg,seg])))))
        refs[key], contents[key] = ref, value
    positions = {proof["id"]:dict(whole=[], spaces=1, windows=list(refs))}
    stats = cut(book, [proof], refs, contents, "g", positions)
    check(stats["characters"] == 6 and stats["spaces"] == stats["split_pages"] == stats["partial"] == 1,
          "gap_accounting")
    refuse(lambda:cut(book, [proof], refs, dict(contents, y="丙"), "g"))
    refuse(lambda:cut(book, [proof], {"x":refs["x"], "z":refs["z"]}, contents, "g"))
    refuse(lambda:cut(book, [proof], dict(refs, x=dict(refs["x"], revision="old")), contents, "g"))
    refuse(lambda:cut(book, [proof], refs, contents, "g", {proof["id"]:dict(whole=[], spaces=1, windows=["x"])}))
    refuse(lambda:select([("x", 1), ("z", 2)], positions, []))
    check(select([("x", 1), ("y", 1), ("z", 2), ("another", 2), ("excluded", 3)], positions, [2])
          == {0, 1, 2, 3}, "unrelated_page")
    print("verified synthetic cross-page reconstruction, dual hashes, snapshot and rejection paths")


if __name__ == "__main__":
    import os
    import django
    os.environ.update(DJANGO_SETTINGS_MODULE="config.settings", DATABASE_URL="sqlite:///:memory:",
                      CACHE_URL="", REDIS_URL="redis://127.0.0.1:1/0")
    django.setup()
    safe(verify)
