"""Local evidence, mention and argument projections. No implicit publication."""
from collections import defaultdict, deque
import re
from .academic_reading import ensure, digest

VERSION = "d2-mentions-1"


def vocabulary(works):
    from catalog.models import QueryLexiconEntry, QueryLexiconState
    from catalog.services.query_lexicon.sync import _validate_state

    state=QueryLexiconState.objects.select_related("active_generation").get(key="default")
    _validate_state(state)
    entries=QueryLexiconEntry.objects.filter(generation=state.active_generation,public_active=True,
             displayable=True,trust_level__in=("authoritative","verified")).order_by("pk")
    names=[]
    for row in entries:
        if row.entity_type=="work" and str(row.entity_id) not in works:
            continue
        if len("".join(row.term.split()))<2:
            continue
        names.append(dict(key=str(row.pk),term=row.term,kind=row.entity_type,target=str(row.entity_id),
                          role=row.term_type,trust=row.trust_level,language=row.language))
    ensure(QueryLexiconState.objects.filter(key="default",revision=state.revision,
                                            active_generation=state.active_generation).exists(),"lexicon_changed")
    return dict(generation=str(state.active_generation_id),revision=state.revision,entries=names)


class MentionIndex:
    """One scan per page for all verified forms. Preserve overlaps and ambiguous identities."""
    def __init__(self, vocab):
        self.fingerprint=digest([VERSION,vocab])
        self.entries={r["key"]:r for r in vocab["entries"]}
        ensure(len(self.entries)==len(vocab["entries"]), "duplicate_entry")
        self.trie={}
        for row in self.entries.values():
            node=self.trie
            for c in "".join(row["term"].split()):
                node=node.setdefault(c,{})
            node.setdefault(None,[]).append(row["key"])

    def scan(self, book, guard):
        hits=defaultdict(list)
        for p in book.pages:
            if p.number%32==1:
                guard()
            coords=[i for i,c in enumerate(p.text) if not c.isspace()]
            compact="".join(p.text.split())
            for start,c in enumerate(compact):
                node=self.trie.get(c)
                if not node:
                    continue
                j=start+1
                while node:
                    for key in node.get(None,()):
                        a,b=coords[start],coords[j-1]+1
                        # Word boundaries are checked in original text, before whitespace removal.
                        if (a and p.text[a].isascii() and p.text[a].isalnum()
                              and p.text[a-1].isascii() and p.text[a-1].isalnum()) or (
                              b<len(p.text) and p.text[b-1].isascii() and p.text[b-1].isalnum()
                              and p.text[b].isascii() and p.text[b].isalnum()):
                            continue
                        term=self.entries[key]["term"]
                        if re.search("[a-zA-Z]",term) and " ".join(p.text[a:b].split())!=" ".join(term.split()):
                            continue
                        hits[key].append([p.number,a,b])
                    if j==len(compact):
                        break
                    node=node.get(compact[j])
                    j+=1
        return dict(snapshot=book.snapshot,lexicon=self.fingerprint,
                    edition=book.source["edition"],hits=dict(hits))

    def resolved(self, book, data, guard):
        ensure((data["snapshot"],data["lexicon"],data["edition"])==
               (book.snapshot,self.fingerprint,book.source["edition"]),"expired_postings")
        for key,positions in data["hits"].items():
            entry=self.entries[key]
            previous=None
            for i,position in enumerate(positions):
                if i%512==0:
                    guard()
                ensure(previous is None or previous<position,"unordered_postings")
                previous=position
                ref=book.evidence([position])
                exact,=book.verify(ref)
                ensure("".join(exact.split())=="".join(entry["term"].split()),"term_mismatch")
                yield entry,ref


RELATIONS = {"defines","distinguishes","premise","supports","opposes","qualifies","explains","illustrates",
             "responds_to","cites","reports","criticizes","revises","compares","parallel",
             "inherits","influences","mentions"}


def relation(subject, predicate, target, evidence, reason, *, provenance, time=None):
    """A relation is a separately reviewable proposition. No transitive closure of meaning."""
    ensure(subject and target and subject!=target and predicate in RELATIONS, "bad_endpoints")
    ensure(evidence and len(set(evidence))==len(evidence) and reason.strip() and provenance,
           "missing_relation_evidence")
    ensure(not (predicate in {"inherits","influences"} and
                not (provenance.get("reception_source") in evidence and time)), "missing_reception")
    data=dict(kind="relation",subject=subject,predicate=predicate,target=target,refs=evidence,
              parents=[subject,target],reason=reason,provenance=provenance,time=time)
    return dict(data,id=digest(data),state="machine_candidate")


class ResearchLinks:
    """Build only from the caller's already revalidated proof set. Private links never count publicly."""
    def __init__(self, records, verified_ids, *, withdrawn=(), owner=None):
        invalid=set(withdrawn)
        proofs=set(verified_ids)-invalid
        waiting,by_id,children={}, {}, defaultdict(set)
        for row in records:
            key=row["id"]
            ensure(key not in by_id,"duplicate_node")
            by_id[key]=row
            if key in invalid or row["state"] not in {"machine_candidate","machine_draft","reviewed"}:
                continue
            if row.get("owner") is not None and row["owner"]!=owner:
                continue
            if not row["refs"] or not set(row["refs"])<=proofs:
                continue
            parents=set(row.get("parents",[]))
            waiting[key]=parents
            for parent in parents:
                children[parent].add(key)
        ready=deque(k for k,parents in waiting.items() if not parents)
        visible=set()
        while ready:
            key=ready.popleft()
            visible.add(key)
            for child in children[key]:
                waiting[child].remove(key)
                if not waiting[child]:
                    ready.append(child)
        # Missing parents, self-references and cycles fail closed. Do not expose hidden counts.
        self.nodes={k:row for k,row in by_id.items() if k in visible}
        self.incoming=defaultdict(list)
        for k,row in self.nodes.items():
            for source in dict.fromkeys([*row["refs"],*row.get("parents",[])]):
                self.incoming[source].append(k)

    def backlinks(self, key):
        return [self.nodes[k] for k in self.incoming.get(key,())]

    def affected(self, sources):
        seen=set(sources)
        queue=deque(seen)
        while queue:
            for child in self.incoming.get(queue.popleft(),()):
                if child not in seen:
                    seen.add(child)
                    queue.append(child)
        return seen & self.nodes.keys()

    def collection(self, **filters):
        ensure(set(filters)<={"kind","state","term","group","voice","predicate","edition","target"},
               "invalid_filter")
        return [row for row in self.nodes.values() if all(row.get(k)==v for k,v in filters.items())]
