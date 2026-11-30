import doctest
import json

import pytest

from insights.core.exceptions import ParseException
from insights.parsers import crau_query
from insights.parsers.crau_query import CrauQuery
from insights.tests import context_wrap

CRAU_QUERY = """
{"context": "68a2e60f95765e29fbb951313e873079", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-cli", "start": 1790151001.942579, "end": 1790151001.942579, "events": {"name": "tls::handshake_client", "tls::protocol_version": 770}, "parent": null}
{"context": "9af3939c1656ed52233d86128e2588fd", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-serv", "start": 1790151001.9429486, "end": 1790151001.9429486, "events": {"name": "tls::handshake_server", "tls::protocol_version": 770}, "parent": null}
{"context": "5b37bf7a8ee8db80561700d67c2925e5", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-serv", "start": 1790151001.94301, "end": 1790151001.94305, "events": {"name": "tls::key_exchange", "tls::curve": "x25519"}, "parent": "9af3939c1656ed52233d86128e2588fd"}
""".strip()

CRAU_QUERY_WITH_BAD_LINES = """
{"context": "68a2e60f95765e29fbb951313e873079", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-cli", "start": 1790151001.942579, "end": 1790151001.942579, "events": {"name": "tls::handshake_client", "tls::protocol_version": 770}, "parent": null
not a json line
{"context": "9af3939c1656ed52233d86128e2588fd", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-serv", "start": 1790151001.9429486, "end": 1790151001.9429486, "events": {"name": "tls::handshake_server", "tls::protocol_version": 771}, "parent": null}
""".strip()


def test_crau_query_parse():
    result = CrauQuery(context_wrap(CRAU_QUERY))
    assert isinstance(result.data, list)
    assert len(result.data) == 3
    assert result.data[0]['executable'] == 'gnutls-cli'
    assert result.data[0]['events']['name'] == 'tls::handshake_client'
    assert result.data[1]['events']['tls::protocol_version'] == 770
    # no nested spans are left in the flattened records
    assert all('spans' not in s for s in result.data)


def test_crau_query_parent_linkage():
    result = CrauQuery(context_wrap(CRAU_QUERY))
    roots = result.roots()
    assert len(roots) == 2
    assert roots[0]['context'] == '68a2e60f95765e29fbb951313e873079'
    assert roots[1]['context'] == '9af3939c1656ed52233d86128e2588fd'
    # the key_exchange span points at its root context
    span = result.data[2]
    assert span['events']['name'] == 'tls::key_exchange'
    assert span['parent'] == '9af3939c1656ed52233d86128e2588fd'


def test_crau_query_iter_spans():
    result = CrauQuery(context_wrap(CRAU_QUERY))
    spans = list(result.iter_spans())
    # every recorded context and span, in recorded order
    assert len(spans) == 3
    assert [s['context'] for s in spans] == [
        '68a2e60f95765e29fbb951313e873079',
        '9af3939c1656ed52233d86128e2588fd',
        '5b37bf7a8ee8db80561700d67c2925e5',
    ]


def test_crau_query_spans_with_event():
    result = CrauQuery(context_wrap(CRAU_QUERY))
    hits = result.spans_with_event('tls::protocol_version')
    assert len(hits) == 2
    assert all(s['events']['tls::protocol_version'] == 770 for s in hits)
    # the key_exchange span does not carry the protocol_version event
    assert 'tls::protocol_version' not in result.spans_with_event('tls::curve')[0]['events']
    assert result.spans_with_event('tls::curve')[0]['events']['tls::curve'] == 'x25519'
    assert result.spans_with_event('tls::cipher_suite') == []


def test_crau_query_get_role_from_context_name():
    result = CrauQuery(context_wrap(CRAU_QUERY))
    assert result.get_role(result.data[0]) == 'client'
    assert result.get_role(result.data[1]) == 'server'
    # the key_exchange span carries no role
    assert result.get_role(result.data[2]) is None


def test_crau_query_get_role_from_role_event():
    ROLE_EVENT = json.dumps({
        'context': '68a2e60f95765e29fbb951313e873079',
        'origin': '63cbea55b45c409d713de2b5da007ec4a717acd9',
        'executable': 'curl',
        'start': 1790151001.942579,
        'end': 1790151001.942579,
        'events': {'name': 'tls::handshake', 'tls::role': 'client', 'tls::protocol_version': 772},
        'parent': None,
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


def test_crau_query_bad_lines_skipped():
    # one truncated line and one non-JSON line: the valid record survives
    result = CrauQuery(context_wrap(CRAU_QUERY_WITH_BAD_LINES))
    assert len(result.data) == 1
    assert result.data[0]['events']['tls::protocol_version'] == 771


def test_crau_query_all_bad_lines():
    with pytest.raises(ParseException):
        CrauQuery(context_wrap('not json at all\n{"broken'))


def test_crau_query_empty_log():
    result = CrauQuery(context_wrap(''))
    assert result.data == []
    assert list(result.iter_spans()) == []
    assert result.spans_with_event('tls::protocol_version') == []


def test_crau_query_documentation():
    failed_count, _ = doctest.testmod(
        crau_query,
        globs={'crau_query': CrauQuery(context_wrap(CRAU_QUERY))},
    )
    assert failed_count == 0
