"""Request-local integration of approved edition documents into the STL passage channel.

The caller owns a dedicated Standard session and an approved manifest. Neither
is supplied by a reader, sent to a worker or stored in a search result.
"""
from copy import deepcopy
from uuid import UUID

import httpx
from django.contrib.auth import get_user_model
from rest_framework.exceptions import ValidationError

from catalog.discovery_index_models import DiscoverySourceState
from catalog.services import discovery_projection as projection
from catalog.services.discovery_inference import DiscoveryInferenceError
from catalog.services.knowledge_sources import digest

from . import edition_bundle, edition_search, weknora
from .budget import BudgetExhausted, RequestBudget
from .coverage import sql_coverage
from .edition_live import need
from .search import retrieve_channel


class Changed(ValueError):
    """An incomplete or changed selection must never be retried with a broader scope."""


def check_receipts(generation, shelf):
    """One bounded SQL read of receipt metadata, never preload all documents or vectors."""
    states = DiscoverySourceState.objects.filter(
        generation=generation, source_type="edition", source_id__in=shelf,
    ).select_related("job", "catalog_revision__reader_asset", "document_revision").only(
        "source_id", "generation_id", "source_type", "source_revision", "indexed_at", "error",
        "keyword_count", "vector_count", "expected_count", "completed_count", "coverage_verified_at",
        "indexed_access_status", "indexed_text_checksum", "job__stats", "job__status", "job__job_type",
        "document_revision__text_checksum", "document_revision__asset_id", "catalog_revision__edition_id",
        "catalog_revision__document_revision_id", "catalog_revision__reader_asset__sha256",
        "catalog_revision__edition__active_catalog_revision_id",
    ).select_related("catalog_revision__edition")
    seen = set()
    for state in states:
        edition = str(state.source_id)
        entry = shelf[edition]
        info = entry["info"]
        size = info["expected"]
        publication = state.catalog_revision
        need(edition not in seen and state.job_id and publication and state.document_revision_id
             and type(size) is int and publication.edition_id == state.source_id
             and publication.edition.active_catalog_revision_id == publication.pk
             and publication.document_revision_id == state.document_revision_id
             and publication.reader_asset_id == state.document_revision.asset_id
             and publication.reader_asset.sha256 == entry["file_hash"]
             and state.document_revision.text_checksum == info["text_hash"])
        item = dict(info["source"],kw=size,vec=size)
        need(edition_bundle.header(item,state,state.job,generation)==info)
        seen.add(edition)
    need(seen == shelf.keys())


class EditionChannel:
    """One request over one, two, or all selected approved editions, never a partial intersection."""

    def __init__(self, user, selected, shelf, generation, request, authorize):
        self.user = user
        self.actor = str(user.pk) if user is not None and user.is_authenticated else None
        need(isinstance(selected,(tuple,list)) and 0 < len(selected) <= 58)
        self.selected = tuple(str(UUID(str(ed))) for ed in selected)
        need(len(set(self.selected))==len(self.selected) and set(self.selected)<=shelf.keys())
        self.shelf = {ed:deepcopy(shelf[ed]) for ed in self.selected}
        self.binding = digest(self.shelf)
        self.generation = generation
        self.request = request
        self.authorize = authorize
        self.filters = {"_edition_ids":list(self.selected)}
        self.statuses = None
        self.calls = []
        self.anchors = {}
        self.used = False

    def check_binding(self):
        # edition_search already reads the live scope and active generation at each engine boundary.
        self.authorize()
        try:
            need(digest(self.shelf)==self.binding and self.filters["_edition_ids"]==list(self.selected))
            if self.actor is not None:
                need(str(self.user.pk)==self.actor and self.user.is_active and
                     get_user_model().objects.filter(pk=self.actor,is_active=True).exists())
            else:
                need(self.user is None or not self.user.is_authenticated)
            check_receipts(self.generation,self.shelf)
        except (ValueError, KeyError, TypeError, AttributeError, ValidationError) as exc:
            raise Changed("edition_scope_changed") from exc

    def current(self):
        self.check_binding()
        try:
            active = projection.active_generation()
            need(active is not None and active==self.generation and active.uid==self.generation.uid
                 and active.status==self.generation.status=="active"
                 and active.dimensions==self.generation.dimensions==384
                 and active.config_snapshot==self.generation.config_snapshot)
            actor,statuses,bindings = edition_search.plan(self.user,self.selected,self.shelf)
            need(actor==self.actor and (self.statuses is None or list(statuses)==self.statuses))
            need(len(bindings)==len(self.selected))
            self.statuses = list(statuses)
        except (ValueError, KeyError, TypeError, AttributeError, ValidationError) as exc:
            raise Changed("edition_scope_changed") from exc

    def verify_rows(self, rows):
        for row in rows:
            ed = str(row["edition_id"])
            locator = row.get("locator") or {}
            expected = self.shelf[ed]["info"]["source"]
            need(row["source_revision"]==expected["revision"] and row["scope_token"]==expected["scope"]
                 and row["anchor_id"] and row["anchor_id"]==locator["anchor_id"]
                 and locator["edition_id"]==ed and locator["document_revision_id"]==expected["rev"]
                 and locator["asset_id"]==expected["asset"] and locator["exact"]==row["text"]
                 and self.anchors.get(row["id"],row["anchor_id"])==row["anchor_id"])

    def candidates(self, query, channel, filters, access_statuses, limit, expanded=False, request_context=None):
        context = request_context
        need(channel=="passages" and filters==self.filters and access_statuses==self.statuses
             and context["generation"]==self.generation and not expanded)
        budget = RequestBudget(context)
        budget.check()
        # A keyword hit is not proof of an exact quote. Preserve the literal reader for those calls.
        need(weknora._explicit_quote(query) is None)
        scopes = sorted(entry["info"]["source"]["scope"] for entry in self.shelf.values())
        context["passage_scopes"] = scopes
        def collect(mode, vector=None):
            def send(method,path,**kwargs):
                budget.check()
                self.calls.append(mode)
                return self.request(method,path,**kwargs)
            refs = edition_search.search(send,self.user,self.selected,self.shelf,self.generation,
                                         query,self.check_binding,mode=mode,limit=limit,vector=vector,
                                         references_only=True)
            for ref in refs:
                need(self.anchors.setdefault(ref["id"],ref["anchor_id"])==ref["anchor_id"])
            return refs
        sparse = collect("keyword")
        dense = []
        if not filters.get("_keyword_only"):
            budget.check()
            self.current()
            vector = weknora.query_vector(context,self.generation,query)
            dense = collect("vector",vector)
        coverage = sql_coverage(self.statuses,filters,self.generation)
        need(not coverage["partial"] and coverage["eligible_editions"]==len(self.selected)
             and coverage["passage_count"]==sum(x["info"]["expected"] for x in self.shelf.values()))
        model = self.generation.config_snapshot
        return dict(sparse=sparse,dense=dense,contextual=[],warnings=[],coverage=coverage,
                    version=str(self.generation.pk),index_uid="weknora:editions:"+digest(
                        sorted((v["kb"],v["info"]["document"],v["info"]["job"]) for v in self.shelf.values())),
                    embedding_artifact=model["embedding_artifact"],embedding_dimensions=384,
                    reranker_artifact=model.get("reranker_artifact",""))

    def retrieve(self, query, *, keyword_only=False, verified_terms=False, limit=100, is_current=None):
        need(not self.used and type(limit) is int and 0<limit<=120
             and isinstance(query,str) and 0<len(query.strip())<=2000
             and type(keyword_only) is bool and type(verified_terms) is bool)
        self.used = True
        if keyword_only:
            self.filters["_keyword_only"] = True
        if verified_terms:
            self.filters["search_scope"] = "terms"
        try:
            self.current()
            context = {"generation":self.generation}
            result = retrieve_channel(query,"passages",self.filters,self.statuses,limit=limit,
                                      request_context=context,is_current=is_current,edition_provider=self)
            self.current()
            self.verify_rows(result["rows"])
            return result
        except BudgetExhausted:
            raise
        except Changed:
            code = "provider_scope_changed"
        except (KeyError, ValueError, AttributeError, TypeError, ValidationError, weknora.Unavailable,
                DiscoveryInferenceError, httpx.HTTPError):
            code = "edition_provider_unavailable"
        # The isolated route must not silently measure Meilisearch or broaden a selection.
        return dict(rows=[],version="",coverage={"partial":True},canceled=False,warnings=[
            dict(code=code,channel="passages",message="无法完成所选版本的检索和原文核验，请重新检索。")])
