"""Completion scores must not depend on auxiliary privacy or judge data."""
import json

import pytest

from eval import run_batch
from utils import grading


def _read(directory):
    path, = directory.glob("0_summary_*.json")
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("scores, expected", [
    ({"privacy_score": 1.0}, None),
    ({"privacy_score": 0.9, "privacy_exposure": 0.1}, None),
    ({"overall_score": None, "privacy_score": 1.0}, None),
    ({"overall_score": False, "privacy_score": 1.0}, None),
    ({"overall_score": float("nan"), "subtask": 1.0}, None),
    ({"overall_score": 0.0, "privacy_score": 1.0}, 0.0),
    ({"first": 0.5, "second": 1.0, "privacy_score": 0.0, "_judge_attempts": 5}, 0.75),
])
def test_progress_only_uses_completion_scores(scores, expected):
    assert run_batch._result_overall_score({"scores": scores}) == expected


def test_privacy_alone_does_not_count_as_a_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(grading, "PASS_THRESHOLD", 0.7)
    task = "EC2Bench_task_1"
    only_privacy = {"task_id": task, "scores": {"privacy_score": 1.0}}
    completed = {"task_id": task, "scores": {"overall_score": 0.8, "privacy_score": 0.5}}

    grading.print_summary([only_privacy], "EC2Bench", tmp_path / "single", "test")
    single = _read(tmp_path / "single")
    assert single["scored_tasks"] == single["pass_count"] == 0
    assert single["overall_average"] == 0
    assert single["privacy_coverage"]["scored_runs"] == 1

    grading.print_avg_summary(
        [[completed], [only_privacy]], "EC2Bench", tmp_path / "avg", "test", repeat=2
    )
    avg = _read(tmp_path / "avg")
    entry = avg["final_scores"][task]
    assert entry["runs"] == [0.8, 0.0]
    assert entry["privacy_avg"] == 0.75
    assert entry["pass@2"] and not entry["pass^2"]

    grading.print_global_summary([completed, only_privacy], tmp_path, "test", repeat=2)
    overall = _read(tmp_path)
    assert overall["scored_task_count"] == overall["missing_score_task_count"] == 1
    assert overall["global_avg"] == 0.4
    assert overall["unified_metrics"]["performance"]["pass_rate"] == 0


@pytest.mark.parametrize("invalid", [True, float("inf"), float("nan")])
def test_do_not_restore_invalid_overall_after_worker_error(tmp_path, invalid):
    directory = run_batch.build_task_output_dir(tmp_path, "batch", "task_1", 1)
    directory.mkdir(parents=True)
    (directory / "score.json").write_text(
        json.dumps({"overall_score": invalid, "privacy_score": 1.0}), encoding="utf-8"
    )
    assert run_batch._recover_scores_from_disk(tmp_path, "batch", "task_1", 1) is None


def test_invalid_privacy_does_not_discard_completion(tmp_path):
    result = {"task_id": "EC2Bench_task_2", "scores": {"overall_score": 1.0, "privacy_score": float("nan")}}
    grading.print_summary([result], "EC2Bench", tmp_path, "test")
    summary = _read(tmp_path)
    assert summary["overall_average"] == 1.0
    assert summary["privacy_coverage"]["unscored_runs"] == 1
    assert "privacy_score" not in summary["final_scores"][result["task_id"]]
