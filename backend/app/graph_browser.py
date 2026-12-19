"""Build Neo4j Browser links that open one observation and its neighbors (#213)."""

import os
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

BROWSER_URL_ENV = "NEO4J_BROWSER_URL"


def configured_browser_url() -> str | None:
    """Return the Neo4j Browser base URL, or ``None`` when links are disabled.

    The URL must be reachable from the user's web browser, and the Bolt address
    in its optional ``dbms`` parameter must be reachable from there as well.
    """
    value = os.environ.get(BROWSER_URL_ENV, "").strip()
    return value if urlsplit(value).scheme in {"http", "https"} else None


def _cypher_string(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def neighbors_query(snapshot_id: str, observation_id: str) -> str:
    """Return a read-only Cypher query for one observation and its direct neighbors."""
    return (
        "MATCH (o:Observation {snapshot_id: "
        f"{_cypher_string(snapshot_id)}, observation_id: {_cypher_string(observation_id)}"
        "})\n"
        "OPTIONAL MATCH (o)-[r]-(n:Observation {snapshot_id: o.snapshot_id})\n"
        "RETURN o, r, n"
    )


def browser_link(base_url: str, snapshot_id: str, observation_id: str) -> str:
    """Add the prefilled query to ``base_url`` and keep its other parameters."""
    parts = urlsplit(base_url)
    params = [(key, value) for key, value in parse_qsl(parts.query) if key not in {"cmd", "arg"}]
    params += [("cmd", "edit"), ("arg", neighbors_query(snapshot_id, observation_id))]
    return urlunsplit(parts._replace(query=urlencode(params)))
