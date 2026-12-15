"""Verify the documented Catalog routing baseline against a local Git checkout."""

import argparse
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.migration_status import compare_route_targets
from shared_contracts.route_transitions import (
    ConfiguredRouteTarget,
    RouteEvidence,
    RouteEvidenceRole,
)
from shared_contracts.source_span import SourceSpan

ROUTE_ROOT = "/CustomerOrderServicesWeb/jaxrs"
RESOURCES = ("Category", "Product")
BASELINE = (
    (
        "step-05",
        "6f559ed04264c4293676f48ad9888eab0354554a",
        "splitted-frontend-open",
        "storefront-backend-open",
        9080,
    ),
    (
        "step-06",
        "5387027197169716dc6f7d2f00532f9518c7d10f",
        "catalog-native",
        "storefront-catalog",
        8082,
    ),
)


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8"
    )
    if result.returncode:
        raise ValueError(f"{repo}: git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout.strip("\n")


@dataclass(frozen=True)
class Evidence:
    role: RouteEvidenceRole
    span: SourceSpan
    lines: tuple[str, ...]

    def __str__(self) -> str:
        span = self.span
        return "\n".join(
            f"{span.repo_id}@{span.commit_sha}:{span.path}:{number}: {line}"
            for number, line in enumerate(self.lines, start=span.start_line)
        )

    def citation(self) -> RouteEvidence:
        return RouteEvidence(role=self.role, source_span=self.span)


def evidence(
    role: RouteEvidenceRole, repo: Path, repo_id: str, commit: str, path: str, *expected: str
) -> Evidence:
    lines = git(repo, "show", f"{commit}:{path}").splitlines()
    normalized = [" ".join(line.split()) for line in lines]
    for start in range(len(lines) - len(expected) + 1):
        if normalized[start : start + len(expected)] == list(expected):
            return Evidence(
                role=role,
                span=SourceSpan(
                    repo_id=repo_id,
                    commit_sha=commit,
                    path=path,
                    start_line=start + 1,
                    end_line=start + len(expected),
                ),
                lines=tuple(line.strip() for line in lines[start : start + len(expected)]),
            )
    raise ValueError(f"{commit}:{path}: expected consecutive lines {expected!r}")


def verify(root: Path) -> tuple[list[str], list[ConfiguredRouteTarget]]:
    proof: list[str] = []
    targets: list[ConfiguredRouteTarget] = []
    for stage, commit, config, service, port in BASELINE:
        if git(root, "rev-parse", "--verify", f"refs/tags/{stage}^{{commit}}") != commit:
            raise ValueError(f"{stage} no longer points to the reviewed commit {commit}")
        proof.append(f"{stage} ({commit})")
        manifest = json.loads(git(root, "show", f"{commit}:stage.json"))
        members = manifest["komponenten"]

        catalog = stage == "step-06"
        repos: dict[str, tuple[Path, str, str]] = {}
        for name in ("proxy", "monolith", "catalog-service") if catalog else ("proxy", "monolith"):
            path = f"components/{name}"
            revision = members[name]["sha"]
            if git(root, "ls-tree", commit, "--", path) != f"160000 commit {revision}\t{path}":
                raise ValueError(f"{stage}: manifest and Git link disagree for {name}")
            url = git(
                root, "config", "--blob", f"{commit}:.gitmodules", "--get", f"submodule.{path}.url"
            )
            repos[name] = (
                root / path,
                url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git"),
                revision,
            )

        proxy = repos["proxy"]
        legacy = repos["monolith"]
        target = repos["catalog-service"] if catalog else legacy
        root_revision = (root, "legacy-example-stages", commit)
        script = (
            "build-and-run-catalog.sh" if catalog else "build-and-run-splitted-frontend-open.sh"
        )
        build_dir = "service-catalog-quarkus" if catalog else "monolith-open-liberty"
        component_path = "components/catalog-service" if catalog else "components/monolith"
        if manifest["kompatibilitaets_links"][build_dir] != component_path:
            raise ValueError(f"{stage}: build path {build_dir} does not identify {component_path}")
        target_build = f"docker build {'-f Dockerfile ' if catalog else ''}-t {service} ."
        nginx = f"nginx-{config}.conf"
        wiring = [
            evidence(
                "launch_script",
                *root_revision,
                f"scripts-docker/{script}",
                "cd ${root_folder}/proxy",
                f"docker build -f Dockerfile-{config} -t proxy-nginx .",
            ),
            evidence(
                "launch_script",
                *root_revision,
                f"scripts-docker/{script}",
                "cd ${root_folder}/" + build_dir + ("" if catalog else "/"),
                target_build,
            ),
            evidence(
                "build_mapping", *root_revision, "stage.json", f'"{build_dir}": "{component_path}",'
            ),
            evidence(
                "launch_script",
                *root_revision,
                f"scripts-docker/{script}",
                f"docker-compose -f docker-compose-{config}.yml up",
            ),
            evidence(
                "compose_service",
                *root_revision,
                f"scripts-docker/docker-compose-{config}.yml",
                f"{service}:",
                f"image: {service}",
            ),
            evidence(
                "proxy_config",
                *proxy,
                f"Dockerfile-{config}",
                f"COPY {nginx} /etc/nginx/nginx.conf",
            ),
            evidence(
                "proxy_upstream",
                *proxy,
                nginx,
                f"upstream {service} {{",
                f"server {service}:{port};",
            ),
        ]
        fallback = None
        if not catalog:
            # Verify the reviewed location set, not just the presence of the catch-all.
            locations = [
                line.strip()
                for line in git(proxy[0], "show", f"{proxy[2]}:{nginx}").splitlines()
                if line.strip().startswith("location ")
            ]
            if locations != ["location / {", f"location {ROUTE_ROOT}/ {{"]:
                raise ValueError(f"{stage}: reviewed proxy location set changed")
            fallback = evidence(
                "proxy_route", *proxy, nginx, locations[1], f"proxy_pass http://{service};"
            )
            wiring.append(fallback)
        proof.extend(str(item) for item in wiring)
        for resource in RESOURCES:
            route = f"{ROUTE_ROOT}/{resource}"
            legacy_path = "src/main/java" if catalog else "CustomerOrderServicesWeb/src"
            legacy_route = f"/jaxrs/{resource}" if catalog else f"/{resource}"
            legacy_handler = evidence(
                "route_handler",
                *legacy,
                f"{legacy_path}/org/pwte/example/resources/{resource}Resource.java",
                f'@Path("{legacy_route}")',
            )
            proof.append(str(legacy_handler))
            route_evidence = [*wiring]
            if fallback is None:
                location = evidence(
                    "proxy_route",
                    *proxy,
                    nginx,
                    f"location {route} {{",
                    f"proxy_pass http://{service};",
                )
                handler = evidence(
                    "route_handler",
                    *target,
                    f"src/main/java/com/ibm/catalog/{resource}Resource.java",
                    f'@Path("{route}")',
                )
                proof.extend((str(location), str(handler)))
                route_evidence.append(location)
            else:
                handler = legacy_handler
            targets.append(
                ConfiguredRouteTarget(
                    route=route,
                    step_id=stage,
                    component=target[1],
                    evidence=tuple(item.citation() for item in (*route_evidence, handler)),
                )
            )
    return proof, targets


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path, help="Local legacy-example-stages checkout")
    parser.add_argument("--json", action="store_true", help="Output structured route transitions")
    args = parser.parse_args()
    try:
        proof, targets = verify(args.reference.resolve(strict=True))
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"Catalog baseline not verified: {error}\n")
    transitions = [
        compare_route_targets(f"{ROUTE_ROOT}/{resource}", "step-05", "step-06", targets)
        for resource in RESOURCES
    ]
    if args.json:
        print(
            json.dumps(
                [
                    item.model_dump(mode="json", by_alias=True, exclude_none=True)
                    for item in transitions
                ]
            )
        )
        return
    print("\n".join(proof))
    for item in transitions:
        before = (
            ", ".join(sorted({fact.component for fact in item.earlier_targets})) or "unresolved"
        )
        after = ", ".join(sorted({fact.component for fact in item.later_targets})) or "unresolved"
        print(f"{item.route}: {before} -> {after} ({item.status})")
    print(
        "The step-06 monolith still contains both handlers. This checks config, not live traffic."
    )


if __name__ == "__main__":
    main()
