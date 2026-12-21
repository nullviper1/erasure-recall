import json
import sys
from pathlib import Path

import pytest

from recall import cli
from recall.commands import collect, pack
from recall.engine import reconcile
from scripts.evaluate import rows
from scripts.verify import classify, main

CASES = json.loads(Path("fixtures/benchmark_data.json").read_bytes())


@pytest.mark.parametrize("case", CASES, ids=[v["case"] for v in CASES])
def test_policy(case: dict[str, object]) -> None:
    record = case["record"]
    assert isinstance(record, dict)
    assert classify(record) == case["expected"]


def test_benchmark(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["verify"])
    main()
    with pytest.raises(ValueError, match="digest"):
        list(rows(b"wrong archive"))


def test_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    packet = pack(Path("fixtures/before"))
    assert reconcile(packet)[1] == collect(Path("fixtures/after"))

    def run(*args: str) -> str:
        monkeypatch.setattr(sys, "argv", ["erasure-recall", *args])
        cli.main()
        return capsys.readouterr().out

    assert "held | pending" in run("demo")
    assert json.loads(run("pack", "fixtures/before")) == packet.model_dump()
    data = json.loads(run("plan", "fixtures/before", "north", "staff", str(tmp_path / "export")))
    assert data["counts"]["inherited"] == 1
    assert (
        json.loads(run("observe", "fixtures/after", data["reference"]))["observed"]
        == reconcile(packet)[1].model_dump()
    )
    db = str(tmp_path / "app.db")
    generation = run("init", db)
    assert generation == run("info", db)
    assert len(run("pin", db).strip()) == 64
    backup = str(tmp_path / "backup")
    run("backup", db, backup)
    assert run("restore", str(tmp_path / "copy.db"), backup) != generation


def test_repeated_fields(tmp_path: Path) -> None:
    (tmp_path / "orders.csv").write_text("invoice,owner,fingerprint\n")
    (tmp_path / "search.ndjson").write_text('{"row":"a","row":"b"}\n')
    with pytest.raises(ValueError, match="duplicate"):
        collect(tmp_path)
