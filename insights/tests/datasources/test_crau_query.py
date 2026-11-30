import json

import pytest

from unittest.mock import Mock

from insights.core.exceptions import SkipComponent
from insights.core.spec_factory import DatasourceProvider
from insights.specs.datasources.crau_query import (
    MAX_ITEMS,
    LocalSpecs,
    _iter_contexts,
    _prune,
    latest_audit_log,
)

RELATIVE_PATH = 'insights_datasources/crau_query'

CRAU_QUERY_RAW = """
[
    {
        "context": "68a2e60f95765e29fbb951313e873079",
        "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9",
        "executable": "gnutls-cli",
        "start": 1790151001.942579,
        "end": 1790151001.942579,
        "events": {
            "name": "tls::handshake_client",
            "tls::protocol_version": 770
        }
    },
    {
        "context": "9af3939c1656ed52233d86128e2588fd",
        "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9",
        "executable": "gnutls-serv",
        "start": 1790151002.9429486,
        "end": 1790151002.9429486,
        "events": {
            "name": "tls::handshake_server",
            "tls::protocol_version": 772
        },
        "spans": [
            {
                "context": "5b37bf7a8ee8db80561700d67c2925e5",
                "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9",
                "executable": "gnutls-serv",
                "start": 1790151002.94301,
                "end": 1790151002.94305,
                "events": {
                    "name": "tls::key_exchange",
                    "tls::curve": "x25519"
                }
            }
        ]
    }
]
""".strip()

INVALID_JSON = """
crau-query: error
""".strip()

NOT_A_LIST = """
{"context": "68a2e60f95765e29fbb951313e873079"}
""".strip()


def _broker(content):
    raw = Mock()
    raw.content = content.splitlines() if content else []
    return {LocalSpecs.crau_query_raw: raw}


def test_latest_audit_log():
    result = latest_audit_log(_broker(CRAU_QUERY_RAW))
    assert isinstance(result, DatasourceProvider)
    assert result.relative_path == RELATIVE_PATH
    kept = json.loads('\n'.join(result.content))
    # all items kept, sorted from the latest context
    assert len(kept) == 2
    assert kept[0]['context'] == '9af3939c1656ed52233d86128e2588fd'
    assert kept[0]['events']['tls::protocol_version'] == 772
    assert len(kept[0]['spans']) == 1
    assert kept[1]['context'] == '68a2e60f95765e29fbb951313e873079'
    assert 'spans' not in kept[1]


def test_latest_audit_log_cap():
    contexts = [
        {
            'context': 'c%d' % i,
            'origin': '63cbea55b45c409d713de2b5da007ec4a717acd9',
            'executable': 'gnutls-cli',
            'start': float(i),
            'end': float(i),
            'events': {'name': 'tls::handshake_client', 'tls::protocol_version': 772},
        }
        for i in range(250)
    ]
    result = latest_audit_log(_broker(json.dumps(contexts)))
    kept = json.loads('\n'.join(result.content))
    # capped at 200 items, the latest 200 contexts
    assert len(kept) == MAX_ITEMS
    assert kept[0]['context'] == 'c249'
    assert kept[-1]['context'] == 'c50'
    assert 'c49' not in [c['context'] for c in kept]


def test_latest_audit_log_empty_log():
    result = latest_audit_log(_broker('[]'))
    assert isinstance(result, DatasourceProvider)
    assert json.loads('\n'.join(result.content)) == []


def test_latest_audit_log_empty_output():
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker(None))


def test_latest_audit_log_invalid_json():
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker(INVALID_JSON))


def test_latest_audit_log_not_a_list():
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker(NOT_A_LIST))


def test_latest_audit_log_not_objects():
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker('[1, 2]'))
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker('[null]'))


def test_latest_audit_log_multiline_output():
    # one context per line, so no line exceeds the cleaner's limit
    result = latest_audit_log(_broker(CRAU_QUERY_RAW))
    assert result.content[0] == '['
    assert result.content[-1] == ']'
    assert len(result.content) == 4
    assert all(len(line) < 1048576 for line in result.content)
    kept = json.loads('\n'.join(result.content))
    assert len(kept) == 2


def test_iter_contexts():
    assert list(_iter_contexts('[1, 2]')) == [1, 2]
    assert list(_iter_contexts('[ {"a": 1}, [] ]')) == [{'a': 1}, []]
    assert list(_iter_contexts('[]')) == []
    assert list(_iter_contexts('  [ ]  ')) == []


def test_iter_contexts_malformed():
    with pytest.raises(ValueError):
        list(_iter_contexts('{"a": 1}'))
    with pytest.raises(ValueError):
        list(_iter_contexts('[1, 2'))
    with pytest.raises(ValueError):
        list(_iter_contexts('[1 2]'))


def test_prune_nested_budget():
    spans = [
        {
            'context': 'parent',
            'events': {'name': 'tls::handshake'},
            'spans': [
                {'context': 'child%d' % i, 'events': {'name': 'tls::key_exchange'}}
                for i in range(5)
            ],
        },
    ]
    kept, used = _prune(spans, 3)
    # the parent and its first two children fit the budget
    assert used == 3
    assert len(kept) == 1
    assert kept[0]['context'] == 'parent'
    assert [s['context'] for s in kept[0]['spans']] == ['child0', 'child1']


def test_prune_no_spans_key():
    spans = [{'context': 'leaf', 'events': {'name': 'tls::handshake'}}]
    kept, used = _prune(spans, 10)
    assert used == 1
    assert kept == spans
    assert 'spans' not in kept[0]


def test_prune_zero_budget():
    kept, used = _prune([{'context': 'a'}, {'context': 'b'}], 0)
    assert kept == []
    assert used == 0
