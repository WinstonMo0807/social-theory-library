"""A read-only expansion in the existing research desk. No material copied to a reader cache."""
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from catalog.models import RevisionPage
from catalog.services.academic_reading import digest, ensure
from catalog.services.retrieval import wording_passages as wp, reading_extent

RECEIPT = "15f5e64448782699a9d71f7d886b0e9d6a16de49ac01ca69f01fb56a7bc9e59c"
LABELS = {"context":"所在句段", "speaker":"发言标志", "reporting":"引述动词或标记", "proposition":"待核发言范围",
          "reaction":"回应标志", "negative":"发言中的否定用词", "reply":"另一处回应线索",
          "naming":"原书命名", "term":"原写法", "extent":"按页内标点补读"}
ZONES = {"proposition":"发言中", "reply":"回应中", "context":"上下文中"}
CUES = {"condition":"限定", "objection":"反例或异议", "negation":"否定",
        "revision":"修正", "method":"方法或材料", "note":"注释"}
FLAGS = {"open_left":"句首可能缺失", "open_right":"句末可能缺失", "physical_join":"跨页，需核连贯性",
         "unknown_voice":"未确定发言者", "multiple_frames":"有多处发言标志", "unbalanced":"引号不成对",
         "nested":"有嵌套引语", "unassigned_tail":"后文归属待辨", "open_reply":"回应结尾待补",
         "ambiguous_name":"姓名有歧义"}


def label(key):
    if key in LABELS:
        return LABELS[key]
    zone, kind = key.split(".")
    return ZONES[zone]+"的"+CUES[kind]+"线索"


def display(item, row, pages):
    ensure(row["edition"] == item["edition"] and row["state"] == "machine_candidate"
           and row["retrieval_eligible"] is False and row["publication_eligible"] is False,
           "unapproved_reading")
    parts = []
    roles = dict(row["roles"])
    focus = roles["naming" if row["term"] else "proposition"]
    extra = reading_extent.extension(pages[focus[1][0][0]],item["rev"],row)
    if extra:
        roles["extent"] = extra
    for role,(uid,spans) in sorted(roles.items(),key=lambda pair:
            (list(LABELS).index(pair[0]) if pair[0] in LABELS else len(LABELS),pair[0])):
        inputs = []
        for n,a,b in spans:
            page = pages[n]
            ensure(page.page_number == n and str(page.document_revision_id) == item["rev"]
                   and page.content_hash == digest(page.text) and 0 <= a < b <= len(page.text), "page_drift")
            text = page.text[a:b]
            inputs.append((str(page.pk),a,b,digest(text)))
            parts.append(dict(id=digest([row["id"],role,n,a,b]), role=label(role), exact=text,
                              pageTarget=dict(page=n,revision=item["rev"],asset=item["asset"]),
                              start=a,end=b))
        ensure(digest([item["rev"],inputs]) == uid, "changed_proof")
    notes = [FLAGS[f] for f in row["flags"]]
    if extra:
        notes.append("补读按页内标点切分，长句分段。多出的文字可能另起段落，发言范围不随之扩大。")
    return dict(notes=notes, parts=parts)


def attach(hits, allowed, read, scope, speech, naming, check):
    index = read(RECEIPT)
    code = [sha256(Path(m.__file__).read_bytes()).hexdigest() for m in (wp,wp.speech,wp.context_names)]
    ensure(index["code"] == code and index["protocol"] == wp.context.PROTOCOL and
           index["scope"] == scope and index["state"] == "unreviewed" and
           (index["speech"],index["naming"]) == (speech,naming), "stale_wording")
    grouped = defaultdict(list)
    for h in hits:
        grouped[h["edition"]].append(h)
    for ed, group in grouped.items():
        check()
        item = allowed[ed]
        pointer = index["books"][ed]
        data = read(pointer["key"],pointer["body"])
        ensure(data["state"] == "unreviewed" and all(data["source"][k] == v for k,v in item.items()), "stale_book")
        graph = wp.network(data["rows"])
        visible = {r["origin"]:r for r in graph.collection(kind="wording_location")}
        wanted = {n for h in group for _,segments in visible[h["id"]]["roles"].values() for n,_,_ in segments}
        pages = {p.page_number:p for p in RevisionPage.objects.filter(
            document_revision_id=item["rev"],page_number__in=wanted).only(
                "page_number","text","document_revision_id","content_hash")}
        ensure(wanted == pages.keys(), "missing_page")
        for h in group:
            row = visible[h["id"]]
            ensure((not row["term"] and "wording" not in h) or row["term"] == digest(h["wording"]),
                   "different_word")
            h["reading"] = display(item,row,pages)
