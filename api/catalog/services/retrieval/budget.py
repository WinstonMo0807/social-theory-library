"""Request-wide counters; reserve before dispatch, persist before external work."""
import hashlib
import json
import time
import unicodedata


class BudgetExhausted(ValueError):
    pass


def query_key(value):
    return ' '.join(unicodedata.normalize('NFKC',value).casefold().split())


def evidence_key(row):
    locator=row.get('locator') or {}
    revision=str(locator.get('document_revision_id') or row.get('document_revision_id') or '')
    segments=locator.get('segments') or []
    parts=[]
    for part in segments:
        page=part.get('pdf_page') or part.get('page_number')
        start,end=part.get('start'),part.get('end')
        content_hash=part.get('content_hash')
        if (type(page) is not int or page<1 or type(start) is not int or type(end) is not int
                or not 0<=start<end or not isinstance(content_hash,str) or len(content_hash)!=64):
            parts=[]; break
        parts.append((page,start,end,content_hash))
    # Legacy evidence is never coalesced by normalized text, uncertain offsets,
    # or a shared work/asset. Keep the canonical projection identity intact.
    identity=('exact',revision,parts) if revision and parts else ('legacy',str(row.get('id','')),str(row.get('source_revision','')))
    return hashlib.sha256(json.dumps(identity,separators=(',',':')).encode()).hexdigest()


class RequestBudget:
    def __init__(self,context,*,complex_query=False,clock=time.time):
        self.context,self.clock=context,clock
        self.state=context.setdefault('request_budget',{'version':1,'complex':bool(complex_query),
            'deadline':clock()+120,'evidence':[],'auxiliary':[],'rerank_windows':0,
            'generation_calls':[],'queries':[],'round':0})
        self.persist=context.get('persist_budget',lambda state:None)

    def check(self):
        if self.clock()>=self.state['deadline'] or (self.context.get('is_current') and not self.context['is_current']()):
            raise BudgetExhausted('request_expired')

    def save(self):
        self.persist(json.loads(json.dumps(self.state)))

    def admit(self,rows,*,auxiliary=False,new_limit=120):
        self.check()
        seen=set(self.state['evidence']); aux=set(self.state['auxiliary'])
        output=[]; added=0
        for row in rows:
            key=evidence_key(row)
            if key not in seen:
                if len(seen)>=120 or added>=new_limit or (auxiliary and len(aux)>=20):
                    continue
                seen.add(key);self.state['evidence'].append(key);added+=1
                if auxiliary:
                    aux.add(key);self.state['auxiliary'].append(key)
            output.append(row)
        self.save()
        return output

    def passages(self, primary, leads, limit, rerank_limit):
        """Charge once, after validation. Repeated evidence never reserves capacity."""
        self.check()
        from .ranking import unique
        primary = unique(primary)
        leads = unique(leads)
        known = set(self.state['evidence'])
        room = max(0, min(limit, 120 - len(known)))
        available = max(0, 20 - len(self.state['auxiliary']))
        first = {evidence_key(row) for row in primary[:room]}
        # Keep the primary prefix even for tiny custom budgets. Leads already
        # inside the candidate pool keep their original position until seats().
        floor = min(room, len(primary), max(0, rerank_limit - 8))
        new = [evidence_key(row) for row in leads
               if evidence_key(row) not in known | first][:min(available, room - floor)]
        wanted = set(new)
        chosen = []
        for row in primary:
            key = evidence_key(row)
            if key not in known and key not in wanted:
                if len(wanted) >= room:
                    continue
                wanted.add(key)
            chosen.append(row)
        admitted = [row for row in leads if evidence_key(row) in known | wanted]
        self.state['evidence'].extend(dict.fromkeys(
            evidence_key(row) for row in [*chosen, *admitted] if evidence_key(row) not in known))
        self.state['auxiliary'].extend(new)
        self.save()
        return chosen, admitted

    def reserve_windows(self,maximum):
        self.check()
        cap=48 if self.state['complex'] else 32
        amount=max(0,min(maximum,cap-self.state['rerank_windows']))
        self.state['rerank_windows']+=amount
        self.save()
        return amount

    def settle_windows(self,reserved,executed):
        if type(executed) is not int or not 0<=executed<=reserved:
            raise ValueError('invalid executed window receipt')
        # Release only an acknowledged never-dispatched remainder. On timeout,
        # crash or uncertain delivery the full reservation remains consumed.
        self.state['rerank_windows']-=reserved-executed
        self.save()

    def generation(self,stage):
        self.check()
        if stage not in {'gap_plan','answer','support_check'} or stage in self.state['generation_calls'] or len(self.state['generation_calls'])>=3:
            raise BudgetExhausted('generation_budget')
        self.state['generation_calls'].append(stage)
        self.save()

    def followups(self,queries):
        self.check()
        result=[]; seen=set(self.state['queries'])
        for query in queries:
            key=query_key(query)
            if key and key not in seen and len(seen)<2:
                seen.add(key);result.append(query[:1000]);self.state['queries'].append(key)
        self.save()
        return result
