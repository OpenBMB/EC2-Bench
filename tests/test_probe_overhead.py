"""Probe overhead is relative to executor inputs served by the edge, not the cloud."""
import json

import pytest

from simple_agent.llm import UsageStats
from simple_agent.transcript import CloudAuditWriter, TranscriptWriter
from utils import grading
from utils.grading import print_avg_summary, print_summary


@pytest.mark.parametrize("cloud_input,expected", [(0, 0.4), (50, 0.8), (100, None)])
def test_overhead_uses_edge_action_inputs(tmp_path, cloud_input, expected):
    # The mixed executor chat always contains 100 input tokens, with 40 more for the probe.
    result = {
        "task_id": "EC2Bench_task_28_run1",
        "scores": {"overall_score": 1.0},
        "usage": {
            "input_tokens": 60, "cache_read_tokens": 40, "output_tokens": 9,
            "request_count": 2,
        },
        "probe_usage": {"total": {"calls": 1, "input_tokens": 40, "output_tokens": 1}},
    }
    if cloud_input:
        result["cloud_usage"] = {
            "prompt_tokens": cloud_input, "cache_read_tokens": min(cloud_input, 40),
            "completion_tokens": 5, "total_tokens": cloud_input + 5, "request_count": 1,
        }
    label = "edge_ec_step-router-execute-glimpse-cloud"
    print_summary([result], "EC2Bench", tmp_path, label)
    print_avg_summary([[result], [result]], "EC2Bench", tmp_path, label, 2)
    reports = list(tmp_path.glob("*.json"))
    assert len(reports) == 2
    for report in reports:
        saved = json.loads(report.read_text(encoding="utf-8"))
        assert saved["probe_usage"]["input_vs_edge_ratio"] == expected


def test_probe_ratio_includes_edge_cache_writes(tmp_path):
    result = {
        "task_id": "EC2Bench_task_28_run1", "scores": {"overall_score": 1.0},
        "usage": {"input_tokens": 20, "cache_write_tokens": 80, "request_count": 1},
        "probe_usage": {"total": {"calls": 1, "input_tokens": 40, "output_tokens": 1}},
    }
    print_summary([result], "EC2Bench", tmp_path, "edge_ec_step-router-execute-glimpse-cloud")
    saved = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert saved["probe_usage"]["input_vs_edge_ratio"] == 0.4


def test_probe_ratio_stays_exact_when_cloud_writes_cache(tmp_path):
    """Combined interaction: cloud cache writes must not shrink the edge denominator of probe ratio."""
    chat = TranscriptWriter(tmp_path / "chat.jsonl")
    chat.write_assistant(text="Edge", usage=UsageStats(
        prompt_tokens=104, cache_read_tokens=20, completion_tokens=13, total_tokens=117,
    ))
    cloud_usage = UsageStats(
        prompt_tokens=205, cache_read_tokens=44, cache_write_tokens=80,
        completion_tokens=32, total_tokens=237,
    )
    chat.write_assistant(text="Cloud", usage=cloud_usage)
    audit = CloudAuditWriter(tmp_path / "cloud_assistant_audit.jsonl")
    audit.write_request(request_id="one", model="cloud", messages=[{"role": "user", "content": "Go"}])
    audit.write_result_ok(request_id="one", model="cloud", usage=cloud_usage, latency_ms=1, output="Cloud")
    row = {
        "task_id": "EC2Bench_task_28_run1",
        "scores": {"overall_score": 1.0},
        "usage": grading.extract_usage_from_jsonl(chat.path),
        "cloud_usage": grading.extract_cloud_usage(tmp_path),
        "probe_usage": {"total": {"calls": 2, "input_tokens": 52, "output_tokens": 2}},
    }
    label = "Qwen3.5-9B_ec_step-router-execute-glimpse-GLM-5.3"
    print_summary([row], "EC2Bench", tmp_path, label)
    print_avg_summary([[row], [row]], "EC2Bench", tmp_path, label, 2)
    reports = list(tmp_path.glob("0_summary_*.json"))
    assert len(reports) == 2
    for report in reports:
        saved = json.loads(report.read_text(encoding="utf-8"))
        # True edge action input is 104 (84 raw + 20 cache_read); probe input is 52 -> 0.5
        assert saved["probe_usage"]["input_vs_edge_ratio"] == 0.5
