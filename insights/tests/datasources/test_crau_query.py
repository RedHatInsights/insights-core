import json

import pytest

from collections import defaultdict
from unittest.mock import Mock

from insights.core import filters
from insights.core.context import HostContext
from insights.core.exceptions import SkipComponent
from insights.core.spec_factory import DatasourceProvider
from insights.specs import Specs
from insights.specs.datasources.crau_query import (
    MAX_ITEMS,
    _iter_contexts,
    _iter_items,
    latest_audit_log,
)

RELATIVE_PATH = 'insights_datasources/crau_query'

# The worked example from the spec review: a root context with one
# matching event, one matching span holding a non-matching nested span,
# and one non-matching sibling span.
REVIEW_EXAMPLE = """
[
    {
        "context": "ab3009a2961caabd59fca42c493774b2",
        "origin": "636e5c8305bb686f2c5a3c73fa04c190aaf084e1",
        "executable": "gnutls-cli",
        "start": 1796901559.5847092,
        "end": 1796901559.5847092,
        "events": {
            "name": "tls::handshake_client",
            "tls::protocol_version": 771
        },
        "spans": [
            {
                "context": "edbca1e04892bb7716be18e5d7958b77",
                "origin": "636e5c8305bb686f2c5a3c73fa04c190aaf084e1",
                "executable": "gnutls-cli",
                "start": 1796901559.5967236,
                "end": 1796901559.5967236,
                "events": {
                    "name": "tls::verify",
                    "tls::signature_algorithm": 1027
                },
                "spans": [
                    {
                        "context": "c2ad7cc8e379b76e6c268a79740ccc9d",
                        "origin": "636e5c8305bb686f2c5a3c73fa04c190aaf084e1",
                        "executable": "gnutls-cli",
                        "start": 1796901559.5967517,
                        "end": 1796901559.5967517,
                        "events": {
                            "name": "pk::verify",
                            "pk::algorithm": "EC/ECDSA",
                            "pk::curve": "SECP256R1",
                            "pk::hash": "SHA256"
                        }
                    }
                ]
            },
            {
                "context": "882ec752be1c9ba0b39036162810474f",
                "origin": "636e5c8305bb686f2c5a3c73fa04c190aaf084e1",
                "executable": "gnutls-cli",
                "start": 1796901559.5973613,
                "end": 1796901559.5973613,
                "events": {
                    "name": "pk::generate",
                    "pk::algorithm": "ECDH (X25519)"
                }
            }
        ]
    }
]
""".strip()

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


def _broker(content, rc=0):
    ctx = Mock(spec=HostContext)
    lines = content.splitlines() if content else []
    ctx.shell_out = Mock(return_value=(rc, lines))
    return {HostContext: ctx}


def _records(result):
    return [json.loads(line) for line in result.content]


@pytest.fixture(autouse=True)
def teardown_filters():
    filters.FILTERS = defaultdict(dict)
    filters._CACHE.clear()
    yield
    filters.FILTERS = defaultdict(dict)
    filters._CACHE.clear()


def test_no_filters():
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker(CRAU_QUERY_RAW))


def test_root_context_matched():
    # only the root context matches; every span is a separate record,
    # so nothing else is recorded
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 770')
    result = latest_audit_log(_broker(CRAU_QUERY_RAW))
    assert isinstance(result, DatasourceProvider)
    assert result.relative_path == RELATIVE_PATH
    records = _records(result)
    assert len(records) == 1
    assert records[0]['context'] == '68a2e60f95765e29fbb951313e873079'
    assert records[0]['executable'] == 'gnutls-cli'
    assert records[0]['events']['tls::protocol_version'] == 770
    assert records[0]['parent'] is None
    # one record per line, no line exceeds the cleaner's limit
    assert all(len(line) < 1048576 for line in result.content)


def test_root_context_and_span_matched():
    # the worked example from the review: with both filters, the root
    # context and the tls::verify span are recorded, while the nested
    # pk::verify span and the pk::generate span are not
    filters.add_filter(
        Specs.crau_query,
        ['"tls::protocol_version": 771', '"tls::signature_algorithm": 1027'],
    )
    result = latest_audit_log(_broker(REVIEW_EXAMPLE))
    records = _records(result)
    assert len(records) == 2
    assert records[0]['context'] == 'ab3009a2961caabd59fca42c493774b2'
    assert records[0]['parent'] is None
    assert records[1]['context'] == 'edbca1e04892bb7716be18e5d7958b77'
    assert records[1]['parent'] == 'ab3009a2961caabd59fca42c493774b2'
    assert records[1]['events']['tls::signature_algorithm'] == 1027
    recorded = [r['context'] for r in records]
    assert 'c2ad7cc8e379b76e6c268a79740ccc9d' not in recorded
    assert '882ec752be1c9ba0b39036162810474f' not in recorded


def test_span_matched_without_parent():
    # a matching span is recorded even when its parent does not match
    filters.add_filter(Specs.crau_query, '"tls::signature_algorithm": 1027')
    result = latest_audit_log(_broker(REVIEW_EXAMPLE))
    records = _records(result)
    assert len(records) == 1
    assert records[0]['context'] == 'edbca1e04892bb7716be18e5d7958b77'
    # the parent id is kept even though the parent is not recorded
    assert records[0]['parent'] == 'ab3009a2961caabd59fca42c493774b2'


def test_no_matched_record():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 999')
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker(CRAU_QUERY_RAW))


def test_latest_records_kept_on_cap():
    # 250 matching contexts: the newest 200 are recorded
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
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 772')
    result = latest_audit_log(_broker(json.dumps(contexts)))
    records = _records(result)
    assert len(records) == MAX_ITEMS
    assert records[0]['context'] == 'c249'
    assert records[-1]['context'] == 'c50'
    assert 'c49' not in [r['context'] for r in records]


def test_cap_counts_only_matched_records():
    # 100 contexts without a match precede 150 matching spans: the cap
    # applies to the records that match, not to the raw contexts
    contexts = [
        {
            'context': 'd%d' % i,
            'origin': '63cbea55b45c409d713de2b5da007ec4a717acd9',
            'executable': 'curl',
            'start': float(i),
            'end': float(i),
            'events': {'name': 'tls::handshake_client', 'tls::protocol_version': 771},
            'spans': [
                {
                    'context': 'e%d' % i,
                    'origin': '63cbea55b45c409d713de2b5da007ec4a717acd9',
                    'executable': 'curl',
                    'start': float(i),
                    'end': float(i),
                    'events': {'name': 'pk::derive', 'pk::algorithm': 'X25519'},
                }
            ],
        }
        for i in range(100)
    ]
    # only the pk::derive spans match
    filters.add_filter(Specs.crau_query, '"pk::algorithm": "X25519"')
    result = latest_audit_log(_broker(json.dumps(contexts)))
    records = _records(result)
    assert len(records) == 100
    assert all(r['events']['name'] == 'pk::derive' for r in records)
    # newest first
    assert records[0]['context'] == 'e99'


def test_empty_log():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 772')
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker('[]'))


def test_empty_output():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 772')
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker(None))


def test_command_failed():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 772')
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker(CRAU_QUERY_RAW, rc=1))


def test_invalid_json():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 772')
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker(INVALID_JSON))


def test_not_a_list():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 772')
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker(NOT_A_LIST))


def test_not_objects():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 772')
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker('[1, 2]'))
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker('[null]'))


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


def test_iter_items_flattens_tree():
    context = json.loads(REVIEW_EXAMPLE)[0]
    items = list(_iter_items(context))
    assert len(items) == 4
    # the root has no parent, spans point at their enclosing span
    assert items[0]['context'] == 'ab3009a2961caabd59fca42c493774b2'
    assert items[0]['parent'] is None
    assert items[1]['context'] == 'edbca1e04892bb7716be18e5d7958b77'
    assert items[1]['parent'] == 'ab3009a2961caabd59fca42c493774b2'
    assert items[2]['context'] == 'c2ad7cc8e379b76e6c268a79740ccc9d'
    assert items[2]['parent'] == 'edbca1e04892bb7716be18e5d7958b77'
    assert items[3]['context'] == '882ec752be1c9ba0b39036162810474f'
    assert items[3]['parent'] == 'ab3009a2961caabd59fca42c493774b2'
    # no nested spans are left in the flattened records
    assert all('spans' not in item for item in items)


def test_iter_items_without_spans():
    context = {
        'context': 'leaf',
        'origin': '63cbea55b45c409d713de2b5da007ec4a717acd9',
        'executable': 'gnutls-cli',
        'start': 1790151001.942579,
        'end': 1790151001.942579,
        'events': {'name': 'tls::handshake_client'},
    }
    items = list(_iter_items(context))
    assert len(items) == 1
    assert items[0]['parent'] is None
