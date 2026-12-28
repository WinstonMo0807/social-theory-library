"""Small public-edition evidence compiler for an isolated comparison.

Extractive records point to an exact sentence, not an inferred author's claim.
A topic link means lexical co-occurrence only. No automatic publication, stored
reader queries or second model. The serving path does not import this module.
"""
from collections import Counter, defaultdict
from hashlib import sha256
from math import log
import json
import re
from unicodedata import normalize

from .weknora import require

# A match is an editing cue, not a semantic label. Several may apply.
CUES = {
    "reported":r"指出|曾说|据说|主张|声称|写道|认为|说过|所谓|[“「《]",
    "objection":r"反对|批评|反驳|反之|相反|然而|不过|但是|不能|不应|不等于",
    "boundary":r"只有|如果|除非|仅仅|限于|至少|条件|范围|未必|之下|无论|并非",
    "comparison":r"相比|比较|区别|相同|不同|差别|相似|对照|差异",
    "definition":r"定义|称为|意指|叫做|是指|特征|概念|指的是",
    "example":r"例如|举例|比如|试想|事例|证据|资料|统计|数字|调查|观察",
    "sequence":r"以前|后来|当初|直到|年代|时期|早期|世纪|演变|历史|[0-9]{4}年",
    "explanation":r"解释|原因|结果|导致|引起|造成|产生|由于|取决于",
}
BOUNDARY = re.compile(r"[^。！？；\n]{14,144}[。！？；]")
TOKEN = re.compile(r"[a-z]{2,}|[\u3400-\u9fff]+")


def identity(value):
    return sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()


def terms(text):
    words = set()
    for token in TOKEN.findall(normalize("NFKC", text).casefold()):
        if token.isascii():
            words.add(token)
        else:
            words.update(token[i:i+2] for i in range(len(token)-1))
    return words


def checksums(sources):
    require(sources and len({(s.generation,s.scope,s.edition,s.revision,s.revision_checksum)
                             for s,_ in sources.values()}) == 1)
    for key,(s,text) in sources.items():
        require(s.access == "public" and s.document == key and s.anchor and s.anchor_hash
                and sha256(text.encode()).hexdigest() == s.text_hash)
    return identity(sorted((k,s.generation,s.edition,s.revision,s.anchor,s.anchor_hash,
                            s.text_hash,s.segments) for k,(s,_) in sources.items()))


def cue_labels(text):
    return sorted(k for k,pattern in CUES.items() if re.search(pattern,text))


def compile_edition(sources, nouns, check):
    """One review selection per physical page. Never remove unselected passages from recall."""
    stamp = checksums(sources)
    options, counts = {}, Counter()
    for number,(key,(source,text)) in enumerate(sorted(sources.items())):
        if number % 40 == 0:
            check()
        at = 0
        for part in source.segments:
            size = part["end"] - part["start"]
            body = text[at:at+size]
            require(size > 0 and len(body)==size)
            at += size + 1
            for hit in BOUNDARY.finditer(body):
                # Without a leading boundary within the source, this can be a cut sentence.
                if not hit.start() or body[hit.start()-1] not in "。！？；\n":
                    continue
                sentence = hit.group()
                labels = cue_labels(sentence)
                if not labels:
                    continue
                page = part["page_number"]
                start, end = part["start"]+hit.start(), part["start"]+hit.end()
                addr = identity([source.edition,source.revision,page,start,end,sentence])
                if addr in options:
                    options[addr]["documents"].append(key)
                    continue
                words = sorted(terms(sentence) & nouns)
                counts.update(words)
                options[addr] = dict(page=page,start=start,end=end,documents=[key],node=part["node_id"],
                    revision=source.revision, exact=sentence, cues=labels, words=words, address=addr,
                    attribution="unresolved",stance="unresolved",origin="machine_excerpt",status="pending")
        require(at == len(text)+1)
    pages = defaultdict(list)
    for item in options.values():
        pages[item["page"]].append(item)
    # Deterministic and query independent. Prefer rich cues and terms that recur at other locations.
    def priority(item):
        recurring = sum(1 for w in item["words"] if counts[w] > 1)
        return (-len(item["cues"]),-recurring,abs(len(item["exact"])-70),item["address"])
    cards = [min(pages[n],key=priority) for n in sorted(pages)]
    groups = defaultdict(list)
    for i,card in enumerate(cards):
        for word in card["words"]:
            groups[word].append(i)
    # Co-occurrence links cannot establish speaker identity, influence or support.
    groups = {w:members for w,members in groups.items() if 2 <= len(members) <= 12}
    topics = []
    for word,members in sorted(groups.items()):
        nodes = {cards[i]["node"] for i in members}
        if len(nodes)<2:
            continue
        ordered = sorted(members,key=lambda i:(cards[i]["page"],cards[i]["start"]))
        topics.append(dict(term=word, entries=ordered, relation="parallel_use", status="pending",
                           origin="machine_concordance",nodes=len(nodes)))
    return dict(scope=stamp, cards=cards, topics=topics, eligible_sentences=len(options),
                covered_pages=len(pages), protocol="extractive-v1")


def inputs(compilation):
    """Texts for ephemeral passage encoding. Do not persist the vectors or send to a hosted model."""
    cards = compilation["cards"]
    texts = [row["exact"] for row in cards]
    for topic in compilation["topics"]:
        lines = []
        for i in topic["entries"][:4]:
            text = cards[i]["exact"]
            pos = text.find(topic["term"])
            if pos >= 0:
                lines.append(text[max(0,pos-15):pos+17])
        texts.append(topic["term"]+"\n"+"\n".join(lines))
    return texts


def by_similarity(query_vector, vectors):
    require(query_vector and all(len(v)==len(query_vector) for v in vectors))
    scores = [sum(x*y for x,y in zip(query_vector,v,strict=True)) for v in vectors]
    return sorted(range(len(scores)),key=lambda i:(-scores[i],i))


def verified_documents(aliases, sources):
    """Only accepts the result of experience.verified_terms, before any semantic inference."""
    hits = Counter()
    for term in sorted(aliases):
        found = [k for k,(_,text) in sources.items()
                 if normalize("NFKC", term).casefold() in normalize("NFKC", text).casefold()]
        for k in found:
            hits[k] += log((len(sources)+1)/len(found))
    return [k for k in sorted(hits,key=lambda k:(-hits[k],k)) if hits[k] > 0][:8]


def unique(first, second, cap=8):
    return list(dict.fromkeys([*first,*second]))[:cap]


def shadow_leads(compilation, query_vector, vectors, verified, approved):
    """Unreviewed trial only. Return source IDs, never machine text, as possible rerank seats."""
    cards = compilation["cards"]
    topics = compilation["topics"]
    require(len(vectors)==len(cards)+len(topics))
    order = by_similarity(query_vector,vectors[:len(cards)])
    position = {i:n for n,i in enumerate(order)}
    best = [cards[i]["documents"][0] for i in order]
    pointers, paths = [], {}
    for j in by_similarity(query_vector,vectors[len(cards):]):
        group = topics[j]
        for i in sorted(group["entries"],key=position.get)[:2]:
            key = cards[i]["documents"][0]
            if key in paths:
                continue
            pointers.append(key)
            paths[key] = dict(topic=j, address=cards[i]["address"],relation="parallel_use")
        if len(pointers)>=8:
            break
    c = unique(verified,best)
    direct = unique(verified,approved)
    d = unique(unique(direct, best, cap=max(len(direct),4)),pointers)
    d = unique(d,best)
    return c,d,{k:v for k,v in paths.items() if k in d and k not in direct}

