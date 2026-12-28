"""A spelling is not a citation, a nearby page number is not a link target."""
import json
from types import SimpleNamespace

import pytest

from catalog.services.academic_links import MentionIndex
from catalog.services.research import work_mentions as wm
from tests.test_academic_reading import volume, guard


def example():
    book=volume("说法见《群体行动》，第 21—28 页。“另一个人的转述不能代言作者。”", "群体行动。行动与群体。旧书。")
    words=[("a","群体行动","target","canonical"), ("b","行动与群体","target","alias"),
           ("c","旧书","w","canonical"),("d","某书","s","search_variant")]
    index=MentionIndex(dict(entries=[dict(key=k,term=t,kind="work",target=w,role=r,trust="verified")
                                    for k,t,w,r in words]))
    part=wm.ctx.compile_guide(book,index,index.scan(book,guard),guard)
    targets=wm.vocabulary(index)
    positions=wm.positions(book,part,index,targets,guard)
    books={"e":dict(work="w"),"t1":dict(work="target"),"t2":dict(work="target"),"s":dict(work="s")}
    guide=dict(books=books,lexicon=index.fingerprint)
    raw={ed:positions if ed=="e" else [] for ed in books}
    return book,index,books,wm.table("guide",guide,index,raw,guard)


def test_works_and_editions_do_not_manufacture_citations():
    book,index,allowed,table=example()
    def find(mode="work_mentions",q="",expand=False,visible=allowed):
        return list(wm.select(table,"guide",index,visible,mode,q,expand,guard))
    assert table["publication"] is False
    assert table["classification"]=="navigation_only"
    assert table["counts"]==dict(brackets=1,pages=1,quotes=1,total=3,targets=1)
    assert "群体行动" not in json.dumps(table,ensure_ascii=False)
    assert len(find())==3 and len(find(q="《群体行动》"))==2 and len(find(q="行动与群体",expand=True))==3
    assert not find(q="群体") and not find(q="《 》") and not find(q="某书")
    assert all(len(find(m))==1 for m in wm.MODES[1:])
    for editions,n in ((("e","t1"),3),(("e","t2"),3),(("t1","t2"),0),(("e","s"),0),(("e",),0)):
        assert len(find(visible={k:allowed[k] for k in editions}))==n
    result=find("work_pages")[0]
    _,n,pid,checksum,row,signal=result
    page=SimpleNamespace(pk=pid,text=book.pages[n-1].text,content_hash=checksum,document_revision_id="rev")
    a,b,label=wm.bind(page,book.source,signal,index,row[:2])
    assert "第 21—28 页" in label and "另一个人" in page.text[a:b] and n==1
    assert not {"citation","influence","target_revision","page_url"} & signal.keys()


@pytest.mark.parametrize("bad",["letters","source","revision","offset","title","page","identity","marks"])
def test_changed_mention_rejected(bad):
    book,index,allowed,data=example()
    _,_,pid,checksum,row,signal=next(wm.select(data,"guide",index,allowed,"work_mentions","",False,guard))
    page=SimpleNamespace(pk=pid,text=book.pages[0].text,content_hash=checksum,document_revision_id="rev")
    if bad=="letters":
        page.text+="。"
    elif bad=="revision":
        page.document_revision_id="old"
    elif bad=="source":
        signal["target"]="w"
    elif bad=="offset":
        signal["left"]+=1
    elif bad=="title":
        index.entries["a"]["term"]="另一个标题"
    elif bad=="page":
        page.pk="another"
    elif bad=="identity":
        signal["id"]="another"
    elif bad=="marks":
        signal["marks"].pop("pages")
    with pytest.raises(ValueError):
        wm.bind(page,book.source,signal,index,row[:2])


@pytest.mark.parametrize("bad",["version","manifest","code","lexicon","classification","publication"])
def test_no_other_vocabulary_or_guide(bad):
    _,index,allowed,data=example()
    data[bad]="changed"
    with pytest.raises(ValueError):
        list(wm.select(data,"guide",index,allowed,"work_mentions","",False,guard))


def test_same_spelling_for_distinct_objects_and_query_variants_are_excluded():
    _,index,_,_=example()
    index.entries["other"]=dict(index.entries["a"],key="other",target="other")
    assert wm.vocabulary(index)=={"b":"target","c":"w"}


def test_nearby_signals_not_inferred_from_title_words_or_distant_paragraph():
    assert wm.hints("《群体行动史》",1,5)=={}
    assert wm.hints("〈 群体行动 〉",2,6)=={"brackets":[0,8]}
    assert wm.hints("「群体行动」第十章",1,5)=={}
    assert wm.hints("群体行动\n\n第32页",0,4)=={}
    assert wm.hints("群体行动"+"人"*200+"第32页",0,4)=={}
    assert wm.hints("Social Action, pp. 23–31",0,13)=={"pages":[15,24]}
    assert wm.hints("见「以下另有一个思想」和《群体行动》",13,17)["quotes"]==[1,11]
