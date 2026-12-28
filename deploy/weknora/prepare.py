"""Provision private launchd definitions only. No changes to the STL service or login items."""
import json
import os
from pathlib import Path
import plistlib
import secrets
import shutil
import subprocess
import sys

home = Path.home()
lab = home / ".local/share/stl/weknora-standard"
native = home / ".local/share/stl/native-lan-20261122"
os.umask(0o077)
lab.mkdir(exist_ok=True, mode=0o700)
if lab.is_symlink() or lab.stat().st_uid != os.getuid() or lab.stat().st_mode & 0o077:
    raise SystemExit("需要本人专用运行目录")
upstream, vue, dictionary = map(lambda x: Path(x).resolve(), sys.argv[1:])
if subprocess.check_output(["git","rev-parse","HEAD"], cwd=upstream, text=True).strip() != "71c32af9273482e0dad013d0e3bea2f4d719516c":
    raise SystemExit("上游版本不匹配")
os.chdir(lab)
for name, source in (("config", upstream/"config"), ("migrations", upstream/"migrations"),
                     ("web", vue), ("dict", dictionary)):
    if not Path(name).exists():
        shutil.copytree(source, name)
for name in ("logs","agents","data","temp","home","data/redis","data/qdrant"):
    Path(name).mkdir(exist_ok=True)
keyfile = Path("private.json")
if not keyfile.exists():
    if Path("data/postgres").exists():
        raise SystemExit("请恢复原有配置，不能重新生成密钥")
    with keyfile.open("x") as f:
        json.dump({k:secrets.token_hex(16 if k=="SYSTEM_AES_KEY" else 32) for k in
                   ("DB_PASSWORD","REDIS_PASSWORD","JWT_SECRET","SYSTEM_AES_KEY","QDRANT_API_KEY","GRPC_AUTH_TOKEN","model_key")},f)
keys = json.loads(keyfile.read_text())
if not Path("data/postgres").exists():
    subprocess.run(["pgsql/bin/initdb","-D","data/postgres","-U","stl_lab","--locale=C","-E","UTF8",
                    "--auth-local=trust","--auth-host=scram-sha-256","--pwfile=/dev/stdin"],
                   check=True,input=keys["DB_PASSWORD"]+"\n",text=True)
Path("redis.conf").write_text("bind 127.0.0.1\nport 59442\ndir ./data/redis\nappendonly yes\nrequirepass "+keys["REDIS_PASSWORD"]+"\n")
Path("nginx.conf").write_text(f"""worker_processes 1;
pid {lab}/temp/nginx.pid;
error_log {lab}/logs/nginx-error.log warn;
events {{worker_connections 128;}}
http {{
  access_log off;
  types {{text/html html; text/css css; application/javascript js mjs; image/svg+xml svg; image/png png; image/jpeg jpg jpeg; font/woff2 woff2; application/wasm wasm; application/json json;}}
  server {{
    listen 127.0.0.1:59446;
    server_name 127.0.0.1;
    if ($host != "127.0.0.1") {{ return 403; }}
    client_max_body_size 50m;
    root {lab}/web;
    add_header X-Frame-Options DENY;
    location /api/ {{
      proxy_pass http://127.0.0.1:59445;
      proxy_buffering off;
      proxy_http_version 1.1;
      proxy_set_header Host $http_host;
      proxy_set_header X-Forwarded-For $remote_addr;
      proxy_read_timeout 180s;
    }}
    location / {{try_files $uri /index.html;}}
  }}
}}
""")
# Permit only the isolated database, queue, retrieval engine, local inference bridge and DocReader.
Path("server.sb").write_text(f"""(version 1)
(deny default)
(import "system.sb")
(allow process-exec (literal "{lab}/WeKnora"))
(allow signal (target self))
(allow sysctl-read mach-lookup ipc-posix-shm file-read-metadata)
(allow file-read* (subpath "/System") (subpath "/usr") (subpath "/Library/Preferences") (subpath "/private/etc") (subpath "/dev") (subpath "{lab}"))
(allow file-map-executable (subpath "/System") (subpath "/usr") (literal "{lab}/WeKnora"))
(allow file-write* (subpath "{lab}/data") (subpath "{lab}/temp") (subpath "{lab}/home") (literal "/dev/null"))
(deny network*)
(allow network-bind network-inbound (local tcp "localhost:59445"))
(allow network-outbound (remote tcp "localhost:59441") (remote tcp "localhost:59442") (remote tcp "localhost:59444") (remote tcp "localhost:59447") (remote tcp "localhost:59448"))
""")
def agent(name,args,**env):
    log = str(lab/"logs"/(name+".log"))
    definition = dict(Label="com.winston.stl.weknora."+name,ProgramArguments=list(map(str,args)),
                      RunAtLoad=True,WorkingDirectory=str(lab),StandardOutPath=log,StandardErrorPath=log,
                      EnvironmentVariables={"HOME":str(lab/"home"),"TMPDIR":str(lab/"temp"),**env},
                      Umask=0o077)
    (lab/"agents"/(name+".plist")).write_bytes(plistlib.dumps(definition))

agent("pg",[lab/"pgsql/bin/postgres","-D",lab/"data/postgres","-k",lab/"temp","-h","127.0.0.1","-p","59441",
            "-c","shared_buffers=32MB","-c","max_connections=35"])
agent("redis",[native/"bin/redis-server",lab/"redis.conf"])
agent("vector",[lab/"qdrant","--disable-telemetry"],QDRANT__SERVICE__HOST="127.0.0.1",
      QDRANT__SERVICE__HTTP_PORT="59443",QDRANT__SERVICE__GRPC_PORT="59444",
      QDRANT__SERVICE__API_KEY=keys["QDRANT_API_KEY"],QDRANT__STORAGE__STORAGE_PATH="./data/qdrant",
      QDRANT__STORAGE__SNAPSHOTS_PATH="./data/snapshots",QDRANT__STORAGE__PERFORMANCE__MAX_SEARCH_THREADS="2")
agent("web",[native/"bin/nginx","-p",str(lab)+"/","-c",lab/"nginx.conf","-g","daemon off;"])
agent("model",[native/"runtime/venv/bin/python","-B",lab/"local_models.py"])
agent("api",["/usr/bin/sandbox-exec","-f",lab/"server.sb",lab/"WeKnora"],
      **{k:v for k,v in keys.items() if k.isupper()},GOMAXPROCS="2",GOMEMLIMIT="320MiB",
      JIEBA_DICT_DIR=str(lab/"dict"),SERVER_HOST="127.0.0.1",SERVER_PORT="59445",DB_DRIVER="postgres",DB_HOST="127.0.0.1",DB_PORT="59441",
      DB_USER="stl_lab",DB_NAME="postgres",DB_MAX_OPEN_CONNS="12",STREAM_MANAGER_TYPE="redis",
      REDIS_ADDR="127.0.0.1:59442",WEKNORA_REDIS_NAMESPACE="stl_lab",RETRIEVE_DRIVER="qdrant",
      QDRANT_HOST="127.0.0.1",QDRANT_PORT="59444",QDRANT_COLLECTION="stl_lab",STORAGE_TYPE="local",
      LOCAL_STORAGE_BASE_DIR=str(lab/"data/files"),DOCREADER_ADDR="127.0.0.1:59448",
      SSRF_DNS_WHITELIST_ONLY="true",SSRF_WHITELIST="127.0.0.1",GIN_MODE="release",LOG_LEVEL="warn",
      DISABLE_REGISTRATION="false" if os.getenv("WK_FIRST_SETUP")=="1" and not Path("admin.json").exists() else "true",
      **{"WEKNORA_"+k+"_CONCURRENCY":"1" for k in ["ASYNQ_CORE","ASYNQ_POSTPROCESS","ASYNQ_ENRICHMENT","ASYNQ_MAINTENANCE","ASYNQ_SHARED","WIKI_ASYNQ"]})
shutil.copy2(Path(__file__).with_name("local_models.py"),lab/"local_models.py")
# Upstream binds [::] even in local mode. Only change this private copy.
reader = lab/"docreader"
main = reader/"main.py"
if not (reader/".venv/bin/python").is_file():
    raise SystemExit("请先按上游锁文件准备独立 DocReader")
code = (upstream/"docreader/main.py").read_text()
if code.count("[::]:{CONFIG.grpc_port}") != 2:
    raise SystemExit("请重新检查 DocReader 监听地址")
main.write_text(code.replace("[::]:{CONFIG.grpc_port}", "127.0.0.1:{CONFIG.grpc_port}"))
profile = lab/"reader.sb"
profile.write_text(f"""(version 1)
(deny default)
(import "system.sb")
(allow process-exec (subpath "{native}/runtime/python") (subpath "{reader}/.venv/bin"))
(allow signal (target self))
(allow sysctl-read mach-lookup ipc-posix-shm file-read-metadata)
(allow file-read* (literal "{lab}"))
(allow file-read* file-map-executable (subpath "/System") (subpath "/usr") (subpath "/Library/Preferences") (subpath "/private/etc") (subpath "/dev") (subpath "{reader}") (subpath "{native}/runtime/python") (subpath "{lab}/temp") (subpath "{lab}/home"))
(allow file-write* (subpath "{lab}/temp") (subpath "{lab}/home") (literal "/dev/null"))
(deny network*)
(allow network-bind network-inbound (local tcp "localhost:59448"))
""")
agent("reader",["/usr/bin/sandbox-exec","-f",profile,reader/".venv/bin/python","-B","-m","docreader.main"],
      GRPC_AUTH_TOKEN=keys["GRPC_AUTH_TOKEN"],DOCREADER_GRPC_PORT="59448",DOCREADER_GRPC_MAX_WORKERS="1",
      DOCREADER_PDF_RENDER_PARALLELISM="1",DOCREADER_IMAGE_OUTPUT_DIR=str(lab/"temp"),
      OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",PYTHONNOUSERSITE="1")
