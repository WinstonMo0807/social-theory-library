"""Serial structured inference. Only the installed STL model on the local Mac."""
import json
import math
from time import monotonic

import httpx

NAME = "stl-corpus-qwen35-9b:latest"


def schema(fields):
    return {"type":"object","properties":fields,"required":list(fields),"additionalProperties":False}


def text(n):
    return {"type":"string","minLength":1,"maxLength":n}


def array(item, n, low=None):
    return {"type":"array","items":item,"minItems":n if low is None else low,"maxItems":n}


class Local:
    def __init__(self, check, observe):
        self.check, self.observe = check, observe
        self.http = httpx.Client(base_url="http://127.0.0.1:11434", trust_env=False,
                                 follow_redirects=False, timeout=httpx.Timeout(90,connect=3))
        self.check()
        entries = self.http.get("/api/tags").raise_for_status().json()["models"]
        matches = [x for x in entries if x["name"] == NAME and not x.get("remote_host")]
        if len(matches)!=1 or not matches[0]["digest"].startswith("56671c2ab938"):
            raise RuntimeError("local model identity changed")
        self.digest = matches[0]["digest"]
        self.check()

    def generate(self, system, data, shape, limit, *, seed=185):
        self.check()
        if not 1 <= limit <= 1200:
            raise ValueError("generation limit")
        body = dict(model=NAME, stream=True, think=False, keep_alive="60s", format=shape,
                    options=dict(num_ctx=3072,temperature=0.0,num_predict=limit,seed=seed),
                    messages=[dict(role="system",content=system),
                              dict(role="user",content=json.dumps(data,ensure_ascii=False))])
        start=monotonic()
        chunks=[]
        stats={"model":self.digest, "complete":False}
        try:
            with self.http.stream("POST","/api/chat",json=body) as res:
                res.raise_for_status()
                for line in res.iter_lines():
                    if not line:
                        continue
                    if len(chunks)%8==0:
                        self.check()
                    row=json.loads(line)
                    if "error" in row or row.get("model")!=NAME:
                        raise RuntimeError("inference error")
                    chunks.append(row["message"]["content"])
                    if row.get("done"):
                        stats.update(prompt=row.get("prompt_eval_count"),generated=row.get("eval_count"),
                                     stop=row.get("done_reason"))
                        if row.get("done_reason")!="stop" or (row.get("prompt_eval_count") or 0)+limit>=3072:
                            raise ValueError("incomplete generation")
                        result=json.loads("".join(chunks))
                        stats["complete"]=True
                        self.check()
                        return result
            raise RuntimeError("interrupted local generation")
        finally:
            stats["ms"]=round((monotonic()-start)*1000)
            self.observe(stats)

