# Database access extraction and graph representation

Implements Research 3c ([`stage-comparison-research.md`](../stage-comparison-research.md#3c-database-access-which-service-uses-which-datastore)) to extract, classify, resolve, and persist database mappings, queries, operations, and datastore dependencies into Neo4j on top of the `#159` context graph ([`initial-graph-schema.md`](initial-graph-schema.md)).

## 1. Hexagonal Ports-and-Adapters Architecture

Database extraction follows `migration_assistant`'s Hexagonal layout so syntax lexers/parsers delegate to maintained libraries, framework-specific keys live in a declarative YAML catalog, and new persistence stacks plug in without modifying the orchestrator or Neo4j persistence:

- **Declarative rule catalog ([`config/database-rules.yaml`](../../backend/code-ingestion-pipeline/config/database-rules.yaml) & [`domain/database.py`](../../backend/code-ingestion-pipeline/src/migration_assistant/domain/database.py)):**
  Defines JDBC vendor defaults, Open Liberty / JPA / Quarkus / Panache configuration keys and annotations, Docker Compose service matchers, and standalone SQL image hints, validated via Pydantic (`DatabaseRulesCatalog`).
- **Abstract ports ([`application/ports/database_extraction.py`](../../backend/code-ingestion-pipeline/src/migration_assistant/application/ports/database_extraction.py)):**
  - `QuerySyntaxParser` (`split_script`, `analyze_sql`, `analyze_jpql`)
  - `KeyValueConfigParser`, `XmlConfigParser`, `ComposeConfigParser`
  - `ComposeDatastoreAdapter`
  - `DatabaseBindingAdapter` (`extract_bindings`)
  - `DatabaseAccessAdapter` (`extract_access`)
- **Framework-agnostic orchestrator ([`application/database_extractor.py`](../../backend/code-ingestion-pipeline/src/migration_assistant/application/database_extractor.py)):**
  `DatabaseAccessExtractor` runs registered `DatabaseBindingAdapter` and `DatabaseAccessAdapter` instances per component, joins AST spans onto Graphify `SymbolObservation` nodes, reconciles container hostnames, and builds `DatabaseAccessGraph`.
- **Concrete outbound adapters ([`adapters/outbound/database/`](../../backend/code-ingestion-pipeline/src/migration_assistant/adapters/outbound/database/)):**
  - *Library-backed syntax parsers ([`syntax_parsers.py`](../../backend/code-ingestion-pipeline/src/migration_assistant/adapters/outbound/database/syntax_parsers.py)):*
    `SqlglotQueryParser` (`sqlglot`), `JavaPropertiesConfigParser` (`javaproperties`), `DotenvConfigParser` (`python-dotenv`), `ExpatXmlConfigParser` (stdlib `xml.parsers.expat`), and `PyYamlComposeParser` (`PyYAML`).
  - *MVP framework adapters:*
    `LibertyJpaBindingAdapter`, `QuarkusDatasourceBindingAdapter`, `JpaAccessAdapter`, `QuarkusPanacheAccessAdapter`, `SqlScriptAdapter`, and `DockerComposeDatastoreAdapter`.
  - *Plug-in extensibility:*
    Future persistence stacks (such as a `QuarkusJakartaNoSqlAdapter` or `SpringDataAdapter`) implement `DatabaseBindingAdapter` / `DatabaseAccessAdapter` and register via `extractor.register_binding_adapter(...)` and `extractor.register_access_adapter(...)`.

---

## 2. Supported Extraction Rules (MVP)

### 2.1 Datastore configuration and environment bindings

| Source format | Adapter | Supported rules |
|---|---|---|
| **JPA `persistence.xml`** | `LibertyJpaBindingAdapter` | Parses `<persistence-unit name="…">`, `<jta-data-source>` / `<non-jta-data-source>` (normalizing `java:comp/env/…`), listed `<class>` and `<mapping-file>` declarations, direct JDBC URL properties (`javax.persistence.jdbc.url`, `jakarta.persistence.jdbc.url`, `hibernate.connection.url`), and schema-generation properties (`eclipselink.ddl-generation`, `javax.persistence.schema-generation.database.action`, `jakarta.persistence.schema-generation.database.action`, `hibernate.hbm2ddl.auto`). |
| **Open Liberty / WebSphere Liberty `server.xml`, `server.env`, `bootstrap.properties`** | `LibertyJpaBindingAdapter` | Parses active `<dataSource>` blocks and `<properties.*>` children (`properties.db2.jcc`, `properties.postgresql`, `properties.derby.embedded`, `properties`, etc.) with `expat` XML comment stripping (`<!-- … -->` blocks are ignored while preserving exact 1-based line spans). Resolves `${env.VAR}` against `.env` files (`DotenvConfigParser`) and `${VAR}` against `<variable>` declarations and `bootstrap.properties` (`JavaPropertiesConfigParser`), retaining every referenced line as source evidence. |
| **Quarkus / MicroProfile `application.properties`, `microprofile-config.properties`** | `QuarkusDatasourceBindingAdapter` | Parses default and named datasources (`quarkus.datasource.url`, `quarkus.datasource.jdbc.url`, `quarkus.datasource.<name>.*`), `quarkus.datasource.db-kind`, `quarkus.datasource.driver`, `quarkus.hibernate-orm.database.generation`, and `quarkus.hibernate-orm.sql-load-script` via `javaproperties`. Commented lines (`#`, `!`), multi-line `\` continuations, and non-production `%dev.` / `%test.` profile keys are handled per spec; `%prod.` overrides unprefixed defaults. Resolves `${VAR}` and `${VAR:default}` placeholders. |
| **Standalone SQL / database image components (`db2`, etc.)** | `SqlScriptAdapter` | Extracts database vendor and database name from `CONNECT TO <db>`, `CREATE DATABASE <db>`, `Dockerfile*` (`FROM ibmcom/db2…`, `ENV DBNAME=…`, `ENV POSTGRES_DB=…`), and shell scripts (`db2 connect to <db>`). Reconciles hostless database components against the unique matching `(kind, canonical_database_name)` datastore in the snapshot when unambiguous. |
| **Docker Compose (`docker-compose*.yml`)** | `DockerComposeDatastoreAdapter` | Extracts `services.<name>` container names, images, ports, and database environment variables (`DBNAME`, `POSTGRES_DB`, `MYSQL_DATABASE`, `MARIADB_DATABASE`) via `PyYAML` line marks to enrich `Datastore.container_name` and attach Compose line evidence when matching hostnames (`storefront-db2`, `postgres`) are present. |

**Component-scoped JNDI isolation:** JNDI datasource lookups (such as `jdbc/orderds`) resolve strictly within the declaring component's own configuration. Leftover frozen copies—such as `frontend-dojo`'s `CustomerOrderServices/ejbModule/META-INF/persistence.xml` and `Common/*.sql`, where `frontend-dojo`'s `liberty/server.xml` defines no `<dataSource>`—are recorded with `resolution_status = "unresolved"` (`resolution_reason = "unconfigured_jndi"`) and never leak into `monolith`'s resolved Db2 datastore.

### 2.2 Entity mappings and queries

- **JPA / Jakarta Persistence Java annotations (`JpaAccessAdapter` via `tree-sitter-java`):**
  - `@Entity` (with optional `name`), `@Table(name, schema)`, `@SecondaryTable(name)`, `@JoinTable(name)`, `@CollectionTable(name)`, and `@Inheritance(strategy)`.
  - Single-table JPA inheritance (`SINGLE_TABLE` or default `@Inheritance`): `@Entity` subclasses without `@Table` (such as `ResidentialCustomer extends AbstractCustomer`) inherit their parent entity's resolved table (`CUSTOMER`).
  - `@Embeddable` value classes (such as `Address`, `LineItemId`) do not produce standalone `Table` nodes.
  - `@NamedQuery`, `@NamedQueries`, `@NamedNativeQuery`, and `@NamedNativeQueries`, including `static final String` query-name or query-body constants across classes in the component.
- **JPA XML mappings (`orm.xml` and `<mapping-file>`):**
  - `<entity>`, `<table>` (taking JPA-standard precedence over `@Table`), `<join-table>`, `<collection-table>`, `<named-query>`, and `<named-native-query>`.
- **Quarkus Hibernate ORM Panache (`QuarkusPanacheAccessAdapter`):**
  - Active-record entities extending `PanacheEntity` / `PanacheEntityBase` and repository beans implementing `PanacheRepository<T>` / `PanacheRepositoryBase<T, Id>`.
- **SQL and JPQL analysis (`SqlglotQueryParser` via `sqlglot`):**
  - Native SQL `SELECT … FROM` (including CTE scope filtering so `WITH cte AS (…) SELECT … FROM cte` resolves only physical tables, comma-separated `FROM` lists, `JOIN` clauses, and Db2 `WITH UR` isolation clauses), `INSERT INTO`, `UPDATE`, `DELETE FROM`, `MERGE INTO`, and DDL (`CONNECT TO`, `CREATE DATABASE`, `CREATE/ALTER/DROP/TRUNCATE TABLE` including Db2 `IN <tablespace>`, `CREATE INDEX … ON`), with `--` and `/* … */` comments stripped via `sqlglot.tokenize()` while preserving 1-based statement line spans.
  - JPQL `SELECT … FROM`, `FROM …`, `JOIN [FETCH] alias.field`, JPA 1.0 `IN(alias.field)` collection joins (resolving both target `@Entity` tables and `@JoinTable` join tables such as `PROD_CAT`), `UPDATE Entity …`, and `DELETE [FROM] Entity …`.

### 2.3 Access classification and datastore resolution status

Every extracted `DatabaseAccessFact` carries one of five `access_kind` values and maps to a dedicated Neo4j relationship type so mapping or initialization declarations are never misinterpreted as confirmed runtime reads or writes:

| `access_kind` | Neo4j relationship | Supported constructs |
|---|---|---|
| `read` | `READS_TABLE` | `EntityManager.find`, `getReference`, `refresh`; `SELECT` queries executed via `createNamedQuery`, `createQuery` (JPQL or `CriteriaQuery`), `createNativeQuery`, or JDBC `prepareStatement`/`executeQuery`; Quarkus Panache entity/repository `findById`, `find`, `list`, `listAll`, `stream*`, `count`. |
| `write` | `WRITES_TABLE` | `EntityManager.persist`, `merge`, `remove`; managed-entity dirty-checking mutations (`entity.setX(…)` / `entity.field = …`) inside `@Transactional` / `@Stateless` persistence classes (excluding transient unpersisted `new Entity()` locals and input DTO parameters); `INSERT`/`UPDATE`/`DELETE`/`MERGE` via JPQL, native SQL, `CriteriaUpdate`/`CriteriaDelete`, Panache `persist*`/`update`/`delete*`, or JDBC `executeUpdate`. |
| `mapping_only` | `MAPS_TABLE` | `@Entity`, `@Table`, `@JoinTable`, `@CollectionTable`, `@SecondaryTable`, `orm.xml` `<entity>`/`<table>`/`<join-table>`, and uninvoked `@NamedQuery`/`@NamedNativeQuery` declarations. **Never** interpreted as confirmed `read` or `write`. |
| `init` | `INITIALIZES_TABLE` / `INITIALIZES_DATASTORE` | SQL DDL and startup seed scripts (`createOrderDB.sql`, `orderdb-data.sql`, `import.sql` via `quarkus.hibernate-orm.sql-load-script`) and schema-generation settings (`quarkus.hibernate-orm.database.generation`, `eclipselink.ddl-generation`, `javax.persistence.schema-generation.database.action`, `hibernate.hbm2ddl.auto`). |
| `unknown` | `UNKNOWN_DATABASE_ACCESS` | Dynamic/non-constant query strings (`em.createQuery(dynamicVar)`), references to undefined named queries (`em.createNamedQuery("missing")`), dynamic `Class<?>` arguments in `em.find`, or persistence calls on unresolved non-entity types. |

Every `Datastore`, `BINDS_DATASTORE` edge, and access edge also carries an explicit `resolution_status`:

- `resolved`: Vendor, host (or reconciled database service), and database name are deterministically resolved.
- `unresolved`: Required configuration is missing or incomplete (for example, `unresolved_placeholder` for `${env.MISSING_HOST}`, `unconfigured_jndi` for `frontend-dojo`'s `jdbc/orderds`, or `missing_datastore_configuration`).
- `ambiguous`: Multiple conflicting targets match the same binding (for example, `conflicting_datasources` for duplicate active `<dataSource jndiName="…">` blocks, `ambiguous_persistence_unit` when multiple persistence units target different datastores without `unitName`, or `ambiguous_compose_container`).
- `unsupported`: Unrecognized or non-JDBC scheme/format (for example, `r2dbc:…`, `mongodb://…`, or invalid port syntax when no corresponding adapter is registered).

---

## 3. Neo4j Graph Representation

All database access facts are persisted additively (`replace_props=False` on shared anchors) through [`Neo4jPersistenceWriter`](../../backend/code-ingestion-pipeline/src/migration_assistant/adapters/outbound/neo4j.py) and [`Neo4jDatabaseWriter`](../../backend/code-ingestion-pipeline/src/migration_assistant/adapters/outbound/neo4j_database.py), reusing `Neo4jGraphStore` and the `#159` context nodes (`Snapshot`, `Component`, `ComponentState`, `File`, `Evidence`, `Observation`).

```mermaid
flowchart TD
    S["Snapshot (snapshot_id)"]
    CS["ComponentState (snapshot_id, repo_id)"]
    C["Component (repo_id)"]
    F["File (snapshot_id, file_id)"]
    SYM["Observation / SymbolObservation (snapshot_id, observation_id)"]
    DS["Datastore (snapshot_id, datastore_id)"]
    T["Table (snapshot_id, table_id)"]
    EV["Evidence (evidence_id)"]

    S -->|HAS_COMPONENT| CS
    CS -->|OF_COMPONENT| C
    S -->|SCOPES| DS
    S -->|SCOPES| T
    S -->|HAS_EVIDENCE| EV
    DS -->|STORES| T
    CS -->|BINDS_DATASTORE| DS
    F -->|BINDS_DATASTORE| DS
    SYM -->|"READS_TABLE / WRITES_TABLE / MAPS_TABLE"| T
    SYM -->|UNKNOWN_DATABASE_ACCESS| DS
    F -->|"INITIALIZES_TABLE / MAPS_TABLE"| T
    F -->|INITIALIZES_DATASTORE| DS
    CS -->|"READS_TABLE / WRITES_TABLE / MAPS_TABLE / INITIALIZES_TABLE"| T
    CS -->|"INITIALIZES_DATASTORE / UNKNOWN_DATABASE_ACCESS"| DS
    EV -->|EVIDENCES| DS
    EV -->|EVIDENCES| T
```

### 3.1 Node keys and properties

- **`Datastore` (`unique: (snapshot_id, datastore_id)`)**:
  `datastore_key` (for example, `db2:storefront-db2:orderdb`, `postgresql:postgres:postgres`, or `unresolved:<repo_id>:<binding>`), `kind` (`db2`, `postgresql`, …), `host`, `port`, `database_name`, `canonical_database_name`, `container_name`, `resolution_status`, `resolution_reason`, `unresolved_placeholders`, `evidence_ids`, `evidence_locators`.
- **`Table` (`unique: (snapshot_id, table_id)`)**:
  Keyed within a snapshot by `(datastore_key, canonical_name)` (`table_key`), keeping duplicated tables on different datastores (such as Db2 `PRODUCT` and PostgreSQL `product`) as distinct physical `Table` nodes while sharing `canonical_name = "product"`. Carries `name`, `canonical_name`, `schema_name`, `naming_source` (`explicit`, `sql`, `jpa_default`), `entity_names`, `resolution_status`, `evidence_ids`, `evidence_locators`.
- **Access relationships (`READS_TABLE`, `WRITES_TABLE`, `MAPS_TABLE`, `INITIALIZES_TABLE`, `INITIALIZES_DATASTORE`, `UNKNOWN_DATABASE_ACCESS`)**:
  Emitted both at the fine-grained `:Observation` / `:File` level (keyed by `record_id`, with primary `span_*` properties) and aggregated at the `:ComponentState` level (keyed by `(snapshot_id, resolution_status)`), carrying `access_kind`, `operations`, `resolution_status`, `resolution_reason`, `query_names`, `entity_names`, `evidence_ids`, and commit-pinned `evidence_locators` (`git:<repo>@<sha>:<path>#L<a>-L<b>`).

### 3.2 Example Neo4j verification queries

```cypher
// 1. Verify monolith confirmed read access to Product on Db2
MATCH (s:Snapshot {snapshot_id: $snapshot_id})-[:HAS_COMPONENT]->(cs:ComponentState)
      -[:OF_COMPONENT]->(c:Component {repo_id: 'legacy-example-monolith'})
MATCH (cs)-[:HAS_CODE_GRAPH]->(:CodeGraph)-[:HAS_MEMBER]->(sym:SymbolObservation)
      -[r:READS_TABLE {resolution_status: 'resolved'}]->(t:Table {canonical_name: 'product'})
      <-[:STORES]-(ds:Datastore {kind: 'db2', resolution_status: 'resolved'})
RETURN c.repo_id, sym.name, r.operations, ds.host, ds.database_name, r.evidence_locators;

// 2. Verify Catalog service confirmed write (update) operations on PostgreSQL
MATCH (s:Snapshot {snapshot_id: $snapshot_id})-[:HAS_COMPONENT]->(cs:ComponentState)
      -[:OF_COMPONENT]->(c:Component {repo_id: 'legacy-example-catalog-service'})
MATCH (cs)-[:HAS_CODE_GRAPH]->(:CodeGraph)-[:HAS_MEMBER]->(sym:SymbolObservation)
      -[r:WRITES_TABLE {resolution_status: 'resolved'}]->(t:Table {canonical_name: 'product'})
      <-[:STORES]-(ds:Datastore {kind: 'postgresql', resolution_status: 'resolved'})
RETURN c.repo_id, sym.name, r.operations, ds.host, ds.database_name, r.evidence_locators;

// 3. Detect tables duplicated across distinct resolved datastores (Db2 vs. PostgreSQL)
MATCH (ds:Datastore {snapshot_id: $snapshot_id, resolution_status: 'resolved'})-[:STORES]->(t:Table)
WITH t.canonical_name AS canonical_table, collect(DISTINCT ds.datastore_key) AS datastores
WHERE size(datastores) > 1
RETURN canonical_table, datastores;

// 4. Inspect unresolved, ambiguous, or unsupported datastore bindings and unknown accesses
MATCH (cs:ComponentState {snapshot_id: $snapshot_id})-[r:BINDS_DATASTORE]->(ds:Datastore)
WHERE r.resolution_status <> 'resolved'
RETURN cs.repo_id, r.binding_name, r.resolution_status, r.resolution_reason,
       ds.unresolved_placeholders, r.evidence_locators;
```

---

## 4. Limitations

- **Relational MVP adapter scope (NoSQL & Spring Data via plug-in adapters):** The default MVP adapter set covers relational SQL / JDBC / JPA / Open Liberty / Quarkus Panache stacks in `legacy-example-stages`. Non-JDBC URI schemes (such as `mongodb://…`, `redis://…`, or `r2dbc:…`) are marked `resolution_status = "unsupported"` until a dedicated `DatabaseBindingAdapter` / `DatabaseAccessAdapter` (such as a future `QuarkusJakartaNoSqlAdapter` or `SpringDataAdapter`) is registered.
- **Static analysis only:** Repositories and containers are never built or executed. Dynamic SQL assembled at runtime (for example, `StringBuilder` queries or external user/filter concatenation) cannot be statically resolved to table names and is recorded explicitly as `UNKNOWN_DATABASE_ACCESS` (`access_kind = "unknown"`).
- **Identifier case folding:** Unquoted SQL and JPA default table identifiers are folded to lowercase `canonical_name` within each datastore so JPA default entity names (such as `Product`) reconcile with SQL DDL/DML (`PRODUCT` in Db2, `product` in PostgreSQL). Databases configured with case-sensitive quoted identifiers that differ only by case in the same datastore are merged under `canonical_name`.
- **Schema generation settings at runtime:** Static declarations such as `eclipselink.ddl-generation` or `quarkus.hibernate-orm.database.generation` are recorded as `init` (`schema_generation`) facts based on configuration text; whether a container runtime provider applies or ignores them against an existing database schema is not verified dynamically.
- **Inter-procedural entity tracking:** Managed-entity dirty-checking (`jpa_dirty_write`) inspects `@Transactional` / `@Stateless` classes that inject `EntityManager` and tracks types across local variables, loops, fields, and same-class helper return types, but does not perform whole-program inter-class points-to analysis.
