"""
Custom datasources for ``crau-query`` command
"""

import json

from collections import deque

from insights.core.context import HostContext
from insights.core.exceptions import SkipComponent
from insights.core.plugins import datasource
from insights.core.spec_factory import DatasourceProvider, simple_command
from insights.specs import Specs

# Maximum number of contexts and spans to be recorded
MAX_ITEMS = 200


class LocalSpecs(Specs):
    """Local specs used only by crau_query datasources"""

    crau_query_raw = simple_command("/usr/bin/crau-query --since '24 hours ago'")
    """ Returns the raw crypto-auditing events of the last 24 hours """


def _prune(spans, budget):
    """
    Keep the contexts and spans within the given budget, preserving the
    parent-child structure of the kept items.

    Returns:
        (tuple): The kept list and the number of items it accounts for.
    """
    kept = []
    used = 0
    for span in spans:
        if used >= budget:
            break
        entry = dict(span)
        child_spans = entry.get('spans')
        if child_spans is not None:
            children, child_used = _prune(child_spans, budget - used - 1)
            entry['spans'] = children
        else:
            child_used = 0
        kept.append(entry)
        used += 1 + child_used
    return kept, used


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


@datasource(LocalSpecs.crau_query_raw, HostContext)
def latest_audit_log(broker):
    """
    This datasource provides the crypto-auditing events of the last 24 hours,
    collected with the ``crau-query`` command.

    The output of ``crau-query`` is a JSON array of contexts with nested
    spans (see :class:`insights.parsers.crau_query.CrauQuery` for the data
    structure). The contexts are recorded starting from the latest one, and
    the total number of recorded contexts and spans is capped at 200. The
    raw output is decoded one context at a time, keeping only the latest
    contexts in memory, and the result is serialized one context per line.

    Typical content of the raw command output::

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
            }
        ]

    Returns:
        DatasourceProvider: JSON string of the recorded contexts and spans.

    Raises:
        SkipComponent: When the command output is empty, not valid JSON,
                       not a JSON array, or not an array of objects.
    """
    raw_content = broker[LocalSpecs.crau_query_raw].content
    if not raw_content:
        raise SkipComponent("Empty output.")

    try:
        contexts = deque(_iter_contexts('\n'.join(raw_content)), maxlen=MAX_ITEMS)
    except Exception:
        raise SkipComponent("Invalid JSON output.")

    if not all(isinstance(c, dict) for c in contexts):
        raise SkipComponent("Unexpected JSON output.")

    # Record from the latest context
    contexts = sorted(contexts, key=lambda s: s.get('start', 0), reverse=True)
    kept, _used = _prune(contexts, MAX_ITEMS)
    content = '[\n' + ',\n'.join(json.dumps(c) for c in kept) + '\n]' if kept else '[]'
    return DatasourceProvider(
        content=content,
        relative_path='insights_datasources/crau_query',
        ds=Specs.crau_query,
        ctx=broker.get(HostContext),
        cleaner=broker.get("cleaner"),
    )
