"""Verified local oMLX adapter. Business scopes and draft writes stay in Django."""
from contextlib import contextmanager
from contextvars import ContextVar
from collections import deque
import hashlib
import json
import math
import os
from pathlib import Path
import re
import threading
import time
import unicodedata
from urllib.parse import urlsplit

import httpx
from tokenizers import Tokenizer
from runtime import InferenceError, Runtime
from admission import Admission, AdmissionError
from native_manifest import load_manifest, token_batches, NORMALIZATION, PIPELINE
from native.structured_output import require_json_grammar

_background = ContextVar('native_background', default=False)
_canceled = ContextVar('native_canceled', default=None)


class NativeRuntime(Runtime):
    def __init__(self, manifest_path):
        # Do not construct a second model loader: oMLX owns the only MLX process.
        self.manifest_path = manifest_path
        self.models, self.tokenizers, self.completed_roles = {}, {}, set()
        self.file_stats = {}
        self.normalization = NORMALIZATION
        self.error, self.manifest = 'model_missing', {}
        self.lock = threading.RLock()
        self.admission = Admission()
        self.seconds = 120
        self.background_generation_seconds = min(600, max(120,
            int(os.getenv('STL_NATIVE_BACKGROUND_GENERATION_SECONDS','600'))))
        self.next_resource_check = 0.0
        self.rerank_template = None
        self.capacity_verified = False
        self.max_completed_prompt_tokens = 0
        self.backend_context_capacity = 0
        self.backend_status = {}
        self.embedding_dimensions = 1024
        self.base = os.getenv('STL_OMLX_URL','http://127.0.0.1:8092').rstrip('/')
        parsed = urlsplit(self.base)
        if parsed.scheme != 'http' or parsed.hostname not in {'127.0.0.1','localhost','::1'} or parsed.path or parsed.query or parsed.fragment or parsed.username:
            raise ValueError('oMLX must use a dedicated loopback endpoint')
        self.headers = {'Authorization':'Bearer '+os.getenv('STL_OMLX_API_KEY','')}

    def prepare(self):
        try:
            self.manifest = load_manifest(self.manifest_path)
            self.models = self.manifest['models']
            for spec in self.models.values():
                for entry in spec['files']:
                    path=Path(spec['path'])/entry['path']
                    stat=path.stat()
                    self.file_stats[path]=(stat.st_ino,stat.st_size,stat.st_mtime_ns)
            self.error = ''
        except (OSError,ValueError,KeyError,TypeError):
            self.models, self.manifest, self.error = {}, {}, 'model_missing'

    def identity(self, role):
        spec = self.models[role]
        return {key:spec[key] for key in ('model','revision','artifact_id')} | ({'dimensions':1024} if role=='embedding' else {})

    def require(self, role, expected='', *, model='', generation=''):
        if self.error or role not in self.models:
            raise InferenceError('model_missing','原生模型包尚未核对完成。')
        spec = self.models[role]
        # Resolve aliases against the installed manifest before tokenizing, loading, or generating.
        if role == 'generation' and any(re.search(r'(?<![\d.])4(?:\.0+)?b(?![a-z0-9])', str(value), re.I)
                for value in (model, expected, spec.get('model'), spec.get('backend_id'), spec.get('artifact_id'))):
            raise InferenceError('model_disabled', '书库已停用 4B 模型。', 503)
        if expected and expected != spec['artifact_id']:
            raise InferenceError('artifact_mismatch','模型产物与请求不一致。',409)
        if model and model not in {spec['model'],spec['backend_id'],spec['artifact_id']}:
            raise InferenceError('model_mismatch','请求模型未配置。',409)
        # Index generation is a Django identity; one immutable model may serve
        # several compatible generations. Never compare it to a process label.

    def health(self):
        try:
            with httpx.Client(trust_env=False,follow_redirects=False,timeout=1) as client:
                response=client.get(self.base+'/api/status',headers=self.headers)
                data=response.json() if response.status_code==200 else {}
                self.backend_status={key:data.get(key) for key in ('status','version','loaded_models','model_memory_used','model_memory_max','active_requests','waiting_requests')}
        except (httpx.HTTPError,ValueError):
            self.backend_status={}
        # A caller waiting for background recovery must see a fresh sample;
        # the prior request's paused flag otherwise stays true indefinitely.
        try:
            with self.admission.condition:
                self.admission.resources(False)
        except AdmissionError:
            pass
        completed={'embedding','reranker'}<=self.completed_roles
        public_manifest = self.manifest
        return {'status':'ready' if completed and self.backend_status.get('status')=='ok' else 'prepared' if not self.error else 'unavailable',
            'ready':completed and self.backend_status.get('status')=='ok',
            'manifest_ready':not self.error,'error':self.error,'backend':'omlx-mlx-native',
            'runtime_version':'0.7.3','pipeline':PIPELINE,'normalization':NORMALIZATION,
            'pooling':'last_token_l2','document_template':'{title}\n{normalized_text}',
            'document_input':'raw_context_and_text','embedding_dimensions':1024,
            'manifest':public_manifest, 'manifest_hash':self.manifest.get('manifest_hash',''),
            'models':{role:{**self.identity(role),'inference_completed':role in self.completed_roles}
                      for role in self.models}, 'resources':self.admission.last_observation,
            'capacity_verified':self.capacity_verified,
            'backend_context_capacity':self.backend_context_capacity,
            'max_completed_prompt_tokens':self.max_completed_prompt_tokens,
            'request_limits_seconds':{'online':self.seconds,'background_generation':self.background_generation_seconds},
            'backend_status':self.backend_status}

    def tokenizer(self, role):
        with self.lock:
            if role not in self.tokenizers:
                tokenizer = Tokenizer.from_file(str(Path(self.models[role]['path'])/'tokenizer.json'))
                tokenizer.no_truncation(); tokenizer.no_padding()
                self.tokenizers[role] = tokenizer
            return self.tokenizers[role]

    def normalize(self, text):
        text = re.sub(r'(?<=[A-Za-z])-\s*\r?\n\s*(?=[A-Za-z])','',text)
        return re.sub(r'\s+',' ',unicodedata.normalize('NFKC',text)).strip()

    def passage_input(self, text):
        return text

    @contextmanager
    def work_class(self, background=False, canceled=None):
        token = _background.set(background)
        cancel_token = _canceled.set(canceled)
        try:
            yield
        finally:
            _background.reset(token)
            _canceled.reset(cancel_token)

    @contextmanager
    def dispatch(self, deadline, *, background=None, canceled=None):
        background=_background.get() if background is None else background
        canceled=_canceled.get() if canceled is None else canceled
        try:
            with self.admission.slot(background=background, deadline=min(deadline,time.monotonic()+5), canceled=canceled) as observation:
                yield observation
        except AdmissionError as exc:
            raise InferenceError(exc.code,'本机资源暂未满足推理准入条件。',429) from exc

    def check_running(self, deadline, canceled=None):
        canceled=_canceled.get() if canceled is None else canceled
        if canceled and canceled():
            raise InferenceError('inference_canceled','请求已取消。',499)
        if time.monotonic() >= deadline:
            raise InferenceError('inference_timeout','推理已达请求时限。',504)
        # SSE may yield several lines per token; keep cancellation immediate
        # while sampling system counters once per second of active dispatch.
        now=time.monotonic()
        if now < self.next_resource_check:
            return
        self.next_resource_check=now+1
        try:
            with self.admission.condition:
                # The recovery cooldown controls new background admission; an
                # active call still checks actual pressure, swap and footprint.
                self.admission.resources(False)
        except AdmissionError as exc:
            raise InferenceError(exc.code,'本机资源已触发推理保护。',429) from exc

    def verify_backend(self,client):
        for path,expected in self.file_stats.items():
            try:
                stat=path.stat()
            except OSError as exc:
                raise InferenceError('artifact_mismatch','已核对模型文件发生变化。',409) from exc
            if (stat.st_ino,stat.st_size,stat.st_mtime_ns)!=expected:
                raise InferenceError('artifact_mismatch','已核对模型文件发生变化。',409)
        status=client.get(self.base+'/api/status',headers=self.headers)
        models=client.get(self.base+'/v1/models/status',headers=self.headers)
        if status.status_code!=200 or models.status_code!=200 or status.json().get('version')!='0.7.3':
            raise InferenceError('artifact_mismatch','后端运行版本未匹配。',409)
        loaded={row.get('id'):row for row in models.json().get('models',[])}
        for role,spec in self.models.items():
            actual=loaded.get(spec['backend_id'],{})
            if Path(actual.get('model_path','')).resolve()!=Path(spec['path']).resolve():
                raise InferenceError('artifact_mismatch','后端模型目录与清单不一致。',409)
            if role=='generation' and actual.get('model_type')!='llm':
                raise InferenceError('artifact_mismatch','生成模型未使用已配置的纯文本引擎。',409)

    def post(self, path, payload, deadline):
        remaining = deadline-time.monotonic()
        if remaining <= 0:
            raise InferenceError('inference_timeout','推理已达请求时限。',504)
        try:
            with self.dispatch(deadline), httpx.Client(trust_env=False,follow_redirects=False,
                    timeout=httpx.Timeout(min(15,remaining),connect=min(3,remaining))) as client:
                self.check_running(deadline)
                self.verify_backend(client)
                with client.stream('POST',self.base+path,json=payload,headers=self.headers) as response:
                    if response.status_code != 200:
                        message=bytearray()
                        for part in response.iter_bytes():
                            message.extend(part[:max(0,4096-len(message))])
                            if len(message)>=4096: break
                        if any(marker in bytes(message).lower() for marker in
                               (b'prefill memory guard rejected',b'process memory limit exceeded')):
                            raise InferenceError('resource_pressure','当前资源不足以完成该长度的上下文。',429)
                        raise InferenceError('inference_failed','本地模型未完成请求。')
                    body=bytearray()
                    for part in response.iter_bytes():
                        self.check_running(deadline)
                        body.extend(part)
                        if len(body)>4_000_000 or time.monotonic()>deadline:
                            raise InferenceError('inference_timeout','模型响应超出预算。',504)
                    result=json.loads(body)
                    if not isinstance(result,dict):
                        raise ValueError('invalid envelope')
                    if result.get('error'):
                        detail=json.dumps(result['error']).lower()
                        if any(marker in detail for marker in ('prefill memory guard rejected','process memory limit exceeded')):
                            raise InferenceError('resource_pressure','当前资源不足以完成该长度的上下文。',429)
                        raise InferenceError('inference_failed','本地模型未完成请求。')
                    return result
        except httpx.TimeoutException as exc:
            raise InferenceError('inference_timeout','模型连接或响应超时。',504) from exc
        except (httpx.HTTPError,ValueError,TypeError) as exc:
            raise InferenceError('inference_failed','本地模型响应不可用。') from exc

    def embed(self,texts,kind,expected):
        self.require('embedding',expected)
        spec=self.models['embedding']
        prepared=[self.normalize(text) for text in texts]
        if kind=='query':
            prepared=[f'Instruct: {spec["query_instruction"]}\nQuery: {text}' for text in prepared]
        counts=[self.count(text) for text in prepared]
        try:
            batches=list(token_batches(counts))
        except ValueError as exc:
            raise InferenceError('input_too_long','编码文字须先按实际 tokenizer 分块。',422) from exc
        vectors=[None]*len(texts)
        deadline=time.monotonic()+self.seconds
        for indices in batches:
            result=self.post('/v1/embeddings',{'model':spec['backend_id'],'input':[prepared[i] for i in indices],
                'encoding_format':'float','dimensions':1024,'max_length':4096,'truncation':False},deadline)
            data=result.get('data',[])
            if len(data)!=len(indices) or {r.get('index') for r in data}!=set(range(len(indices))):
                raise InferenceError('invalid_output','向量批次顺序无效。')
            for row in data:
                vector=row.get('embedding')
                if (not isinstance(vector,list) or len(vector)!=1024 or
                    any(type(x) not in (int,float) or not math.isfinite(x) for x in vector) or
                    not .995 < sum(x*x for x in vector) < 1.005):
                    raise InferenceError('invalid_output','向量不符合模型契约。')
                vectors[indices[row['index']]]=vector
        self.completed_roles.add('embedding')
        return {**self.identity('embedding'),'dimensions':1024,'vectors':vectors,'token_counts':counts,'truncated':[False]*len(texts)}

    def _rerank_affixes(self):
        # Derive exactly the pinned oMLX template without loading any weights.
        if self.rerank_template is not None:
            return self.rerank_template
        from transformers import AutoTokenizer
        from omlx.models.reranker import MLXRerankerModel
        spec=self.models['reranker']
        tok=AutoTokenizer.from_pretrained(spec['path'],local_files_only=True,trust_remote_code=False)
        yes,no=tok.convert_tokens_to_ids('yes'),tok.convert_tokens_to_ids('no')
        if yes is None or no is None or yes==no or yes==tok.unk_token_id or no==tok.unk_token_id:
            raise InferenceError('artifact_mismatch','重排词元不符合契约。')
        parser=MLXRerankerModel(spec['path'])
        prefix,suffix=parser._extract_causal_lm_affixes(tok)
        self.rerank_template=(tok,len(tok.encode(prefix,add_special_tokens=False))+len(tok.encode(suffix,add_special_tokens=False)))
        return self.rerank_template

    def rerank(self,query,documents,top_n,expected,contexts=None,window_budget=None):
        self.require('reranker',expected)
        if contexts is not None and len(contexts)!=len(documents):
            raise InferenceError('context_budget','邻文与原文数量不一致。',422)
        spec=self.models['reranker']
        tok,affix_tokens=self._rerank_affixes()
        query=self.normalize(query)
        lead=f'<Instruct>: {spec["instruction"]}\n<Query>: {query}\n<Document>: '
        capacity=spec['max_tokens']-affix_tokens
        if len(tok.encode(lead,add_special_tokens=False))>=capacity:
            raise InferenceError('context_budget','完整问题与指令超过重排预算。',422)
        remaining=min(48,window_budget if window_budget is not None else 32)
        windows=[]; pending=deque()
        for index,document in enumerate(documents):
            original=self.normalize(document)
            if contexts is not None:
                original='\n'.join(filter(None,[self.normalize(contexts[index]['before']),original,self.normalize(contexts[index]['after'])]))
            if original: pending.append((index,original,0))
        # One window per candidate before spending another on a long passage.
        # This preserves the eight auxiliary seats under the global window cap.
        while pending and remaining:
            index,original,start=pending.popleft()
            low,high=start+1,len(original); end=start
            while low<=high:
                middle=(low+high)//2
                if len(tok.encode(lead+original[start:middle],add_special_tokens=False))<=capacity:
                    end,low=middle,middle+1
                else: high=middle-1
            if end<=start: continue
            windows.append((index,original[start:end],end<len(original)))
            remaining-=1
            if end<len(original):
                overlap=min(128,(end-start)//4)
                pending.append((index,original,end-overlap))
        results={}; deadline=time.monotonic()+self.seconds
        for offset in range(0,len(windows),4):
            batch=windows[offset:offset+4]
            output=self.post('/v1/rerank',{'model':spec['backend_id'],'query':query,
                'documents':[w[1] for w in batch],'instruction':spec['instruction'],
                'max_length':spec['max_tokens'],'top_n':len(batch),'return_documents':False},deadline)
            ranked=output.get('results',[])
            if len(ranked)!=len(batch) or {r.get('index') for r in ranked}!=set(range(len(batch))):
                raise InferenceError('invalid_output','重排批次映射无效。')
            for row in ranked:
                index,part,truncated=batch[row['index']]; score=row.get('relevance_score')
                if type(score) not in (int,float) or not math.isfinite(score) or not 0<=score<=1:
                    raise InferenceError('invalid_output','重排分值无效。')
                prior=results.setdefault(index,{'index':index,'relevance_score':score,'windows':0,'truncated':False})
                prior.update(relevance_score=max(prior['relevance_score'],score),windows=prior['windows']+1,
                    truncated=prior['truncated'] or truncated)
        self.completed_roles.add('reranker')
        return {**self.identity('reranker'),'results':sorted(results.values(),key=lambda r:(-r['relevance_score'],r['index']))[:top_n],
            'windows_executed':len(windows),'query_truncated':False,'window_budget':window_budget,
            **({'context_policy':'adjacent-evidence-v1'} if contexts is not None else {})}

    def prepare_chat(self,payload):
        self.require('generation',payload.get('expected_artifact',''),model=payload.get('model',''))
        spec=self.models['generation']
        allowed={'model','messages','tools','tool_choice','parallel_tool_calls','temperature','top_p','max_tokens',
                 'stream','stream_options','stop','seed','response_format','chat_template_kwargs','expected_artifact',
                 'max_completion_tokens','reasoning_effort','enable_thinking','thinking_budget',
                 'presence_penalty','frequency_penalty','top_k','min_p','repetition_penalty','n','user'}
        if set(payload)-allowed or not isinstance(payload.get('messages'),list) or not payload['messages']:
            raise InferenceError('invalid_request','生成请求字段无效。',422)
        for message in payload['messages']:
            if not isinstance(message,dict) or message.get('role') not in {'system','developer','user','assistant','tool'} or not isinstance(message.get('content',''),(str,type(None))):
                raise InferenceError('invalid_request','当前候选仅支持文本消息。',422)
        if payload.get('n',1)!=1:
            raise InferenceError('invalid_request','每次请求仅允许一个生成序列。',422)
        if 'max_tokens' in payload and 'max_completion_tokens' in payload:
            raise InferenceError('invalid_request','输出预算不能重复指定。',422)
        output=payload.get('max_tokens',payload.get('max_completion_tokens',1024))
        if type(output) is not int or not 1<=output<=8192:
            raise InferenceError('context_budget','输出预算无效。',422)
        payload={k:v for k,v in payload.items() if k not in {'expected_artifact','max_completion_tokens','n','user'}}
        payload.update(model=spec['backend_id'],max_tokens=output)
        template=dict(payload.get('chat_template_kwargs') or {})
        for key in ('enable_thinking','reasoning_effort'):
            if key in payload:
                if key in template and template[key]!=payload[key]:
                    raise InferenceError('invalid_request','模板参数冲突。',422)
                template[key]=payload[key]
        template.setdefault('enable_thinking',False)
        payload['chat_template_kwargs']=template
        # Explicit grammar failure is preferable to silently unenforced JSON.
        # Include the original format/schema instruction before counting. With
        # grammar, oMLX injects no further prompt; count and generation agree.
        try:
            payload=require_json_grammar(payload)
        except (ValueError, AttributeError) as exc:
            raise InferenceError('invalid_request','JSON 输出约束无效。',422) from exc
        started=time.monotonic()
        deadline=started+self.seconds
        # oMLX's tokenize route uses the same tools/template preparation as chat.
        count=self.post('/v1/tokenize',{k:v for k,v in payload.items() if k in
            {'model','messages','tools','chat_template_kwargs'}},deadline)
        tokens=count.get('count')
        actual=count.get('max_model_len')
        if type(tokens) is not int or type(actual) is not int or actual<spec['context_capacity']:
            raise InferenceError('context_budget','服务实际容量尚未满足 64K 契约。',422)
        if tokens+output>min(actual,spec['context_capacity']):
            raise InferenceError('context_budget','历史、工具、证据与输出总量超过实际容量。',422)
        self.backend_context_capacity=actual
        if _background.get():
            deadline=started+self.background_generation_seconds
        return payload,deadline

    def chat(self,payload):
        payload,deadline=self.prepare_chat(payload)
        result=self.post('/v1/chat/completions',payload,deadline)
        tokens=(result.get('usage') or {}).get('prompt_tokens',0)
        choices=result.get('choices') or []
        if type(tokens) is int and choices and all(choice.get('finish_reason')=='stop' for choice in choices):
            self.max_completed_prompt_tokens=max(self.max_completed_prompt_tokens,tokens)
            self.capacity_verified=self.max_completed_prompt_tokens>=60000
        result['stl_identity']=self.identity('generation')
        self.completed_roles.add('generation')
        return result

    def chat_stream(self,payload):
        payload,deadline=self.prepare_chat(payload)
        background=_background.get()
        canceled=_canceled.get()
        def generate():
            # The slot stays owned through streaming; disconnect closes the
            # upstream response. No interrupt of another request or model unload.
            # Streaming next()/close() may run in different worker contexts;
            # carry request state explicitly instead of holding ContextVar tokens.
            with self.dispatch(deadline,background=background,canceled=canceled), httpx.Client(trust_env=False,follow_redirects=False,
                    timeout=httpx.Timeout(15,connect=3)) as client:
                try:
                    self.check_running(deadline,canceled)
                    self.verify_backend(client)
                    with client.stream('POST',self.base+'/v1/chat/completions',json=payload,headers=self.headers) as response:
                        if response.status_code!=200: raise ValueError('upstream failure')
                        for line in response.iter_lines():
                            self.check_running(deadline,canceled)
                            yield (line+'\n').encode()
                    self.completed_roles.add('generation')
                except (httpx.HTTPError,ValueError,InferenceError) as exc:
                    if canceled and canceled():
                        return
                    code=exc.code if isinstance(exc,InferenceError) else 'inference_timeout' if isinstance(exc,httpx.TimeoutException) else 'inference_failed'
                    yield ('data: '+json.dumps({'error':{'code':code}})+'\n\ndata: [DONE]\n\n').encode()
        return generate()
