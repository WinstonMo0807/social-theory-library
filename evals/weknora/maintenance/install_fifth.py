"""Local login schedule for exactly one registered job. No privileged launch domain."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import plistlib
import subprocess

from maintenance import stl_schedule as run

LABEL="local.winston.scheduler.stl-continuation"
DOMAIN=f"gui/{os.getuid()}"
AGENT=Path.home()/"Library/LaunchAgents"/(LABEL+".plist")
PROGRAM=run.JOB/"stl_schedule.py"
ENV="PATH"


def agent():
    return dict(Label=LABEL,RunAtLoad=True,StartInterval=60,ProcessType="Background",
                Nice=15,Umask=0o077,WorkingDirectory=str(run.JOB),
                EnvironmentVariables={ENV:"/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                                      "LANG":"en_US.UTF-8"},
                ProgramArguments=[str(run.NAT/"runtime/venv/bin/python"),"-I","-B",str(PROGRAM)],
                StandardOutPath="/dev/null",StandardErrorPath="/dev/null")


def register():
    from maintenance import trial_window
    run.safe_dir(run.BASE)
    run.safe_dir(run.BROKER)
    run.require(not os.path.lexists(AGENT) and not os.path.lexists(run.JOB))
    run.sealed({},trial_window)
    run.require(run.journal()[0]==run.ANCHOR)
    trial_window.target(run.TRIAL,1,None,run.safe_dir)
    run.JOB.mkdir(mode=0o700)
    run.safe_dir(run.JOB)
    run.atomic(run.JOB,PROGRAM.name,Path(run.__file__).read_bytes())
    run.saved(dict(phase="batch1",code=run.code_id(),inflight=False))
    with AGENT.open("xb") as out:
        plistlib.dump(agent(),out)
        out.flush()
        os.fsync(out.fileno())
    subprocess.run(["/usr/bin/plutil","-lint",str(AGENT)],check=True)
    subprocess.run(["/bin/launchctl","bootstrap",DOMAIN,str(AGENT)],check=True)


def control(action):
    run.safe_dir(run.JOB)
    run.require(plistlib.loads(run.raw(AGENT))==agent())
    with run.directory_lock(run.JOB):
        if action=="enable":
            info=json.loads(run.raw(run.JOB/"status.json"))
            state=json.loads(run.raw(run.JOB/"progress.json"))
            run.require(info["reason"]=="disabled" and info["precheck"] in
                        ("ready","room","busy","scheduler","operator","pressure","sync","disk"))
            run.require(not state.get("hold") and state["code"]==run.code_id()
                        and run.raw(PROGRAM)==Path(run.__file__).read_bytes())
            run.atomic(run.JOB,"enabled",state["code"].encode())
        else:
            run.atomic(run.JOB,"enabled",b"off")
    subprocess.run(["/bin/launchctl","kickstart",DOMAIN+"/"+LABEL],check=True)


if __name__=="__main__":
    os.umask(0o077)
    cli=ArgumentParser()
    cli.add_argument("action",choices=("register","enable","disable"))
    args=cli.parse_args()
    run.install_environment()
    if args.action=="register":
        register()
    else:
        control(args.action)
