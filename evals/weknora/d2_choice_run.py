"""A bounded foreground reader. No change to server settings or archived model client."""
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path

from d2_voice_control import Serial, protection
from d2_voice_cycle import cooldown, resident
from d2_work import BASE, TrialGuard, desk
from theory_local import Local

LEASE = "5s"


class BriefStream:
    """Request the existing runtime's ordinary short idle expiry for this trial only."""
    def __init__(self, client):
        self.client=client

    def stream(self, method, path, *, json):
        if (method,path)!=("POST","/api/chat") or json["keep_alive"]!="60s":
            raise ValueError("unexpected trial request")
        return self.client.stream(method,path,json=dict(json,keep_alive=LEASE))


class BriefLocal(Local):
    def __init__(self, local):
        self.http=BriefStream(local.http)
        self.digest=local.digest
        self.check=local.check
        self.observe=local.observe


def fingerprint(*paths):
    return [sha256(Path(path).read_bytes()).hexdigest() for path in paths]


class Choices(Serial):
    def profile(self):
        from catalog.services.retrieval import speaker_choice as sc
        return dict(model=self.identity,code=fingerprint(sc.sr.__file__,sc.__file__,__file__),
                    version=sc.VERSION,lease=LEASE)

    def read(self, job, arm, packet, shape, source, authorize):
        from catalog.services.academic_reading import ensure
        from catalog.services.retrieval import speaker_choice as sc
        from deep_jobs import start_model
        authorize()
        key=sc.call_key(packet,shape,arm,self.profile(),source)
        reply=self.store.get(key)
        if reply is None:
            if self.calls>=self.maximum:
                return None
            if self.calls%4==0:
                if self.model:
                    self.store.event(job,key,"cooldown",calls=self.calls)
                    self.close()
                cooldown(self.check,lambda:not resident(self.check))
                self.model=start_model(self.check,self.store,BASE)
                ensure(self.model.digest==self.identity,"model_changed")
                if self.model.http.get("/api/ps").raise_for_status().json()["models"]:
                    raise InterruptedError("runtime in use")
            def run():
                prompt,body,schema=sc.render(packet,shape,arm)
                authorize()
                raw=BriefLocal(self.model).generate(prompt,body,schema,310)
                sc.decode(packet,shape,arm,raw)
                return raw
            reply=self.store.step(job,key,run,authorize)
            self.calls+=1
        canonical=sc.decode(packet,shape,arm,reply)
        authorize()
        return key,reply,canonical


def main(job,run,maximum):
    parser=ArgumentParser()
    parser.add_argument("--batches",type=int,choices=range(maximum+1),default=0)
    args=parser.parse_args()
    os.umask(0o077)
    desk.verify_directory(BASE)
    try:
        with TrialGuard(BASE,job) as monitor:
            def check():
                protection(monitor.check)
            check()
            from readonly import g
            from theory_jobs import Archive
            with Archive(BASE/"artifacts") as store:
                client=Choices(check,store,args.batches)
                try:
                    result=run(check,store,client)
                    check()
                except InterruptedError:
                    store.event(job,"foreground","paused",calls=client.calls)
                    raise
                finally:
                    client.close()
                    print("usage",dict(client.usage),flush=True)
        print(json.dumps(result,ensure_ascii=False))
    except InterruptedError:
        raise SystemExit(42)
