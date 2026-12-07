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

Status: not started
Next step: read the ticket above, confirm the behaviour to preserve and write the plan below.
Blockers: none

## Plan

<!-- Small steps, each independently verifiable. Link a detailed plan file here if your agent writes one. -->
- [ ] 1. Reproduce the behaviour to preserve through one real caller (add a characterization test if coverage is missing)
- [ ] 2. …

## Decisions

<!-- Date – decision – why. Include options you rejected if a later agent might retry them. -->

## Validation log

<!-- Date – working directory and exact command – result – notes (mocks, skipped checks, services running). -->

## Noticed, out of scope

<!-- Problems found along the way. Turn them into issues; do not fix them in this branch. -->
