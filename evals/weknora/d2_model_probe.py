"""Recheck the two model routes of the original public edition trial, in isolation.

This is an API session, not a Vue test. No refresh, redirects, saved tokens or writes.
"""
from collections import Counter
import json
from uuid import UUID


def require(ok):
    if not ok:
        raise ValueError("pilot mismatch")


class Pilot:
    def __init__(self,config,bindings,guard):
        import httpx
        self.guard=guard
        self.kb=config["kb"]
        self.rerank=config["rerank"]
        self.ids={b["knowledge"] for b in bindings.values()}
        require(str(UUID(self.kb))==self.kb and len(self.ids)==len(bindings)==628)
        self.path="knowledge-bases/"+self.kb
        self.session=httpx.Client(base_url="http://127.0.0.1:59445/api/v1/",
            follow_redirects=False,trust_env=False,timeout=40)

    def login(self,source,config):
        self.guard()
        require(not source.is_symlink() and source.is_file() and not source.stat().st_mode & 0o077)
        admin=json.loads(source.read_bytes())
        require(admin["username"]=="stl-test-admin" and admin["email"]=="stl-test-admin@localhost.test")
        r=self.session.post("auth/login",json={"email":admin["email"],"password":admin["password"]})
        require(r.status_code==200)
        body=r.json()
        require(body["success"] is True and body["user"]["username"]==admin["username"] and body["token"])
        self.session.headers["Authorization"]="Bearer "+body["token"]
        info=self.request("GET",self.path)["data"]
        require(info["id"]==self.kb and info["embedding_model_id"]==config["embedding"]
                and info["type"]=="document" and not info.get("summary_model_id")
                and info["indexing_strategy"]==dict(graph_enabled=False,wiki_enabled=False,
                                                   keyword_enabled=True,vector_enabled=True))
        require(self.request("GET",self.path+"/shares")["data"]["total"]==0)
        models={m["id"]:m for m in self.request("GET","models")["data"]}
        for k,name,kind in (("embedding","stl-e5","Embedding"),("rerank","stl-rerank","Rerank")):
            m=models[config[k]]
            require(m["name"]==name and m["type"]==kind and m["status"]=="active"
                    and m["parameters"]["base_url"]=="http://127.0.0.1:59447/v1")

    def request(self,method,path,params=None,json=None):
        self.guard()
        if method=="GET":
            require(path in ("models",self.path,self.path+"/shares",self.path+"/knowledge")
                    and json is None)
        else:
            require(method=="POST" and params is None and json["match_count"]==20
                    and len(json["knowledge_ids"])==628 and set(json["knowledge_ids"])==self.ids)
            if path=="knowledge-search":
                require(set(json)=={"query","match_count","knowledge_ids","keyword_threshold",
                                    "vector_threshold","rerank"} and json["rerank"]=={"enabled":False})
            else:
                require(path==self.path+"/hybrid-search" and
                        set(json)=={"query_text","match_count","knowledge_ids","query_embedding","rerank"}
                        and json["rerank"]==dict(model_id=self.rerank,enabled=True,top_k=10,threshold=-100))
        r=self.session.request(method,path,params=params,json=json)
        self.guard()
        require(r.status_code==200)
        body=r.json()
        require(body.get("success") is True and "data" in body)
        return body

    def close(self):
        self.session.headers.clear()
        self.session.close()


def usage(path,offset):
    tally=Counter()
    with path.open("rb") as f:
        f.seek(offset)
        for line in f:
            row=json.loads(line)
            require(row["ok"] and row["operation"] in ("embeddings","rerank"))
            op=row["operation"]
            tally[op]+=1
            if row["tokens"] is None:
                tally[op+"_unknown_tokens"]+=1
            else:
                tally[op+"_tokens"]+=row["tokens"]
    return dict(tally)
