from urllib.parse import parse_qs, urlsplit

import pytest

from app.graph_browser import browser_link, configured_browser_url, neighbors_query


def test_query_reads_one_observation_and_its_neighbors_in_the_same_snapshot() -> None:
    query = neighbors_query("s1", "o1")

    assert query.startswith("MATCH (o:Observation {snapshot_id: 's1', observation_id: 'o1'})")
    assert "OPTIONAL MATCH (o)-[r]-(n:Observation {snapshot_id: o.snapshot_id})" in query
    assert query.endswith("RETURN o, r, n")


def test_query_escapes_quotes_and_backslashes() -> None:
    query = neighbors_query("a'b", "c\\d")

    assert "snapshot_id: 'a\\'b'" in query
    assert "observation_id: 'c\\\\d'" in query


def test_link_keeps_connection_parameters_and_replaces_an_old_query() -> None:
    link = browser_link(
        "http://localhost:7474/browser/?dbms=neo4j://neo4j@localhost:7687&cmd=play&arg=movies",
        "s1",
        "o1",
    )

    parts = urlsplit(link)
    params = parse_qs(parts.query)
    assert (parts.scheme, parts.netloc, parts.path) == ("http", "localhost:7474", "/browser/")
    assert params["dbms"] == ["neo4j://neo4j@localhost:7687"]
    assert params["cmd"] == ["edit"]
    assert params["arg"] == [neighbors_query("s1", "o1")]


@pytest.mark.parametrize("value", ["", "   ", "localhost:7474/browser/", "javascript:alert(1)"])
def test_links_are_disabled_without_an_http_url(
    value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NEO4J_BROWSER_URL", value)

    assert configured_browser_url() is None


def test_configured_url_is_trimmed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEO4J_BROWSER_URL", " http://localhost:7474/browser/ ")

    assert configured_browser_url() == "http://localhost:7474/browser/"
