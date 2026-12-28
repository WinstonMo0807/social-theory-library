"""Explicit, isolated native Wiki drill. No public publishing, removal, sharing or inference."""
import json
import time
from uuid import UUID

from catalog.services.academic_links import MentionIndex, vocabulary
from catalog.services.academic_reading import authorized_volume, digest, ensure
from catalog.services.retrieval import argument_reading as ar, wiki_passages as pages
from catalog.services.retrieval.weknora import ORIGIN, revalidate_public


LEGACY_TITLE = "隔离演练 · 同一词条的界定与限定用语（机器待核）"
TITLE = "隔离演练 · 同一词条的原文核引（自动生成，待核）"
MARK = {"X-STL-Wiki-Projection":"passage-v1"}


def comparison(blocks):
    """First definition with a distant condition. Do not treat a cue as a semantic label."""
    rows = sorted((b["evidence"] for b in blocks.values()),
                  key=lambda e:(e["page"],e["start"],e["block"]))
    choices = {}
    for e in rows:
        if e["role"] == "condition":
            choices.setdefault((e["target_kind"],e["target"]),[]).append(e)
    for left in rows:
        if left["role"] != "definition":
            continue
        candidates = choices.get((left["target_kind"],left["target"]),[])
        for right in reversed(candidates):
            if abs(left["page"]-right["page"]) >= 10 and right["anchor"] != left["anchor"]:
                return [left["block"],right["block"]]
    raise ValueError("insufficient_material")


def stages(blocks, selected):
    ensure(len(selected) == 2, "pair_required")
    original = pages.draft(blocks,selected)
    left,right = original["dependencies"]
    held = pages.draft(blocks,selected,withdrawn=[left["anchor"]])
    ensure(held["dependencies"] == [right] and left["anchor"] not in held["content"]
           and right["anchor"] in held["content"], "incorrect_hold")
    restored = pages.draft(blocks,selected)
    ensure(restored == original, "restoration_drift")
    result = []
    for p in (original,held,restored):
        status = "模拟暂撤一处，保留独立依据。" if p == held else "两处出处均在本次回读范围内。"
        content = "隔离演练，馆藏与正式学术判断未变。"+status+"\n\n"+p["content"]
        result.append(dict(p,content=content))
    return result


def verify(row, kb, spec, versions, number, *, history=False, page_id=None):
    ensure(type(number) is int and 1 <= number <= len(versions) and
           row["knowledge_base_id"] == kb and row["version"] == number and
           row["content"] == versions[number-1]["content"] and
           all(row[k] == spec[k] for k in ("slug","status","title","page_type")) and
           not row.get("summary") and not row.get("aliases"), "foreign_or_modified_page")
    identity = row["page_id" if history else "id"]
    ensure(str(UUID(identity)) == identity and (not page_id or identity == page_id), "page_changed")
    ensure(row.get("edit_source" if history else "last_edit_source") == "pipeline"
           and row.get("editor_id" if history else "last_editor_id"), "incorrect_attribution")
    if not history:
        ensure(row["page_metadata"] == spec["page_metadata"] and not any(row.get(k) for k in
               ("chunk_refs","source_refs","parent_slug","folder_id","out_links","in_links")), "foreign_links")
    return identity


def exercise(client,kb,versions,folder,log,live):
    """Allow exactly one deterministic machine-owned draft. Recheck every historic state on resume."""
    session = client.session
    ensure(str(session.base_url) == ORIGIN and str(UUID(kb)) == kb and kb != client.kb, "wrong_endpoint")
    key = digest(["stl-wiki-drill-1",versions])
    slug = "stl-d2-auto-"+key[:24]
    spec = dict(slug=slug,title=TITLE,page_type="comparison",status="draft",
                page_metadata=dict(origin="stl_machine_draft",protocol="d2-passage-1",projection=key))
    base = f"knowledgebase/{kb}/wiki/"
    page = base+"pages/"+slug
    old = base+"revisions/"+slug
    info = "knowledge-bases/"+kb
    def get(path,params=None,missing=False):
        live(False)
        r = session.get(path,params=params)
        if missing and r.status_code == 404:
            return None
        ensure(r.status_code == 200,"wiki_read_failed")
        return r.json()
    def private():
        data = get(info)["data"]
        ensure(data["id"] == kb and data["name"] == "STL · 考证草稿（隔离）"
               and data["type"] == "document" and not data.get("summary_model_id")
               and data["indexing_strategy"] == dict(graph_enabled=False,wiki_enabled=True,
                   keyword_enabled=False,vector_enabled=False)
               and get(info+"/shares")["data"]["total"] == 0, "not_private_wiki")
    def history(n,identity):
        for j in range(1,n):
            verify(get(old,dict(version=j)),kb,spec,versions,j,history=True,page_id=identity)
    private()
    live(True)
    row = get(page,missing=True)
    n = 0
    identity = None
    if row is not None:
        n = row["version"]
        identity = verify(row,kb,spec,versions,n)
        history(n,identity)
    log(folder,"wiki_resume",prior=n,exercise=key)
    for j in range(n+1,4):
        draft = versions[j-1]
        ensure(not draft["publication_eligible"] and not draft["retrieval_eligible"]
               and draft["status"] == "draft", "not_draft")
        private()
        live(True)
        started = time.monotonic()
        if j == 1:
            r = session.post(base+"pages",headers=MARK,json=dict(spec,content=draft["content"]))
            ensure(r.status_code == 201,"draft_create")
        else:
            verify(get(page),kb,spec,versions,j-1,page_id=identity)
            live(False)
            r = session.put(page,headers=MARK,json=dict(version=j-1,status="draft",content=draft["content"]))
            ensure(r.status_code == 200,"draft_update")
        identity = verify(r.json(),kb,spec,versions,j,page_id=identity)
        verify(get(page),kb,spec,versions,j,page_id=identity)
        history(j,identity)
        log(folder,"wiki_version",version=j,dependencies=len(draft["dependencies"]),
            write_and_read_ms=round((time.monotonic()-started)*1000))
    private()
    live(True)
    final = get(page)
    verify(final,kb,spec,versions,3,page_id=identity)
    history(3,identity)
    records = [dict(version=i,body=digest(v["content"]),projection=v["revision"],
                    dependencies=v["dependencies"]) for i,v in enumerate(versions,1)]
    receipt = dict(exercise=key,slug=slug,page=identity,versions=records,autopublish=False,
                   native_edit_source=final.get("last_edit_source"),simulated_withdrawal=True)
    with (folder/"wiki-versions.json").open("x") as out:
        json.dump(receipt,out,sort_keys=True)
    log(folder,"wiki_checked",versions=3,receipt=digest(receipt),writes=3-n,
        edit_source=final.get("last_edit_source"),held=1,restored=True)


def experiment(g,sources,guard):
    from d2_work import shelf
    import context_desk as desk
    items,_,scope = shelf(guard)
    item, = [i for i in items if i["scope"] in {src.scope for src,_ in sources.values()}]
    guide = desk.artifact(desk.MANIFEST)
    ptr = guide["books"][item["edition"]]
    book = authorized_volume(item,["public"],guard)
    works = {i["work"] for i in items}
    index = MentionIndex(vocabulary(works))
    lookup = ar.ArgumentIndex(book,desk.artifact(ptr["key"],ptr["body"]),index,guard)
    blocks = pages.public_blocks(lookup,sources,guard)
    pair = comparison(blocks)
    plan = stages(blocks,pair)
    anchors = {v["anchor"] for v in plan[0]["dependencies"]}
    bound = {k:v for k,v in sources.items() if v[0].anchor in anchors}
    ensure({src.anchor for src,_ in bound.values()} == anchors, "no_binding")
    def live(deep):
        guard()
        if deep:
            scope()
            revalidate_public(bound,g)
            ensure(MentionIndex(vocabulary(works)).fingerprint == index.fingerprint, "terms_changed")
            guard()
    live(True)
    return lambda client,kb,folder,log:exercise(client,kb,plan,folder,log,live)


def browser_check(client, receipt, sources, generation, *, legacy=False):
    """Only digests and known machine labels go to the in-memory browser harness."""
    plan = receipt["versions"]
    prefix = "stl-d2-reading-" if legacy else "stl-d2-auto-"
    ensure(receipt["slug"] == prefix+receipt["exercise"][:24]
           and [v["version"] for v in plan] == [1,2,3] and plan[0]["body"] == plan[2]["body"]
           and plan[0]["dependencies"] == plan[2]["dependencies"]
           and plan[1]["dependencies"] == plan[0]["dependencies"][1:], "unknown_receipt")
    fresh = {src.anchor:(k,src,text) for k,(src,text) in sources.items()}
    bound = {}
    urls = []
    for e in plan[2]["dependencies"]:
        k,src,text = fresh[e["anchor"]]
        ensure(src.asset == e["asset"] and src.revision == e["revision"] and
               src.anchor_hash == e["checksum"] and src.access == "public", "anchor_drift")
        bound[k] = (src,text)
        urls.append(digest(f'https://books.winstonmo.com/reader/{src.asset}?page={e["page"]}'
                           f'&anchor={src.anchor}&revision={src.revision}'))
    ensure(len(bound) == 2, "missing_anchor")
    revalidate_public(bound,generation)
    response = client.send("wikiDraft",slug=receipt["slug"],title=LEGACY_TITLE if legacy else TITLE,links=urls,
                           versions=[v["body"] for v in plan])
    revalidate_public(bound,generation)
    v = response.get("value") or {}
    return bool(response["ok"] and v["rows"] == 3 and v["active"] == 1
                and (v["manual"] == 3 if legacy else v["automatic"] == 3 and v["manual"] == 0) and
                v["checks"] == [True,True] and v["readerMatch"] and v["notice"] and v["draft"])
