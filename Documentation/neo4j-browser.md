# Inspect the graph in the Neo4j Browser

The development stack (`docker-compose.yml`) publishes the Neo4j Browser on
`http://localhost:7474/browser/`, bound to `127.0.0.1` only. Use it to look at
the persisted graph while the in-app graph view (#213) does not exist yet.

## Open a node from the chat

In the chat, choose **View Graph Node** on a source card. When the backend has
`NEO4J_BROWSER_URL` set, the sidebar shows **Open <node> in Neo4j Browser**. The
link opens the Browser with the connection and a read-only query for the selected
node and its direct neighbors prefilled. Sign in with the Neo4j credentials of
the stack and run the query with **Run** or Ctrl+Enter. The Browser accepts only
`edit`, `param` and `params` as URL commands, so a link cannot run a query by itself.

Later links reuse the same Browser tab, so you sign in once per tab. Ctrl-click
or middle-click opens an additional tab, which needs its own sign-in.

`docker-compose.yml` sets `NEO4J_BROWSER_URL` to
`http://localhost:${NEO4J_HTTP_PORT:-7474}/browser/?dbms=neo4j://neo4j@localhost:${NEO4J_PORT:-7687}`.
Set `NEO4J_BROWSER_URL` to an empty value to hide the link. The tester stack
does not set it, because Docker Desktop keeps Neo4j on the internal Compose
network, so the web browser could not connect to it.

The web browser must reach both the Browser port and the Bolt port. If you
change `NEO4J_HTTP_PORT` or `NEO4J_PORT`, the default URL follows. For a remote
Docker host, set `NEO4J_BROWSER_URL` to addresses that your web browser can reach.

## Example queries

Replace the stage, snapshot ID or symbol name with your own values. The
snapshot ID of a stage comes from the first query.

Snapshot selected for each stage:

```cypher
MATCH (st:Stage)-[:SELECTS_SNAPSHOT]->(s:Snapshot)
RETURN st.step_id AS step, s.snapshot_id AS snapshot
```

Components of a snapshot with symbol counts and coverage:

```cypher
MATCH (:Snapshot {snapshot_id: '<snapshot id>'})-[:HAS_COMPONENT]->(c:ComponentState)
RETURN c.repo_id AS repository, c.symbol_count AS symbols, c.coverage_status AS coverage
```

Files with the most symbols in a stage:

```cypher
MATCH (:Stage {step_id: 'step-06'})-[:SELECTS_SNAPSHOT]->(:Snapshot)
      -[:HAS_COMPONENT]->(c:ComponentState)-[:HAS_CODE_GRAPH]->(:CodeGraph)
      -[:HAS_FILE]->(f:File)
RETURN c.repo_id AS repository, f.path AS file, f.symbol_count AS symbols
ORDER BY symbols DESC LIMIT 20
```

A symbol by name, in every repository that declares it:

```cypher
MATCH (f:File)-[:DECLARES]->(o:SymbolObservation {name: 'ProductResource'})
RETURN o.snapshot_id AS snapshot, o.repo_id AS repository, o.kind AS kind, f.path AS file
```

A symbol and its direct neighbors as a graph (the query behind the link):

```cypher
MATCH (o:Observation {snapshot_id: '<snapshot id>', name: 'ProductResource'})
OPTIONAL MATCH (o)-[r]-(n:Observation {snapshot_id: o.snapshot_id})
RETURN o, r, n
```

Source evidence of a symbol:

```cypher
MATCH (o:SymbolObservation {name: 'ProductResource'})<-[:EVIDENCES]-(e:Evidence)
RETURN o.repo_id AS repository, e.kind AS kind, e.path AS file, e.start_line AS line
```

Relationships between repositories in a snapshot. An empty result means the
graph has no edges across component boundaries yet (see #181–#184):

```cypher
MATCH (a:Observation {snapshot_id: '<snapshot id>'})-[r]->(b:Observation {snapshot_id: '<snapshot id>'})
WHERE a.repo_id <> b.repo_id
RETURN a.repo_id AS source, type(r) AS relationship, b.repo_id AS target, count(*) AS edges
```

The node labels, relationship types and context nodes are described in the
[graph schema](graph-schema/initial-graph-schema.md).
