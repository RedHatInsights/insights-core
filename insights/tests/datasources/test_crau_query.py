import json

import pytest

from collections import defaultdict
from unittest.mock import Mock

from insights.core import filters
from insights.core.exceptions import SkipComponent
from insights.core.spec_factory import DatasourceProvider
from insights.specs import Specs
from insights.specs.datasources.crau_query import (
    MAX_ITEMS,
    LocalSpecs,
    _count,
    _filtered,
    _truncate,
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


def _broker(content):
    # split=False delivers the command output as a single string
    raw = Mock()
    raw.content = content
    return {LocalSpecs.crau_query_raw: raw}


def _records(result):
    return [json.loads(line) for line in result.content if line.strip()]


@pytest.fixture(autouse=True)
def teardown_filters():
    filters.FILTERS = defaultdict(dict)
    filters._CACHE.clear()
    yield
    filters.FILTERS = defaultdict(dict)
    filters._CACHE.clear()


def test_latest_audit_log_no_filters():
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker(CRAU_QUERY_RAW))


def test_latest_audit_log_root_context_matched():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 770')
    result = latest_audit_log(_broker(CRAU_QUERY_RAW))
    assert isinstance(result, DatasourceProvider)
    assert result.relative_path == RELATIVE_PATH
    kept = _records(result)
    # only the matching root context is recorded, without spans
    assert len(kept) == 1
    assert kept[0]['context'] == '68a2e60f95765e29fbb951313e873079'
    assert kept[0]['events']['tls::protocol_version'] == 770
    assert 'spans' not in kept[0]


def test_latest_audit_log_review_example():
    # the worked example from the review: with both filters, the root
    # context and the tls::verify span are recorded, the nested pk::verify
    # span and the pk::generate span are dropped
    filters.add_filter(
        Specs.crau_query,
        ['"tls::protocol_version": 771', '"tls::signature_algorithm": 1027'],
    )
    result = latest_audit_log(_broker(REVIEW_EXAMPLE))
    kept = _records(result)
    assert len(kept) == 1
    root = kept[0]
    assert root['context'] == 'ab3009a2961caabd59fca42c493774b2'
    assert len(root['spans']) == 1
    span = root['spans'][0]
    assert span['context'] == 'edbca1e04892bb7716be18e5d7958b77'
    assert span['events']['tls::signature_algorithm'] == 1027
    assert 'spans' not in span
    recorded = [root['context'], span['context']]
    assert 'c2ad7cc8e379b76e6c268a79740ccc9d' not in recorded
    assert '882ec752be1c9ba0b39036162810474f' not in recorded


def test_latest_audit_log_span_matched_without_parent_match():
    # a matching span keeps its ancestors as containers, even when the
    # ancestors themselves do not match any filter
    filters.add_filter(Specs.crau_query, '"pk::algorithm": "EC/ECDSA"')
    result = latest_audit_log(_broker(REVIEW_EXAMPLE))
    kept = _records(result)
    assert len(kept) == 1
    root = kept[0]
    assert root['context'] == 'ab3009a2961caabd59fca42c493774b2'
    verify = root['spans'][0]
    assert verify['context'] == 'edbca1e04892bb7716be18e5d7958b77'
    assert verify['spans'][0]['events']['pk::algorithm'] == 'EC/ECDSA'
    # the non-matching sibling span is dropped
    assert len(root['spans']) == 1


def test_latest_audit_log_no_matched_record():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 999')
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker(CRAU_QUERY_RAW))


def test_latest_audit_log_cap():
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
    kept = _records(result)
    assert len(kept) == MAX_ITEMS
    assert kept[0]['context'] == 'c249'
    assert kept[-1]['context'] == 'c50'
    assert 'c49' not in [c['context'] for c in kept]


def test_latest_audit_log_cap_truncates_tree():
    # 199 matching single-item contexts (newest first), then the oldest
    # context whose tree holds 4 matching items: only the root of the
    # tree fits the remaining budget of 1 and its spans are cut
    def context(cid, start, extra_spans=0):
        return {
            'context': cid,
            'origin': '63cbea55b45c409d713de2b5da007ec4a717acd9',
            'executable': 'curl',
            'start': float(start),
            'end': float(start),
            'events': {'name': 'tls::handshake_client', 'tls::protocol_version': 771},
            'spans': [
                {
                    'context': '%s_%d' % (cid, j),
                    'origin': '63cbea55b45c409d713de2b5da007ec4a717acd9',
                    'executable': 'curl',
                    'start': float(start),
                    'end': float(start),
                    'events': {'name': 'pk::derive', 'pk::algorithm': 'X25519'},
                }
                for j in range(extra_spans)
            ],
        }

    contexts = [context('s%d' % i, i) for i in range(1, 200)]
    contexts.append(context('big', 0, extra_spans=3))
    filters.add_filter(
        Specs.crau_query,
        ['"tls::protocol_version": 771', '"pk::algorithm": "X25519"'],
    )
    result = latest_audit_log(_broker(json.dumps(contexts)))
    kept = _records(result)
    assert len(kept) == MAX_ITEMS
    assert sum(_count(c) for c in kept) == MAX_ITEMS
    truncated = kept[-1]
    assert truncated['context'] == 'big'
    assert 'spans' not in truncated


def test_latest_audit_log_empty_log():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 772')
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker('[]'))


def test_latest_audit_log_empty_output():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 772')
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker(None))


def test_latest_audit_log_invalid_json():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 772')
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker(INVALID_JSON))


def test_latest_audit_log_not_a_list():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 772')
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker(NOT_A_LIST))


def test_latest_audit_log_not_objects():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 772')
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker('[1, 2]'))
    with pytest.raises(SkipComponent):
        latest_audit_log(_broker('[null]'))


def test_latest_audit_log_json_lines_output():
    # one independent JSON context per line, without any array wrapper:
    # a line dropped by the analysis-phase filtering removes only its own
    # context and never malforms the output
    filters.add_filter(
        Specs.crau_query,
        ['"tls::protocol_version": 770', '"tls::curve": "x25519"'],
    )
    result = latest_audit_log(_broker(CRAU_QUERY_RAW))
    assert len(result.content) == 2
    assert all(line.startswith('{') and line.endswith('}') for line in result.content)
    assert all(json.loads(line) for line in result.content)
    assert all(len(line) < 1048576 for line in result.content)
    kept = _records(result)
    # the 770 context matches directly; the 772 context is kept as the
    # ancestor of its matching key_exchange span
    assert len(kept) == 2
    assert kept[0]['context'] == '9af3939c1656ed52233d86128e2588fd'
    assert kept[0]['spans'][0]['events']['tls::curve'] == 'x25519'
    assert kept[1]['events']['tls::protocol_version'] == 770


def test_latest_audit_log_cap_drops_non_matching_parent():
    # with the budget nearly exhausted, a context kept only for its
    # matching span does not fit: it is dropped whole instead of being
    # recorded as a parent that matches nothing on its own, and the next
    # context that fits is recorded
    def context(cid, start, matching_root=True, matching_span=False):
        record = {
            'context': cid,
            'origin': '63cbea55b45c409d713de2b5da007ec4a717acd9',
            'executable': 'curl',
            'start': float(start),
            'end': float(start),
            'events': (
                {'name': 'tls::handshake_client', 'tls::protocol_version': 771}
                if matching_root else
                {'name': 'pk::derive', 'pk::algorithm': 'RSA'}
            ),
        }
        if matching_span:
            record['spans'] = [{
                'context': '%s_span' % cid,
                'origin': '63cbea55b45c409d713de2b5da007ec4a717acd9',
                'executable': 'curl',
                'start': float(start),
                'end': float(start),
                'events': {'name': 'tls::handshake_client', 'tls::protocol_version': 771},
            }]
        return record

    contexts = [context('s%d' % i, i) for i in range(1, 200)]
    # 2 items, only the span matches; processed when the budget is 1
    contexts.append(context('spanonly', 0.5, matching_root=False, matching_span=True))
    # 1 matching item, fits the remaining budget of 1
    contexts.append(context('last', 0.25))
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 771')
    result = latest_audit_log(_broker(json.dumps(contexts)))
    kept = _records(result)
    assert len(kept) == MAX_ITEMS
    assert sum(_count(c) for c in kept) == MAX_ITEMS
    contexts_recorded = [c['context'] for c in kept]
    # the non-fitting parent is dropped whole, span included
    assert 'spanonly' not in contexts_recorded
    assert 'spanonly_span' not in [
        s['context'] for c in kept for s in c.get('spans') or []
    ]
    # the next context that fits is recorded instead
    assert contexts_recorded[-1] == 'last'


def test_latest_audit_log_command_failed():
    # a missing/failed raw spec skips the datasource instead of raising
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 772')
    with pytest.raises(SkipComponent):
        latest_audit_log({})


def test_latest_audit_log_newest_first():
    filters.add_filter(Specs.crau_query, '"tls::protocol_version": 770')
    contexts = [
        {
            'context': 'old',
            'origin': '63cbea55b45c409d713de2b5da007ec4a717acd9',
            'executable': 'curl',
            'start': 1.0,
            'end': 1.0,
            'events': {'name': 'tls::handshake_client', 'tls::protocol_version': 770},
        },
        {
            'context': 'new',
            'origin': '63cbea55b45c409d713de2b5da007ec4a717acd9',
            'executable': 'curl',
            'start': 2.0,
            'end': 2.0,
            'events': {'name': 'tls::handshake_client', 'tls::protocol_version': 770},
        },
    ]
    result = latest_audit_log(_broker(json.dumps(contexts)))
    kept = _records(result)
    assert [c['context'] for c in kept] == ['new', 'old']


def test_filtered():
    item = json.loads(REVIEW_EXAMPLE)[0]
    flts = ['"tls::protocol_version": 771']
    kept = _filtered(item, flts)
    # the matching root without any span
    assert kept['context'] == 'ab3009a2961caabd59fca42c493774b2'
    assert 'spans' not in kept
    # nothing matches
    assert _filtered(item, ['"tls::protocol_version": 999']) is None
    # a nested span keeps its ancestors
    kept = _filtered(item, ['"pk::algorithm": "EC/ECDSA"'])
    assert kept['spans'][0]['spans'][0]['events']['pk::algorithm'] == 'EC/ECDSA'
    assert len(kept['spans']) == 1


def test_count():
    item = json.loads(REVIEW_EXAMPLE)[0]
    assert _count(item) == 4


def test_truncate():
    item = _filtered(
        json.loads(REVIEW_EXAMPLE)[0],
        ['"tls::protocol_version": 771', '"pk::algorithm": "EC/ECDSA"',
         '"tls::signature_algorithm": 1027'],
    )
    # root + tls::verify + pk::verify match; pk::generate is dropped
    assert _count(item) == 3
    trimmed, used = _truncate(item, 2)
    assert used == 2
    # the root and its first span fit the budget, the nested span is cut
    assert len(trimmed['spans']) == 1
    assert 'spans' not in trimmed['spans'][0]
