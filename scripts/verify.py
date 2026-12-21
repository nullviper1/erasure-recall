"""Verify v1 schema compatibility and reproducible, non-timing outcomes."""

import json
import re
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

import jsonschema
from pydantic import BaseModel, ValidationError

from recall.commands import export, pack, read, review
from recall.engine import Json, Packet, reconcile
from recall.proof import Context, Receipt
from scripts.evaluate import SHA


def require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def classify(data: Json) -> list[str]:
    try:
        return list(reconcile(Packet.model_validate(data))[0]["rules"])
    except ValidationError:
        return ["invalid"]


def comparable(path: Path) -> Json:
    value = read(path)
    timing = value.pop("timing")
    require(
        timing["plan"]["n"] == 190 and 0 < timing["plan"]["p50_ms"] <= timing["plan"]["p95_ms"],
        "timing",
    )
    return value


def main() -> None:
    meta = tomllib.loads(Path("pyproject.toml").read_text())
    pkg = meta["project"]
    build = meta["build-system"]["requires"]
    require(build == Path("requirements-build.in").read_text().splitlines(), "build input")
    for suffix, expected in [
        ("", pkg["dependencies"]),
        ("-dev", pkg["dependencies"] + build + pkg["optional-dependencies"]["dev"]),
        ("-build", build),
    ]:
        file = "requirements" + suffix + ".txt"
        pins = set(re.findall(r"^([a-zA-Z0-9_.-]+==[^\s]+)", Path(file).read_text(), re.M))
        require(set(expected) <= pins, file)
    for name in ("Dockerfile", "docker-compose.yml", ".github/workflows/ci.yml"):
        require(
            pkg["name"] + ("==" if name == "Dockerfile" else ":") + pkg["version"]
            in Path(name).read_text(),
            name,
        )
    models: list[tuple[str, type[BaseModel]]] = [
        ("packet", Packet),
        ("context", Context),
        ("receipt", Receipt),
    ]
    for key, model in models:
        schema = read(Path(f"docs/{key}-v1.schema.json"))
        require(schema == model.model_json_schema(), "v1 contract changed")
        jsonschema.Draft202012Validator.check_schema(schema)
    cases = json.loads(Path("fixtures/benchmark_data.json").read_bytes())
    require(len(cases) == len({c["case"] for c in cases}) == 20, "regression count")
    for case in cases:
        require(classify(case["record"]) == case["expected"], case["case"])
    original = comparable(Path("reports/benchmark.json"))
    require(original["source_sha256"] == SHA, "benchmark source")
    require(
        original["methods"]["reconciled"]["fp"] == 0
        and original["methods"]["reconciled"]["recall"] > original["methods"]["direct"]["recall"],
        "erasure accuracy",
    )
    require(original["modeled_faults"]["blocked_without_changes"] == 190, "fault handling")
    for extra in ["reports/repeat.json", *sys.argv[1:]]:
        require(original == comparable(Path(extra)), "replay changed in " + extra)
    with TemporaryDirectory() as d:
        folder = Path(d) / "out"
        export(review(pack(Path("fixtures/before")), "north", "staff"), folder)
        for name in ("review.sarif", "report.json", "review.html"):
            require(
                (folder / name).read_text("utf8") == Path("reports", name).read_text("utf8"), name
            )
    print("Verified contracts, dependencies, 20 regressions, evidence exports and repeatability.")


if __name__ == "__main__":
    main()
