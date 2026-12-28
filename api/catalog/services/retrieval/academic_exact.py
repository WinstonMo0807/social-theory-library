"""Internal streamed search for literal citations. No index or model dependency.

The caller supplies the authenticated Django principal and stores the cursor
server-side. No caller-supplied access statuses, search results or SQL ranges.
"""
from ..academic_reading import authorized_volume, digest, ensure, iter_literals


def live_scope(user, editions):
    from ..discovery_sources import source_queryset, edition_revision
    from ..semantic_search import viewer_access_statuses

    signed=bool(user is not None and user.is_active and user.is_authenticated)
    statuses=viewer_access_statuses(authenticated=signed)
    qs=source_queryset("edition",statuses)
    if editions is not None:
        ensure(editions and len(editions)==len(set(editions)),"empty_or_duplicate_selection")
        qs=qs.filter(pk__in=editions)
    rows=qs.order_by("pk").values_list("pk","work_id","active_catalog_revision_id",
        "active_catalog_revision__reader_asset_id","active_catalog_revision__reader_asset__access_status",
        "active_catalog_revision__document_revision_id","active_catalog_revision__document_revision__text_checksum")
    items=[]
    for ed,work,pub,asset,access,rev,checksum in rows.iterator(chunk_size=200):
        stamp=edition_revision(pub,rev,checksum,access)
        items.append(dict(work=str(work),edition=str(ed),asset=str(asset),access=access,
                          revision=stamp,rev=str(rev),scope=f"edition:{ed}:{stamp}"))
    ensure(items and (editions is None or {v["edition"] for v in items}==set(editions)),"scope_unavailable")
    return str(user.pk) if signed else None,statuses,items


def literal_batch(user, queries, guard, *, editions=None, spacing="exact", cursor=None,
                  batch_size=1, max_hits=100, for_research=False):
    """Scan one or more volumes, announcing completion only after all have been visited.

    Use one query, or an equal-length batch for controls. A full hit buffer
    resumes by the last emitted proof (including overlaps) inside that book.
    Re-read the current publication and visibility snapshot before returning.
    """
    ensure(type(for_research) is bool,"invalid_output_mode")
    ensure(type(batch_size) is int and 1<=batch_size<=4 and
           type(max_hits) is int and 1<=max_hits<=256,"batch_bounds")
    ensure(isinstance(queries,dict) and 1<=len(queries)<=256 and all(
        isinstance(k,str) and isinstance(q,str) and q.strip() for k,q in queries.items()),"bad_query")
    ensure(spacing in ("exact","ignore_space") and (len(queries)==1 or spacing=="exact"),"bad_spacing")
    if editions is not None:
        ensure(isinstance(editions,(tuple,list)),"bad_selection")
        editions=tuple(str(x) for x in editions)
    guard()
    scope=live_scope(user,editions)
    principal,statuses,items=scope
    seal=digest(["literal-batch-1",principal,items,queries,spacing])
    if for_research:
        ensure(principal is not None,"login_required")
        seal=digest([seal,"research"])
    start,previous=0,None
    if cursor is not None:
        ensure(type(cursor) is dict and set(cursor)=={"scope","book","last"}
               and cursor["scope"]==seal and type(cursor["book"]) is int
               and 0<=cursor["book"]<len(items) and (cursor["last"] is None or
               isinstance(cursor["last"],str) and len(cursor["last"])==64),"obsolete_cursor")
        start,previous=cursor["book"],cursor["last"]
    hits,finished=[],[]
    next_cursor=None
    for i in range(start,min(start+batch_size,len(items))):
        guard()
        book=authorized_volume(items[i],statuses,guard,raw_only=True)
        if len(queries)==1:
            key,q=next(iter(queries.items()))
            stream=((key,ref) for ref in book.literal(q,guard,spacing=spacing))
        else:
            stream=iter_literals(book,queries,guard)
        last=None
        for key,proof in stream:
            if previous is not None:
                if proof["id"]==previous:
                    previous=None
                continue
            if len(hits)>=max_hits:
                next_cursor=dict(scope=seal,book=i,last=last)
                break
            last=proof["id"]
            match=dict(query=key,proof=proof)
            if for_research:
                from reading.academic_reference import research_reference
                guard()
                match["research"]=research_reference(user,book,proof)
            hits.append(match)
        ensure(previous is None,"resume_position_missing")
        if next_cursor:
            break
        finished.append(dict(edition=items[i]["edition"],pages=len(book.pages),snapshot=book.snapshot))
        if len(hits)==max_hits:
            break
    count=start+len(finished)
    if not next_cursor and count<len(items):
        next_cursor=dict(scope=seal,book=count,last=None)
    guard()
    ensure(scope==live_scope(user,editions),"access_changed")
    guard()
    return dict(hits=hits,finished=finished,processed=count,total=len(items),cursor=next_cursor,
                scope=seal,complete=next_cursor is None,mode="literal",spacing=spacing)
