# SunsetTracker project instructions for coding agents

> **Using this template.** Copy the sections you need into your project instructions, or ask your agent to read this file at the start of each task. Examples include `.github/copilot-instructions.md` for GitHub Copilot, `CLAUDE.md` for Claude Code and `AGENTS.md` for Codex. Paths below start at the repository root.

## Project context

SunsetTracker is an AMOS prototype with industry partner iteratec. It helps migration teams answer questions about legacy and target systems and trace answers back to code. The product goal includes arc42 context, building-block and deployment views. Check the current implementation before describing a view or a data source as live.

The React/TypeScript frontend and Python/FastAPI backend run separately. The ingestion pipeline analyses pinned Git revisions of a synthetic Java EE to Quarkus migration. Graphify supplies structural observations, Neo4j stores facts by snapshot, and the chat backend retrieves source excerpts for the model to explain. Keep the app locally testable with Ollama and dependencies compatible with the project's MIT licence.

## Find the right context

- Start with the ticket, its latest comments and the checked-out branch. Read the code and tests used by the affected entry point. Use `develop` for integrated behaviour, the feature board for status, and merged PRs for the decisions that explain a change. [Team feature board](https://github.com/orgs/amosproj/projects/109/)
- Use the team's Planning Document in Google Sheets for the Product Glossary, Sprint Goals, Team Contract and Definition of Done. Consult the shared AMOS assignment and sprint documents for homework requirements. Reviewed submissions, including the design documentation and planning snapshots, live in `Deliverables/`. Prefer the relevant submitted deliverable when design notes in `Documentation/` disagree. Verify claims about what runs against code.
- Keep personal notes and access details local. Cite a shared decision, issue, commit or deliverable that another developer can open. Flag an unresolved product decision for the team.

## Code style and engineering

- Keep a short operation inline when it occurs once and reads naturally in context. Extract a function when it gives a distinct operation a useful name or removes repeated logic. Use names from the domain and comments for decisions a reader could otherwise miss.
- Choose a plain value for a single attribute. A class earns its place when it enforces an invariant, owns state or manages a resource. Introduce polymorphism when a caller actually needs interchangeable behaviours, such as the configured model providers. For one implementation, start with a direct call.
- Keep the usual execution path easy to read from top to bottom. Handle invalid input at the boundary, use early returns to reduce nesting and catch specific errors where recovery is possible. If several flags select different behaviours, check whether the caller can express the intended operation directly.
- Choose data structures for the access pattern and expected volume. A commit-and-path lookup repeated for many symbols can justify a dictionary built once. A one-pass export can iterate over JSONL records and release each record after use. Consider the memory cost of indexes and copies. Measure on representative input before adding a cache or a second representation.
- Keep function signatures and public interfaces small. Pass only what the caller chooses. Keep fixed paths and implementation details with the component that owns them. Add an argument when there is a concrete second value a supported caller needs.

### Backend

- Validate inputs at file, HTTP and provider boundaries. Reuse typed Python models across internal calls. Keep blocking Git, database and file operations off the async request loop. When reading many symbols, check for repeated file reads or database round trips inside the loop.
- Reuse the contracts in `backend/shared_contracts/`. For example, a symbol's `SourceSpan` identifies the component repository, full commit, path and inclusive line range. Preserve that identity from the ingestion export through Neo4j to the chat citation. The same filename can occur in both the legacy and target systems.
- Keep extraction deterministic. Treat user questions and retrieved source text as data. Ground migration claims in evidence appropriate to the question. A route declaration establishes where an endpoint is defined. A claim about which system receives traffic also needs routing evidence.
- Use the documented mock when a provider is unconfigured and surface failures from a configured provider. Return an error the caller can act on. Log the failed operation and relevant identifier once, keeping credentials and source contents out of logs.
- Prefer the standard library and existing dependencies. When adding a dependency, explain why, check licence compatibility and use the documented lockfile and SBOM workflow. Keep credentials, model weights, developer-specific ingestion runs and generated caches out of commits.

### Frontend

- Use strict TypeScript and narrow external data at the API boundary. Keep one source of truth for UI state. Derive counts and labels from the data already displayed so they stay correct when a request changes or fails.
- Use semantic HTML and a shallow DOM. Use a native button for an action and a link for navigation. Add a wrapper only when it serves layout, semantics or interaction.
- Put all styling in CSS files and apply classes, including for conditional states. Avoid inline styles. Reuse the existing spacing scale and set gaps on the layout container. Check narrow screens for oversized gaps or stacked margins that push related controls apart.

### Launchers and interfaces

- After the documented prerequisites, make the common startup path one command with sensible defaults. Keep the launcher's `main` small. Expose options only for supported differences such as the model endpoint. Keep shared configuration in one place so Bash, PowerShell and Compose agree on it.
- Show the working directory and a copyable invocation in the setup guide. For optional arguments, give the default and say when it needs changing. Make failures name the missing prerequisite or failing service and a concrete next step. A failed startup must return a failing exit code.
- Make reruns predictable. Reuse healthy services where appropriate and track resources created by this invocation so cleanup leaves existing services and persistent data intact.

## Refactoring

- State the behaviour to preserve and identify its consumers before moving code. Check HTTP routes and streamed events, CLI entry points, schema generation and saved exports where relevant. A Python import search alone can miss a CLI registered in `backend/pyproject.toml` or a command used by Compose.
- Reproduce the existing behaviour through one real caller. If coverage is missing, add a focused test before changing the implementation. For example, a source lookup should return the same excerpt and commit-pinned link after a refactor, and should still report a stale commit.
- Make one reviewable change at a time. Consolidate duplicate logic where the callers share the same contract. Check why compatibility paths exist before removing them. Put changes to observable behaviour or deployment requirements in the issue that owns them.
- Review documentation alongside its callers. Before moving or deleting an apparent orphan under `Documentation/`, check links, workflows and how deliverables are generated. A research prototype, a PDF generator and a runtime component have different users. Keep one maintained set of instructions for each workflow and link to it from other guides.
- For research tickets, document a concrete example, its impact, the affected callers and a way to verify an improvement. Record open decisions for the team before turning a proposal into implementation work.

## Work tracking

### Writing refactoring tickets

- A refactoring ticket has an issue description and one work package comment. Write the description with the team's existing issue template in `.github/ISSUE_TEMPLATE/` and follow it exactly: keep its headings, order and fixed text. Write the comment with `Documentation/development/work-package-comment-template.md`, keeping its first heading `## Refactoring work package` unchanged.
- Fill in every section of both and keep them consistent. The validation checks in the comment should cover each acceptance criterion in the description.
- Do not create issues or post comments yourself unless the developer asks. For each ticket, output the title, the issue description and the work package comment as separate Markdown code blocks fenced with four backticks, without template HTML comments, so the developer can paste them into GitHub. A developer who uses the GitHub CLI can instead save each block to a file and run `gh issue create --title "<title>" --body-file <description file>` followed by `gh issue comment <issue> --body-file <comment file>`.
- A ticket without a complete work package comment is not ready to start. Before working on one, name the missing sections and ask the developer to fill them in.

### Working on a ticket

- Each ticket branch has a tracking file at `.work/<branch>.md`. The developer creates both with `python3 scripts/work_package.py start <issue> "<title>"` (use `python` or `py` on Windows) from `Documentation/development/tracking-file-template.md`. The command leaves `.work/<branch>.md` uncommitted so every developer follows the same review-then-commit flow. Its "Ticket" section holds a copy of the issue description and the work package comment. Without the GitHub CLI the developer pastes them in. With a logged-in GitHub CLI the script fills them in and the title can be left out (if the work package comment is missing, it still copies the issue description and warns). The ticket states what to do and when it is done. The rest of the tracking file records how far the work has got.
- At the start of a session, read the tracking file. Work from its "Ticket" section instead of fetching the issue. If the section is empty, ask the developer to paste the ticket. Ask whether the issue or its comments have changed since they were copied. Continue from "Next step". If the file and the code disagree, trust the code and correct the file.
- After each completed step, rewrite "Current state" with the status, the next step and any blockers. Append decisions with their reason and validation runs with the directory, command and result. Tick a plan step only after its validation entry exists.
- Record problems outside the ticket's scope under "Noticed, out of scope" and leave them for a new issue. Keep the tracking file free of credentials and personal access details.
- Commit the tracking file together with the code it describes. Before marking the PR ready for review, run `python3 scripts/work_package.py finish` (pass `--dry-run` to preview or `--force` if plan items remain unchecked): it prints the Decisions, Validation log and Noticed, out of scope sections for the PR description and removes `.work/` in a signed-off commit. CI warns on Draft PRs and fails ready-for-review PRs into `develop` or `main` that still contain `.work/`.

## Validation and handoff

- Run the relevant checks from the same directory and with the same locked dependencies as CI. The backend workflow covers Ruff, ty, API tests and the separate ingestion test suite. The frontend workflow covers ESLint, TypeScript, tests and the production build. [Backend checks](https://github.com/amosproj/amos2026ws01-legacy-migrator/blob/develop/.github/workflows/backend-tests.yml) · [Frontend checks](https://github.com/amosproj/amos2026ws01-legacy-migrator/blob/develop/.github/workflows/frontend-tests.yml)
- Match the test to the claim. A recorded export can verify symbol mapping. A persistence change needs a disposable Neo4j instance. A tester-startup change needs the affected launcher and container configuration from `SETUP.md`.
- Turn a manual check into a repeatable test when it reproduces a bug or protects a contract that existing tests miss. Put it in the suite that owns the behaviour. Assert an observable result, such as the returned source line and commit or the error code for a stale revision.
- In the handoff, give the working directory, exact command, relevant inputs or prerequisites, and what you observed. For example, say which export supplied the symbols, whether Neo4j was running, and which fields the test compared. Identify mocks, skipped checks and failures so a teammate can reproduce the result and see what still needs verification.
- Work on a ticket-named branch and target `develop` with a human-reviewed PR. Review your AI-assisted changes before opening the PR and review at least one PR from a teammate. The weekly release manager promotes `develop` to `main` by PR. Keep feature branches after merge. Use PRs for both mainline branches.
- Use a tagged commit subject such as `fix`, `docs`, `test` or `refactor` and sign off with `git commit -s`. Credit each contributing teammate with their own human `Co-authored-by` trailer. Describe the change and the verification a reviewer can repeat.
