"""Resolve chat evidence from an imported reference snapshot."""

import re
from collections.abc import Callable, Iterable

from neo4j.exceptions import DriverError, Neo4jError

from migration_assistant import api as migration_api
from shared_contracts.records import SnapshotIdentity, SymbolQueryResult, SymbolQuerySymbol

from .source_fragments import (
    FragmentFetcher,
    FragmentPosition,
    SourceFragment,
    SourceFragmentError,
    resolve_fragment,
)
from .source_loader_adapter import LoaderFragmentFetcher
from .symbol_query import SnapshotEntity, query_snapshot_symbols

CATALOG_REPOSITORY = "legacy-example-catalog-service"
ROUTE_TERMS = {"endpoint", "endpoints", "route", "routes", "endpunkt", "endpunkte", "routen"}


def fragment_positions(result: SymbolQueryResult) -> list[FragmentPosition]:
    """Return one position per symbol in result order, carrying the query's stage."""
    return [
        FragmentPosition.model_validate(
            {**symbol.source_span.model_dump(), "stage": result.step_id}
        )
        for symbol in result.symbols
    ]


def _default_load_entities(snapshot_id: str) -> Iterable[SnapshotEntity]:
    return migration_api.load_snapshot(snapshot_id).all_entities.values()


def load_catalog_symbols(
    step_id: str,
    snapshot: SnapshotIdentity,
    fetcher: LoaderFragmentFetcher,
    load_entities: Callable[[str], Iterable[SnapshotEntity]] | None = None,
) -> SymbolQueryResult:
    """Verify stage revisions against the snapshot and load Catalog symbols."""
    revisions = fetcher.revisions_for_stage(step_id)
    if not revisions:
        raise SourceFragmentError("stage_not_loaded", f"No source export is loaded for {step_id}.")
    if revisions != {member.repo_id: member.commit_sha for member in snapshot.source_members}:
        raise SourceFragmentError(
            "commit_sha_mismatch",
            "The graph snapshot and the source export have different repository revisions.",
        )
    entity_loader = load_entities or _default_load_entities
    try:
        result = query_snapshot_symbols(
            entity_loader,
            snapshot.snapshot_id,
            step_id,
            CATALOG_REPOSITORY,
        )
    except (DriverError, Neo4jError, ValueError) as error:
        raise SourceFragmentError(
            "graph_lookup_failed", "Could not read the Catalog symbols from Neo4j."
        ) from error
    if not result.symbols:
        raise SourceFragmentError(
            "catalog_not_loaded", f"No Catalog symbols are stored for the selected {step_id} run."
        )
    return result


def select_question_symbols(question: str, result: SymbolQueryResult) -> SymbolQueryResult:
    """Select Catalog symbols matching route or named-symbol terms in the question."""
    terms = set(re.findall(r"\w+", question.casefold()))
    if terms & ROUTE_TERMS:
        hits = [
            symbol
            for symbol in result.symbols
            if symbol.kind == "class"
            and symbol.name.endswith("Resource")
            and (
                symbol.name.casefold() in terms
                or symbol.name.removesuffix("Resource").casefold() in terms
            )
        ]
    else:
        hits = [
            symbol
            for symbol in result.symbols
            if symbol.kind != "file"
            and symbol.name.strip(".").removesuffix("()").casefold() in terms
        ]
    if not hits:
        raise SourceFragmentError(
            "no_source_hits", "No Catalog symbols matched. Try naming an endpoint or a symbol."
        )
    return result.model_copy(update={"symbols": hits, "total_symbols": len(hits)})


def resolve_symbol_fragments(
    result: SymbolQueryResult,
    fetcher: FragmentFetcher,
) -> list[SourceFragment]:
    """Resolve pinned source fragments for the selected symbols."""
    return [resolve_fragment(position, fetcher) for position in fragment_positions(result)]


def resolve_question_fragments(
    question: str,
    step_id: str,
    snapshot: SnapshotIdentity,
    fetcher: LoaderFragmentFetcher,
    *,
    load_entities: Callable[[str], Iterable[SnapshotEntity]] | None = None,
) -> list[SourceFragment]:
    """Find named Catalog symbols and resolve their pinned source evidence."""
    return [
        fragment
        for _, fragment in resolve_question_evidence(
            question, step_id, snapshot, fetcher, load_entities=load_entities
        )
    ]


def resolve_question_evidence(
    question: str,
    step_id: str,
    snapshot: SnapshotIdentity,
    fetcher: LoaderFragmentFetcher,
    *,
    load_entities: Callable[[str], Iterable[SnapshotEntity]] | None = None,
) -> list[tuple[SymbolQuerySymbol, SourceFragment]]:
    """Keep the selected observations paired with their pinned fragments."""
    catalog = load_catalog_symbols(step_id, snapshot, fetcher, load_entities=load_entities)
    selected = select_question_symbols(question, catalog)
    return list(zip(selected.symbols, resolve_symbol_fragments(selected, fetcher), strict=True))
