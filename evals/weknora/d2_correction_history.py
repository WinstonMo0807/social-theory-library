"""Read-only audit of actual adopted corrections. No historical text or identities in the log."""
from collections import Counter
from pathlib import Path
from time import time_ns

from d2_companion import CATALOGUE
from d2_route_questions import (load_routes,guarded,safe,freeze,key,valid,BASE,sha)
from d2_excerpt_windows import current_windows


def run(check,store):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.models import PageTextRevision,DiscoveryDocument
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.retrieval import correction_history as history,route_documents
    from catalog.services.retrieval.excerpt_windows import resolve
    from catalog.services.retrieval.reading_dependencies import ReadingDependencies
    from catalog.services.retrieval.route_search import ReadingGuide

    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        valid(cursor.fetchone()[0]=="on","not_readonly")
    parts,identity,items,access,current=load_routes(check,store,CATALOGUE)
    allowed={item["asset"]:item for item in items}
    staff=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    valid(set(route_documents.available(staff))==set(access),"different_scope")
    guide=ReadingGuide(parts,identity["scope"],identity["generation"],check)
    index=ReadingDependencies(guide,check)
    candidates=PageTextRevision.objects.filter(applied_asset_id__in=allowed.keys(),confirmed=True,
        review_only=False,applied_at__isnull=False).order_by("pk")
    audit=[]
    for row in candidates:
        current()
        item=allowed[str(row.applied_asset_id)]
        book=authorized_volume(item,access,check,raw_only=True)
        record=history.adopted(row,book,staff,check)
        n=record.pop("page")
        page=book.pages[n-1]
        coverage=Counter()
        if page.text:
            proof=book.evidence([(n,0,len(page.text))])
            docs=current_windows(book,item,[proof],access,check)
            mapping=resolve(book,[proof],docs,generation=str(g.pk))[proof["id"]]
            gaps=mapping["ranges"][0]["gaps"]
            coverage.update(windows=len(mapping["dependencies"]),gaps=len(gaps),
                missing_nonspace=sum(not c.isspace() for a,b in gaps for c in page.text[a:b]))
        impact=index.impact([page.key])
        edition=index.impact([item["rev"]])
        stale=DiscoveryDocument.objects.filter(generation=g,channel="passages",source_type="edition",
                source_id=item["edition"],document_revision=row.document_revision,
                keyword_ready=True,vector_ready=True).count()
        current()
        report=dict(record,access=item["access"],coverage=dict(coverage),stale_windows=stale,
                    affected_notes=len(impact.pages),held_routes=len(impact.routes),
                    revision_dependent_notes=len(edition.pages),revision_dependent_routes=len(edition.routes))
        audit.append(report)
        print({k:v for k,v in report.items() if "witness" not in k},flush=True)
    current()
    valid(audit and set(route_documents.available(staff))==set(access),"no_usable_history")
    name=BASE/("adopted-changes-"+str(time_ns())+".json")
    print(name.name,freeze(name,dict(catalogue=CATALOGUE,records=audit,code=sha(Path(__file__)),
                                    service=sha(Path(history.__file__)),writes=False)))


if __name__=="__main__":
    safe(lambda:guarded("adopted-changes",run))
