"""Loopback-only model compatibility for WeKnora. No text or keys enter metering."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.request import ProxyHandler, build_opener, Request, HTTPRedirectHandler
import hmac
import json
import math
import time


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def inference(path, payload):
    request = Request("http://127.0.0.1:58911/" + path, json.dumps(payload).encode(),
                      {"Content-Type":"application/json"})
    with build_opener(ProxyHandler({}), NoRedirect).open(request, timeout=25) as r:
        return json.load(r)


class LocalModel(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        if not hmac.compare_digest(self.headers.get("Authorization","").encode(), b"Bearer "+key):
            return self.send_error(401)
        method = self.path.removeprefix("/v1/")
        if method not in ("embeddings","rerank"):
            return self.send_error(404)
        started = time.monotonic()
        receipt = {"at":int(time.time()),"operation":method,"ok":False,"tokens":None}
        try:
            size = int(self.headers.get("Content-Length",0))
            if not 0 < size <= 1024*1024:
                return self.send_error(413)
            body = json.loads(self.rfile.read(size))
            name = body["model"]
            if method == "embeddings" and name == "stl-e5":
                texts = body["input"]
                if isinstance(texts,str):
                    texts = [texts]
                if not isinstance(texts,list) or not 0 < len(texts) <= 64 or not all(isinstance(x,str) for x in texts):
                    raise ValueError
                # WK document import uses the passage prefix. Query vectors are
                # computed with kind=query by Django and passed as query_embedding.
                identity = models["embedding"]
                result = inference("embed",dict(kind="passage",texts=texts,expected_artifact=identity,background=True))
                vectors = result["vectors"]
                if (result["artifact_id"] != identity or len(vectors)!=len(texts)
                    or result["truncated"] != [False]*len(texts)
                    or any(len(v)!=384 or not 0.995 < sum(x*x for x in v) < 1.005 for v in vectors)):
                    raise ValueError
                count = sum(result["token_counts"])
                receipt.update(tokens=count,inputs=len(texts))
                output = dict(object="list", model=name,usage=dict(prompt_tokens=count,total_tokens=count),
                              data=[dict(object="embedding",embedding=v,index=i) for i,v in enumerate(vectors)])
            elif method=="rerank" and name=="stl-rerank":
                identity = models["reranker"]
                docs = body["documents"]
                result = inference("rerank",dict(query=body["query"],documents=docs,
                    top_n=body.get("top_n") or len(docs),expected_artifact=identity))
                if result["artifact_id"]!=identity or any(not math.isfinite(r["relevance_score"]) for r in result["results"]):
                    raise ValueError
                output = dict(results=result["results"])
                receipt.update(inputs=len(docs))
            else:
                return self.send_error(400)
            raw = json.dumps(output,allow_nan=False).encode()
            receipt["ok"]=True
        except (ValueError,KeyError,OSError,TypeError):
            return self.send_error(503)
        finally:
            receipt["ms"]=round((time.monotonic()-started)*1000)
            with Path("usage.jsonl").open("a") as dst:
                print(json.dumps(receipt),file=dst)
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


if __name__=="__main__":
    key=json.loads(Path("private.json").read_text())["model_key"].encode()
    models=json.loads(Path("models.json").read_text())
    HTTPServer(("127.0.0.1",59447),LocalModel).serve_forever()
