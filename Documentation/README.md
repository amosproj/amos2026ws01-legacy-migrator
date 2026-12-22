# SunsetTracker documentation

## Maintained guides

| Workflow | Guide |
|---|---|
| Try the demo with published images | [Tester setup](../SETUP.md) |
| Set up a local development checkout | [Development setup](../SETUP.md#development-setup) and [backend startup and configuration](../backend/README.md#setup-and-start) |
| Load a pinned reference stage and persist its graph | [Ingestion pipeline](../backend/code-ingestion-pipeline/README.md) |
| Run automated tests and static checks | [Testing guide](development/testing.md) |
| Check the migration questions and expected source evidence | [Acceptance test baseline](acceptance-test-baseline.md) |
| Build and publish container images | [Container builds](containers.md) |
| Generate the SPDX SBOM and legal notices | [SBOM generation](../README.md#sbom-and-legal-notices) using [`scripts/sbom/`](../scripts/sbom/) |
| Compare two saved ingestion runs | [Stage comparison CLI](stage-comparison.md) |

## Research and design records

- [Stage comparison research](stage-comparison-research.md) covers runtime dependencies, database access and deployment wiring.
- [Architecture validation research](architecture-validation-research.md) defines the two-step LLM validation design, merged `#159` baseline, implemented `#183` database extractor, remaining graph-data gaps (`#130` Phase 2, `#181`, `#182`, `#184`), and open UI decisions for `#130`.
- [arc42 rendering research](research-arc42-view-rendering-options/arc42-view-rendering.md) includes the historical Mermaid, LikeC4 and Structurizr experiment.
- [SBOM design research](SBOM/README.md) records the Sprint 02 stack options and their planned component inventories.
- [Code analysis tool research](research-existing-code-analysis-and-code-to-graph-tooling/tool-evaluation.md) records the extractor evaluation.
- [Initial graph schema](graph-schema/initial-graph-schema.md) and [database access extraction](graph-schema/database-access-extraction.md) document the persisted Neo4j context and database access subgraphs, extraction rules, and limitations.
- [Initial graph schema research](graph-schema/initial-schema-research.md) records early decisions about the graph model.
- [Sprint 02 architecture sources](architecture/) include the Mermaid diagrams used for the software architecture deliverable.

## Submitted sprint deliverables

Browse [deliverables by sprint](../Deliverables/). The [Sprint 02 software architecture](../Deliverables/sprint-02/software-architecture.pdf)
and [Sprint 06 build documentation](../Deliverables/sprint-06/build-documentation.pdf) describe their submitted snapshots.
Use the [build documentation sources](build-documentation/README.md) to regenerate the Sprint 06 PDF.
