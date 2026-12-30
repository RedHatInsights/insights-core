"""
``crau-query`` Crypto-Auditing Event Log
========================================

Parser for the output of the ``crau_query`` spec, provided by the
:func:`insights.specs.datasources.crau_query.latest_audit_log` datasource.

The ``crau-query`` command reads the crypto-auditing event log written by the
``crau-agent`` daemon (``/var/log/crypto-auditing/audit.cborseq``) and prints
a JSON array of contexts recorded by the USDT probe points instrumented in
cryptographic libraries such as GnuTLS. The datasource keeps the events of
the last 24 hours whose contexts or spans match the filters defined for the
spec, starting from the latest context and capped at 200 contexts and spans,
and emits them one JSON context per line, without any array wrapper.

CrauQuery - command ``crau-query --since '24 hours ago'``
---------------------------------------------------------
"""
import json

from insights import parser
from insights.core import Parser
from insights.specs import Specs

# Wire codes of the ``tls::protocol_version`` event, as negotiated on the
# connection. The DTLS codes are numerically far higher than the TLS codes,
# so a plain ``version < 771`` comparison matches only SSL 3.0 and TLS 1.x
# versions below 1.2.
TLS_PROTOCOL_VERSIONS = {
    768: 'SSL 3.0',
    769: 'TLS 1.0',
    770: 'TLS 1.1',
    771: 'TLS 1.2',
    772: 'TLS 1.3',
    65279: 'DTLS 1.0',  # 0xFEFF
    65277: 'DTLS 1.2',  # 0xFEFD
    65276: 'DTLS 1.3',  # 0xFEFC
}


@parser(Specs.crau_query)
class CrauQuery(Parser):
    """
    Class for parsing the output of the
    :func:`insights.specs.datasources.crau_query.latest_audit_log`
    datasource.

    The output is the list of contexts recorded in the last 24 hours that
    match the filters of the spec, newest first and capped at 200 contexts
    and spans, one independent JSON context per line without any array
    wrapper. Each context holds the events recorded for one operation of an
    instrumented executable, optionally with nested ``spans`` for its
    matching sub-operations. The ``events`` dictionary always contains a
    ``name`` key and may contain additional event keys namespaced as
    ``<library>::<field>``, e.g. ``tls::protocol_version``.

    Each line is parsed independently: a line dropped by the filters of
    the analysis phase, or otherwise unparsable, removes only its own
    context.

    Typical output of this command::

        {"context": "68a2e60f95765e29fbb951313e873079", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-cli", "start": 1790151001.942579, "end": 1790151001.942579, "events": {"name": "tls::handshake_client", "tls::protocol_version": 770}, "spans": [{"context": "5b37bf7a8ee8db80561700d67c2925e5", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-cli", "start": 1790151001.94301, "end": 1790151001.94305, "events": {"name": "tls::key_exchange", "tls::group": 29}}]}
        {"context": "9af3939c1656ed52233d86128e2588fd", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-serv", "start": 1790151001.9429486, "end": 1790151001.9429486, "events": {"name": "tls::handshake_server", "tls::protocol_version": 770}}

    Attributes:
        data (list): The list of root contexts as dictionaries.

    An empty list means the crypto-auditing agent is enabled but no event
    matched the filters of the spec within the queried time window; the
    parser is still emitted with empty ``data`` in that case.

    Examples:
        >>> type(crau_query)
        <class 'insights.parsers.crau_query.CrauQuery'>
        >>> len(crau_query.data)
        2
        >>> crau_query.data[0]['executable']
        'gnutls-cli'
        >>> crau_query.data[1]['events']['tls::protocol_version']
        770
        >>> len(list(crau_query.iter_spans()))
        3
        >>> [s['events']['tls::protocol_version']
        ...  for s in crau_query.spans_with_event('tls::protocol_version')]
        [770, 770]
        >>> crau_query.get_role(crau_query.data[0])
        'client'
        >>> crau_query.get_role(crau_query.data[1])
        'server'
        >>> len(crau_query.spans_with_event('tls::cipher_suite'))
        0
    """

    def parse_content(self, content):
        """
        Parse the content lines: each line is one independent JSON context.
        """
        self.data = []
        for line in content:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                self.data.append(record)

    def iter_spans(self):
        """
        Iterates over all root contexts and their nested spans, depth-first.

        Returns:
            (generator): Every context and span as a dictionary.
        """
        stack = list(reversed(self.data))
        while stack:
            span = stack.pop()
            yield span
            stack.extend(reversed(span.get('spans') or []))

    def spans_with_event(self, event_name):
        """
        Lists all contexts and spans whose ``events`` dictionary contains the
        given event key, e.g. ``tls::protocol_version``.

        Returns:
            (list): The matching context and span dictionaries.
        """
        return [s for s in self.iter_spans() if event_name in (s.get('events') or {})]

    def get_role(self, span):
        """
        The role of the local endpoint of a TLS handshake span.

        The role is read from the ``tls::role`` event ("client" or "server").
        Older crypto-auditing versions encode it in the context name instead
        (``tls::handshake_client`` or ``tls::handshake_server``).

        Returns:
            (str): "client", "server", or None if the role is unknown.
        """
        events = span.get('events') or {}
        role = events.get('tls::role')
        if role:
            return role
        name = events.get('name', '')
        if name.endswith('_client'):
            return 'client'
        if name.endswith('_server'):
            return 'server'
        return None
