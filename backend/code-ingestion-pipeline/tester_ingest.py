"""Import the pinned demo stage inside the prebuilt tester image."""

import sys
from argparse import ArgumentParser
from contextlib import ExitStack
from fcntl import LOCK_EX, flock
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from migration_assistant.api import ingest_step
from migration_assistant.domain.checkout import CheckoutError
from migration_assistant.domain.reference_source import load_config


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--remote", action="store_true", help="Fetch into the Docker Git workspace")
    args = parser.parse_args()
    with TemporaryDirectory() as temporary, ExitStack() as stack:
        workspace = Path(temporary)
        config = load_config("/tester/reference-source.yaml")
        checkout = workspace / "checkout"
        if args.remote:
            reference = config.source.replace("https://github.com/", "ssh://git@github.com/", 1)
            checkout = Path("/reference-workspace")
            # Keep concurrent runs from changing a checkout while Graphify reads it.
            lock = stack.enter_context((checkout / ".lock").open("a"))
            flock(lock, LOCK_EX)
            action = "Updating" if (checkout / "legacy-example-stages").exists() else "Cloning"
            print(f"{action} the reference checkout in Docker.", flush=True)
        else:
            # Git's local clone requires the source to be owned by the caller.
            reference = str(copytree("/reference", workspace / "reference", symlinks=True))
        config = config.model_copy(
            update={
                "source": reference,
                "stage": "step-06",
                "components": [],
                "workspace": checkout,
            }
        )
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
