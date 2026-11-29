"""Private observation of real candidate HTTP traffic, before schema validation."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
from uuid import uuid4

from candidate_endpoint import loopback_url
from candidate_run_state import write_receipt


class HTTPReceipts:
    def __init__(self, lab, api_url, lineage, model_identity):
        self.lab = Path(lab)
        self.api_url = loopback_url(api_url, '/v1')
        self.lineage, self.model_identity = lineage, model_identity
        self.calls = []
        self.pending = {}

    def body(self, observation_id, direction, raw):
        folder = self.lab / 'c-http-receipts'
        folder.mkdir(exist_ok=True, mode=0o700)
        path = folder / f'{observation_id}.{direction}.body'
        with path.open('xb') as stream:
            stream.write(raw)
        path.chmod(0o400)
        return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}

    def request(self, request):
        if str(request.url) not in {self.api_url + '/chat/completions', self.api_url + '/models'}:
            raise ValueError('Candidate HTTP observer refused an unexpected endpoint')
        observation_id = str(uuid4())
        raw = request.read()
        call = {'observation_id': observation_id, 'lineage': self.lineage,
            'configured_model_identity': self.model_identity,
            'method': request.method, 'url': str(request.url),
            'observed_at': datetime.now(timezone.utc).isoformat(),
            'request_id_header': request.headers.get('x-request-id'),
            'request_body': self.body(observation_id, 'request', raw)}
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            payload = None
        call['request_model'] = payload.get('model') if isinstance(payload, dict) else None
        reference = write_receipt(self.lab, 'candidate-http-request', call)
        self.pending[id(request)] = (call, reference, time.monotonic())
        self.calls.append({'observation_id': observation_id, 'request': reference, 'response': None})

    def response(self, response):
        call, request_ref, started = self.pending[id(response.request)]
        metadata = {'observation_id': call['observation_id'], 'lineage': self.lineage,
            'configured_model_identity': self.model_identity, 'request': request_ref,
            'status_code': response.status_code,
            'response_request_id_header': response.headers.get('x-request-id')}
        try:
            raw = response.read()  # Real httpx response; retain before AIClient parses or validates it.
        except Exception as exc:
            metadata.update(read_error=type(exc).__name__, complete_body_observed=False)
            reference = write_receipt(self.lab, 'candidate-http-response-incomplete', metadata)
            next(r for r in self.calls if r['observation_id'] == call['observation_id'])['response'] = reference
            raise
        metadata.update(response_body=self.body(call['observation_id'], 'response', raw),
            complete_body_observed=True, elapsed_ms=round((time.monotonic() - started) * 1000))
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            payload = None
        if isinstance(payload, dict):
            choices = payload.get('choices')
            metadata.update(response_id=payload.get('id'), response_model=payload.get('model'), usage=payload.get('usage'),
                finish_reasons=[choice.get('finish_reason') for choice in choices if isinstance(choice, dict)]
                    if isinstance(choices, list) else None)
        else:
            metadata.update(response_id=None, response_model=None, usage=None, finish_reasons=None)
        reference = write_receipt(self.lab, 'candidate-http-response', metadata)
        next(r for r in self.calls if r['observation_id'] == call['observation_id'])['response'] = reference

    def attach(self, client):
        client.event_hooks['request'].append(self.request)
        client.event_hooks['response'].append(self.response)
        return client


@contextmanager
def observe_ai_client(lab, api_url, lineage, model_identity):
    from ingestion.services.ai_client import AIClient
    recorder = HTTPReceipts(lab, api_url, lineage, model_identity)
    original = AIClient._http_client

    def observed(instance, **kwargs):
        client = original(instance, **kwargs)  # Keep the real configured transport and all existing hooks.
        if instance.config.profile_key != model_identity['profile_key']:
            client.close()
            raise ValueError('Unexpected profile in candidate HTTP observation window')
        return recorder.attach(client)

    AIClient._http_client = observed
    try:
        yield recorder
    finally:
        AIClient._http_client = original
        recorder.receipt = write_receipt(lab, 'candidate-http-observation', {
            'lineage': lineage, 'model_identity': model_identity, 'calls': recorder.calls,
            'transport_replaced': False, 'response_repaired': False,
            'response_not_observed_ids': [r['observation_id'] for r in recorder.calls if r['response'] is None],
            'credential_headers_saved': False})
