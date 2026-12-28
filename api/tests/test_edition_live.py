from copy import deepcopy
from hashlib import sha256
from uuid import UUID,uuid5

import pytest

from catalog.services.retrieval.edition_live import EditionScope,rowkey

KB="de5ff865-4c8b-4806-809f-097bc4c82d31"


def book(name="edition"):
    entries=[]
    src=dict(Edition=name,Document="document-"+name,Access="public",Count=4,FileHash="file")
    for i in range(4):
        fragments=["　引语","保留条件。 "] if i==0 else [f"前后文{i}"]
        segments=[dict(Page=1+i+j,Start=0,End=len(f),Checksum=sha256(f.encode()).hexdigest())
                  for j,f in enumerate(fragments)]
        entries.append(dict(Fragments=fragments,Previous=str(i-1) if i else "",Next=str(i+1) if i<3 else "",
            Position=dict(Ordinal=i,Anchor="anchor-"+str(i),Window=str(i),Segments=segments,Offset=100+i*20,
                          Checksum=sha256("\n".join(fragments).encode()).hexdigest())))
    return src,entries


def scope():
    return EditionScope(KB,{"edition":book()},["edition"],["public"])


def hit(s,i,kind=1):
    row=deepcopy(s.by_id[rowkey(s.documents[0],str(i))])
    return dict(row,match_type=kind,score=0 if kind==2 else .6,chunk_metadata=row["metadata"])


def test_context_is_distinct_and_ordered_by_parents():
    s=scope()
    p,c=s.separate([hit(s,2),hit(s,0,0),hit(s,3,2),hit(s,1,2)],2)
    assert [row["chunk_index"] for row in p]==[2,0]
    assert [(row["chunk_index"],len(parents)) for row,parents in c]==[(1,2),(3,1)]
    assert len(p[1]["source_locators"])==2
    assert p[1]["content"]=="　引语\n保留条件。 "
    assert p[1]["id"]==str(uuid5(uuid5(UUID(KB),"document-edition"),"window/0"))
    assert s.separate([hit(s,1),hit(s,0,2),hit(s,2,2)],1)[0][0]["chunk_index"]==1


@pytest.mark.parametrize("case",["repeat","detached","extra","scored_context","other_edition","parent","changed",
                                 "wrong_page","edited","moved","old","nonscore","malformed"])
def test_reject_inconsistent_response(case):
    s=scope()
    batch=[hit(s,0),hit(s,1,2)]
    if case=="repeat":
        batch.append(batch[0])
    elif case=="detached":
        batch[1]=hit(s,2,2)
    elif case=="extra":
        batch[1]=hit(s,1)
    elif case=="scored_context":
        batch[1]["score"]=.1
    elif case=="other_edition":
        batch[0]["knowledge_id"]="foreign"
    elif case=="parent":
        batch[0]["match_type"]=4
    elif case=="changed":
        batch[0]["content"]=batch[0]["content"].strip()
    elif case=="wrong_page":
        batch[0]["source_locators"][1]["page"]=1
    elif case=="edited":
        batch[1]["chunk_metadata"]["Evidence"]["Anchor"]="new"
    elif case=="moved":
        batch[0]["end_at"]+=1
    elif case=="old":
        batch[0]["chunk_metadata"]["Source"]["Document"]="old"
    elif case=="nonscore":
        batch[1]["score"]=float("nan")
    else:
        batch[1]["match_type"]=True
    with pytest.raises(ValueError):
        s.separate(batch,1)


def test_scope_prior_to_contact_and_recheck_afterwards():
    s=scope()
    calls=[]
    def request(method,path,json):
        calls.append(json)
        assert method=="POST" and path=="knowledge-bases/"+KB+"/hybrid-search"
        assert json["knowledge_ids"]==s.documents and json["disable_vector_match"]
        return dict(success=True,data=[hit(s,1)])
    with pytest.raises(ValueError):
        s.retrieve(request,"问题",lambda:{},mode="keyword")
    assert not calls
    seen=iter([s.sources,{}])
    with pytest.raises(ValueError):
        s.retrieve(request,"问题",lambda:next(seen),mode="keyword")
    assert len(calls)==1
    assert len(s.retrieve(request,"问题",lambda:s.sources,mode="keyword")[0])==1


@pytest.mark.parametrize("fault",["private","wrong","missing","gap","mutation","empty","extra"])
def test_unapproved_edition(fault):
    src,entries=book()
    books={"edition":(src,entries)}
    if fault=="private":
        src["Access"]="login"
    elif fault=="wrong":
        src["Edition"]="other"
    elif fault=="missing":
        entries.pop()
    elif fault=="gap":
        entries[2]["Previous"]="0"
    elif fault=="mutation":
        entries[0]["Fragments"][1]="坏"
    elif fault=="empty":
        entries[2]["Position"]["Segments"]=[]
    else:
        books["other"]=book("other")
    with pytest.raises(ValueError):
        EditionScope(KB,books,["edition"],["public"])


def test_two_editions_same_local_window_keeps_distinct_ids():
    names=["edition","other"]
    s=EditionScope(KB,{k:book(k) for k in names},names,["public"])
    assert len(s.by_id)==8 and len(set(s.documents))==2
    assert rowkey(s.documents[0],"0")!=rowkey(s.documents[1],"0")
