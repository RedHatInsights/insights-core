"""
``crau-query`` Crypto-Auditing Event Log
========================================

Parser for the ``crau_query`` spec, provided by the
:func:`insights.specs.datasources.crau_query.latest_audit_log` datasource.

The ``crau-query`` command reads the crypto-auditing event log written by the
``crau-agent`` daemon (``/var/log/crypto-auditing/audit.cborseq``) and prints
a JSON array of contexts recorded by the USDT probe points instrumented in
cryptographic libraries such as GnuTLS.  The datasource flattens each context
and span into a self-contained record, one JSON object per line, reduced by
the filters defined for the spec, starting from the latest context and capped
at 200 records.

CrauQuery - command ``crau-query --since '24 hours ago'``
---------------------------------------------------------
"""
import json

from insights import Parser, parser
from insights.core.exceptions import ParseException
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

    The output is one flattened JSON object per line.  Each line holds one
    recorded context or span: its ``context`` and ``origin`` ids, the
    ``executable`` that performed the operation, the ``start`` and ``end``
    times, its ``events`` dictionary, and the ``context`` id of the enclosing
    span as ``parent`` (``null`` for root contexts).  The ``events``
    dictionary always contains a ``name`` key and may contain additional
    event keys namespaced as ``<library>::<field>``, e.g.
    ``tls::protocol_version``.

    Because every line is an independent record, an unparsable line is
    skipped without affecting the rest of the data.

    Typical output of this command::

        {"context": "68a2e60f95765e29fbb951313e873079", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-cli", "start": 1790151001.942579, "end": 1790151001.942579, "events": {"name": "tls::handshake_client", "tls::protocol_version": 770}, "parent": null}
        {"context": "9af3939c1656ed52233d86128e2588fd", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-serv", "start": 1790151001.9429486, "end": 1790151001.9429486, "events": {"name": "tls::handshake_server", "tls::protocol_version": 770}, "parent": null}
        {"context": "5b37bf7a8ee8db80561700d67c2925e5", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-serv", "start": 1790151001.94301, "end": 1790151001.94305, "events": {"name": "tls::key_exchange", "tls::curve": "x25519"}, "parent": "9af3939c1656ed52233d86128e2588fd"}

    Attributes:
        data (list): The list of recorded contexts and spans as
            dictionaries, newest first.

    An empty list means the crypto-auditing agent is enabled and no event
    matched the filters of the spec within the queried time window; the
    parser is still emitted with empty ``data`` in that case.

    Examples:
        >>> type(crau_query)
        <class 'insights.parsers.crau_query.CrauQuery'>
        >>> len(crau_query.data)
        3
        >>> crau_query.data[0]['executable']
        'gnutls-cli'
        >>> crau_query.data[1]['events']['tls::protocol_version']
        770
        >>> len(crau_query.roots())
        2
        >>> crau_query.data[2]['parent']
        '9af3939c1656ed52233d86128e2588fd'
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
        self.data = []
        invalid = 0
        for line in content:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                invalid += 1
                continue
            if isinstance(item, dict):
                self.data.append(item)
            else:
                invalid += 1
        if not self.data and invalid:
            raise ParseException("No parsable record: {0} bad lines.".format(invalid))

    def iter_spans(self):
        """
        Iterates over all recorded contexts and spans, in the recorded
        order (newest first).

        Returns:
            (generator): Every recorded context and span as a dictionary.
        """
        return iter(self.data)

    def roots(self):
        """
        Lists the recorded root contexts, i.e. the records without a parent.

        Returns:
            (list): The root context dictionaries.
        """
        return [s for s in self.data if not s.get('parent')]

    def spans_with_event(self, event_name):
        """
        Lists all recorded contexts and spans whose ``events`` dictionary
        contains the given event key, e.g. ``tls::protocol_version``.

        Returns:
            (list): The matching context and span dictionaries.
        """
        return [s for s in self.data if event_name in s.get('events', {})]

    def get_role(self, span):
        """
        The role of the local endpoint of a TLS handshake span.

        The role is read from the ``tls::role`` event ("client" or "server").
        Older crypto-auditing versions encode it in the context name instead
        (``tls::handshake_client`` or ``tls::handshake_server``).

        Returns:
            (str): "client", "server", or None if the role is unknown.
        """
        events = span.get('events', {})
        role = events.get('tls::role')
        if role:
            return role
        name = events.get('name', '')
        if name.endswith('_client'):
            return 'client'
        if name.endswith('_server'):
            return 'server'
        return None
