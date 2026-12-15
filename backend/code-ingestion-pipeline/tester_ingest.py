"""Import the pinned demo stage inside the prebuilt tester image."""

import sys
from pathlib import Path

from app.ingestion import create_ingestion_runner
from migration_assistant.domain.checkout import CheckoutError


def main() -> None:
    run = create_ingestion_runner(
        config_path=Path("/tester/reference-source.yaml"),
        graph_run_dir=Path("/graph-run/current"),
    )
    result = run("step-06", lambda message: print(message, flush=True))
    print(
        f"Imported {result.entity_count} entities and {result.relationship_count} "
        f"relationships for step-06 ({result.snapshot_id}).",
        flush=True,
    )


if __name__ == "__main__":
    try:
        main()
    except CheckoutError as error:
        sys.exit(f"Reference checkout failed: {error}")
