"""Read-only extension for the next knowledge index. All visibility checks remain local."""
from dataclasses import dataclass
from itertools import islice
from typing import Protocol

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.utils.module_loading import import_string


@dataclass(frozen=True)
class Subject:
    kind: str
    id: str
    edition_id: str = ""


@dataclass(frozen=True)
class PublishedFact:
    subject: Subject
    source_id: str
    revision: str
    label: str
    text: str
    published: bool = False
    share_with_model: bool = False


class PublicIndex(Protocol):
    def __call__(self, *, actor, subject: Subject, purpose: str, limit: int) -> list[PublishedFact]:
        """Recheck the actor and edition, return only public, revision-bound, shareable summaries."""
        ...


def supplemental(card, actor, purpose, safe):
    # Optional server configuration only. No URL, adapter name or raw index query from the client.
    provider=getattr(settings,"STL_INTELLIGENT_PUBLIC_INDEX",None)
    if not provider:
        return []
    subject=Subject(card["kind"],str(card["id"]),str(card.get("edition_id") or ""))
    try:
        read=import_string(provider) if isinstance(provider,str) else provider
        facts=read(actor=actor,subject=subject,purpose=purpose,limit=4)
        result=[]
        for fact in islice(facts,4):
            if (not isinstance(fact,PublishedFact) or fact.subject!=subject or fact.published is not True
                    or fact.share_with_model is not True or not all(isinstance(v,str) and v.strip()
                    for v in [fact.source_id,fact.revision,fact.label,fact.text])
                    or len(fact.source_id)>128 or len(fact.revision)>128 or len(fact.label)>28
                    or len(fact.text)>220 or not safe(fact.label) or not safe(fact.text)):
                continue
            result.append(fact)
        return result
    except (DatabaseError,PermissionDenied,ImportError,AttributeError,LookupError,TypeError,ValueError,TimeoutError,OSError,PermissionError):
        # A version that was available for preview then disappears changes the request fingerprint.
        return []
