"""Shared, permission-scoped recall with durable request budgets."""
import logging
import time
from django.db import DatabaseError, transaction
from django.conf import settings
from .budget import BudgetExhausted, RequestBudget, evidence_key, query_key
from .ranking import family, fuse, rrf, seats, unique

logger=logging.getLogger(__name__)


def retrieve_channel(query,channel,filters,access_statuses,*,limit=100,expanded=False,aliases=(),request_context=None,is_current=None):
    from catalog.services.discovery_inference import interactive_inference
    context=request_context if request_context is not None else {}
    if is_current: context['is_current']=is_current
    # The public retrieval entry point verifies the SQL active pointer against
    # the external index before serving candidates. Low-level evaluation and
    # coverage callers can pin a generation without making a network probe.
    context.setdefault('verify_generation_index', True)
    with interactive_inference(context) as inference:
        result=_retrieve(query,channel,filters,access_statuses,limit=limit,expanded=expanded,aliases=aliases,context=context)
        result.setdefault('retrieval',{})['inference']={'scope':'query_task','calls':inference['calls'],
            'elapsed_ms':round(inference['elapsed_seconds']*1000),'budget_seconds':inference['limit_seconds'],
            'unavailable':inference['unavailable'], 'failure_codes':dict(inference['failures'])}
        return result


def _retrieve(query,channel,filters,access_statuses,*,limit,expanded,aliases,context):
    from catalog.services.discovery_projection import discovery_candidates,validate_discovery_results
    from catalog.services.discovery_sessions import _warning,_rerank,_diverse_prefix
    from .locators import attach_locators
    started=time.monotonic(); timings={};warnings=[]
    budget=RequestBudget(context,complex_query=bool(context.get('complex_query')))
    try: budget.check()
    except BudgetExhausted:
        return {'rows':[],'warnings':[_warning('request_budget','本次检索预算已用完，已保留此前结果。',channel)],'canceled':bool(context.get('is_current') and not context['is_current']()),'version':''}
    result=discovery_candidates(query,channel,filters,access_statuses,limit=min(120,limit),expanded=expanded,request_context=context)
    warnings.extend(result.get('warnings',[]))
    def original_rows(branch):
        rows=validate_discovery_results(channel,branch,access_statuses,filters=filters)
        return attach_locators(rows) if channel=='passages' else rows
    lexical=original_rows(result.get('sparse',[]))
    dense=original_rows(result.get('dense',[]))
    contextual=original_rows(result.get('contextual',[]))
    # Two field searches for the same question form one lexical query list.
    lexical=rrf([(lexical,.5),(contextual,.5)]) if contextual and contextual!=lexical else lexical
    explorations=[]
    if channel=='passages' and filters.get('search_scope')=='terms':
        from catalog.models import QueryLexiconState
        from catalog.services.query_lexicon.search import resolve_search_query
        from catalog.services.query_lexicon.sync import QueryLexiconInvariantError
        try:
            explorations=[r['query'] for r in resolve_search_query(query)['expansion_branches']
                if r.get('branch_type')=='verified_translation' and r.get('displayable') and not r.get('ambiguous') and r.get('language','').split('-')[0] in {'zh','en'}]
        except (QueryLexiconState.DoesNotExist,QueryLexiconInvariantError):
            warnings.append(_warning('terms_pending','已确认术语索引尚未就绪。',channel))
    elif channel=='passages' and expanded and not filters.get('search_scope'):
        explorations=list(aliases)
    sparse_extra=[];dense_extra=[];seen_queries={query_key(query)}
    for alias in explorations:
        if query_key(alias) in seen_queries: continue
        seen_queries.add(query_key(alias))
        if len(seen_queries)>4: break
        budget.check()
        branch=discovery_candidates(alias,channel,filters,access_statuses,limit=min(40,limit),request_context=context)
        sparse_extra.append((alias,original_rows(branch.get('sparse',[]))))
        dense_extra.append((alias,original_rows(branch.get('dense',[]))))
        warnings.extend(branch.get('warnings',[]))
    section_rows, section_observations, section_context_pairs = [], {}, {}
    if (channel == 'passages' and getattr(settings,'MAC_INTELLIGENCE_ENABLED',False)
            and not query.lstrip().startswith(('"','“'))):
        from .section_recall import scoped_passages
        identifiers = scoped_passages(query, [*lexical,*dense], context.get('generation'), access_statuses, filters, observations=section_observations, context_pairs=section_context_pairs)
        if identifiers:
            section_rows = original_rows(identifiers)
            lexical = rrf([(lexical,1.), (section_rows,1.)])
    rows=fuse(family(lexical,sparse_extra),family(dense,dense_extra))
    timings['recall_ms']=round((time.monotonic()-started)*1000)
    graph={'status':'disabled'};aux=[];step=time.monotonic()
    auxiliary_enabled=bool(getattr(settings,'MAC_KNOWLEDGE_AUXILIARY_ENABLED',False))
    if channel=='passages':
        phase_limit=context.get('phase_candidate_limit',80 if budget.state['complex'] else 120)
        rows=budget.admit(rows,new_limit=max(0,phase_limit-(20 if auxiliary_enabled and budget.state['round']==0 and not filters.get('_keyword_only') else 0)))
        if (auxiliary_enabled and budget.state['round']==0 and not filters.get('search_scope') and not filters.get('_baseline') and not filters.get('_keyword_only')
                and not query.lstrip().startswith(('"','“'))):
            from .knowledge_graph import recall
            try:
                with transaction.atomic():
                    aux,graph=recall(query,rows,access_statuses,generation=context.get('generation'),
                        scopes=context.get('passage_scopes',[]),filters=filters,
                        limit=20-len(budget.state['auxiliary']),request_context=context)
                references={row['id']:row for row in aux}
                aux=original_rows(aux)
                for row in aux:
                    for field in ('paths','retrieved_via','knowledge_assertion_ids'):
                        if field in references.get(row['id'],{}): row[field]=references[row['id']][field]
                aux=budget.admit(aux,auxiliary=True,new_limit=min(20,phase_limit))
            except DatabaseError as exc:
                logger.warning('Auxiliary recall unavailable: %s',type(exc).__name__)
                graph={'status':'unavailable'}
                warnings.append(_warning('knowledge_graph_unavailable','知识关系召回暂不可用，已保留原文结果。',channel))
        rows,pool_size=seats(rows,aux,limit=context.get('phase_rerank_limit',32))
        budget.check()
        annotations={row['id']:row for row in rows}
        rows=original_rows(rows)
        for row in rows:
            for field in ('paths','retrieved_via','knowledge_assertion_ids','family_ranks'):
                if field in annotations.get(row['id'],{}): row[field]=annotations[row['id']][field]
        pool_size=min(pool_size,len(rows))
        if not filters.get('_keyword_only'):
            contexts=None
            if str(result.get('reranker_artifact') or '').startswith('stl-native-'):
                from catalog.services.discovery_context import bounded_parent_contexts
                contexts=bounded_parent_contexts(rows[:pool_size],access_statuses)
            rows,rank_warnings=_rerank(query,rows,pool_size,str(result.get('reranker_artifact') or ''),budget=budget,contexts=contexts)
            warnings.extend(rank_warnings)
            scored=sum(bool(r.get('_rerank_scored')) for r in rows)
            if not filters.get('_relevance_first') and scored:
                rows=_diverse_prefix(rows,eligible_count=scored)
    timings['knowledge_graph_ms']=round((time.monotonic()-step)*1000)
    step=time.monotonic()
    references={row['id']:row for row in rows}
    rows=validate_discovery_results(channel,rows,access_statuses,filters=filters)
    for row in rows:
        for field in ('paths','retrieved_via','knowledge_assertion_ids','family_ranks'):
            if field in references.get(row['id'],{}): row[field]=references[row['id']][field]
    if channel=='passages':
        rows=attach_locators(rows)
        # Pure dependency recheck: no second recall/PPR or new candidate budget.
        from . import knowledge_graph
        if aux and hasattr(knowledge_graph,'revalidate_paths'):
            with transaction.atomic():
                rows=knowledge_graph.revalidate_paths(rows,references,access_statuses,
                    generation=context.get('generation'),scopes=context.get('passage_scopes',[]),filters=filters)
        elif aux:
            for row in rows:
                for field in ('paths','retrieved_via','knowledge_assertion_ids','knowledge_paths'):
                    row.pop(field,None)
            warnings.append(_warning('knowledge_paths_pending','关系解释重检尚未就绪，已保留原文结果。',channel))
        rows=knowledge_graph.enrich_paths(rows,{row['id']:row for row in rows})
        if section_observations:
            from .section_recall import attach_observed_sections, retain_section_context
            attach_observed_sections(rows, section_observations)
            rows = retain_section_context(rows, section_context_pairs)
    timings['final_validation_locators_ms']=round((time.monotonic()-step)*1000)
    timings['total_ms']=round((time.monotonic()-started)*1000)
    coverage=result.get('coverage') or {}
    if coverage.get('index_pending_editions') or coverage.get('text_pending_editions'):
        warnings.append(_warning('coverage_pending','所选来源仍有原文或索引待完成；零条结果不代表原文不存在。',channel))
    layouts = sorted({str(row.get('projection_layout') or '').strip() for row in rows
                      if str(row.get('projection_layout') or '').strip()})
    retrieval_representation = {
        'schema': 'stl.retrieval_representation.v1',
        'document_spine': 'document-native' if any(layout.startswith('logical-node-v') for layout in layouts) else 'legacy-flat',
        'projection_layouts': layouts,
        'parent_child_view': 'hydrated-from-revision' if any(row.get('node_id') for row in rows) else 'pending',
        'evidence_contract': 'revision-exact-text-range',
        'claim_graph': str(graph.get('status') or 'disabled'),
        'observed_section_passages':len(section_rows),
    }
    return {'rows':rows,'warnings':warnings,'version':str(result.get('version') or ''),'coverage':coverage,
        'retrieval':{'algorithm':'two-family-rrf-v1','rrf_k':60,'knowledge_graph':graph,'timings':timings,
            'budget':{k:v for k,v in budget.state.items() if k not in {'evidence','auxiliary','queries'}},
            'unique_evidence':len(budget.state['evidence']),'auxiliary_evidence':len(budget.state['auxiliary']),
            'representation': retrieval_representation},
        **{k:result.get(k) for k in ('index_uid','embedding_artifact','embedding_dimensions','reranker_artifact')},'canceled':False}
