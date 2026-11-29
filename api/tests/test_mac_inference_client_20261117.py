"""Exercise the real maintenance helper boundary before a stub HTTP response."""
from contextlib import nullcontext
from unittest.mock import Mock
import httpx
import pytest

from common import on_demand
from catalog.services import discovery_inference as client


@pytest.mark.parametrize('interactive',[False,True])
def test_actual_maintenance_helper_signature_is_preserved(monkeypatch,settings,interactive):
    settings.NAS_ON_DEMAND_ENABLED=False
    settings.DISCOVERY_INFERENCE_URL='http://127.0.0.1:8093'
    settings.DISCOVERY_INFERENCE_ALLOWED_HOSTS='127.0.0.1'
    helper=Mock(wraps=on_demand.ensure_service)
    monkeypatch.setattr(on_demand,'ensure_service',helper)
    real_client=httpx.Client
    monkeypatch.setattr(client.httpx,'Client',lambda **kwargs:real_client(
        transport=httpx.MockTransport(lambda request:httpx.Response(200,json={'texts':['question']})),**kwargs))
    context={}
    with client.interactive_inference(context) if interactive else nullcontext():
        # Do not pass transport: that would bypass ensure_service in _request.
        assert client.normalize_texts(['question'],expected_artifact='test-embed')['texts']==['question']
    helper.assert_called_once_with('inference',url='http://127.0.0.1:8093')
    if interactive:
        assert context['inference_budget']['calls']==1
        assert not context['inference_budget']['unavailable']


def test_resource_refusal_keeps_cause_and_stops_optional_calls(monkeypatch,settings):
    settings.NAS_ON_DEMAND_ENABLED=False
    settings.DISCOVERY_INFERENCE_URL='http://127.0.0.1:8093'
    settings.DISCOVERY_INFERENCE_ALLOWED_HOSTS='127.0.0.1'
    requests=[]
    def response(request):
        requests.append(request)
        return httpx.Response(429,json={'detail':{'code':'resource_pressure','message':'private message'}})
    real_client=httpx.Client
    monkeypatch.setattr(client.httpx,'Client',lambda **kwargs:real_client(transport=httpx.MockTransport(response),**kwargs))
    context={}
    with client.interactive_inference(context):
        with pytest.raises(client.DiscoveryInferenceError) as caught:client.normalize_texts(['question'])
        assert caught.value.code=='resource_pressure' and 'private message' not in str(caught.value)
        with pytest.raises(client.DiscoveryInferenceError):client.normalize_texts(['again'])
    assert len(requests)==1 and context['inference_budget']['unavailable']
