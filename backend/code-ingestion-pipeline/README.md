# Reference source to graph pipeline

The ingestion pipeline shares the backend's uv environment, dependencies, and
lockfile. The CLI loads a pinned reference stage and extracts a separate graph
for each selected component. It reads selected files directly from checkout;
it does not reconstruct source copies, run clustering, or generate graph reports.

## Setup and run

Install uv, Python 3.12, Git, and Docker with Compose. From the repository root:

```bash
docker compose up -d neo4j
docker compose exec -T neo4j cypher-shell -u neo4j -p change-this "RETURN 1;"
cd backend
uv sync --locked
cd code-ingestion-pipeline
uv run --project .. ingest --stage step-06
```

Run the connectivity check once Neo4j has started. Use `docker compose logs -f
neo4j` from the repository root to check startup if the connection fails.

The commands are the same in Linux/macOS terminals and Windows PowerShell.
`uv sync --locked` installs the API, loader, Graphify, Neo4j driver, CLI, and
development tools into `backend/.venv`. No separate ingestion environment, pip
setup script, or `PYTHONPATH` configuration is needed. The module entry point
remains available:

```bash
uv run --project .. python -m migration_assistant.bootstrap.cli
```

Runs do not invoke package installers. Use `uv sync --locked` after dependency
changes. Normal uv commands may synchronize the environment before invoking the
CLI; use `uv run --locked --no-sync --project .. ingest` after setup when an
explicitly preinstalled environment is required.

No API key is needed for local AST extraction. Fetching an HTTPS reference source
uses Git and any existing Git credentials.

### Neo4j connection

| Setting | Default | Used by |
| --- | --- | --- |
| `NEO4J_PORT` | `7687` | Docker Compose host port. Set it in the repository root `.env` or in the shell that starts Compose. |
| `NEO4J_URI` | `bolt://localhost:7687` | Ingestion CLI. Export it in the shell that runs ingestion when the Bolt address differs. |
| Username and password | `neo4j` / `change-this` | Fixed development login in Compose and the CLI on this branch. |

For example, if Compose publishes port `17687`, run the following from
`backend/code-ingestion-pipeline/` in Bash.

```bash
NEO4J_URI=bolt://localhost:17687 uv run --project .. ingest --stage step-06
```

In PowerShell, set `$env:NEO4J_URI = 'bolt://localhost:17687'` before running
`uv run --project .. ingest --stage step-06`. The Compose `.env` sets the Compose
port. The CLI reads `NEO4J_URI` from its process environment.

The CLI checks connectivity before extraction. It writes the canonical files and
then stores the observations and relationships in Neo4j. Re-running the same
snapshot replaces its records. Compose keeps the data in the `neo4j-data` volume
when you run `docker compose stop neo4j`.

To inspect a run, copy `snapshotId` from its `snapshot-identity.json` and open
`docker compose exec neo4j cypher-shell -u neo4j -p change-this` from the root.
Set the parameter and check the Catalog observations for that exact snapshot.

```cypher
:param snapshot => 'paste-snapshotId-here';
MATCH (n:SymbolObservation {
  snapshot_id: $snapshot, repo_id: 'legacy-example-catalog-service'
})
RETURN count(n) AS catalog_symbols;
```

## Configuration

Run the commands below from `backend/code-ingestion-pipeline/`. The default
configuration is `config/reference-source.yaml`. A Git-ignored
`config/reference-source.local.yaml`, if present, replaces it completely.
Alternatively, pass `--config PATH`.

To configure a local source, copy the default configuration and edit `source`:

```bash
cp config/reference-source.yaml config/reference-source.local.yaml
```

In PowerShell, use `Copy-Item` instead of `cp`. Example source paths:

```yaml
# Linux/macOS
source: /home/developer/reference/legacy-example-stages
# Windows: forward slashes avoid YAML escape sequences
# source: D:/reference/legacy-example-stages
```

The local umbrella repository must have its selected component submodules initialized.

| Setting | Meaning |
|---|---|
| `stage` | Stage tag, such as `step-00` or `step-04a` |
| `project_id` | Optional stable project identifier (set in `config/reference-source.yaml`, or `None` to mark project context missing) |
| `project_name` | Optional human-readable project name |
| `components` | Omit or use `[]` to select every component in that stage; a list restricts selection |
| `source` | HTTPS URL or local umbrella repository path |
| `workspace` | Checkout cache, default `.cache/reference` |
| `public_url` | Base URL used for revision-pinned source links |
| `include` | File extensions (for example `.java`) and supported exact filenames (for example `Dockerfile` — note: currently exact-match only, omitting `Dockerfile-catalog-native` and `Dockerfile.multistage`) |
| `exclude` | Repository-relative glob patterns with `/` separators. `**` crosses directories. Exclusions take precedence over includes. |
| `max_file_size_kb` | Maximum loaded file size, default 1024 KiB |

Each component is checked out at the commit pinned by the selected stage.
Components are processed sequentially; selecting all components does not enable
parallel downloads. Relative configuration paths are resolved from the current
working directory.

Database extraction rules live in `config/database-rules.yaml`. At runtime, `load_database_rules()` checks `DATABASE_RULES_PATH` (env var override, set in `backend/Dockerfile` for non-editable installs), then `DEFAULT_RULES_PATH`, then `./code-ingestion-pipeline/config/database-rules.yaml`, then `./config/database-rules.yaml`, raising `FileNotFoundError` if none exist. Direct database-extraction dependencies in `backend/pyproject.toml` are `sqlglot`, `javaproperties`, and `python-dotenv`.

The checkout cache is tied to its source. Use a separate workspace when switching
sources. The loader checks that component checkouts are clean and match their
pinned commits. It skips symlinks and paths outside the component, and reads
source files without building or running them.

CLI overrides:

```bash
uv run --project .. ingest --stage step-04a
uv run --project .. ingest --stage step-04a --project-id my-project --project-name "My Project"
uv run --project .. ingest --components monolith catalog-service
uv run --project .. ingest --config config/reference-source.local.yaml
uv run --project .. ingest --output-dir .cache/ingestion --verbose
uv run --project .. ingest --out .cache/export/sources.jsonl
```

`--out` writes an additional source export. Every run saves its own `sources.jsonl`
regardless of that option. There is no graph-mode option: extraction always runs
separately for each component with loaded files. An entirely empty selection fails
before extraction.

To persist an already-written handoff without repeating checkout or extraction:

```bash
uv run --project .. persist-handoff --handoff-dir .cache/ingestion/<existing-run>
uv run --project .. persist-handoff --handoff-dir .cache/ingestion/<existing-run> --project-id legacy-example-stages --stage step-06
```

To associate an already-persisted snapshot in Neo4j with extended project, stage,
component, file, and evidence context without replacing existing observations:

```bash
uv run --project .. associate-context --snapshot-id <snapshot-id> --handoff-dir .cache/ingestion/<existing-run> --project-id legacy-example-stages --stage step-06
```

This reads `snapshot-identity.json`, `entities.jsonl`, and `relationships.jsonl`
from the run folder and uses the same Neo4j connection settings as `ingest`.
It validates the snapshot and source revisions, reports rejected rows as JSON
on stderr (file, line, code and message), and replaces that snapshot with the
valid facts in one transaction. Edges with missing endpoints are rejected.
An unreadable manifest or file fails the import. A run without valid entities
leaves the existing snapshot in place. Add `--verbose` for a traceback on failure.

Developers control output and checkout locations and their Git ignore rules. The
pipeline does not enforce output placement or refuse Git commands based on the
original source directory. Keep the configured workspace separate from that source
and choose output paths that do not overwrite source files. Default `.cache/`
locations are Git-ignored.

## Python interface for backend callers

Import the operations directly from `migration_assistant.api`. For example,
with paths relative to `backend/`:

```python
from pathlib import Path

from migration_assistant.api import (
    associate_snapshot_context,
    extract_database_access,
    ingest_step,
    load_database_access,
    load_snapshot,
    load_snapshot_context,
    persist_database_access,
    persist_handoff,
)
from migration_assistant.domain.reference_source import load_config

config = load_config(Path("code-ingestion-pipeline/config/reference-source.yaml"))
result = ingest_step(config, Path("code-ingestion-pipeline/.cache/ingestion"))
snapshot = load_snapshot(result.snapshot_id)
context = load_snapshot_context(result.snapshot_id)

# Replay an existing run without extracting again:
handoff = persist_handoff(result.run_directory)

# Associate already-persisted Neo4j facts with extended graph context:
associated = associate_snapshot_context(
    result.snapshot_id,
    handoff_dir=result.run_directory,
    project_id="legacy-example-stages",
    stage_id="step-06",
)
```

`ingest_step` keeps its existing `(config, output_dir, *, source_export=None, on_loaded=None, progress=None)` signature and returns a `PipelineResult`.
`PipelineService.run` also keeps its existing call signature, writes `graph-context.json`, `database-access.json`, and per-component `extraction-coverage.json`, and calls `PersistenceWriter.persist_handoff(handoff, context=context)` followed by `PersistenceWriter.persist_database_access(database_access)`. Any custom `PersistenceWriter` implementation must accept `context: GraphContext | None = None` on `persist_handoff` and implement `persist_context(context: GraphContext) -> None` and `persist_database_access(graph: DatabaseAccessGraph) -> None`. See [database access extraction](../../Documentation/graph-schema/database-access-extraction.md) for supported rules, Neo4j representation, and limitations.

`persist_handoff` remains compatible with a single `handoff_dir` argument and accepts optional keyword-only overrides (`project_id`, `project_name`, `project_source`, `project_public_url`, `stage_id`, `ordinal`). It returns rejected rows in `handoff.issues`.
`associate_snapshot_context` attaches extended project, stage, component, file, and evidence context to an already-persisted snapshot in Neo4j without altering existing observations or symbol relationships.
`load_snapshot_context` reads the persisted context structure (`project`, `stages`, `snapshot`, `extraction_runs`, `components`, `evidences`, `counts`) for one `snapshot_id`.
The backend image includes the Python package for snapshot reads. Compose uses
`bolt://neo4j:7687` inside its network. Run extraction on the host as described
above.

The configuration selects the stage and components. `ingest_step` returns a
`PipelineResult` and accepts optional `source_export`, `on_loaded`, and `progress`
arguments matching `PipelineService.run`. `persist_handoff` and `load_snapshot`
return a `RelationshipHandoffResult` with `snapshot_id`, `all_entities`,
`all_relationships`, `entity_count`, and `relationship_count`. An absent snapshot
returns empty dictionaries and zero counts.

These synchronous functions use the same Neo4j settings as the CLI, open and close
a connection for each operation, and propagate exceptions to the caller. Importing
the module does not connect to Neo4j. Reads require an explicit snapshot ID;
stage-to-snapshot lookup is not part of this interface. The CLI commands wrap
these functions and retain their existing arguments and exit codes.

## Pipeline and artifacts

```text
CLI -> pinned checkout -> selected source files -> sources.jsonl
    -> Graphify per component -> graph.json + graph.html
    -> canonical handoff + snapshot identity
```

Dependencies are checked before graph extraction. Graphify receives the selected
original checkout paths and uses each component as its extraction root. This
preserves develop's per-component relative paths and node IDs. Graphify may parse
only a subset of selected formats; unparsed files are logged while the extracted
portion is retained. No clustering, community labeling, analysis, LLM calls, or
reports are generated.

Each successful source load creates a unique run directory:

```text
.cache/ingestion/<UTC-time>-<unique-suffix>/
  sources.jsonl
  bootstrap.log
  snapshot-identity.json
  code-graphs.jsonl
  entities.jsonl
  relationships.jsonl
  graph-context.json
  database-access.json
  relationship-issues.jsonl       # only when normalization reports issues
  graphs/<repoId>/
    extract.log
    extraction-coverage.json
    graphify-out/
      graph.json
      graph.html
      cache/
```

`bootstrap.log` records loading diagnostics. Each `extract.log` captures Python
extraction output, logging, and failure tracebacks in place of the former subprocess
log. There is no `cluster.log`. Extraction and handoff failures retain partial
outputs and report their location. Use `--verbose` for a terminal traceback. If HTML
export fails, any already-generated JSON remains available.

### Source export

`sources.jsonl` and the optional `--out` export contain the same records, one
JSON object per loaded file, sorted by component repository and path. The
[source file contract](../shared_contracts/source_file.py) defines the camelCase
fields, including the component `repoId`, stage, full `commitSha`, relative
`path`, language, and revision-pinned `githubUrl`. Each record includes the
raw byte size and SHA-256 hash, plus the decoded text and its encoding
(UTF-8 or Latin-1 fallback).

The loader reports skip counts by reason, including file filters, size limits,
binary content, symlinks and read errors.

## Canonical handoff

The relationship adapter preserves develop's canonical handoff behavior in
per-component mode, including its existing path-resolution behavior. Its outputs are:

- `entities.jsonl`: source-backed, external, and unresolved observations.
- `relationships.jsonl`: canonical relationships and original edge provenance.
- `code-graphs.jsonl`: repository roots with member and file observation IDs.
- `snapshot-identity.json`: source revisions, extractor versions, extraction
  configuration, and the deterministic snapshot ID shared by all facts.
- `graph-context.json`: project, stage, component, file, evidence, and coverage
  context written alongside canonical facts; see the
  [extended graph schema](../../Documentation/graph-schema/initial-graph-schema.md).
- `database-access.json`: extracted datastores, bindings, tables, and typed
  database access facts; see
  [database access extraction](../../Documentation/graph-schema/database-access-extraction.md).
- `relationship-issues.jsonl`: diagnostics with raw edge data, when present.

When Graphify reports one line for a declaration, the handoff writer uses
Tree-sitter to find the matching declaration in the pinned source file and
derive its inclusive end line. It keeps Graphify's start line and any existing
multi-line range. One-line declarations remain valid. Missing grammars,
ambiguous matches and syntax errors retain the original position. File spans
and relationship evidence follow the existing rules. The range extractor version
is included in snapshot identity, so re-ingest a stage to use the new ranges.

The normalizer and serialization use `../shared_contracts/`; the generated schema
is `../schemas/project-contract.schema.json`. Regenerate it from `backend/` with:

```bash
uv run python -m shared_contracts.schema
```

Snapshot configuration records `graphMode: per-component` even though the CLI no
longer exposes a mode switch. Only repositories represented by selected source
files contribute source revisions, matching develop. Known relationship labels use
the shared dictionary; unknown labels and original edge data are retained. Missing
locations become unresolved observations, and unresolvable edges are diagnosed.

Compatibility intentionally retains a known develop issue: for a component-relative
path such as `src/Main.java`, normalization can interpret `src` as the repository ID.
This can produce unresolved observations, missing relationship evidence, and empty
repository membership. Fixing it requires a separate output-contract change.

## Tests

See the [testing guide](../../Documentation/development/testing.md) for backend
and ingestion test commands, including optional runs against a local reference
checkout and a disposable Neo4j instance. 
