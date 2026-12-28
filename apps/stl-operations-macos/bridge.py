"""Staff operations over the application's private stdin/stdout pipe."""
import json
import os
from pathlib import Path
import sys
from uuid import UUID

resources = Path(__file__).resolve().parent
runtime = Path(sys.argv[1])
sys.path.insert(0, str(runtime / "ops"))
from service import webenv

os.environ.update(webenv())
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
os.environ["PGCONNECT_TIMEOUT"] = "4"
os.environ["PGOPTIONS"] = "-c statement_timeout=15000"
sys.path.insert(0, str(resources / "api"))
import django
django.setup()

from django.conf import settings
from django.middleware.csrf import get_token
from django.db import close_old_connections
from django.http import Http404
from django.test import RequestFactory
from django.utils import timezone
from rest_framework.exceptions import APIException
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from accounts.authentication import VersionedJWTAuthentication
from accounts.views import LoginView
from catalog.services import operations_desk as desk
from catalog.discovery_index_views import DiscoveryIndexView
from catalog.services.discovery_projection import DiscoveryIndexError
from rest_framework.exceptions import ValidationError
from catalog.services import operations as ops
from catalog.services import operations_runs as runs
from catalog.services.operations_host import public_metrics, read_state
from catalog.services.editorial_issues import EditConflict
from common.capabilities import Capability, has_capability
from ingestion.processing_workspace_views import ProcessingWorkspaceView
from ingestion.services.processing_commands import task_actions, task_version
from rest_framework.renderers import JSONRenderer

factory = RequestFactory()
refresh = None
ACTIONS = {"pause", "resume", "retry", "cancel", "recover"}


class Problem(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message


def actor():
    if not refresh:
        raise Problem(401, "请先登录书库。")
    user = VersionedJWTAuthentication().get_user(RefreshToken(refresh))
    if not has_capability(user, Capability.VIEW_SYSTEM_STATUS):
        raise Problem(403, "这个账号没有查看书库运行记录的权限。")
    return user


reader = None


def stop_reader():
    global reader
    if reader:
        reader.stdin.close()
        if reader.poll() is None:
            reader.terminate()
        reader.wait(timeout=3)
        reader = None


def monitor(request):
    import select
    import subprocess
    global reader
    if not isinstance(request, dict) or len(json.dumps(request)) > 4096:
        raise Problem(400, "请缩短查询条件。")
    if not reader or reader.poll() is not None:
        reader = subprocess.Popen([sys.executable, "-B", "-u", str(resources / "monitor.py"), str(runtime)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        token = str(RefreshToken(refresh).access_token)
        reader.stdin.write(json.dumps([token, request]).encode() + b"\n")
        reader.stdin.flush()
        if not select.select([reader.stdout], [], [], 12)[0]:
            raise TimeoutError
        line = reader.stdout.readline(4_000_002)
        if not line.endswith(b"\n"):
            raise OSError
        result = json.loads(line)
    except (ValueError, OSError):
        stop_reader()
        raise Problem(503, "当前站点不支持此版本或读取超时，请检查本机服务。")
    if "value" not in result:
        code = result.get("code", 503)
        raise Problem(code, {401:"登录已过期。", 403:"没有读取权限。", 400:"请核对查询条件和接口版本。",
                     404:"记录不存在或来源权限已变化。", 429:"查询过于频繁。", 413:"详情超出单次传输限制。"
                     }.get(code, "暂时无法读取，请核对当前站点版本与数据库。"))
    return result["value"]


def signout():
    global refresh
    old, refresh = refresh, None
    stop_reader()
    if old:
        try:
            token = RefreshToken(old)
            if hasattr(token, "blacklist"):
                token.blacklist()
        except TokenError:
            pass


def login(data):
    global refresh
    signout()
    req = factory.post("/api/auth/login/", {
        "email": data.get("name", ""), "password": data.get("password", ""), "remember_me": False
    }, content_type="application/json", HTTP_HOST="localhost")
    # The native client and the local login view exchange the CSRF pair in memory.
    req.META["HTTP_X_CSRFTOKEN"] = get_token(req)
    req.COOKIES[settings.CSRF_COOKIE_NAME] = req.META["CSRF_COOKIE"]
    reply = LoginView.as_view()(req)
    if reply.status_code != 200:
        raise Problem(reply.status_code, "尝试次数过多，请稍后再试。" if reply.status_code == 429 else "登录失败，请核对账号和密码。")
    cookie = reply.cookies.get(settings.JWT_REFRESH_COOKIE_NAME)
    refresh = cookie.value if cookie else reply.data["refresh"]
    try:
        user = actor()
    except Exception:
        signout()
        raise
    return {"name": user.username}


class NativeIndexView(DiscoveryIndexView):
    maintenance = True


def read_index(params):
    req = factory.get("/api/catalog/admin/discovery-index/", params,
        HTTP_AUTHORIZATION="Bearer " + str(RefreshToken(refresh).access_token), HTTP_HOST="localhost")
    response = NativeIndexView.as_view()(req)
    if response.status_code >= 400:
        raise Problem(response.status_code, "未能读取索引，请检查账号权限和筛选条件。")
    return response.data


def invoke(view,method,payload):
    user=actor()
    req=getattr(factory,method)("/native/operations/",payload,content_type="application/json",
        HTTP_AUTHORIZATION="Bearer "+str(RefreshToken(refresh).access_token),HTTP_X_EDITOR_OWNER=str(user.pk),HTTP_HOST="localhost")
    resp=view.as_view()(req)
    if resp.status_code>=400:
        detail=resp.data.get("detail") if isinstance(resp.data,dict) else None
        raise Problem(resp.status_code,str(detail)[:240] if detail else "操作未完成，请核对当前配置、页码和任务状态。")
    return resp.data


def dispatch(data):
    name = data["op"]
    if name == "login":
        return login(data)
    if name == "logout":
        signout()
        return {}
    if name == "researchDesk":
        user = actor()
        from research_desk import serve
        try:
            return serve(user, data)
        except PermissionError:
            raise Problem(403, "需要检索运行管理和证据查看权限。")
        except (ValueError, OSError, TypeError, KeyError) as exc:
            if "survey" in data and isinstance(exc, ValueError):
                from survey_desk import failure
                raise Problem(409, failure(exc))
            raise Problem(409, "请检查本机编纂快照、当前版本、检索范围及服务状态。")
    if name in ("editionSource","editionCatalog","wikiComparison","wikiHistory","wikiIncrement"):
        user = actor()
        from edition_desk import resolve,catalog
        try:
            if name=="wikiIncrement":
                from wiki_increment_desk import resolve as increment_route
                from context_desk import BASE
                from catalog.services.research.worksheet_continuation import historical_route
                return historical_route(BASE,increment_route(user,data))
            if name=="wikiHistory":
                from wiki_review_desk import inspect
                from context_desk import BASE
                from catalog.services.research.worksheet_continuation import historical_route
                return historical_route(BASE,inspect(user,data))
            if name=="wikiComparison":
                from edition_desk import comparison_route
                return comparison_route(user)
            if name=="editionCatalog":
                return catalog(user)
            if "document" in data:
                if not isinstance(data["document"],str):
                    raise ValueError
                return resolve(user,[data.get("number")],data["document"])[0]
            return resolve(user, [data.get("number")])[0]
        except PermissionError:
            raise Problem(403, "需要检索运行管理和证据查看权限。")
        except (ValueError, OSError, TypeError, KeyError, IndexError):
            if name in ("wikiHistory","wikiIncrement"):
                raise Problem(409, "无法核对 Wiki 回执，请检查来源版本、编纂暂停状态和本机记录。")
            raise Problem(409, "无法核对该段。请检查段号、当前版本、编纂暂停状态和权限。")
    if name == "weknora":
        principal = actor()
        if not has_capability(principal, Capability.MANAGE_SEARCH_RUNTIME):
            raise Problem(403, "需要检索运行管理权限。")
        from weknora_control import ROOT, control
        import compilation_status as d2
        try:
            action = data.get("action")
            path = ROOT / "d2-20261225"
            if action in {"d2_hold", "d2_release", "d2_cancel"}:
                d2.control(path,action[3:])
                action = "status"
            info = control(action)
            try:
                from edition_desk import route
                info["links"]["edition"] = route(principal)
            except (OSError, ValueError, TypeError, KeyError, ImportError):
                # Optional local pilot. Never disable existing runtime controls.
                pass
            try:
                info["compilation"] = d2.status(path)
                if info["compilation"] is not None:
                    import operations_host
                    from reading_conditions import dashboard
                    info["compilation"]["conditions"] = dashboard(runtime, operations_host)
            except (OSError, ValueError, TypeError):
                info["compilationError"] = True
            return info
        except RuntimeError as exc:
            raise Problem(503, str(exc))
        except (OSError, ValueError):
            raise Problem(503, "未能操作独立检索服务。请检查本机安装、端口及运行日志。")
    if name == "desk":
        user = None if data.get("route") == "home" and (not refresh or data.get("public") is True) else actor()
        records = runtime / "operations-records"
        paths = {"audit": str(records), "candidate": str(records / "candidate.env")}
        return desk.display(data, user, read_index, paths)
    user = actor()
    if name == "intelligent":
        return monitor(data.get("query"))
    if name == "deskSample":
        from catalog.services.operations_sampling import sample_op
        return sample_op(data,user)
    if name == "deskCommand":
        if str(data.get("name", "")).startswith(("trial.", "article.")):
            from catalog.services.operations_trial import exchange
            return exchange(data, user, runtime / "operations-records")
        return desk.command(data, user,invoke)
    if name == "summary":
        out = ops.service_snapshot(user)
        out["tasks"] = runs.run_list(user, {"limit": 5})
        return out
    if name == "runs":
        return runs.run_list(user, data["filters"])
    if name == "events":
        return ops.incident_rows(read_state(), data["status"], max(1, int(data["page"])), actor=user)
    if name == "read":
        return ops.acknowledge(user, data["source"], UUID(data["id"]), data["episode"])
    if name in {"detail", "command"}:
        key, source = UUID(data["id"]), data["source"]
        if source not in runs.MAPS:
            raise Http404
        detail = runs.run_detail(user, source, key)
        if name == "detail":
            detail.update(actions=[], version="", metrics=None, sample_at=None)
            if source != runs.C:
                job = runs.stores(user)[source].get(pk=key)
                detail.update(actions=[a for a in task_actions(job, user) if a in ACTIONS], version=task_version(job))
            at = detail["run"]["updated"].timestamp()
            pt = min(read_state().get("samples", []), key=lambda v: abs(v["at"] - at), default=None)
            if pt and abs(pt["at"] - at) <= 90:
                detail.update(metrics=public_metrics(pt), sample_at=ops.stamp(pt["at"]))
            return detail
        if source == runs.C or data["action"] not in ACTIONS:
            raise Problem(400, "该任务不支持这项操作。")
        body = dict(job_id=str(key), source=source, action=data["action"],
                    expected_version=data["version"], request_id=str(UUID(data["request"])))
        req = factory.post("/api/ingestion/processing-workspace/", body, content_type="application/json",
                           HTTP_AUTHORIZATION="Bearer " + str(RefreshToken(refresh).access_token),
                           HTTP_X_EDITOR_OWNER=str(user.pk), HTTP_HOST="localhost")
        response = ProcessingWorkspaceView.as_view()(req)
        if response.status_code >= 400:
            raise Problem(response.status_code, "任务状态或权限已变化，请刷新后再试。")
        return {"request": body["request_id"], "state": response.data.get("state")}
    raise Problem(400, "无法识别这项操作。")


for line in sys.stdin:
    try:
        close_old_connections()
        data = json.loads(line)
        if not isinstance(data, dict) or not isinstance(data.get("op"), str):
            raise Problem(400, "无法识别这项请求。")
        result = {"value": dispatch(data)}
    except json.JSONDecodeError:
        result = {"code": 400, "error": "请求格式有误。"}
    except Problem as exc:
        result = {"code": exc.code, "error": exc.message}
    except ValidationError as exc:
        detail = exc.detail
        if isinstance(detail, list) and detail and isinstance(detail[0], str):
            message = str(detail[0])
        else:
            message = "记录或筛选条件已变化，请刷新后重试。"
        result = {"code": 400, "error": message}
    except DiscoveryIndexError as exc:
        msg=str(exc)
        result = {"code": 409, "error": msg if any(ord(c)>127 for c in msg) else "当前索引暂不可用，请检查检索服务。"}
    except EditConflict:
        result = {"code": 409, "error": "记录已更新，请刷新后重试。"}
    except (TokenError, APIException) as exc:
        code = getattr(exc, "status_code", 401)
        message = {401:"登录已过期，请重新登录。", 403:"当前账号没有这项权限。", 429:"请求过多，请稍后再试。"}
        result = {"code": code, "error": message.get(code, "读取失败，请重新选择记录或筛选条件。")}
    except Http404:
        result = {"code": 404, "error": "找不到这条记录。"}
    except Exception:
        result = {"code": 503, "error": "无法连接本机书库，请检查书库服务后重试。"}
    print(JSONRenderer().render(result).decode(), flush=True)
