"""Read-only inventory of Meilisearch dependency sites and test-time line coverage.

No service import, settings load, credential, query text, locals or raw process
arguments in receipts. An observed line is not evidence of external transport.
"""
import ast
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

AREAS = {
    "catalog/management/commands/benchmark_discovery_search.py":"evaluation",
    "catalog/management/commands/prepare_v304_search_indexes.py":"preparation",
    "catalog/management/commands/prewarm_semantic_model.py":"preparation",
    "catalog/services/claims/indexing.py":"claims",
    "catalog/services/discovery_indexing.py":"discovery_write",
    "catalog/services/discovery_projection.py":"discovery_read",
    "catalog/services/retrieval/condition_recall.py":"condition_cache",
    "catalog/services/retrieval/deep_index.py":"deep_write",
    "catalog/services/retrieval/deep_pipeline.py":"deep_read",
    "catalog/services/search_backend.py":"passages_read",
    "catalog/services/semantic_index_consistency.py":"consistency",
    "catalog/services/semantic_indexing.py":"semantic_write",
    "catalog/services/semantic_search.py":"semantic_read",
    "catalog/services/semantic_search_evaluation_environment.py":"evaluation",
    "catalog/services/system_health.py":"health",
    "config/settings.py":"configuration",
    "distribution/index_backup.py":"backup",
    "ingestion/management/commands/check_library_pipeline.py":"health",
    "ingestion/services/indexing.py":"passages_write",
    "ingestion/services/system_health.py":"health",
}
MARKERS = (b"MEILISEARCH_URL", b"MEILI_URL", b"meili", b"/indexes", b"candidate_search",
           b"58770", b"/multi-search")
PACKAGES = ("catalog","reading","ingestion","config","distribution","common","accounts")
VERSION = "retrieval-consumers-1"


class References(ast.NodeVisitor):
    def __init__(self, path):
        self.path = path
        self.scope = []
        self.names = {"meili":"meili", "candidate_search":"candidate_search"}
        self.sites = set()

    def mark(self, node, feature):
        self.sites.add((".".join(self.scope) or "<module>", node.lineno, feature))

    def visit_FunctionDef(self,node):
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_AsyncFunctionDef = visit_ClassDef = visit_FunctionDef

    def visit_ImportFrom(self,node):
        for alias in node.names:
            if alias.name in ("meili","candidate_search"):
                self.names[alias.asname or alias.name] = alias.name

    def visit_Call(self,node):
        f = node.func
        name = f.id if isinstance(f,ast.Name) else getattr(f,"attr","")
        if name in self.names:
            self.mark(node,self.names[name])
        if name == "_base_url" and self.path == "catalog/services/claims/indexing.py":
            self.mark(node,"claim_url")
        if name == "_request" and self.path == "distribution/index_backup.py":
            self.mark(node,"backup_request")
        self.generic_visit(node)

    def visit_Attribute(self,node):
        if node.attr in ("MEILISEARCH_URL","MEILI_URL"):
            self.mark(node,"endpoint")
        self.generic_visit(node)

    def visit_Constant(self,node):
        if not isinstance(node.value,str):
            return
        if node.value in ("MEILISEARCH_URL","MEILI_URL"):
            self.mark(node,"configured_endpoint")
        if any(token in node.value for token in ("/indexes","/multi-search",":58770")):
            self.mark(node,"url_literal")


def scan(api, check):
    output = {}
    signatures = {}
    for package in PACKAGES:
        folder = api/package
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("missing_package")
        for file in sorted(folder.rglob("*.py")):
            rel = file.relative_to(api)
            if set(rel.parts)&{"tests","migrations","__pycache__"}:
                continue
            check()
            if file.is_symlink() or not file.is_file() or file.stat().st_size > 4_000_000:
                raise ValueError("unreadable_source")
            raw = file.read_bytes()
            path = rel.as_posix()
            signatures[path] = sha256(raw).hexdigest()
            # Helper-only modules may lack a URL literal and import their client indirectly.
            if path not in AREAS and not any(tag in raw for tag in MARKERS):
                continue
            found = References(path)
            found.visit(ast.parse(raw))
            if found.sites:
                output[path] = dict(area=AREAS.get(path,"unclassified"),
                                    sites=[list(x) for x in sorted(found.sites)])
    return dict(files=signatures, references=output)


def compare(candidate, deployed):
    left,right = candidate["files"],deployed["files"]
    all_refs = set(candidate["references"])|set(deployed["references"])
    return dict(only_workspace=sorted(left.keys()-right.keys()),only_deployment=sorted(right.keys()-left.keys()),
                changed=sorted(path for path in left.keys()&right.keys() if left[path]!=right[path]),
                same=sum(left[p]==right[p] for p in left.keys()&right.keys()),
                affected=sorted(path for path in all_refs if left.get(path)!=right.get(path)),
                unmapped=sorted(all_refs-AREAS.keys()))


def operating(native):
    """Bind process roles to observed working directories, not to similarly named backups."""
    def read(*argv):
        return subprocess.check_output(argv,text=True,stderr=subprocess.DEVNULL,timeout=5)
    rows = []
    for line in read("ps","-ww","-axo","pid=,ppid=,rss=,args=").splitlines():
        fields = line.split(None,3)
        if len(fields)!=4:
            continue
        pid,parent,rss,args = fields
        if not args.startswith(str(native)+"/") or not pid.isdecimal():
            continue
        role = None
        if "/meilisearch " in args:
            role = "meilisearch"
        if " -m gunicorn " in args and "config.wsgi:application" in args:
            role = "api"
        if " -m celery " in args:
            m = re.search(r"--hostname[= ](worker-lan|worker|index|query|ingestion|r2-staging)-mac",args)
            role = m[1] if m else "beat" if " beat " in args else None
        if role is None:
            continue
        cwd = [Path(v[1:]) for v in read("lsof","-a","-p",pid,"-d","cwd","-Fn").splitlines()
               if v.startswith("n")]
        if len(cwd)!=1 or not cwd[0].is_relative_to(native):
            raise ValueError("unknown_runtime_source")
        rows.append(dict(pid=int(pid),parent=int(parent),rss_kib=int(rss),role=role,
                         cwd=str(cwd[0].relative_to(native))))
    return rows


def inventory(api,native,check):
    before = operating(native)
    if not {"api","index","ingestion","worker","query","meilisearch"} <= {r["role"] for r in before}:
        raise ValueError("incomplete_process_observation")
    roots = {r["cwd"] for r in before if r["role"]!="meilisearch"}
    candidate = scan(api,check)
    units = {}
    for root in sorted(roots):
        deployed = scan(native/root,check)
        units[root] = dict(deployment=deployed,comparison=compare(candidate,deployed))
    after = operating(native)
    def identity(rows):
        return sorted((r["role"],r["pid"],r["cwd"]) for r in rows)
    if identity(before)!=identity(after):
        raise ValueError("runtime_changed")
    return dict(version=VERSION,processes=after,workspace=candidate,units=units,
                loaded_code_verified=False,retirement_approved=False)


def describe(report):
    for path,unit in report["units"].items():
        delta = unit["comparison"]
        print(path, {k:len(v) if type(v) is list else v for k,v in delta.items()})
        print("different consumers",delta["affected"],"unmapped",delta["unmapped"])
    for table in [report["workspace"],*[r["deployment"] for r in report["units"].values()]]:
        refs = table["references"]
        print(len(table["files"]),"sources",len(refs),"files with references",
              sum(len({x[0] for x in row["sites"]}) for row in refs.values()),"functions or modules")
    print("observed",dict(Counter(r["role"] for r in report["processes"])))


class Coverage:
    """Instrument only listed line numbers in a separate Python 3.12 pytest process."""
    def __init__(self, api, references, target):
        self.api = api
        self.target = target
        self.lines = {str(api/path):{r[1] for r in item["sites"]} for path,item in references.items()}
        self.observed = defaultdict(set)
        self.monitor = sys.monitoring
        self.tool = 3
        self.name = None

    def enter(self,code,offset):
        if code.co_filename in self.lines:
            self.monitor.set_local_events(self.tool,code,self.monitor.events.LINE)
        return self.monitor.DISABLE

    def record(self,code,line):
        if line not in self.lines[code.co_filename]:
            return self.monitor.DISABLE
        if self.name is None:
            return
        # Only file paths relative to the API and function names. No locals or arguments.
        stack = []
        frame = sys._getframe(1)
        while frame and len(stack)<12:
            if frame.f_code.co_filename.startswith(str(self.api)+"/"):
                relative = frame.f_code.co_filename[len(str(self.api))+1:]
                if not relative.startswith("tests/"):
                    stack.append(relative+"#"+frame.f_code.co_qualname)
            frame = frame.f_back
        self.observed[(code.co_filename,line)].add((self.name,tuple(stack)))

    def pytest_sessionstart(self, session):
        m = self.monitor
        m.use_tool_id(self.tool,"stl-consumer-lines")
        m.register_callback(self.tool,m.events.PY_START,self.enter)
        m.register_callback(self.tool,m.events.LINE,self.record)
        m.set_events(self.tool,m.events.PY_START)

    def pytest_runtest_setup(self,item):
        self.name = item.nodeid.split("[",1)[0]

    def pytest_runtest_logfinish(self,nodeid,location):
        self.name = None

    def pytest_sessionfinish(self,session,exitstatus):
        m = self.monitor
        m.set_events(self.tool,0)
        for event in (m.events.PY_START,m.events.LINE):
            m.register_callback(self.tool,event,None)
        m.free_tool_id(self.tool)
        if exitstatus==0:
            rows = [dict(file=str(Path(p).relative_to(self.api)),line=line,calls=sorted(calls))
                    for (p,line),calls in sorted(self.observed.items())]
            with self.target.open("x") as stream:
                json.dump(dict(version=VERSION,observations=rows),stream,sort_keys=True)


def main():
    """Audit the two local source trees only. Pause on the same operator and VM signals as other light work."""
    import tempfile
    from contexts.session import BASE, Probe, TrialGuard, desk

    native = Path.home()/".local/share/stl/native-lan-20261122"
    api = Path(__file__).resolve().parents[3]/"api"
    if native.resolve() != native or not native.is_dir() or native.stat().st_uid != os.getuid():
        raise ValueError("unknown_native_root")
    desk.verify_directory(BASE)
    probe = Probe()
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="index-inventory-"))
    desk.verify_directory(folder)
    print(folder.name, flush=True)
    try:
        with TrialGuard(folder,"index-inventory",read=probe.read) as guard:
            guard.check()
            report = inventory(api,native,guard.check)
            guard.check()
            raw = json.dumps(report,sort_keys=True).encode()
            with (folder/"inventory.json").open("xb") as output:
                output.write(raw)
    except InterruptedError as exc:
        print("held", probe.pause_fields(exc))
        return 42
    describe(report)
    print("digest",sha256(raw).hexdigest())
    return 1 if any(row["comparison"]["unmapped"] for row in report["units"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
