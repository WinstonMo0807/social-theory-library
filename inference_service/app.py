from __future__ import annotations

from contextlib import asynccontextmanager
import os
from pathlib import Path
import threading
from typing import Literal
import anyio

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from runtime import InferenceError, Runtime


native = None
if os.getenv("STL_NATIVE_MANIFEST"):
    from native_runtime import NativeRuntime
    native = NativeRuntime(os.environ["STL_NATIVE_MANIFEST"])

runtime = Runtime(Path(os.getenv("DISCOVERY_MODEL_ROOT", "/models/discovery/v308-fp32-v1")))


@asynccontextmanager
async def lifespan(_app):
    runtime.prepare()
    if native:
        native.prepare()
    yield


app = FastAPI(title="STL local discovery inference", version=os.getenv("DISCOVERY_SERVICE_VERSION", "4.0"), lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


class AdmissionLimit:
    """Bound requests before parsing a body or occupying the sync worker pool."""
    def __init__(self, app):
        self.app = app
        self.online = threading.BoundedSemaphore(2)
        self.background = threading.BoundedSemaphore(3)
        self.background_turn = anyio.Lock()
        # One book, one article and one waiting review share the same serial turn.
        self.queue_timeout = 120

    async def busy(self, scope, receive, send):
        return await JSONResponse({"detail": {"code": "inference_busy", "message": "本地推理正在处理其他请求。"}},
                                  429, headers={"Retry-After": "3"})(scope, receive, send)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST":
            return await self.app(scope, receive, send)
        headers=dict(scope.get("headers", []))
        slots=self.background if headers.get(b"x-stl-work-class")==b"background" else self.online
        if not slots.acquire(blocking=False):
            return await self.busy(scope, receive, send)
        has_turn = False
        try:
            if slots is self.background:
                with anyio.move_on_after(self.queue_timeout):
                    await self.background_turn.acquire()
                    has_turn = True
                if not has_turn:
                    return await self.busy(scope, receive, send)
            size, messages = 0, []
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                size += len(message.get("body", b""))
                if size > 1_000_000:
                    return await JSONResponse({"detail": {"code": "body_too_large", "message": "推理请求超过大小限制。"}}, 413)(scope, receive, send)
                messages.append(message)
                if not message.get("more_body", False):
                    break
            canceled=threading.Event()
            disconnected=anyio.Event()
            scope['stl.canceled']=canceled
            async def watch_disconnect():
                while True:
                    if (await receive())['type']=='http.disconnect':
                        canceled.set();disconnected.set()
                        return
            async def bounded_receive():
                if messages:
                    return messages.pop(0)
                await disconnected.wait()
                return {'type':'http.disconnect'}
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(watch_disconnect)
                try:
                    await self.app(scope, bounded_receive, send)
                finally:
                    tasks.cancel_scope.cancel()
        finally:
            if has_turn:
                self.background_turn.release()
            slots.release()


class TextBatch(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=64)
    expected_artifact: str = Field(default="", max_length=100)
    background: bool = False

    @field_validator("texts")
    @classmethod
    def bounded(cls, value):
        if sum(len(text) for text in value) > 192_000 or any(len(text) > 100_000 for text in value):
            raise ValueError("文字超过分批上限")
        return value


class EmbedRequest(TextBatch):
    kind: Literal["query", "passage"] = "passage"
    expected_artifact: str = Field(default="", max_length=100)


class DeepEmbedRequest(EmbedRequest):
    generation: str = Field(min_length=1, max_length=160)
    titles: list[str] | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def matching_titles(self):
        if self.titles is not None and (len(self.titles) != len(self.texts) or any(len(title) > 2000 for title in self.titles)):
            raise ValueError("题名须与文本逐项对应且不超过2000字符")
        return self


class ChunkRequest(BaseModel):
    expected_artifact: str = Field(default="", max_length=100)
    text: str = Field(max_length=100_000)
    title: str = Field(default="", max_length=2000)
    max_tokens: int = Field(default=320, ge=128, le=448)
    overlap_tokens: int = Field(default=40, ge=0, le=64)


class RerankContext(BaseModel):
    before: str = Field(default="", max_length=1000)
    after: str = Field(default="", max_length=1000)


class RerankRequest(BaseModel):
    query: str = Field(min_length=1, max_length=8000)
    documents: list[str] = Field(min_length=1, max_length=64)
    top_n: int = Field(default=20, ge=1, le=64)
    expected_artifact: str = Field(default="", max_length=100)
    model: str = Field(default="", max_length=160)
    generation: str = Field(default="", max_length=160)
    return_documents: bool = False
    window_budget: int | None = Field(default=None, ge=0, le=48)
    contexts: list[RerankContext] | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def matching_contexts(self):
        if self.contexts is not None and len(self.contexts) != len(self.documents):
            raise ValueError("邻文数量必须与候选相同")
        return self

    @field_validator("documents")
    @classmethod
    def bounded(cls, value):
        if sum(len(text) for text in value) > 192_000 or any(len(text) > 16_000 for text in value):
            raise ValueError("重排候选超过分批上限")
        return value


class DeepRerankRequest(RerankRequest):
    """Explicitly opt into the isolated BGE deep lane."""
    model: str = Field(default="BAAI/bge-reranker-v2-m3", max_length=160)


class ContextOrganizeHit(BaseModel):
    id: str = Field(min_length=1, max_length=160)
    text: str = Field(min_length=1, max_length=16_000)
    before: str = Field(default="", max_length=1000)
    after: str = Field(default="", max_length=1000)
    title: str = Field(default="", max_length=1000)
    page: int | None = Field(default=None, ge=1, le=100_000)


class ContextOrganizeRequest(BaseModel):
    query: str = Field(min_length=1, max_length=8000)
    hits: list[ContextOrganizeHit] = Field(min_length=1, max_length=10)
    model: str = Field(default="ConvMemory-v2", max_length=160)
    expected_artifact: str = Field(default="", max_length=100)
    generation: str = Field(default="", max_length=160)


def selected(role, expected=''):
    if native and (not expected or expected == native.models.get(role,{}).get('artifact_id')):
        return native
    return runtime


def native_call(function, background=False, canceled=None):
    try:
        with native.work_class(background,canceled):
            return function()
    except InferenceError as exc:
        raise HTTPException(exc.status,detail={'code':exc.code,'message':str(exc)}) from exc


@app.middleware('http')
async def local_auth(request: Request, call_next):
    if native:
        import secrets
        configured = os.getenv('STL_NATIVE_API_KEY','')
        supplied = request.headers.get('authorization','').removeprefix('Bearer ')
        if not configured or not secrets.compare_digest(configured,supplied):
            return JSONResponse({'detail':{'code':'unauthorized'}},401)
    return await call_next(request)


# Observe the raw ASGI disconnect before inner middleware/streaming consumers.
app.add_middleware(AdmissionLimit)


def serialized(function):
    if not runtime.lock.acquire(timeout=3):
        raise HTTPException(429, detail={"code": "inference_busy", "message": "本地推理正在处理其他请求。"},
                            headers={"Retry-After": "3"})
    try:
        return function()
    except InferenceError as exc:
        detail = {"code": exc.code, "message": str(exc)}
        if exc.code in {"deep_unavailable", "deep_pending"}:
            detail["status"] = "pending" if exc.code == "deep_pending" else "unavailable"
            detail["stage"] = "deep"
        raise HTTPException(exc.status, detail=detail) from exc
    finally:
        runtime.lock.release()


@app.get("/health")
def health():
    value = native.health() if native else runtime.health()
    return JSONResponse(value, 200 if value["manifest_ready"] else 503)


@app.post("/normalize")
def normalize(request: TextBatch):
    target=selected('embedding',request.expected_artifact)
    def operation():
        target.require('embedding',request.expected_artifact)
        return {'texts':[target.normalize(text) for text in request.texts], 'normalization':target.normalization}
    return native_call(operation) if target is native else serialized(operation)


@app.post("/chunk")
def chunk(request: ChunkRequest):
    target=selected('embedding',request.expected_artifact)
    def operation():
        target.require('embedding',request.expected_artifact)
        return target.chunk(request.text,request.title,request.max_tokens,request.overlap_tokens)
    return native_call(operation) if target is native else serialized(operation)


@app.post("/embed")
def embed(request: EmbedRequest):
    target=selected('embedding',request.expected_artifact)
    operation=lambda: target.embed(request.texts,request.kind,request.expected_artifact)
    return native_call(operation,request.background) if target is native else serialized(operation)


@app.post("/deep-embed")
def deep_embed(request: DeepEmbedRequest):
    return serialized(lambda: runtime.deep_embed(request.texts, request.kind, request.expected_artifact,
                                                request.generation, request.titles))


@app.post("/rerank")
def rerank(request: RerankRequest):
    target=selected('reranker',request.expected_artifact)
    def operation():
        target.require('reranker',request.expected_artifact,model=request.model,generation=request.generation)
        kwargs={}
        if request.contexts is not None:
            kwargs['contexts']=[item.model_dump() for item in request.contexts]
        if request.window_budget is not None:
            kwargs['window_budget']=request.window_budget
        return target.rerank(request.query,request.documents,min(request.top_n,len(request.documents)),request.expected_artifact,**kwargs)
    return native_call(operation) if target is native else serialized(operation)


@app.get('/v1/models')
def models():
    if not native or native.error:
        raise HTTPException(503,detail={'code':'model_missing'})
    spec=native.models['generation']
    return {'object':'list','data':[{'id':spec['backend_id'],'object':'model','owned_by':'local',
        'max_model_len':spec['context_capacity'],'context_length':spec['context_capacity'],
        'stl_identity':native.identity('generation')}]}


@app.post('/v1/chat/completions')
def chat_completions(payload: dict, request: Request):
    if not native:
        raise HTTPException(503,detail={'code':'model_missing'})
    canceled=request.scope['stl.canceled'].is_set
    if payload.get('stream'):
        iterator=native_call(lambda:native.chat_stream(payload),request.headers.get('x-stl-work-class')=='background',canceled)
        async def stream():
            try:
                while True:
                    part=await anyio.to_thread.run_sync(lambda:next(iterator,None))
                    if part is None:break
                    yield part
            finally:
                with anyio.CancelScope(shield=True):
                    await anyio.to_thread.run_sync(iterator.close)
        return StreamingResponse(stream(),media_type='text/event-stream',
            headers={'X-STL-Artifact':native.models.get('generation',{}).get('artifact_id','')})
    return native_call(lambda:native.chat(payload),request.headers.get("x-stl-work-class")=="background",canceled)


@app.get("/deep/status")
def deep_status():
    return JSONResponse(runtime.deep_health(), 200)


@app.post("/deep-rerank")
def deep_rerank(request: DeepRerankRequest):
    def operation():
        return runtime.deep_rerank(
            request.query,
            request.documents,
            min(request.top_n, len(request.documents)),
            model=request.model,
            artifact=request.expected_artifact,
            generation=request.generation,
            contexts=[item.model_dump() for item in request.contexts] if request.contexts is not None else None,
        )
    return serialized(operation)


@app.post("/context-organize")
def context_organize(request: ContextOrganizeRequest):
    # This endpoint deliberately returns a typed 200 envelope for unavailable
    # context models. The caller can keep the original EvidenceSpan ordering
    # without interpreting an unavailable ConvMemory lane as a success.
    return serialized(lambda: runtime.organize_context(
        model=request.model,
        artifact=request.expected_artifact,
        generation=request.generation,
        hits=[item.model_dump() for item in request.hits],
        query=request.query,
    ))


@app.post('/count')
def count_tokens(request: TextBatch):
    if not native:
        raise HTTPException(503,detail={'code':'model_missing'})
    def operation():
        native.require('generation',request.expected_artifact)
        return {**native.identity('generation'),'token_counts':[native.count(text,'generation') for text in request.texts]}
    return native_call(operation)
