from copy import deepcopy

import pytest

from catalog.services.academic_reading import digest
from catalog.services.research import context_review as cr
from .test_context_retry import failed, retry
from .test_continuous_reading import answer


def case():
    b,rows,record,first,archive = failed()
    req,_ = retry.prepare(b,rows,record,first,archive.get)
    failure = retry.failure(req[0])
    archive[digest(failure)] = failure
    second = dict(retry.identity(first,req),state="incomplete",failure=digest(failure))
    def fetch(k,stamp=None):
        data = archive[k]
        assert digest(data)==(stamp or k)
        return data
    entry, = record["entries"]
    return (b,rows,record,entry,first,second,fetch),archive


def test_only_recheck_existing_statement_with_both_neighbours_and_without_old_labels():
    args,archive = case()
    b,rows,record,entry,first,second,fetch = args
    before = deepcopy(record)
    req,codes,parts = cr.prepare(*args)
    prior,_,_ = cr.review.prepare(b,record,entry,"m")
    assert req[0]!=prior[0]
    assert req[2]==dict(prior[2],前文="".join(b.verify(rows[1].proof)),后文="".join(b.verify(rows[3].proof)))
    assert req[2]["待查说法"]==entry["unit"]["statement"]
    assert req[4]<770 and list(parts)==["1"] and codes["D"]=="opposes"
    values = dict(分句={"1":"D"},判读="1",发言身份="1",语气="1",发言位置="无",范围位置="无")
    reply = answer(req,values)
    archive[req[0]] = reply
    check = cr.bind(*args,reply)
    assert check["approval"]=="unreviewed" and {"inconsistent","no_direct_basis"}<=set(check["flags"])
    assert all(not check[f] for f in ("publication_eligible","speaker_verified","retrieval_eligible"))
    assert check["clauses"][0]["role"]=="opposes" and check["clauses"][0]["prior"]=="supports"
    binding = dict(input=req[0],state="reviewed",response=digest(reply),check=check["id"])
    assert cr.result(*args,binding)==check
    for ref in [*check["dependencies"],check["id"]]:
        with pytest.raises(ValueError):
            cr.result(*args,binding,withdrawn=[ref])
    with pytest.raises(ValueError):
        cr.result(*args,dict(binding,check="different"))
    for invalid in (answer(prior,values),answer(req,dict(values,分句={})),answer(req,dict(values,发言位置="2"))):
        with pytest.raises(ValueError):
            cr.bind(*args,invalid)
    assert before==record


def test_exclude_pending_success_and_missing_failure_receipts():
    args,archive = case()
    req,_,_ = cr.prepare(*args)
    pending = dict(input=req[0],state="pending")
    assert cr.result(*args,pending) is None
    marker = dict(input=req[0],state="incomplete",version=cr.VERSION)
    archive[digest(marker)] = marker
    failed_check = dict(pending,state="incomplete",failure=digest(marker))
    assert cr.result(*args,failed_check) is None
    with pytest.raises(ValueError):
        cr.result(*args,failed_check,withdrawn=[digest(marker)])
    for state in ("pending","compared"):
        with pytest.raises(ValueError):
            cr.prepare(*args[:5],dict(args[5],state=state),args[6])
    with pytest.raises(ValueError):
        cr.prepare(*args[:5],dict(args[5],failure="wrong"),args[6])
    with pytest.raises(ValueError):
        cr.result(*args,dict(pending,check="unexpected"))
