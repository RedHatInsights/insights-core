"""
Custom datasource for ``crau-query`` command
"""

import json

from insights.core.context import HostContext
from insights.core.exceptions import SkipComponent
from insights.core.filters import get_filters
from insights.core.plugins import datasource
from insights.core.spec_factory import DatasourceProvider
from insights.specs import Specs
from insights.specs.datasources import DEFAULT_SHELL_TIMEOUT

# Maximum number of contexts and spans to be recorded
MAX_ITEMS = 200

CRAU_QUERY_CMD = "/usr/bin/crau-query --since '24 hours ago'"


def _skip_ws(text, idx):
    """
    Skip the JSON whitespace starting at the given position.

    Returns:
        (int): The position of the next non-whitespace character.
    """
    while idx < len(text) and text[idx] in ' \t\n\r':
        idx += 1
    return idx


def _iter_contexts(text):
    """
    Decode the elements of a JSON array one by one, so the parsed data
    stays bounded for large outputs.

    Yields:
        (object): Each element of the JSON array.

    Raises:
        ValueError: When the text is not a well-formed JSON array.
    """
    decoder = json.JSONDecoder()
    idx = _skip_ws(text, 0)
    if idx >= len(text) or text[idx] != '[':
        raise ValueError("not a JSON array")
    idx = _skip_ws(text, idx + 1)
    if idx < len(text) and text[idx] == ']':
        return
    while True:
        context, idx = decoder.raw_decode(text, idx)
        yield context
        idx = _skip_ws(text, idx)
        if idx >= len(text):
            raise ValueError("unterminated array")
        if text[idx] == ']':
            return
        if text[idx] != ',':
            raise ValueError("unterminated array")
        idx = _skip_ws(text, idx + 1)


def _flatten(item, parent):
    """
    Flatten a context or span into a self-contained record.

    The nested ``spans`` are dropped; each span is flattened separately,
    with the ``context`` id of the enclosing span as its ``parent``.

    Returns:
        (dict): The flattened record.
    """
    return {
        'context': item.get('context'),
        'origin': item.get('origin'),
        'executable': item.get('executable', ''),
        'start': item.get('start'),
        'end': item.get('end'),
        'events': item.get('events') or {},
        'parent': parent,
    }


def _iter_items(context, parent=None):
    """
    Iterate the context and all its nested spans, depth-first, each
    flattened with :func:`_flatten`.

    Yields:
        (dict): The context and each nested span as a flattened record,
            with the ``context`` id of the enclosing span as ``parent``.
    """
    yield _flatten(context, parent)
    for span in context.get('spans') or []:
        yield from _iter_items(span, context.get('context'))


@datasource(HostContext)
def latest_audit_log(broker):
    """
    This datasource provides the crypto-auditing events of the last 24 hours,
    collected with the ``crau-query`` command and reduced by the filters
    defined for the ``crau_query`` spec.

    The command is executed directly through the host context rather than
    as a command spec: a command spec backing a filterable datasource is
    pre-filtered line by line by the framework, which would destroy the
    JSON array the datasource needs as a whole.

    The output of ``crau-query`` is a JSON array of contexts with nested
    spans (see :class:`insights.parsers.crau_query.CrauQuery` for the data
    structure).  Each context and span is flattened into a self-contained
    record serialized as a single line of JSON, with a ``parent`` key
    holding the ``context`` id of the enclosing span (``null`` for root
    contexts).  The records are emitted starting from the latest context,
    and only the records whose line contains one of the filters are
    collected, up to ``MAX_ITEMS`` records.

    The spec is filterable: when no filters are defined for the
    ``crau_query`` spec, or when no record matches them, nothing is
    collected and the datasource is skipped.

    Typical filters, matched as substrings against each record line::

        '"tls::protocol_version": 770'

    Typical content of the collected data, one JSON object per line::

        {"context": "68a2e60f95765e29fbb951313e873079", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-cli", "start": 1790151001.942579, "end": 1790151001.942579, "events": {"name": "tls::handshake_client", "tls::protocol_version": 770}, "parent": null}

    Returns:
        DatasourceProvider: One filtered record per line.

    Raises:
        SkipComponent: When no filters are defined, the command fails or
            returns nothing, the output is invalid JSON, or no record
            matches the filters.
    """
    filters = get_filters(Specs.crau_query)
    if not filters:
        raise SkipComponent("Filters not defined for crau_query.")

    ret, raw_content = broker[HostContext].shell_out(
        CRAU_QUERY_CMD, keep_rc=True, timeout=DEFAULT_SHELL_TIMEOUT
    )
    if ret != 0 or not raw_content:
        raise SkipComponent("Empty output.")

    try:
        contexts = list(_iter_contexts('\n'.join(raw_content)))
    except Exception:
        raise SkipComponent("Invalid JSON output.")

    if not all(isinstance(c, dict) for c in contexts):
        raise SkipComponent("Unexpected JSON output.")

    # Record from the latest context
    contexts.sort(key=lambda c: c.get('start') or 0, reverse=True)

    lines = []
    done = False
    for context in contexts:
        for item in _iter_items(context):
            line = json.dumps(item)
            if any(f in line for f in filters):
                lines.append(line)
                if len(lines) >= MAX_ITEMS:
                    done = True
                    break
        if done:
            break

    if not lines:
        raise SkipComponent("No record matched the filters.")

    return DatasourceProvider(
        content=lines,
        relative_path='insights_datasources/crau_query',
        ds=Specs.crau_query,
        ctx=broker.get(HostContext),
        cleaner=broker.get("cleaner"),
    )
