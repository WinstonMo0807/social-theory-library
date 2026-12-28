"""Source positions in a scholar's dossier. A mention and a reporting construction are distinct."""
from collections import defaultdict

from ..academic_links import ResearchLinks
from ..academic_reading import digest, ensure
from . import scholarly_context as ctx


VERSION="person-occurrences-1"
IDENTITY=("work","edition","asset","rev","revision","scope","access")


def compile_volume(book, guide, wiki, speech, entries, check):
    ed=book.source["edition"]
    ensure(guide["protocol"]==ctx.PROTOCOL and guide["classification"]=="navigation_only"
           and guide["snapshot"]==wiki["snapshot"] and wiki["status"]=="unlinked_mentions"
           and ed==wiki["edition"]==speech["edition"]
           and book.source["revision"]==wiki["revision"]==speech["revision"]
           and speech["approved"] is False and all(guide["source"][k]==v for k,v in book.source.items()),
           "wrong_index_inputs")
    people={key for key,v in entries.items() if v["kind"]=="person"}
    locations={}
    for article in wiki["entries"]:
        if article["kind"]=="person":
            for item in article["locations"]:
                ensure(item["id"] not in locations,"duplicate_mention")
                locations[item["id"]]=(article["target"],item["proof"])
    by_mention=defaultdict(list)
    for frame in speech["nodes"]:
        if frame["kind"]=="speech_location":
            for mid in frame["mentions"]:
                by_mention[mid].append(frame)
    positions=[]
    for n,uid,checksum,row in ctx.browse(guide["pages"],"term",people,check):
        page=book.pages[n-1]
        ensure((page.key,page.checksum)==(uid,checksum),"wrong_page")
        a,b=ctx.verify_row(page.text,row,entries)
        sentence=book.evidence([(n,a,b)])["id"]
        for key,x,y in row[3]:
            if key not in people:
                continue
            term=entries[key]
            name=book.evidence([(n,x,y)])["id"]
            mid=digest(["mention",name,key])
            ensure(locations.pop(mid,None)==(term["target"],name),"unverified_mention")
            frames=by_mention.pop(mid,[])
            readings=[]
            for f in frames:
                ensure(f["range"]==row[:2] and f["page"]==n and
                       f["spans"]["speaker"]==[x,y,name] and f["state"]=="machine_candidate",
                       "wrong_speaker")
                for left,right,ref in f["spans"].values():
                    ensure(a<=left<right<=row[1] and book.evidence([(n,left,right)])["id"]==ref
                           and ref in f["refs"],"changed_speech")
                ensure(f["refs"][0]==book.evidence([(n,a,row[1])])["id"],"wrong_proposition")
                readings.append(dict(id=f["id"],refs=f["refs"],flags=f["flags"],spans=f["spans"]))
            category=("mention" if not readings else "ambiguous" if len(readings)>1 or readings[0]["flags"]
                      else "report")
            position=dict(edition=ed,page=n,uid=uid,checksum=checksum,start=a,end=b,cut=row[1],
                          left=x,right=y,term=key,identity=term["target"],mention=mid,name=name,
                          proof=sentence,frames=readings,category=category)
            positions.append(dict(position,id=digest([VERSION,mid,sentence,readings])))
    ensure(not locations and not by_mention,"unreconciled_locations")
    return dict(version=VERSION,source=book.source,lexicon=guide["lexicon"],positions=positions,
                approved=False)


def dependencies(position):
    return {position["id"],position["proof"],position["name"],position["mention"],
            *(k for frame in position["frames"] for k in (frame["id"],*frame["refs"]))}


def collect(volumes,allowed,lexicon,*,withdrawn=(),term_keys=None):
    """Limit the collection before forming links or counts. No graph traversal through a hidden work."""
    removed=set(withdrawn)
    for vol in volumes:
        source=vol["source"]
        ed=source["edition"]
        if ed not in allowed:
            continue
        ensure(vol["version"]==VERSION and vol["lexicon"]==lexicon and vol["approved"] is False and
               all(k in source and k in allowed[ed] and source[k]==allowed[ed][k] for k in IDENTITY),
               "stale_index")
        for pos in vol["positions"]:
            ensure(pos["edition"]==ed,"foreign_position")
            if term_keys is not None and pos["term"] not in term_keys:
                continue
            if not removed.isdisjoint(dependencies(pos)):
                continue
            yield pos


def validate_graph(positions):
    """Check local backlinks, not a claim of endorsement or influence."""
    records={}
    proofs=set()
    for pos in positions:
        refs=[pos["proof"],pos["name"]]
        proofs.update(refs)
        parents=[pos["mention"]]
        records[pos["mention"]]=dict(id=pos["mention"],kind="mention",parents=[],
                                      refs=[pos["name"]],state="machine_candidate")
        for frame in pos["frames"]:
            proofs.update(frame["refs"])
            parents.append(frame["id"])
            records[frame["id"]]=dict(id=frame["id"],kind="speech_location",parents=[],
                                       refs=frame["refs"],state="machine_candidate")
        records[pos["id"]]=dict(id=pos["id"],kind="person_passage",refs=refs,parents=parents,
                                state="machine_draft")
    graph=ResearchLinks(records.values(),proofs)
    ensure(len(graph.nodes)==len(records),"orphan_position")
    if positions:
        removed={positions[0]["name"]}
        after=ResearchLinks(records.values(),proofs,withdrawn=removed)
        ensure(graph.nodes.keys()-after.nodes.keys()==graph.affected(removed),"stale_backlink")
        ensure({p["id"] for p in positions if removed.isdisjoint(dependencies(p))}
               =={p["id"] for p in after.collection(kind="person_passage")},"unexpected_neighbors")
    return len(records)
