"""Optional fast path for trials where neither academic source has been published.

Do not cache absences or confuse database failures with an empty collection.
Existence never confers permission. Only the regular scoped resolver may emit hits.
"""
from catalog import models as m
from .knowledge_graph import recall as scoped_recall


def available():
    # One snapshot for both existence checks. No unpublished objects or content
    # are materialized and no caller receives a global publication count.
    assertions = m.Assertion.objects.filter(status="published").order_by().values_list("status")
    pages = m.KnowledgePage.objects.filter(status="published").order_by().values_list("status")
    return assertions.union(pages, all=True).exists()


def recall(query, raw_rows, access_statuses, *, generation, scopes, filters,
           limit=20, request_context=None):
    if limit > 0 and generation and scopes != [] and not available():
        limit = 0
    return scoped_recall(query, raw_rows, access_statuses, generation=generation,
                         scopes=scopes, filters=filters, limit=limit, request_context=request_context)
