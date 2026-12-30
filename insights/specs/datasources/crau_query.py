"""
Custom datasources for ``crau-query`` command
"""

import json

from insights.core.context import HostContext
from insights.core.exceptions import SkipComponent
from insights.core.filters import get_filters
from insights.core.plugins import datasource
from insights.core.spec_factory import DatasourceProvider, simple_command
from insights.specs import Specs

# Maximum number of contexts and spans to be recorded
MAX_ITEMS = 200


class LocalSpecs(Specs):
    """Local specs used only by crau_query datasources"""

    # The output is a single JSON document, not line-oriented data, so it
    # must not be split into lines: a line-split command spec backing a
    # filterable datasource is pre-filtered line by line by the framework,
    # which would destroy the JSON array before this datasource parses it.
    crau_query_raw = simple_command(
        "/usr/bin/crau-query --since '24 hours ago'", split=False)
    """ Returns the raw crypto-auditing events of the last 24 hours """


def _matches(item, filters):
    """
    Whether the own fields of the item match one of the filters.
    """
    own_json = json.dumps(item)
    return any(f in own_json for f in filters)


def _filtered(item, filters):
    """
    Filter a context or span recursively.

    The item is kept when its own fields match one of the filters, or when
    any of its nested spans is kept; the kept ancestors of a matching span
    are kept as well, so the parent-child structure stays connected. The
    non-matching spans are dropped.

    Returns:
        (dict): The filtered copy of the item, or None when neither the
            item nor any of its spans matches.
    """
    own = dict(item)
    kept_spans = []
    for span in own.pop('spans', None) or []:
        kept = _filtered(span, filters)
        if kept is not None:
            kept_spans.append(kept)
    if not _matches(own, filters) and not kept_spans:
        return None
    if kept_spans:
        own['spans'] = kept_spans
    return own


def _count(item):
    """
    Number of items (contexts and spans) in the filtered tree.
    """
    return 1 + sum(_count(s) for s in item.get('spans') or [])


def _truncate(item, budget):
    """
    Trim the filtered tree in depth-first order to at most ``budget``
    items, keeping the parents of any kept span.

    Returns:
        (tuple): The trimmed tree and the number of items it accounts for.
    """
    used = 1
    kept = []
    for span in item.pop('spans', []):
        if used >= budget:
            break
        span, span_used = _truncate(span, budget - used)
        kept.append(span)
        used += span_used
    if kept:
        item['spans'] = kept
    return item, used


@datasource(LocalSpecs.crau_query_raw, HostContext)
def latest_audit_log(broker):
    """
    This datasource provides the crypto-auditing events of the last 24 hours,
    collected with the ``crau-query`` command and reduced by the filters
    defined for the ``crau_query`` spec.

    The output of ``crau-query`` is a JSON array of contexts with nested
    spans (see :class:`insights.parsers.crau_query.CrauQuery` for the data
    structure).  The events are recorded starting from the latest context;
    a context or span is kept when its own fields match one of the filters,
    or when any of its spans is kept, so the matching spans stay nested in
    their enclosing contexts.  The total number of kept contexts and spans
    is capped at ``MAX_ITEMS``.

    The spec is filterable: when no filters are defined for the
    ``crau_query`` spec, or when no record matches them, nothing is
    collected and the datasource is skipped.

    Typical filters, matched as substrings against each flattened record line::

        '"tls::protocol_version": 770'

    Typical content of the collected data, one independent JSON context
    per line, without any array wrapper::

        {"context": "68a2e60f95765e29fbb951313e873079", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-cli", "start": 1790151001.942579, "end": 1790151001.942579, "events": {"name": "tls::handshake_client", "tls::protocol_version": 770}, "spans": [{"context": "5b37bf7a8ee8db80561700d67c2925e5", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-cli", "start": 1790151001.94301, "end": 1790151001.94305, "events": {"name": "tls::key_exchange", "tls::group": 29}}]}
        {"context": "9af3939c1656ed52233d86128e2588fd", "origin": "63cbea55b45c409d713de2b5da007ec4a717acd9", "executable": "gnutls-serv", "start": 1790151001.9429486, "end": 1790151001.9429486, "events": {"name": "tls::handshake_server", "tls::protocol_version": 770}}

    Each line is an independent JSON document, so the line-based filtering
    of the analysis phase can only drop whole contexts, never malform the
    output.

    Returns:
        DatasourceProvider: The filtered contexts, one JSON context per
            line.

    Raises:
        SkipComponent: When no filters are defined, the command output is
            empty or invalid, or no record matches the filters.
    """
    filters = get_filters(Specs.crau_query)
    if not filters:
        raise SkipComponent("Filters not defined for crau_query.")

    try:
        raw_content = broker[LocalSpecs.crau_query_raw].content
    except Exception:
        raise SkipComponent("crau-query command failed.")
    if not raw_content:
        raise SkipComponent("Empty output.")

    try:
        contexts = json.loads(raw_content)
    except Exception:
        raise SkipComponent("Invalid JSON output.")

    if not isinstance(contexts, list) or not all(isinstance(c, dict) for c in contexts):
        raise SkipComponent("Unexpected JSON output.")

    # Record from the latest context
    contexts.sort(key=lambda c: c.get('start') or 0, reverse=True)

    budget = MAX_ITEMS
    kept = []
    for context in contexts:
        if budget <= 0:
            break
        filtered = _filtered(context, filters)
        if filtered is None:
            continue
        count = _count(filtered)
        if count > budget:
            # A context kept only for its spans must not survive without
            # them: drop it whole and try the next one, so the cap never
            # emits a context that matches nothing on its own.
            own_fields = dict((k, v) for k, v in context.items() if k != 'spans')
            if not _matches(own_fields, filters):
                continue
            filtered, count = _truncate(filtered, budget)
            kept.append(filtered)
            break
        kept.append(filtered)
        budget -= count

    if not kept:
        raise SkipComponent("No record matched the filters.")

    # One context per line: each line is an independent JSON document, so
    # the line-based filtering of the analysis phase can only drop whole
    # contexts, never malform the output.
    content = '\n'.join(json.dumps(c) for c in kept)
    return DatasourceProvider(
        content=content,
        relative_path='insights_datasources/crau_query',
        ds=Specs.crau_query,
        ctx=broker.get(HostContext),
        cleaner=broker.get("cleaner"),
    )
