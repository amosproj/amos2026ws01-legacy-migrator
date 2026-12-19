"""SunsetTracker backend query API (tickets #24 and #25).

Minimal FastAPI application exposing the query endpoint the frontend needs:

- ``POST /api/chat``        submit a query, receive an NDJSON answer stream
- ``GET  /api/health``      liveness check (includes the active model name)
- ``GET  /api/repositories`` repository list for the frontend picker (mock stub)
- ``POST /api/comparison``  compare two analyzed migration stages (#161)

The frontend (ticket #27, branch ``create-basic-query-interface``) is hosted
separately (no single origin), so CORS is enabled for the configured origins
instead of serving the frontend from this process.

LLM access (ticket #25) goes through the provider-agnostic ``LlmProvider``
seam: without ``LLM_BASE_URL``/``LLM_NAME`` a mock provider answers, with them
any OpenAI-compatible endpoint (local Ollama or a future external API).
"""

import json
import logging
import os
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from neo4j.exceptions import DriverError, Neo4jError

from migration_assistant import api as migration_api
from shared_contracts.records import SnapshotIdentity

from .comparison_source import ComparisonSourceUnavailable, load_stage_for
from .graph_browser import browser_link, configured_browser_url
from .graph_fragments import resolve_question_evidence
from .graph_neighbors import ObservationNeighbors, describe_neighbors, summarize_symbol
from .ingestion import (
    IngestionAlreadyRunning,
    IngestionError,
    IngestionJob,
    IngestionService,
    StageListUnavailable,
    UnknownStageError,
    create_ingestion_runner,
    create_stage_lister,
)
from .llm import LlmError, create_llm_provider
from .query_service import QueryService, create_query_service
from .repositories import list_repositories
from .schemas import (
    ChatRequest,
    ComparisonRequest,
    DiffFile,
    DiffRequest,
    DiffResponse,
    HealthResponse,
    IngestionRequest,
    IngestionStatusResponse,
    StageListResponse,
)
from .source_fragments import (
    FragmentPosition,
    SourceFragment,
    SourceFragmentError,
    resolve_fragment,
)
from .source_loader_adapter import LoaderFragmentFetcher
from .source_runs import load_published_source_run
from .stage_compare import (
    StageComparison,
    StageData,
    StageDataError,
    StageRef,
    compare_stage_data,
)

SERVICE_NAME = "sunsettracker-backend"
VERSION = "0.2.0"
logger = logging.getLogger(__name__)

# Comma-separated list of allowed origins, e.g. "http://localhost:3000,http://localhost:5173".
# Defaults to the Vite dev server origins.
CORS_ORIGINS = [
    origin.strip()
    for origin in os.environ.get(
        "CORS_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if origin.strip()
]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    provider = create_llm_provider()
    app.state.llm_provider = provider
    app.state.query_service = create_query_service(provider)
    run_dir = _graph_run_dir()
    app.state.graph_run_dir = run_dir
    app.state.startup_source_context = await run_in_threadpool(
        _load_startup_source_context, run_dir
    )
    app.state.ingestion_service = IngestionService(
        runner=create_ingestion_runner(graph_run_dir=run_dir),
        list_stages=create_stage_lister(),
    )
    try:
        with migration_api.open_graph_driver() as driver:
            app.state.neo4j_driver = driver
            yield
    finally:
        await provider.aclose()


def _graph_run_dir() -> Path | None:
    """The folder the chat reads its snapshot from; unset means no published run."""
    value = os.environ.get("GRAPH_RUN_DIR", "").strip()
    return Path(value) if value else None


def _load_startup_source_context(
    run_dir: Path | None,
) -> tuple[LoaderFragmentFetcher | None, SnapshotIdentity | None, str | None]:
    source_path = os.environ.get("SOURCE_LOAD_RESULT", "").strip()
    if run_dir is None and not source_path:
        return None, None, None
    # A directly configured export from before stage-based publication.
    if run_dir is not None and not any(
        (run_dir / name).exists() for name in ("snapshot-identity.json", "sources.jsonl")
    ):
        return None, None, None

    export = run_dir / "sources.jsonl" if run_dir is not None else Path(source_path)
    try:
        fetcher = LoaderFragmentFetcher.from_export(export)
    except (OSError, ValueError) as exc:
        logger.warning("fragment fetcher disabled: %s", exc)
        return (
            None,
            None,
            "The configured graph run has no readable sources.jsonl." if run_dir else None,
        )

    if run_dir is None:
        return fetcher, None, None
    try:
        identity = SnapshotIdentity.model_validate_json(
            (run_dir / "snapshot-identity.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as exc:
        logger.warning("invalid graph run manifest: %s", exc)
        return fetcher, None, "The configured graph run has no valid snapshot-identity.json."
    return fetcher, identity, None


def _source_context_for(
    app: FastAPI, step_id: str
) -> tuple[LoaderFragmentFetcher | None, SnapshotIdentity | None]:
    run_dir: Path | None = app.state.graph_run_dir
    if run_dir is not None and (published := load_published_source_run(run_dir, step_id)):
        return published
    fetcher, identity, config_error = app.state.startup_source_context
    if config_error:
        raise SourceFragmentError("invalid_graph_run", config_error)
    if fetcher is None and run_dir is not None and next(run_dir.glob("*.run"), None) is not None:
        raise SourceFragmentError(
            "stage_not_loaded", f"No source export is loaded for {step_id}. Start ingestion first."
        )
    return fetcher, identity


app = FastAPI(title="SunsetTracker backend query API", version=VERSION, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


def _event(kind: str, text: str, *, code: str | None = None) -> str:
    """One newline-delimited JSON stream event."""
    payload = {"type": kind, "text": text}
    if code is not None:
        payload["code"] = code
    return json.dumps(payload) + "\n"


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        service=SERVICE_NAME,
        version=VERSION,
        model=app.state.llm_provider.name,
    )


@app.get("/api/ingestion/stages", response_model=StageListResponse)
def ingestion_stages() -> StageListResponse:
    """List the reference stages that can be ingested."""
    service: IngestionService = app.state.ingestion_service
    try:
        return StageListResponse(stages=service.stages())
    except StageListUnavailable as exc:
        raise HTTPException(
            status_code=503, detail={"code": "stage_list_unavailable", "message": str(exc)}
        ) from exc


@app.get("/api/ingestion", response_model=IngestionStatusResponse)
def ingestion_status() -> IngestionStatusResponse:
    """Return the current ingestion job state."""
    return _ingestion_response(app.state.ingestion_service.status())


@app.post("/api/ingestion", response_model=IngestionStatusResponse, status_code=202)
async def start_ingestion(request: IngestionRequest) -> IngestionStatusResponse:
    """Start ingesting one reference stage in the background."""
    service: IngestionService = app.state.ingestion_service
    try:
        job = await run_in_threadpool(service.start, request.step_id)
    except UnknownStageError as exc:
        raise HTTPException(
            status_code=404, detail={"code": "unknown_stage", "message": str(exc)}
        ) from exc
    except StageListUnavailable as exc:
        raise HTTPException(
            status_code=503, detail={"code": "stage_list_unavailable", "message": str(exc)}
        ) from exc
    except IngestionAlreadyRunning as exc:
        raise HTTPException(
            status_code=409, detail={"code": "ingestion_running", "message": str(exc)}
        ) from exc
    except IngestionError as exc:
        raise HTTPException(
            status_code=400, detail={"code": "ingestion_failed", "message": str(exc)}
        ) from exc
    return _ingestion_response(job)


def _ingestion_response(job: IngestionJob) -> IngestionStatusResponse:
    return IngestionStatusResponse(
        status=job.status.value,
        step_id=job.step_id,
        snapshot_id=job.snapshot_id,
        entity_count=job.entity_count,
        relationship_count=job.relationship_count,
        error=job.error,
        started_at=job.started_at.isoformat() if job.started_at else None,
        finished_at=job.finished_at.isoformat() if job.finished_at else None,
    )


@app.post("/api/chat")
async def chat(request: ChatRequest) -> StreamingResponse:
    """Submit one migration-status query and receive a streamed answer.

    The NDJSON stream includes model labels, resolved evidence when configured,
    reasoning and answer deltas, or a visible graph, source or model error.
    """
    service: QueryService = app.state.query_service

    async def events() -> AsyncIterator[str]:
        yield _event("sources", json.dumps(service.sources()))
        try:
            step = request.step_id or "step-06"
            fetcher, identity = await run_in_threadpool(_source_context_for, app, step)
            evidence: list[SourceFragment] = []
            if identity is not None and fetcher is not None:
                selections = await run_in_threadpool(
                    resolve_question_evidence,
                    request.query,
                    step,
                    identity,
                    fetcher,
                    load_entities=lambda snapshot_id: migration_api.load_snapshot(
                        snapshot_id, driver=app.state.neo4j_driver
                    ).all_entities.values(),
                )
                evidence = [fragment for _, fragment in selections]
                yield _event(
                    "evidence",
                    json.dumps(
                        [
                            {
                                **fragment.model_dump(
                                    by_alias=True, mode="json", exclude_none=True
                                ),
                                "symbol": summarize_symbol(identity.snapshot_id, symbol).model_dump(
                                    by_alias=True, mode="json", exclude_none=True
                                ),
                            }
                            for symbol, fragment in selections
                        ]
                    ),
                )
            async for kind, delta in service.stream_answer(request.query, evidence=evidence):
                yield _event(kind, delta)
        except SourceFragmentError as exc:
            yield _event("error", str(exc), code=exc.code)
        except LlmError as exc:
            yield _event("error", str(exc))

    return StreamingResponse(events(), media_type="application/x-ndjson")


@app.get(
    "/api/graph/snapshots/{snapshot_id}/observations/{observation_id}/neighbors",
    response_model_exclude_none=True,
)
def observation_neighbors(snapshot_id: str, observation_id: str) -> ObservationNeighbors:
    """Return one observation and its direct neighbors from the requested snapshot."""
    try:
        result = migration_api.load_observation_neighbors(
            snapshot_id, observation_id, driver=app.state.neo4j_driver
        )
        neighbors = describe_neighbors(result, observation_id)
    except (DriverError, Neo4jError, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "graph_lookup_failed",
                "message": "Could not read the symbol's neighbors from the graph.",
            },
        ) from exc
    if neighbors is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "symbol_not_found",
                "message": "The symbol was not found in the requested graph snapshot.",
            },
        )
    if base_url := configured_browser_url():
        neighbors.graph_browser_url = browser_link(base_url, snapshot_id, observation_id)
    return neighbors


@app.post("/api/source-fragment", response_model=SourceFragment, response_model_exclude_none=True)
def source_fragment(position: FragmentPosition) -> SourceFragment:
    """Return the pinned lines and source link for a stage and source span."""
    try:
        fetcher, _ = _source_context_for(app, position.stage)
        if fetcher is None:
            raise SourceFragmentError(
                "fetcher_unavailable",
                "no reference source is loaded. Set SOURCE_LOAD_RESULT to a sources.jsonl export",
            )
        return resolve_fragment(position, fetcher)
    except SourceFragmentError as exc:
        raise HTTPException(
            status_code=404, detail={"code": exc.code, "message": str(exc)}
        ) from exc


# Local run folders are a server detail; clients identify a stage by name and snapshot.
_HIDE_RUN_DIRS = {"earlier": {"run_dir"}, "later": {"run_dir"}}


@app.post("/api/comparison", response_model=StageComparison, response_model_exclude=_HIDE_RUN_DIRS)
def comparison(request: ComparisonRequest) -> StageComparison:
    """Compare an earlier and a later analyzed stage with the #131 comparison.

    Missing or inconsistent stage data is answered with ``state="insufficient_data"``
    and the problems found, never with a partial comparison.
    """
    loaded: list[StageData] = []
    problems: list[str] = []
    for stage in (request.earlier_stage, request.later_stage):
        try:
            loaded.append(load_stage_for(stage))
        except ComparisonSourceUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except StageDataError as error:
            logger.warning("stage comparison: %s", error)
            # An OSError message can contain the run folder; keep paths out of the response.
            problems.extend(
                f"{stage}: {problem.replace(str(error.run_dir), stage)}"
                for problem in error.problems
            )

    if problems:
        return StageComparison(
            state="insufficient_data",
            earlier=StageRef(stage=request.earlier_stage),
            later=StageRef(stage=request.later_stage),
            problems=problems,
        )
    return compare_stage_data(*loaded)


@app.get("/api/repositories")
def repositories() -> list[dict]:
    """Mock repository list so the frontend picker works end to end.

    Real repository loading belongs to ticket #17; this stub only keeps the
    vertical slice testable.
    """
    return [repo.model_dump(by_alias=True) for repo in list_repositories()]


@app.post("/api/diff/explain", response_model=DiffResponse)
async def explain_diff(request: DiffRequest) -> DiffResponse:
    """Return a deterministic comparison until provider-backed Git access exists."""
    logger.info(
        "diff request received provider=%s repository=%s base=%s head=%s",
        request.provider,
        request.repository,
        request.base,
        request.head,
    )
    return DiffResponse(
        summary=(
            "Moves account lookups from the legacy service to the target API "
            "while preserving the billing worker contract."
        ),
        risk="medium",
        files=[
            DiffFile(
                path="src/account/account-service.ts",
                status="modified",
                additions=24,
                deletions=8,
                explanation=(
                    "Replaces the direct legacy database lookup with the typed "
                    "target Account API client."
                ),
                patch=(
                    "- const account = legacyDb.findAccount(accountId)\n"
                    "+ const account = await accountApi.getAccount(accountId)\n"
                    "+ return account"
                ),
            ),
            DiffFile(
                path="src/account/account-api.ts",
                status="added",
                additions=38,
                deletions=0,
                explanation="Adds the HTTP boundary used by the migrated account service.",
                patch=(
                    "+ export async function getAccount(accountId: string) {\n"
                    "+   return client.get(`/accounts/${accountId}`)\n"
                    "+ }"
                ),
            ),
        ],
        warnings=["The billing worker still calls the legacy account service directly."],
    )
