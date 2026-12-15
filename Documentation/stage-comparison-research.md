# Research: runtime wiring for the stage comparison (#131)

*Research result for ticket #131 and PR #152 · 1 Dec 2026*

This document answers the open part of #131: **how** to extract relationships
between components, database access and deployment wiring so that two stages
can be compared and the industry partner's (iteratec) four example views can be
derived. The implementation goes to the follow-up tickets in section 8. The
code-level comparison that already exists is described in
[stage-comparison.md](stage-comparison.md).

**Evidence notation.** Every claim cites a file read in this research:

- `step-06:scripts-docker/build-and-run-catalog.sh:21` is a file of the umbrella
  repository `legacy-example-stages` at a stage tag, read with `git show`.
- `proxy@c52d943:nginx-catalog-native.conf:33` is a file of a component
  repository at the commit that the stage tag pins (`git ls-tree <tag> components/`,
  same SHA as `stage.json` `komponenten.<name>.sha`).
- `migrator:<path>:<line>` is a file of this repository.

`STEPS.md` and `ARCHITECTURE.md` are the same blob at `step-04d`, `step-05` and
`step-06`, so their line numbers hold for all three tags. `ARCHITECTURE.md` has
known errors (see 6.4); it is used only for comparison, never as a source.

Pinned component commits:

| Component | step-04d | step-05 | step-06 |
|---|---|---|---|
| monolith | `cdc24a6` (WebSphere Liberty, folder `monolith-liberty`) | `fc150cc` (Open Liberty, `monolith-open-liberty`) | `73ab85c` (Open Liberty cloud-native, `monolith-open-liberty-cloud-native`) |
| proxy | `e9082cc` | `2345af9` | `c52d943` |
| frontend-dojo | `e3de0e0` | `efe2253` | `3b8b20d` |
| catalog-service | `b7c5be4` (`catalog`) | not in stage | `474422c` (`service-catalog-quarkus`) |
| db2 | `b9090ef` | `4f4f3d2` | `129ed26` |

Source: `stage.json` `komponenten` and `kompatibilitaets_links` at each tag. The
original folder names matter, because the start scripts use them
(`step-06:scripts-docker/build-and-run-catalog.sh:23`).

## 1. Goal and scope

- **#131** asks for a comparison of two stages that reports added, removed,
  modified and unchanged components, **changes in relationships and
  dependencies**, and **changes in database access and deployment
  configuration**, with source evidence. PR #152 covers the first part on code
  level (files, symbols, code relationships).
- **Review feedback.** One reviewer (approved) asked that a component also counts
  as modified when only its relationships change; this is now done in
  `migrator:backend/app/stage_compare.py` (end of `compare_stage_data`) and
  tested by `test_relationship_only_change_marks_component_modified`. The other
  reviewer asked to use #131 to research how runtime relationships, DB access
  and deployment wiring can be extracted and stored, and to implement it in new
  tickets, together with Neo4j persistence, an API and a frontend.
- **The industry partner's four views** for step-05 → step-06: (1) building
  blocks level 1, (2) migration matrix (business function × stage),
  (3) deployment, (4) runtime view of the price update. Their requirement: the
  views must be **derived from code and configuration**, and evidence must come
  **from what is actually started**, not from every file in the repository.

Out of scope here: implementation, step-07 and later (not verified), the
OpenShift files (`step-09`, `step-10`).

## 2. What is active per stage

A stage tag contains more start scripts, compose files and proxy configurations
than it uses. Only the start scripts named in `STEPS.md` decide what runs. The
chain is: start script → `docker build -f <Dockerfile> -t <image> <folder>` and
`docker-compose -f <file> up` → compose `image:` → Dockerfile `COPY … nginx.conf`.

| | step-04d | step-05 | step-06 |
|---|---|---|---|
| Start (STEPS.md) | as step-04c (`build-and-run-monolith-db2.sh`, l.94/100) + catalog (`run-database-postgres-catalog.sh`, `build-and-run-catalog.sh`, l.89) + `run-kafka.sh` (l.105) | `build-and-run-splitted-frontend-open.sh` (l.111); Db2 via `build-and-run-monolith-db2.sh` is **inferred** from l.94, l.111 does not name it | Db2, Postgres, Kafka, then `build-and-run-catalog.sh` (l.118) |
| Main script | `build-and-run-catalog.sh` | `build-and-run-splitted-frontend-open.sh` | `build-and-run-catalog.sh` |
| Proxy image | `-f Dockerfile-catalog` (script l.16) | `-f Dockerfile-splitted-frontend-open` (l.16) | `-f Dockerfile-catalog-native` (l.21) |
| Active nginx config | `nginx-catalog.conf` (`proxy@e9082cc:Dockerfile-catalog:3`) | `nginx-splitted-frontend-open.conf` (`proxy@2345af9:Dockerfile-splitted-frontend-open:3`) | `nginx-catalog-native.conf` (`proxy@c52d943:Dockerfile-catalog-native:3`) |
| Main compose file | `docker-compose-catalog.yml` | `docker-compose-splitted-frontend-open.yml` (l.36) | `docker-compose-catalog-native.yml` (l.33) |
| Other compose files | `docker-compose-monolith-db2.yml`, `-postgres-catalog.yml`, `-kafka.yml` | `docker-compose-monolith-db2.yml` | `docker-compose-monolith-db2.yml`, `-postgres-catalog.yml`, `-kafka.yml` |
| Monolith image | `storefront-backend` from `monolith-liberty/` | `storefront-backend-open` from `monolith-open-liberty/` (l.22) | `storefront-backend-open-native` from `monolith-open-liberty-cloud-native/`, `Dockerfile.multistage` (l.23-24) |

Script line numbers refer to the main script of that column. The db2, postgres
and kafka compose files are identical at the three tags (`diff` of the files).

**Traps found** (the reason why "every file in the repository" gives wrong
answers):

- step-06 has three proxy configs with catalog routes (`nginx-catalog.conf`,
  `nginx-catalog-native.conf`, `nginx-all-quarkus.conf`); only
  `-native` is used. `nginx-catalog.conf` points to `storefront-backend-open:9080`
  (`proxy@c52d943:nginx-catalog.conf:10`), a container that step-06 does not
  start; `nginx-all-quarkus.conf` points to `storefront-backend-quarkus:8080`
  (l.10), the step-07 monolith.
- step-05 still contains `build-and-run-catalog.sh` and
  `docker-compose-catalog.yml` with a `storefront-catalog` service
  (`step-05:scripts-docker/docker-compose-catalog.yml:37-44`), but the script
  builds `${root_folder}/catalog`, which does not exist in this stage. Not
  started.
- step-05's script connects containers that may not exist
  (`docker network connect … storefront-backend`, l.31).
- Compose files declare no `depends_on` between application and data
  containers; dependencies come from configuration (section 3c), the start
  order only from `STEPS.md`.

**Consequence for the tool:** the entry scripts per stage cannot be found in
code; they are prose in `STEPS.md`. Everything after the entry script can be
traced mechanically. We propose a small hand-written start manifest per stage
(section 4) and asking the industry partner whether `stage.json` can carry it
(section 10).

## 3. Extraction rules

### 3a. Proxy routes: location → upstream → container → handler

1. Active nginx config from section 2.
2. `upstream <name> { server <host>:<port>; }` → container name and port.
3. `location <prefix> { proxy_pass http://<upstream>; }` → route. nginx picks
   the **longest matching prefix**, so a more specific route shadows the
   catch-all.
4. Container → image → build folder → component (start script + `stage.json`
   `kompatibilitaets_links`).
5. Handler: full path = context root + `@ApplicationPath` + class `@Path` +
   method `@Path`. Match the route prefix against these paths.

Example step-06, `GET /CustomerOrderServicesWeb/jaxrs/Product?categoryId=2`:

| Step | Value | Evidence |
|---|---|---|
| location | `/CustomerOrderServicesWeb/jaxrs/Product` (longer than `/CustomerOrderServicesWeb/jaxrs/`) | `proxy@c52d943:nginx-catalog-native.conf:51-52` vs `:33-34` |
| upstream | `storefront-catalog` → `storefront-catalog:8082` | `…nginx-catalog-native.conf:17-19` |
| container | `storefront-catalog`, image built from `service-catalog-quarkus/` | `step-06:scripts-docker/docker-compose-catalog-native.yml:37-44`, `build-and-run-catalog.sh:29-30` |
| port | Quarkus listens on 8082 | `catalog-service@474422c:src/main/resources/application.properties:1` |
| handler | `ProductResource.getProductsByCategory` (class `@Path` carries the full prefix, no context root in Quarkus) | `catalog-service@474422c:src/main/java/com/ibm/catalog/ProductResource.java:28,36-38` |

Same request at step-05: only `/` and `/CustomerOrderServicesWeb/jaxrs/` exist
(`proxy@2345af9:nginx-splitted-frontend-open.conf:20,29`) → upstream
`storefront-backend-open:9080` (l.9-10) → context root `CustomerOrderServicesWeb`
(`monolith@fc150cc:CustomerOrderServicesApp/META-INF/application.xml:11`) +
`@ApplicationPath("jaxrs")` (`…/CustomerServicesApp.java:6`) + `@Path("/Product")`
(`…/resources/ProductResource.java:21`).

At step-06 the monolith's `CategoryResource` (`@Path("/jaxrs/Category")`,
`monolith@73ab85c:src/main/java/org/pwte/example/resources/CategoryResource.java:22`,
context root `server.xml:19`, `@ApplicationPath("/")`
`CustomerServicesApplication.java:6`) still exists but is **shadowed** by the
proxy. Rule: a handler whose path is never reached by an active route is
reported as *unreachable*, not as removed.

Limits: regex locations, `rewrite` and `proxy_pass` with a URI part are not in
these configs; a parser should flag them as unsupported instead of guessing.

### 3b. Kafka: topic, producer, consumer

| Pattern | Role | Example |
|---|---|---|
| `KafkaProducerRecord.create("<topic>", …)` / `producer.write` (Vert.x client) | producer, topic is a string literal | `catalog-service@474422c:…/ProductResource.java:95-96`, called from `PUT {id}` (l.51-67) |
| `@Incoming("<channel>")` (MicroProfile Reactive Messaging) | consumer of a channel | monolith `monolith@73ab85c:src/main/java/org/pwte/example/ProductPriceChanged.java:14`; catalog itself `catalog-service@474422c:…/ProductPriceChanged.java:9` |
| `mp.messaging.incoming.<channel>.connector=…kafka` | binds the channel to Kafka; topic = channel name unless `….topic=` is set | `monolith@73ab85c:src/main/resources/META-INF/microprofile-config.properties:1-3`, `catalog-service@474422c:…/application.properties:18-19` |
| `bootstrap.servers` / `kafka.bootstrap.servers` | broker host → container | `kafka:9092` in `microprofile-config.properties:6` and `application.properties:22` → `step-06:scripts-docker/docker-compose-kafka.yml:22-37` |

Message format: plain text `productId#newPrice`
(`ProductResource.java:95`, parsed in monolith `ProductPriceChanged.java:20-21`).
The consumer calls `updateLineItem`, which sets `PRICE_CURRENT` on line items of
the logged-in demo customer only
(`monolith@73ab85c:…/service/CustomerOrderServicesImpl.java:44-56`,
`…/domain/LineItem.java:56`).

Findings: the catalog **consumes its own topic** (log only). step-05's monolith
has the `mpReactiveMessaging-1.0` feature (`monolith@fc150cc:liberty/server.xml:7`)
but **no** `@Incoming` class (`git grep` over the whole tree); the "consumer stub"
named in `STEPS.md:110` is not in this commit. Rule: a producer→consumer edge
exists only if both ends are active in the stage **and** a consumer is in a
different component; Kafka must also be started.

### 3c. Database access: which service uses which datastore

| Service | Chain | Evidence |
|---|---|---|
| monolith step-05 | JPA unit `CustomerOrderServices` → `jdbc/orderds` → Liberty `dataSource` with `${env.DB2_HOST}` → `server.env` `DB2_HOST=storefront-db2`, `ORDERDB` | `monolith@fc150cc:CustomerOrderServices/ejbModule/META-INF/persistence.xml:4-15`, `liberty/server.xml:32-34`, `liberty/server.env:1,3` |
| monolith step-06 | JPA unit `jpa-unit` → `jdbc/orderds` → `dataSource` `serverName="storefront-db2"`, `ORDERDB`, port 50000 (the active block is the second one; the first is commented out) | `monolith@73ab85c:src/main/resources/META-INF/persistence.xml:7-17`, `src/main/liberty/config/server.xml:54-76` |
| catalog step-04d/06 | Quarkus `quarkus.datasource.url=jdbc:postgresql://postgres:5432/postgres`, schema `drop-and-create`, seed `import.sql` | `catalog-service@474422c:src/main/resources/application.properties:6,10,16` |
| Db2 container | image `storefront-db2`, DB `orderdb`, tables from `createOrderDB.sql` | `step-06:scripts-docker/docker-compose-monolith-db2.yml:9-20`, `db2@129ed26:createOrderDB.sql:3-131` |

Entity → table: `@Table(name=…)`, else the class name (JPA default). Monolith
step-06: `CUSTOMER`, `LINE_ITEM`, `ORDERS`, `Category`, `Product`
(`…/domain/AbstractCustomer.java:25`, `LineItem.java:40`, `Order.java:25`,
`Category.java:22`, `Product.java:21`). Catalog: `category`, `product`,
`productcategory` (`Product.java:15,33`, `import.sql`).

Rules: resolve host names in JDBC URLs and datasource properties against
container names of the active compose files (`storefront-db2`, `postgres`);
read `${env.X}` from `server.env`; ignore commented-out XML blocks; flag
unresolved placeholders as *unknown*.

Finding: **catalog data lives in two databases.** The monolith still reads
`Product` from Db2 when items are added to the cart
(`monolith@73ab85c:…/CustomerOrderServicesImpl.java:77,185`), while the catalog
updates prices only in Postgres (`ProductResource.java:59-65`). The Kafka event
updates only `LINE_ITEM.PRICE_CURRENT`. This is a remaining dependency between
old and new that none of the four views shows.

Path-based categories are not enough: `frontend-dojo` ships an old copy of
`persistence.xml`, `orm.xml` and `Common/*.sql` (in the step-06 ingestion run,
`sources.jsonl`) that no active container uses for DB access.

### 3d. Deployment: containers, images, ports, networks

| Source | Gives |
|---|---|
| active compose files | `container_name`, `image`, `ports` (host:container), `environment`, external network `store-front-network` (`docker-compose-catalog-native.yml:3-6`) |
| start script `docker build` lines | image tag → build folder → component, and which Dockerfile (`build-and-run-catalog.sh:21-30`) |
| Dockerfile | base image, copied configuration (`COPY nginx-catalog-native.conf /etc/nginx/nginx.conf`), exposed port |
| server configuration | port the process really listens on: Liberty `httpPort` (`monolith@73ab85c:src/main/liberty/config/server.xml:14-17` → 9088), Quarkus `quarkus.http.port` |

Check rule: compare the compose container port with the listening port. In
step-06 the compose file maps `9088:9080`
(`docker-compose-catalog-native.yml:23-24`) while the monolith listens on 9088,
and the proxy uses 9088 (`nginx-catalog-native.conf:10`). The tool should report
this mismatch (known problem, `STEPS.md:120`), not resolve it.

## 4. Proposed graph extension

All new nodes belong to one snapshot (`snapshot_id`, like the existing
`Observation` nodes in `migrator:backend/code-ingestion-pipeline/src/migration_assistant/adapters/outbound/neo4j.py`)
and carry `evidence` references in the existing format
(`git:<repo>@<sha>:<path>#L<a>-L<b>`).

| Node | Key (within a snapshot) | Main properties |
|---|---|---|
| `Stage` | stage tag | umbrella commit, start manifest digest |
| `StartScript` | path in umbrella | order |
| `Container` | `container_name` | image, ports, environment, compose file |
| `Image` | image tag | Dockerfile path, build folder, component `repoId` |
| `Route` | proxy config + location | prefix, match type |
| `Endpoint` | HTTP method + full path | handler symbol |
| `Topic` | broker + topic name | message format if known |
| `Datastore` | container + database name | kind (Db2, Postgres) |
| `Table` | datastore + table name | |

| Relationship | From → To | Evidence from |
|---|---|---|
| `ACTIVE_IN_STAGE` | `Container`, `Route`, `Topic`, … → `Stage` | start manifest + trace |
| `STARTS` | `StartScript` → `Container` | `docker-compose -f … up` |
| `RUNS_IMAGE`, `BUILT_FROM` | `Container` → `Image` → component / `Dockerfile` file | compose, `docker build` |
| `ROUTES_TO` | `Route` → `Container` (port) | nginx `proxy_pass` + `upstream` |
| `HANDLED_BY` | `Route` → `Endpoint` → existing symbol node | JAX-RS / Quarkus annotations |
| `PUBLISHES`, `CONSUMES` | symbol → `Topic` | 3b |
| `READS_WRITES` | component / entity symbol → `Table` → `Datastore` | 3c |
| `RUNS_IN` | component → `Container` | image → build folder |
| `CONFIGURED_BY` | any of the above → source file (path + lines) | evidence |

Links to existing data: `HANDLED_BY`, `PUBLISHES`, `CONSUMES` and
`READS_WRITES` end at existing `SymbolObservation` nodes (handler method,
producer method, entity class), so the code graph and the runtime graph join.

**Prerequisites in ingestion** (verified gaps):

- The umbrella repository is checked out but not ingested; only
  `stage.json` `komponenten` become source members
  (`migrator:backend/code-ingestion-pipeline/src/migration_assistant/adapters/outbound/git/local_git.py:225-238`).
  Start scripts and compose files are therefore not in the graph. Ingest the
  umbrella files `scripts-docker/`, `stage.json` and `STEPS.md` as an extra
  source member.
- The include filter matches only `Dockerfile` exactly
  (`migrator:backend/code-ingestion-pipeline/config/reference-source.yaml:23-35`,
  `…/git/source_loader.py:40,178-187`). The files that step-06 actually uses,
  `Dockerfile-catalog-native` and `Dockerfile.multistage`, are **missing** from
  the step-06 run's `sources.jsonl`. Add `Dockerfile*`.
- Start manifest: a small reviewed file, for example
  `config/stage-start.yaml`, `{step-06: [run-monolith-db2…, run-database-postgres-catalog.sh, run-kafka.sh, build-and-run-catalog.sh]}`,
  until the reference repository carries this in `stage.json`.

## 5. The four views

Effort: S ≤ 2 days, M ≤ 1 sprint, L > 1 sprint, after the graph extension.

| View | Data needed | How to derive | Effort | Limits |
|---|---|---|---|---|
| 1 Building blocks L1 | active containers, `RUNS_IN`, `ROUTES_TO`, `PUBLISHES`/`CONSUMES`, `READS_WRITES`; diff to previous stage | one node per component/infrastructure container, edges from routes, topics, datastores; colour from the comparison | M | Colour must follow the architecture level, not file changes (see 6.4); no detail inside the monolith |
| 2 Migration matrix | mapping file + active routes and topics per stage | for each function and stage: evaluate route patterns against active routes (who handles them) and topics against producers/consumers | S (once routes and topics exist) | Coarse; mapping is domain knowledge |
| 3 Deployment | active containers, ports, network, `STARTS`, datastores | directly from compose + start manifest; edges from config hosts | S | Mostly configuration, almost empty before `step-04a`; port mismatch must be shown |
| 4 Runtime | one chosen flow: route → endpoint → call chain → topic → consumer → table | graph path query from a starting endpoint | L | Someone chooses the flow; call chains across the broker are only as good as 3b; order of steps is inferred, not observed |

**Our opinion on view 2 (migration matrix): semi-automatic.** Keep a small
hand-written mapping file in this repository, for example:

```yaml
catalog-categories: {routes: ["/CustomerOrderServicesWeb/jaxrs/Category"]}
catalog-products:   {routes: ["/CustomerOrderServicesWeb/jaxrs/Product"]}
price-update:       {topics: ["product-price-updated"]}
cart-open-order:    {routes: ["/CustomerOrderServicesWeb/jaxrs/Customer/OpenOrder"]}
order-submit:       {routes: ["POST /CustomerOrderServicesWeb/jaxrs/Customer/OpenOrder"]}
customer-data:      {routes: ["/CustomerOrderServicesWeb/jaxrs/Customer", "/CustomerOrderServicesWeb/jaxrs/Customer/Info"]}
```

Every cell is then derived per stage from the active configuration
(longest-prefix match → container → component; topic → producers and consumers
in other components). Only the six lines above are hand-written; they are
cheap to write, reviewable in a pull request, and stable across stages because
the public routes do not change. A wrong cell then points either to the mapping
(visible) or to the extraction (testable). Fully automatic mapping (from
domain-model documents or LLM classification) would be harder to review and is
not needed for six functions. A cell gets "not available" when no active route
or no producer exists, "partly" when a function maps to several patterns that
end in different components.

## 6. Manually verified expected results

Usable as acceptance test data for the follow-up tickets. Evidence as in
section 3.

### 6.1 Routes (active proxy config only)

| Prefix | step-04d | step-05 | step-06 |
|---|---|---|---|
| `/` | `storefront-frontend:9080` | `storefront-frontend:9080` | `storefront-frontend:9080` |
| `/CustomerOrderServicesWeb/jaxrs/` | `storefront-backend:9080` (monolith) | `storefront-backend-open:9080` (monolith) | `storefront-backend-open-native:9088` (monolith) |
| `/CustomerOrderServicesWeb/jaxrs/Category` | `storefront-catalog:8082` | — (falls to monolith) | `storefront-catalog:8082` |
| `/CustomerOrderServicesWeb/jaxrs/Product` | `storefront-catalog:8082` | — (falls to monolith) | `storefront-catalog:8082` |
| `/explorer`, `/openapi` | `storefront-catalog:8082` | — | `storefront-catalog:8082` |

Sources: `proxy@e9082cc:nginx-catalog.conf:9-70`,
`proxy@2345af9:nginx-splitted-frontend-open.conf:9-36`,
`proxy@c52d943:nginx-catalog-native.conf:9-76`.

#### Acceptance check for the Catalog transition (#37)

From [`backend/`](../backend/), use a local `legacy-example-stages`
checkout with the `step-05` and `step-06` tags and initialized `proxy`,
`monolith` and `catalog-service` submodules containing the pinned commits:

```bash
uv run --locked python -m scripts.verify_catalog_transition /absolute/path/to/legacy-example-stages
```

The check reads Git objects without modifying the checkout and needs no Neo4j,
model or network access. It verifies the reviewed tags, component Git links,
startup/Compose/proxy configuration and handler declarations, and prints each
repository, commit, path and line. It exits nonzero if the evidence cannot be verified.
Add `--json` for the two structured route transitions. Their shape is the
[shared route transition contract](../backend/shared_contracts/route_transitions.py),
which is part of the [generated project schema](../backend/schemas/project-contract.schema.json).
Each citation pairs a commit-pinned `SourceSpan` with its role: `launch_script`,
`build_mapping`, `compose_service`, `proxy_config`, `proxy_upstream`, `proxy_route`
or `route_handler`. Consumers such as the arc42 views (#180) can therefore reuse
deployment or handler citations without re-deriving them from file paths.
The [backend evaluator](../backend/app/migration_status.py) compares
only resolved route targets, independent of how those facts were collected. It
reports `unknown` when either stage has missing or conflicting target evidence.

The result is limited to the configured path for Product and Category:
the `step-05` proxy targets the monolith; in `step-06` those routes target
`catalog-service`, even though both old handlers remain in the monolith.
This is not a runtime probe or a general status query. Live graph-backed
classification needs stage context (#159) and active deployment/routing facts
(#181/#182); the query belongs with #54.

### 6.2 Containers (host:container ports)

| Container | step-04d | step-05 | step-06 | 05 → 06 |
|---|---|---|---|---|
| `proxy-nginx` | 80:80, 443:443 | same | same | changed (config) |
| monolith | `storefront-backend` 9082:9080 | `storefront-backend-open` 9082:9080 | `storefront-backend-open-native` 9088:9080, listens 9088 | changed (name, image, port) |
| `storefront-frontend` | 9081:9080 | same | same | same role; image now from `Dockerfile.multistage` |
| `storefront-catalog` | 9083:8082 | not started | 9083:8082 | new |
| `storefront-db2` | 5000, 50000, 60000 | same | same | unchanged |
| `postgres` | 5432:5432 | not started | 5432:5432 | new |
| `zookeeper`, `kafka` | 2181, 9092 | not started | 2181, 9092 | new |

Sources: compose files from section 2. All in the external network
`store-front-network`.

### 6.3 Kafka and databases

| Item | step-04d | step-05 | step-06 |
|---|---|---|---|
| `product-price-updated` producer | catalog `ProductResource` | — | catalog `ProductResource` |
| consumers | catalog only (self, log) | — | catalog (self) + **monolith** `ProductPriceChanged` |
| monolith datastore | Db2 `ORDERDB` on `storefront-db2` (env) | same | same (inline in `server.xml`) |
| catalog datastore | Postgres `postgres` on `postgres` | — | same |

Catalog code is **identical** at step-04d and step-06 (`git diff b7c5be4 474422c`
is empty).

### 6.4 Comparison with the industry partner's views and documents

| Item | Their view / document | Our finding |
|---|---|---|
| Building blocks, deployment, matrix for step-05 → step-06 | as in 6.1-6.3 | **agree** on routes, containers, ports, topic, datastores, start order |
| Building blocks / deployment: frontend and Db2 grey (unchanged) | architecture level | Files changed: frontend 7 files incl. a new `Dockerfile.multistage` (`git diff --stat efe2253 3b8b20d`), db2 `Dockerfile` pins `ibmcom/db2:11.5.5.0`. Our file-level report says *modified*. Proposal: views colour by **runtime role** (container, routes, edges); file changes only as a detail. |
| Matrix step-04d "producer only" | no consumer | Catalog has an `@Incoming` on its own topic. Rule must count only consumers in **other** components. |
| Runtime view: "step-05: consumer stub" | stub exists | Not in `monolith@fc150cc`; only the Liberty feature. `STEPS.md:110` refers to the original history. |
| Runtime view: monolith uses event to update price | yes | Agree; but the monolith still reads product prices from **Db2** for new line items (3c). Not shown in any view. |
| Deployment: `storefront-db2` 50000:50000 | | Compose also maps 5000 and 60000 (minor). |
| Matrix step-07 | | Not verified in this research. |
| `ARCHITECTURE.md` 5.4 | `nginx-catalog.conf`, `storefront-backend-open:9080` | Wrong, active is `nginx-catalog-native.conf`, `storefront-backend-open-native:9088` (`ARCHITECTURE.md:84`). Confirms the partner's correction. |
| `ARCHITECTURE.md` 6.1 | products by catalog from step-07 | Wrong, from step-04d (`ARCHITECTURE.md:138` vs `:62`). Confirms the partner's correction. |

### 6.5 Expected architecture-level change sets

step-05 → step-06: **new** `storefront-catalog`, `postgres`, `kafka`,
`zookeeper`; routes `/…/Category`, `/…/Product`, `/explorer`, `/openapi` move
monolith → catalog; topic `product-price-updated` with new producer (catalog)
and new consumer (monolith); **changed** proxy (config), monolith (container
name, image, port 9080 → 9088, EJB → CDI); **unchanged** Db2 datastore and
monolith → Db2 access.

step-04d → step-05: **removed** `storefront-catalog`, `postgres`, `kafka`,
`zookeeper` (by stage definition, `STEPS.md:112`); routes `/…/Category`,
`/…/Product` move catalog → monolith; `/explorer`, `/openapi` disappear;
topic and producer gone; **changed** monolith (WebSphere Liberty → Open Liberty,
container name), proxy (config); **unchanged** frontend route, Db2.

## 7. Source storage

Current state: each run writes `sources.jsonl` with full file contents into the
run folder under `.cache` (step-06: 143 files, 415 KB). Most files are identical
between stages. The open questions are ownership, retention and the role in
evidence retrieval once Neo4j is the store.

| Option | Pro | Contra |
|---|---|---|
| A. Keep `sources.jsonl` per run folder | works today | duplicates, run folder must stay, not shared with the backend container |
| B. Content as property of `SourceFile` nodes in Neo4j | one store | large strings in the graph, duplicated per snapshot unless deduplicated |
| C. No content stored; read from git at the pinned commit on demand | no duplication; commits are pinned and public | needs git access at query time; slower first read |
| D. `SourceFile` metadata nodes in Neo4j + content-addressed blob store (key `contentSha256`) | deduplicated, fast, independent of git availability | one more store to operate |

**Recommendation: D, with C as the way to fill it.** Neo4j stores
`SourceFile {repoId, commitSha, path, contentSha256, language, size}` per
snapshot; evidence references stay `git:<repo>@<sha>:<path>#L…`. Content is
stored once per `contentSha256` in a blob folder (a Docker volume, later
object storage) owned by the ingestion service, and can always be rebuilt from
git, so retention can be short and the run folder can be deleted after
ingestion. The umbrella files (start scripts, compose files) are stored the
same way.

## 8. Proposed follow-up tickets

The implementation breakdown, pipeline ownership and ticket dependencies are
consolidated in the
[stage comparison pipeline integration plan](stage-comparison-integration-plan.md).
Its [proposed tickets](stage-comparison-integration-plan.md#4-proposed-tickets)
cover containerized application ingestion, context wiring, comparison integration
and one extractor for each topic in sections 3a–3d. Use that plan for the current
implementation scope rather than maintaining a second ticket list here.

For the earlier ticket references retained elsewhere in this research:

- **T1** maps to context wiring and the four topic extractors in the integration
  plan: tickets 2 and 4–7.
- **T2** maps to application ingestion and comparison integration: tickets 1 and 3.
- **T3**, architecture-view generation, remains later work described in section 5.
  The runtime view still requires a flow chosen with the industry partner.

## 9. Acceptance criteria of #131

| Criterion | Status | Where |
|---|---|---|
| User can specify two stages | met (CLI, run folders) | PR #152; API/frontend → T2 |
| Based on knowledge graph data | partly: graph records (JSONL), not Neo4j | T2 |
| New / removed / modified / unchanged components | met | PR #152, tests |
| Changes in relationships and dependencies | met for code relationships; runtime dependencies (routes, topics) researched | PR #152; extraction → T1 |
| Changes in DB access and deployment configuration | partly: file categories only; extraction rules researched here | T1, T2 |
| Earlier and later stage clearly distinguished | met | PR #152 report |
| Supported by source evidence | met for code; runtime wiring → T1 | |
| Missing information communicated | met (`insufficient_data`) | PR #152, tests |
| Works for step-05 and step-06 | met | PR #152 real-data test (needs local runs) |
| No stage-specific hardcoded logic | met; the start manifest and mapping file are data, not code | |
| Tests for added, removed, modified, unchanged | met, plus relationship-only change | `test_stage_compare.py` |
| Tests for missing stage data | met | `test_stage_compare.py` |
| Integration test step-05 vs step-06 with real data | met locally; skipped in CI (private data) | `test_real_step_05_to_step_06` |
| Documented | met | [stage-comparison.md](stage-comparison.md), this document |

The Definition of Done ("compared reliably using the knowledge graph … remaining
dependencies") is only reached with T1 and T2.

## 10. Limitations and open questions

- **Start scripts are prose.** Which scripts start a stage is only written in
  `STEPS.md`. Question to the industry partner: can `stage.json` list them
  (`start: [...]`)? Until then: our manifest file.
- **step-05 Db2 start is inferred**, not stated (section 2).
- **Static analysis only.** Bash is not executed; only the patterns used in
  these scripts are parsed (`cd ${root_folder}/…`, `docker build`,
  `docker-compose -f … up`). Other forms must be reported as unsupported.
- **Not read:** step-07 and later, the OpenShift files, the frontend's own HTTP
  calls (Dojo JavaScript) and the `deployment` and `frontend-microfrontends`
  components (not in these stages). The industry partner's matrix column
  step-07 is therefore not verified.
- **JPA table names** for entities without `@Table` follow the JPA default;
  the actual name depends on the provider and database case rules.
- **eclipselink.ddl-generation** is set in the step-06 monolith
  (`persistence.xml:20`), but Open Liberty's provider and the existing Db2
  schema decide whether it has an effect; not verified at runtime.
- **What "changed" means for a view** (architecture role vs. files) needs a
  decision with the industry partner (6.4).
