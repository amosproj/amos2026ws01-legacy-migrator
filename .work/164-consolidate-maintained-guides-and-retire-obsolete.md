# #164 Consolidate maintained guides and retire obsolete documentation prototypes

Issue: https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/164 · Branch: `164-consolidate-maintained-guides-and-retire-obsolete` · Base: `develop@17c91c2`

<!--
Working state for the developer and coding agents on this ticket.
Created by `python3 scripts/work_package.py start`. Lives only on the feature branch.
Run `python3 scripts/work_package.py finish` before marking the PR ready for review
to print Decisions, Validation log and Noticed, out of scope for the PR description
and remove this file in a signed-off commit (CI warns on Draft PRs and blocks
ready-for-review PRs that still contain .work/).

Rules for agents:
- Read this file at the start of every session. "Ticket" holds a copy of the issue
  description and the work package comment, so you do not need GitHub access.
  Ask the developer whether the issue has changed since it was copied.
- Rewrite "Current state" after every completed step. Do not append to it.
- Append to "Decisions" and "Validation log". Never delete entries.
- Only tick a plan step after a matching Validation log entry exists.
- Put unrelated problems under "Noticed, out of scope" instead of fixing them.
-->

## Ticket

### Issue description

#### User story
1. As a SunsetTracker developer or tester,
2. I want the documentation index to identify the maintained instructions for each workflow and explain which material is historical research,
3. So that I can follow the right guide and maintainers can retire obsolete scripts without breaking a deliverable.

#### Acceptance criteria
* `Documentation/README.md` links to the maintained guides for tester setup, development, ingestion, testing, container builds and SBOM generation. It identifies research and submitted sprint deliverables separately. Each supported workflow has one maintained set of instructions; other pages link to it.
* Once PR #152 is merged, `Documentation/README.md` links to `stage-comparison.md` as the guide for running the stage comparison CLI and to `stage-comparison-research.md` as research on runtime dependencies, database access and deployment.
* `Documentation/ingestion/reference-loader.md` no longer presents the deprecated standalone setup as a second installation procedure. Preserve any still-relevant loader details at the appropriate destination and update references to the maintained ingestion guide.
* Record a disposition and the evidence behind it for each of three groups: the historical automation and generated reports under `Documentation/SBOM/`, the arc42 rendering experiment under `Documentation/research-arc42-view-rendering-options/`, and `Documentation/build-documentation/render_pdf.py` with its input pages. Check their callers, including workflows, scripts, research write-ups and deliverable instructions, before retaining, archiving, moving or removing them.
* The index points to the active SBOM tooling in `scripts/sbom/`. Retained arc42 experiments are identifiable as research. The build-documentation guide gives a working command that generates a readable `Deliverables/sprint-06/build-documentation.pdf` from its Markdown sources.
* All changed repository-relative links resolve. Exercise each maintained command affected by the cleanup. Verify PDF generation in a disposable checkout so the previously submitted sprint artefact is preserved.

#### Definition of done (DoD)
* Linked as a direct sub-issue of #153 with a completed `Refactoring work package` comment.
* A reviewed PR is merged into `develop`. It records the decisions for the three groups, any replacement paths, the links checked and the result of regenerating the PDF. Any `.work/` tracking file is removed before merge.

#### DoD general criteria
* Feature has been fully implemented
* Feature has been merged into the mainline
* All acceptance criteria were met
* Product owner approved features
* All tests are passing
* Developers agreed to release

### Refactoring work package

#### Problem
`Documentation/README.md` currently contains two lines and no navigation. The deprecated loader guide still includes a full setup procedure. There are also two scripts called `regenerate_sbom.sh`: the active one under `scripts/sbom/` and an earlier experiment under `Documentation/SBOM/`. Conversely, `render_pdf.py` has a documented caller and produces an actual sprint deliverable.

#### Behaviour to preserve
A reader can reach the current tester and ingestion guides. The active SBOM workflow keeps using `scripts/sbom/`. The build-documentation pages still render into the Sprint 06 PDF. Preserve research evidence referenced by submitted deliverables, including the diagram sources behind the Sprint 02 software architecture.

#### Scope
Own the documentation index, cleanup of material currently under `Documentation/`, and links affected by that cleanup. Use `SETUP.md` for tester setup and `backend/code-ingestion-pipeline/README.md` for ingestion. For SBOM, check `.github/workflows/sbom.yml` to identify the active commands. For arc42, check the research README, `generate.py`, `arc42_mcp.py` and `test_generate.py` together before deciding what to archive.

Package 4 owns the test guide and commands. #160 owns the developer launcher instructions in `backend/README.md`. Package 7 owns the root repository map. Link to those destinations and keep their detailed instructions with their owners.

#### Depends on
None for the documentation audit, loader cleanup or PDF verification. Coordinate the final test-guide link with package 4 if its destination changes.

#### Validation
* From the repository root, search for each retired path with `git grep -n -F -- '<old path>'`. Follow changed relative links from the pages containing them.
* In a disposable checkout with the documented ReportLab dependency installed, run `python3 render_pdf.py` from `Documentation/build-documentation/`. Open the generated PDF and verify that the build, startup and test sections are present.
* If the arc42 experiment is retained as runnable, execute `python3 test_generate.py` from its documented directory. If SBOM instructions change, verify the documented `scripts/sbom/regenerate_sbom.sh --docker --check` command from the repository root.

#### Risk
Medium. A script with no Python import can still be used by a workflow, a research reproduction command or a deliverable generator.

## Current state

Status: documentation changes implemented and validation completed, with a stale committed SBOM identified on the ticket base
Next step: submit for review with the SBOM comparison result. Run the work-package finish command before marking the PR ready.
Blockers: none for the documentation changes. The SBOM comparison fails on the ticket base's version digest.

## Plan

<!-- Small steps, each independently verifiable. Link a detailed plan file here if your agent writes one. -->
- [x] 1. Reproduce the Sprint 06 PDF and arc42 experiment, and audit the SBOM, rendering and loader callers.
- [x] 2. Consolidate the reference-loader instructions in the ingestion guide and verify the loader through its existing tests.
- [x] 3. Retire obsolete SBOM automation and generated output, label retained research, and run the local SBOM policy and completeness checks.
- [x] 4. Publish the documentation index and clarify PDF regeneration, then check changed links and regenerate the PDF in a disposable checkout.
- [x] 5. Exercise the SBOM regeneration check with Docker and investigate any mismatch.

## Decisions

<!-- Date – decision – why. Include options you rejected if a later agent might retry them. -->

- 2026-12-07 – Keep the arc42 experiment runnable as historical research. The research write-up and prototype README call its generator, MCP handler and test suite, which share the fixture model. The checked-in runtime and workflows have no callers. Keep the diagram source with the experiment and the Sprint 02 architecture sources in `Documentation/architecture/` (see `bde1db1`).
- 2026-12-07 – Keep the Sprint 06 PDF renderer with its Markdown inputs. The build-documentation README calls it directly, and its page list and output path match the submitted deliverable.
- 2026-12-07 – GitHub merge commits for #152, #174 and #176 are ancestors of this branch. Use the existing stage comparison, test and backend guides as index destinations. The developer confirmed no issue or comment changes since the local copy.
- 2026-12-07 – Retire the separate loader page. Move file selection, cache and source export details to the existing ingestion guide, use the shared source contract for field definitions, and direct test readers to the testing guide. The initial graph-schema research now links to the ingestion guide.
- 2026-12-07 – Retire the nested CycloneDX spike workflow, scripts, setup docs and generated reports. Its only callers were internal to the spike and the published copies under `.sbom-work/` and `sbom/` were byte-identical. Root CI and the maintained guide use `scripts/sbom/` and SPDX. Preserve the Vision A/B design notes, diagram sources and distinct supplements as Sprint 02 evidence. Move the two supplements beside the notes in `Documentation/SBOM/`; the retired spike remains available at `17c91c2`.

## Validation log

<!-- Date – working directory and exact command – result – notes (mocks, skipped checks, services running). -->

- 2026-12-07 – Repository root, `git grep -niE 'research-arc42-view-rendering-options|arc42-rendering|test_generate\.py|arc42_mcp\.py|Documentation/SBOM|sbom-automation|regenerate_sbom\.sh|build-documentation|render_pdf\.py|reference-loader\.md|stage-comparison(-research)?\.md'` – checked runtime, workflow, research and deliverable callers. Inspected Sprint 02 PDF text with `pdftotext -layout` and the diagram source history with `git show --stat bde1db1`.
- 2026-12-07 – `Documentation/research-arc42-view-rendering-options/arc42-rendering/`, `PYTHONDONTWRITEBYTECODE=1 python3 test_generate.py` – 12 passed.
- 2026-12-07 – Disposable clone, `Documentation/build-documentation/`, `python3 render_pdf.py` with Python 3.12.3 and ReportLab 5.1.0 – generated 12 A4 pages. `pdfinfo` and `pdftotext -layout` confirmed readable Build, Start and Automated tests headings.
- 2026-12-07 – `backend/code-ingestion-pipeline/`, `uv run --locked --no-sync --project .. pytest tests -q` against the existing locked environment before and after the docs change – 145 passed and 16 skipped on each run. Optional Neo4j and real-reference tests skipped, while temporary Git fixtures and real Graphify extraction ran. From the repository root, `git grep -n -F -- 'Documentation/ingestion/reference-loader.md'` found only this ticket's acceptance criteria after cleanup.
- 2026-12-07 – Repository root, `scripts/sbom/regenerate_sbom.sh --docker --check` – blocked by sandboxed Docker config access. Retried outside the sandbox with a disposable `DOCKER_CONFIG`; Docker denied access to `/var/run/docker.sock` before building. Active tooling checks passed: `python3 -m unittest discover -s scripts/sbom -p 'test_*.py'` (2 tests), `python3 scripts/sbom/check_licenses.py sbom.spdx.json` (0 blocked, 0 unresolved) and `python3 scripts/sbom/check_completeness.py sbom.spdx.json` (180 packages, 0 errors).
- 2026-12-07 – Disposable clone, `Documentation/research-arc42-view-rendering-options/arc42-rendering/`, `python3 test_generate.py`, `python3 generate.py`, `python3 arc42_mcp.py building_block catalog` and `./change_test.sh` – 12 tests passed, three formats rendered to source files, scoped MCP output printed and the change test reported the documented 10 diff lines.
- 2026-12-07 – Disposable clone, `Documentation/build-documentation/`, `uv run --no-project --python 3.12 --with 'reportlab==5.1.0' python3 render_pdf.py` – generated 12 pages. Extracted the page text with `pdftotext -layout` and visually checked the Build, Automated tests and Start pages (6–8) rendered by `pdftoppm -f 6 -l 8 -r 85 -png`. The workspace copy of the Sprint 06 PDF retained Git blob `4bf35c2a55ed0930684ca3c8e0eed0e596a63578`.
- 2026-12-07 – `backend/`, `uv run --locked --no-sync pytest tests/test_stage_compare.py -q` – 41 passed and the real step-05/06 fixture test skipped. `uv run --locked --no-sync python -m app.stage_compare <earlier_run_dir> <later_run_dir> --md <report_path>` exited 0 with two temporary run folders from the suite and wrote the comparison to stdout and the report file.
- 2026-12-07 – Repository root, checked 64 relative Markdown links and heading anchors in changed pages, and ran `git grep -n -F -- '<old path>' ':!.work'` for each of the 25 retired paths. All links resolved and no obsolete path references remained outside the tracking file. Both moved CycloneDX supplements matched their original bytes. `git diff --check` passed.
- 2026-12-07 – Tried starting `dockerd-rootless.sh` with its socket and data root under a disposable directory. RootlessKit exited before startup because `newuidmap` is missing.
- 2026-12-07 – The developer ran `docker info --format '{{.ServerVersion}}'` from the repository root in their terminal. The daemon socket returned permission denied, so the subsequent SBOM check did not start.
- 2026-12-07 – The developer ran `sudo ./scripts/sbom/regenerate_sbom.sh --docker --check` from the repository root using Docker 29.9.2. The image built and regenerated SPDX 3.0.1 with 180 packages and 324 dependency edges. Completeness reported zero errors, the BSI checker reported `Conformant: True` with one disconnected element warning, and the license gate reported zero blocked and zero unresolved. The root SBOM comparison produced a version-digest diff. The script stops at that comparison, so the sprint SBOM and legal notices comparisons were not reached.
- 2026-12-07 – Extracted a clean ticket base with `git archive 17c91c2` and called `scripts/sbom/sbom_version.py`'s `compute_sbom_version(base, '1.57.2')`. The base computes `c46fe4f897af5…` while its committed SBOM contains `65d9e410f2ed…`. Replacing only the ingestion README in that temporary tree computes `d786012d0bfb…`, confirming that the generator includes backend Markdown in its source digest. The exact-check mismatch therefore exists before this cleanup, and the updated ingestion guide also changes the digest.

## Noticed, out of scope

<!-- Problems found along the way. Turn them into issues; do not fix them in this branch. -->

- The Sprint 06 source navigation uses extensionless wiki page names in `Index.md` and `Dependencies.md`. These links are intended for wiki publication and do not resolve when browsing those snapshot pages as repository files.
- The committed SPDX digest was stale on `develop@17c91c2`. SBOM regeneration in write mode also replaces the submitted Sprint 06 SBOM, so resolving the active SBOM mismatch and how the frozen sprint copy is treated belongs in a separate SBOM change.
