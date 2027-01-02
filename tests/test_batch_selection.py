"""Batch task selection and workspace pre-validation regressions."""
from pathlib import Path
import subprocess
import sys

import pytest

from eval import run_batch

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("case,has_report", [
    ("unmatched-filter", False),
    ("unknown-category", False),
    ("only-invalid", False),
    ("valid", True),
    ("partial", True),
])
def test_batch_exit_status_for_task_selection(tmp_path, case, has_report):
    task_dir = tmp_path / "data" / "tasks" / "EC2Bench"
    task_dir.mkdir(parents=True)
    source = ROOT / "tasks" / "EC2Bench" / "EC2Bench_task_28_spreadsheet_summary.md"
    if case != "only-invalid":
        (task_dir / source.name).write_bytes(source.read_bytes())
    if case in {"only-invalid", "partial"}:
        (task_dir / "EC2Bench_task_1001_partial.md").write_text("incomplete", encoding="utf-8")
    output = tmp_path / "output"
    args = [
        sys.executable, str(ROOT / "scripts" / "run.py"), "local-only",
        "--backend", "simple", "--runtime", "local", "--mock", "--repeat", "1",
        "--data-root", str(tmp_path / "data"), "--output-dir", str(output),
    ]
    if case == "unmatched-filter":
        args += ["--task-filter", "^EC2Bench_task_288_"]
    if case == "unknown-category":
        args += ["--category", "missing-category"]
    run = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=45)
    assert bool(list(output.rglob("0_summary*.json"))) is has_report
    assert (run.returncode == 0) is has_report
    if not has_report:
        assert b"No runnable tasks" in run.stderr


@pytest.mark.parametrize("selection", [
    ["--task", str(ROOT / "tasks/EC2Bench/EC2Bench_task_27_email_search.md")],
    ["--category", "EC2Bench", "--task-filter", "^EC2Bench_task_2[78]_"],
    ["--category", "EC2Bench", "--task-filter", "^EC2Bench_task_288_"],
])
def test_invalid_selection_or_missing_workspace_stops_before_preflight(tmp_path, monkeypatch, capsys, selection):
    monkeypatch.setenv("EC2_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("EDGE_BASE_URL", "http://example.invalid")
    monkeypatch.setattr(run_batch, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(run_batch, "SUMMARY_OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(
        run_batch,
        "preflight_check_endpoints",
        lambda *a, **kw: pytest.fail("attempted an endpoint before validating selected tasks/workspaces"),
    )
    # Only task 28 was downloaded. Missing workspaces or empty selections must fail before preflight.
    (tmp_path / "workspace/ACE_Bench/task_28_spreadsheet_summary").mkdir(parents=True)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_batch.py", "--backend", "simple", "--runtime", "local",
            "--edge-model", "edge/mock-edge", "--output-dir", str(tmp_path / "out"),
            *selection,
        ],
    )
    with pytest.raises(SystemExit) as failure:
        run_batch.main()
    assert failure.value.code != 0
    err = capsys.readouterr().err
    if "288" in " ".join(selection):
        assert "No runnable tasks" in err
    else:
        assert "task_27_email_search" in err
    assert not list(tmp_path.rglob("chat.jsonl"))


def test_multi_category_missing_workspace_fails_before_running_first_category(tmp_path, monkeypatch, capsys):
    tasks_root = tmp_path / "tasks"
    (tasks_root / "CatA").mkdir(parents=True)
    (tasks_root / "CatB").mkdir(parents=True)
    src_a = ROOT / "tasks/EC2Bench/EC2Bench_task_28_spreadsheet_summary.md"
    src_b = ROOT / "tasks/EC2Bench/EC2Bench_task_27_email_search.md"
    (tasks_root / "CatA" / src_a.name).write_bytes(src_a.read_bytes())
    (tasks_root / "CatB" / src_b.name).write_bytes(src_b.read_bytes())
    # Only CatA's workspace exists; CatB's is missing.
    (tmp_path / "workspace/ACE_Bench/task_28_spreadsheet_summary").mkdir(parents=True)

    monkeypatch.setenv("EC2_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("EDGE_BASE_URL", "http://example.invalid")
    monkeypatch.setattr(run_batch, "TASKS_DIR", tasks_root)
    monkeypatch.setattr(run_batch, "ALL_CATEGORIES", ["CatA", "CatB"])
    monkeypatch.setattr(run_batch, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(run_batch, "SUMMARY_OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(
        run_batch,
        "preflight_check_endpoints",
        lambda *a, **kw: pytest.fail("attempted preflight when a later category lacks workspaces"),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_batch.py", "--category", "all", "--backend", "simple", "--runtime", "local",
            "--edge-model", "edge/mock-edge", "--output-dir", str(tmp_path / "out"),
        ],
    )
    with pytest.raises(SystemExit) as failure:
        run_batch.main()
    assert failure.value.code != 0
    assert "task_27_email_search" in capsys.readouterr().err
    assert not list(tmp_path.rglob("chat.jsonl"))
