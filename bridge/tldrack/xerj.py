"""Optional code search provider. Accept only path hints. No process launch, redirects, proxy, writes or rack data."""

from __future__ import annotations

import http.client
import json
import re
from contextlib import closing

from voidcraft_world_bridge.shape import typed

INDEX = re.compile(r"[a-z0-9][a-z0-9_-]{0,127}")
MAX_BYTES = 64 * 1024


def hints(index: str, query: str) -> list[str] | None:
    """None means unavailable. The caller intersects with its own candidate paths and rereads the source."""
    if not INDEX.fullmatch(index):
        return None
    body = {"size": 20, "_source": ["path"], "query": {"multi_match": {"query": query, "fields": ["name", "body", "text"]}}}
    try:
        with closing(http.client.HTTPConnection("127.0.0.1", 9200, timeout=1)) as conn:
            conn.request("POST", f"/{index}/_search", json.dumps(body), {"Content-Type": "application/json"})
            with conn.getresponse() as response:
                if response.status != 200:
                    return None
                raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return None
        document = typed(json.loads(raw), dict, {})
        rows = typed(document.get("hits"), dict, {}).get("hits")
        if not isinstance(rows, list) or len(rows) > 20:
            return None
        found = []
        for row in rows:
            source = typed(typed(row, dict, {}).get("_source"), dict, {})
            path = source.get("path")
            if isinstance(path, str) and path and path.isprintable():
                found.append(path)
        return found
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        return None
