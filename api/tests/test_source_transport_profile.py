"""An explicit source wire protocol must survive the stored profile intact."""
from dataclasses import replace

import pytest

from common.ai_runtime import AIRuntimeProfileError, validate_runtime_profile
from catalog.services.intelligence_provider import identity
from tests.test_ai_client import config


def profile(reasoning):
    return validate_runtime_profile({'key': 'source-wire', 'capability': 'curation_reasoning',
        'provider': 'openai_compatible', 'model': 'fixture', 'reasoning': reasoning})


def test_explicit_protocol_survives_storage_and_changes_execution_identity():
    old = {'evidence_mode': 'source_span_ids_v2'}
    reasoning = {**old, 'source_transport': 'source_spans_page_pairs_v1'}
    assert profile(reasoning).reasoning == reasoning
    assert profile(old).reasoning == old
    assert identity(replace(config(), reasoning=reasoning)) != identity(replace(config(), reasoning=old))


@pytest.mark.parametrize('value', [None, True, [], {}, 'unknown', ' source_spans_page_pairs_v1 '])
def test_invalid_protocol_is_rejected_before_storage(value):
    with pytest.raises(AIRuntimeProfileError, match='source_transport'):
        profile({'source_transport': value})


def test_protocol_is_not_silently_dropped_or_aliased():
    previous = {f'legacy_{i}': i for i in range(11)}
    setting = {'source_transport': 'source_spans_page_pairs_v1'}
    assert profile({**previous, **setting}).reasoning == {**previous, **setting}
    with pytest.raises(AIRuntimeProfileError, match='12'):
        profile({**previous, 'legacy_11': 11, **setting})
    with pytest.raises(AIRuntimeProfileError, match='source_transport'):
        profile({' source_transport ': 'source_spans_page_pairs_v1'})
    with pytest.raises(AIRuntimeProfileError, match='source_transport'):
        profile({**setting, ' source_transport ': 'source_spans_page_pairs_v1'})
