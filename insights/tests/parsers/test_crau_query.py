import doctest
import json

from insights.parsers import crau_query
from insights.parsers.crau_query import CrauQuery
from insights.tests import context_wrap

CRAU_QUERY = """
{"context": "68a2e60f95765e29fbb951313e873079", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-cli", "start": 1790151001.942579, "end": 1790151001.942579, "events": {"name": "tls::handshake_client", "tls::protocol_version": 770}}
{"context": "9af3939c1656ed52233d86128e2588fd", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-serv", "start": 1790151001.9429486, "end": 1790151001.9429486, "events": {"name": "tls::handshake_server", "tls::protocol_version": 770}, "spans": [{"context": "5b37bf7a8ee8db80561700d67c2925e5", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-serv", "start": 1790151001.94301, "end": 1790151001.94305, "events": {"name": "tls::key_exchange", "tls::curve": "x25519"}}]}
"""

CRAU_QUERY_DEEPLY_NESTED = """
{"context": "68a2e60f95765e29fbb951313e873079", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-cli", "start": 1790151001.942579, "end": 1790151001.942579, "events": {"name": "tls::handshake_client", "tls::protocol_version": 772}, "spans": [{"context": "5b37bf7a8ee8db80561700d67c2925e5", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-cli", "start": 1790151001.9426, "end": 1790151001.9427, "events": {"name": "tls::key_exchange", "tls::curve": "X25519MLKEM768"}, "spans": [{"context": "c2925e55b37bf7a8ee8db80561700d67", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-cli", "start": 1790151001.94261, "end": 1790151001.94262, "events": {"name": "kem::encaps", "kem::algorithm": "ML-KEM-768"}}]}]}
"""


def test_crau_query_parse():
    result = CrauQuery(context_wrap(CRAU_QUERY))
    assert isinstance(result.data, list)
    assert len(result.data) == 2
    assert result.data[0]['executable'] == 'gnutls-cli'
    assert result.data[0]['events']['name'] == 'tls::handshake_client'
    assert result.data[1]['events']['tls::protocol_version'] == 770
    assert 'spans' not in result.data[0]
    assert len(result.data[1]['spans']) == 1


def test_crau_query_iter_spans_nested():
    result = CrauQuery(context_wrap(CRAU_QUERY))
    spans = list(result.iter_spans())
    # 2 root contexts + 1 nested span
    assert len(spans) == 3
    assert spans[0]['context'] == '68a2e60f95765e29fbb951313e873079'
    assert spans[2]['events']['name'] == 'tls::key_exchange'


def test_crau_query_iter_spans_deeply_nested():
    result = CrauQuery(context_wrap(CRAU_QUERY_DEEPLY_NESTED))
    spans = list(result.iter_spans())
    # root + span + nested span, depth-first
    assert len(spans) == 3
    assert [s['events']['name'] for s in spans] == [
        'tls::handshake_client', 'tls::key_exchange', 'kem::encaps'
    ]


def test_crau_query_spans_with_event():
    result = CrauQuery(context_wrap(CRAU_QUERY))
    hits = result.spans_with_event('tls::protocol_version')
    assert len(hits) == 2
    assert all(s['events']['tls::protocol_version'] == 770 for s in hits)
    # nested key_exchange span does not carry the protocol_version event
    assert 'tls::protocol_version' not in result.spans_with_event('tls::curve')[0]['events']
    assert result.spans_with_event('tls::curve')[0]['events']['tls::curve'] == 'x25519'
    assert result.spans_with_event('tls::cipher_suite') == []


def test_crau_query_get_role_from_context_name():
    result = CrauQuery(context_wrap(CRAU_QUERY))
    assert result.get_role(result.data[0]) == 'client'
    assert result.get_role(result.data[1]) == 'server'
    # the nested key_exchange span carries no role
    assert result.get_role(result.data[1]['spans'][0]) is None


def test_crau_query_get_role_from_role_event():
    ROLE_EVENT = json.dumps({
        'context': '68a2e60f95765e29fbb951313e873079',
        'origin': '63cbea55b45c409d713de2b5da007ec4a717acd9',
        'executable': 'curl',
        'start': 1790151001.942579,
        'end': 1790151001.942579,
        'events': {'name': 'tls::handshake', 'tls::role': 'client', 'tls::protocol_version': 772},
    })
    result = CrauQuery(context_wrap(ROLE_EVENT))
    assert result.get_role(result.data[0]) == 'client'


def test_crau_query_tls_protocol_versions():
    assert crau_query.TLS_PROTOCOL_VERSIONS[769] == 'TLS 1.0'
    assert crau_query.TLS_PROTOCOL_VERSIONS[770] == 'TLS 1.1'
    assert crau_query.TLS_PROTOCOL_VERSIONS[771] == 'TLS 1.2'
    # DTLS wire codes (0xFEFF, 0xFEFD, 0xFEFC) are numerically higher than
    # the TLS 1.2 boundary, so a `version < 771` check does not match them
    assert crau_query.TLS_PROTOCOL_VERSIONS[65279] == 'DTLS 1.0'
    assert crau_query.TLS_PROTOCOL_VERSIONS[65277] == 'DTLS 1.2'
    assert crau_query.TLS_PROTOCOL_VERSIONS[65276] == 'DTLS 1.3'
    assert 65276 > 771


def test_crau_query_empty_log():
    result = CrauQuery(context_wrap(''))
    assert result.data == []
    assert list(result.iter_spans()) == []
    assert result.spans_with_event('tls::protocol_version') == []


def test_crau_query_unparsable_lines_are_skipped():
    # a line dropped by the analysis-phase filtering, or otherwise
    # unparsable, removes only its own context
    result = CrauQuery(context_wrap('\n'.join([
        json.dumps({'context': '68a2e60f95765e29fbb951313e873079', 'origin': 'o', 'executable': 'curl',
                    'start': 1.0, 'end': 1.0,
                    'events': {'name': 'tls::handshake', 'tls::protocol_version': 770}}),
        'not json at all',
        json.dumps({'context': '9af3939c1656ed52233d86128e2588fd', 'origin': 'o', 'executable': 'gnutls-serv',
                    'start': 2.0, 'end': 2.0,
                    'events': {'name': 'tls::handshake_server', 'tls::protocol_version': 770}}),
    ])))
    assert len(result.data) == 2
    assert result.data[0]['context'] == '68a2e60f95765e29fbb951313e873079'
    assert result.data[1]['context'] == '9af3939c1656ed52233d86128e2588fd'


def test_crau_query_null_fields_do_not_crash():
    # JSON null in spans/events must not crash the iterators
    # (`.get(k, default)` does not help when the key exists with null)
    result = CrauQuery(context_wrap(json.dumps({
        'context': '68a2e60f95765e29fbb951313e873079', 'origin': 'o', 'executable': 'curl',
        'start': 1.0, 'end': 1.0,
        'events': {'name': 'tls::handshake', 'tls::protocol_version': 770},
        'spans': [{'context': '9af3939c1656ed52233d86128e2588fd', 'origin': 'o',
                   'executable': 'curl', 'start': 1.1, 'end': 1.1,
                   'events': None, 'spans': None}],
    })))
    spans = list(result.iter_spans())
    assert len(spans) == 2
    assert spans[1]['events'] is None
    assert result.spans_with_event('tls::protocol_version') == [result.data[0]]
    assert result.get_role(spans[1]) is None


def test_crau_query_documentation():
    failed_count, _ = doctest.testmod(
        crau_query,
        globs={'crau_query': CrauQuery(context_wrap(CRAU_QUERY))},
    )
    assert failed_count == 0
