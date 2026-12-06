"""Import the pinned demo stage inside the prebuilt tester image."""

import sys
from fcntl import LOCK_EX, flock
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from migration_assistant.api import ingest_step
from migration_assistant.domain.checkout import CheckoutError
from migration_assistant.domain.reference_source import load_config


def main() -> None:
    config = load_config("/tester/reference-source.yaml")
    checkout = Path("/reference-workspace")
    reference = config.source.replace("https://github.com/", "ssh://git@github.com/", 1)
    config = config.model_copy(
        update={
            "source": reference,
            "stage": "step-06",
            "components": [],
            "workspace": checkout,
        }
    )
    with TemporaryDirectory() as temporary, (checkout / ".lock").open("a") as lock:
        workspace = Path(temporary)
        # Keep concurrent runs from changing a checkout while Graphify reads it.
        flock(lock, LOCK_EX)
        action = "Updating" if (checkout / "legacy-example-stages").exists() else "Cloning"
        print(f"{action} the reference checkout in Docker.", flush=True)
        result = ingest_step(
            config, workspace / "runs", progress=lambda message: print(message, flush=True)
        )
        destination = Path("/graph-run/current")
        destination.mkdir(parents=True, exist_ok=True)
        for name in ("snapshot-identity.json", "sources.jsonl"):
            copyfile(result.run_directory / name, destination / name).chmod(0o644)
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
