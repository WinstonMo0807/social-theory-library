"""Control experiment with all real source bindings present in one private transaction."""
from types import SimpleNamespace
from uuid import uuid4


def joint(inputs, stats, fixture, require):
    from django.db import transaction, connection
    from catalog import models as m
    from catalog.services import knowledge_workspace as ws, knowledge_compilation as jobs
    from catalog.services.knowledge_public import page_data
    from ingestion.services.publication import _withdraw_edition
    require(connection.vendor=="sqlite" and connection.settings_dict["NAME"]==":memory:"
            and connection.in_atomic_block)
    reader = SimpleNamespace(is_authenticated=True,is_active=True)
    scope = [fixture(item,stats,shared=True) for item in inputs]
    require(len(scope)==58 and m.Work.objects.count()==57)
    stats["works"] = 57
    pages = {}
    grouped = {}
    references = {}

    def ref(kind, obj):
        return dict(type=kind, id=str(obj.pk))

    def add(*refs):
        return dict(id=str(uuid4()),type="analysis",text="仅供版本依赖对照",references=list(refs))

    def new(blocks):
        obj = m.KnowledgePage.objects.create(status="published",title="版本对照",
            slug=str(uuid4()),body_blocks=blocks)
        ws.sync_dependencies(obj)
        pages[obj.pk] = list(blocks)
        return obj

    def colocated(ed, revision, blocks):
        # One independent placeholder per edition, including those outside the pilot books.
        control = m.Assertion.objects.create(text="仅引用此版",status="published",origin={"fixture":True})
        m.AssertionSource.objects.create(assertion=control,work=ed.work,edition=ed,document_revision=revision)
        m.AssertionEvidence.objects.create(assertion=control,anchor_id=blocks[0]["references"][0]["id"],
                                         stance="supports")
        references[ed.pk] = ref("assertion",control)
        return [new([block]) for block in [add(references[ed.pk]),*blocks]]

    for ed,revision,blocks in scope:
        grouped.setdefault(ed.work_id, []).append(ed)
        colocated(ed,revision,blocks)
    siblings, = [v for v in grouped.values() if len(v)==2]
    # All 58 can independently support different blocks of one survey.
    survey = new([add(references[ed.pk]) for ed,_,_ in scope])
    # This page cites the whole survey; its independent paragraph remains visible.
    overview = new([add(ref("knowledge_page",survey)),add()])
    comparison = new([add(*(references[ed.pk] for ed in siblings))])
    summary = new([add(ref("knowledge_page",comparison))])
    stats["pages_in_projection"] = len(pages)
    require(not m.KnowledgeBlockDependency.objects.filter(stale=True).exists())
    require(page_data(survey,reader)["blocks"]==survey.body_blocks)
    require(page_data(summary,reader)["blocks"]==summary.body_blocks)
    bound = {e.pk:set() for e,_,_ in scope}
    for p, blocks in pages.items():
        for block in blocks:
            for ed,_,_ in scope:
                if references[ed.pk] in block["references"]:
                    bound[ed.pk].add(p)
    for n, (ed,rev,blocks) in enumerate(scope):
        # The expected footprint comes from the construction, independently of the reverse index.
        individual = {p for p,original in pages.items() if len(original)==1 and original[0] in blocks}
        direct = bound[ed.pk] | individual
        require(len(direct)==len(blocks)+2+int(ed in siblings))
        require(set(jobs.affected_pages(rev).values_list("pk",flat=True))==direct)
        with transaction.atomic():
            _withdraw_edition(ed,reason="joint_sqlite_only")
            expected = direct | {overview.pk}
            if ed in siblings:
                expected.add(summary.pk)
            stale = m.KnowledgeBlockDependency.objects.filter(stale=True)
            expected_blocks = {(p, pages[p][n if p==survey.pk else 0]["id"]) for p in expected}
            actual = {(p,str(b)) for p,b in stale.values_list("page_id","block_id")}
            require(expected_blocks == actual)
            targets = jobs.affected_pages(rev)
            require(set(targets.values_list("pk",flat=True)) == expected)
            versions = [(str(p.pk), jobs._page_version(p)) for p in targets.iterator(chunk_size=30)]
            manifest = jobs._target_batches(versions)
            ids = [k for k,_ in versions]
            visited = []
            for group in jobs._checked_groups(ids,manifest):
                require(0<len(group)<=30)
                stats["groups"] += 1
                visited.extend(str(p.pk) for p in group)
            require(visited==ids)
            stats["events_over_limit"] += int(len(visited)>30)
            stats["max_targets"] = max(len(visited),stats["max_targets"])
            stats["expected_invalidations"] += len(expected_blocks)
            stats["unchanged_survey_blocks"] += len(scope)-1
            require(jobs.wiki_context(overview,overview.body_blocks)[0]==overview.body_blocks[1:])
            if ed in siblings:
                remaining = [b for i,b in enumerate(survey.body_blocks) if i!=n]
                require(page_data(survey,reader)["blocks"]==remaining)
                require(jobs.wiki_context(survey,survey.body_blocks)[0]==remaining)
                require(not page_data(summary,reader)["blocks"])
                stats["sibling_directions"] += 1
            _withdraw_edition(ed,reason="repeat")
            require({(p,str(b)) for p,b in stale.values_list("page_id","block_id")}==expected_blocks)
            transaction.set_rollback(True)
        require(not m.KnowledgeBlockDependency.objects.filter(stale=True).exists())
        require(m.Edition.objects.filter(pk=ed.pk,state="published").exists())
        stats["rollbacks"] += 1
    require(all(pages[pk]==blocks for pk,blocks in m.KnowledgePage.objects.values_list("pk","body_blocks")))
    require(page_data(survey,reader)["blocks"]==survey.body_blocks)
    require(page_data(summary,reader)["blocks"]==summary.body_blocks)
    require(stats["events_over_limit"] and stats["sibling_directions"]==2 and stats["rollbacks"]==58)
    transaction.set_rollback(True)
