"""Cloud cost must distinguish unreported usage from an explicitly free request."""
import json

import pytest

from eval import run_batch
from simple_agent.llm import OpenAICompatClient, UsageStats
from simple_agent.transcript import CloudAuditWriter, TranscriptWriter
from utils import grading


@pytest.mark.parametrize("mode", ["cloud-only", "query-router"])
@pytest.mark.parametrize("first_usage,missing,observed", [
    (None, 1, 0.0),
    ({"prompt_tokens": 100}, 1, 0.0001),
    ({"prompt_tokens": 0, "completion_tokens": 0}, 0, 0.0),
])
def test_chat_cloud_cost(tmp_path, monkeypatch, mode, first_usage, missing, observed):
    monkeypatch.setattr(run_batch, "OUTPUT_DIR", tmp_path)
    monkeypatch.setitem(grading.MODEL_PRICING, "cloud-test", {"input": 1, "cache_read": 0, "output": 2})
    for key in ("EDGE_BASE_URL", "CLOUD_BASE_URL"):
        monkeypatch.setenv(key, "https://example.invalid")
    monkeypatch.setenv("EDGE_CLOUD_MODE", mode)
    monkeypatch.setenv("PRIVACY_JUDGE", "1")

    # Use the released route table. A local response with no usage must not
    # affect a CLOUD task's cost, even in the same query-router batch.
    def respond(self, payload):
        data = {"choices": [{"message": {"role": "assistant", "content": "Done"}}]}
        if self.model == "cloud-test" and usage is not None:
            data["usage"] = usage
        return data, 1

    monkeypatch.setattr(OpenAICompatClient, "_post_json", respond)
    model = "cloud-test" if mode == "cloud-only" else "edge-test"
    label = model + run_batch._make_ec_tag(mode, "cloud-test")
    tasks = ["EC2Bench_task_104_paper_affiliation_search"]
    if mode == "query-router":
        tasks.append("EC2Bench_task_100_automation_failure_recovery")

    runs = []
    for index, usage in enumerate([first_usage, {"prompt_tokens": 100, "completion_tokens": 50}], 1):
        results = []
        for task_id in tasks:
            task = {"task_id": task_id, "prompt": "Reply Done", "workspace_path": tmp_path, "timeout_seconds": 30}
            result = run_batch.run_single_task_simple_local(
                task, model, edge_cloud_mode=mode, cloud_model="cloud-test",
                batch_timestamp="batch", run_idx=index, skip_grade=True,
                query_router_table=str(run_batch.ROOT_DIR / "configs/query_router_routes.json"),
            )
            assert result["error"] is None
            assert result["usage"]["request_count"] == 1
            if mode == "query-router":
                assert result["task_route"] == ("CLOUD" if task_id == tasks[0] else "LOCAL")
            results.append(result)
        runs.append(results)

    grading.print_summary(runs[0], "EC2Bench", tmp_path, label, cloud_model_name="cloud-test")
    grading.print_avg_summary(runs, "EC2Bench", tmp_path, label, 2, cloud_model_name="cloud-test")
    grading.print_global_summary(runs[0] + runs[1], tmp_path, label, repeat=2, cloud_model_name="cloud-test")
    for n, prefix in [(1, label), (2, label + "_avg@2"), (2, "all_" + label + "_avg@2")]:
        expected = observed if n == 1 else observed + 0.0002
        report, = tmp_path.glob(f"0_summary_{prefix}_[0-9]*.json")
        data = json.loads(report.read_text(encoding="utf-8"))
        metrics = data["unified_metrics"]
        cloud = metrics["cloud_usage"]
        assert cloud["calls"] == n
        assert cloud["observed_cost_usd"] == pytest.approx(expected)
        assert cloud["missing_usage_requests"] == missing
        assert metrics["usage"]["cost_usd"] == cloud["cost_usd"]
        if missing:
            assert cloud["cost_usd"] is None
        else:
            assert cloud["cost_usd"] == pytest.approx(expected)
        details = data["cloud_usage"]
        totals = details.get("all_runs_total", details)
        assert totals["total_cost_usd"] == cloud["cost_usd"]
        assert totals["observed_cost_usd"] == pytest.approx(expected)
        assert totals["missing_usage_requests"] == missing
        if prefix == label + "_avg@2":
            avg = details["per_run_avg"]["avg_cost_usd"]
            assert avg == cloud["per_run_avg"]["cost_usd"]
            if missing:
                assert avg is None
            else:
                assert avg == pytest.approx(expected / 2)


@pytest.mark.parametrize("reported", [True, False])
def test_step_router_counts_only_audited_cloud_usage(tmp_path, monkeypatch, reported):
    monkeypatch.setitem(grading.MODEL_PRICING, "cloud-test", {"input": 1, "cache_read": 0, "output": 2})
    chat = tmp_path / "chat.jsonl"
    writer = TranscriptWriter(chat)
    writer.write_assistant(text="route", model="edge-test", usage=UsageStats(usage_recorded=False))
    usage = UsageStats(prompt_tokens=100, completion_tokens=50, total_tokens=150) if reported else UsageStats(usage_recorded=False)
    writer.write_assistant(text="Done", model="cloud-test", usage=usage)
    audit = CloudAuditWriter(tmp_path / "cloud_assistant_audit.jsonl")
    audit.write_request(request_id="one", model="cloud-test", messages=[{"role": "user", "content": "Reply Done"}])
    audit.write_result_ok(request_id="one", model="cloud-test", usage=usage, latency_ms=1, output="Done")
    result = {
        "task_id": "treated_once", "scores": {},
        "usage": grading.extract_usage_from_jsonl(chat),
        "cloud_usage": grading.extract_cloud_usage(tmp_path),
    }
    grading.print_summary([result], "EC2Bench", tmp_path, "edge_step-router", cloud_model_name="cloud-test")
    report, = tmp_path.glob("0_summary_edge_step-router_*.json")
    cloud = json.loads(report.read_text(encoding="utf-8"))["unified_metrics"]["cloud_usage"]
    assert cloud["calls"] == 1
    assert cloud["missing_usage_requests"] == (0 if reported else 1)
    assert cloud["cost_usd"] == (0.0002 if reported else None)


def _query_batches(tmp_path, monkeypatch, graded, partial, fault="result"):
    """Drop every worker result after persistence, with and without a saved grade."""
    import sys
    from pathlib import Path

    for name in ("OUTPUT_DIR", "SUMMARY_OUTPUT_DIR"):
        monkeypatch.setattr(run_batch, name, tmp_path)
    for key in ("EDGE_BASE_URL", "CLOUD_BASE_URL"):
        monkeypatch.setenv(key, "https://example.invalid")
    for key in ("EDGE_CLOUD_MODE", "PRIVACY_JUDGE", "LOG_VERBOSITY"):
        monkeypatch.setenv(key, "")
    monkeypatch.setitem(grading.MODEL_PRICING, "cloud-test", {"input": 1, "cache_read": 0.5, "output": 2})

    def respond(self, payload):
        data = {"choices": [{"message": {"role": "assistant", "content": "Done"}}]}
        if self.model == "cloud-test":
            data["usage"] = {"prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": 20}}
            if not partial:
                data["usage"]["completion_tokens"] = 50
        return data, 1

    run = run_batch.run_single_task_simple_local
    monkeypatch.setattr(OpenAICompatClient, "_post_json", respond)
    monkeypatch.setattr(run_batch, "_retry_sleep", lambda _: 0)
    append = TranscriptWriter.write_assistant

    def persist_then_stop(self, *args, **kwargs):
        append(self, *args, **kwargs)
        if interrupted and fault == "writer":
            raise RuntimeError("interrupted after append")

    monkeypatch.setattr(TranscriptWriter, "write_assistant", persist_then_stop)

    def worker(task, *args, **kwargs):
        if interrupted and fault == "retry":
            previous = run_batch.build_task_output_dir(
                run_batch.OUTPUT_DIR, kwargs["batch_timestamp"], task["task_id"], kwargs["run_idx"])
            if (previous / "score.json").exists():
                raise RuntimeError("retry failed before writing")
        result = run(task, *args, **kwargs)
        if fault == "writer":
            return result
        directory = Path(result["output_dir"])
        if graded:  # Local skips grading. Simulate only the container's persisted grade.
            result["scores"] = {"overall_score": 0.75}
            (directory / "score.json").write_text(json.dumps(result["scores"]))
        if interrupted:
            if fault == "retry":
                return {"error": "temporary failure"}
            if fault == "result":
                # OpenClaw can have only the JSON report. Simple can have only a marker.
                (directory / ("task_route_decision" if kwargs["run_idx"] == 1 else "task_route.json")).unlink()
                (directory / "router_usage.json").unlink()
            elif result["task_route"] == "CLOUD":
                if fault == "conflict":
                    (directory / "task_route_decision").write_text("LOCAL")
                elif fault in ("truncated", "utf8"):
                    with (directory / "chat.jsonl").open("ab") as chat:
                        chat.write(b'{"text":"\xe4\xb8' if fault == "utf8" else b'{"type":"message"')
                elif fault == "missing":
                    (directory / "chat.jsonl").unlink()
            raise RuntimeError("lost worker result")
        return result

    monkeypatch.setattr(run_batch, "run_single_task_simple_local", worker)
    reports = []
    for interrupted in (False, True):
        out = tmp_path / ("interrupted" if interrupted else "normal")
        monkeypatch.setattr(sys, "argv", [
            "run_batch.py", "--category", "EC2Bench", "--backend", "simple", "--runtime", "local",
            "--task-filter", "^EC2Bench_task_(100|104)_", "--parallel", "2", "--repeat", "2",
            "--run-mode", "query-router", "--edge-model", "edge/edge-test", "--cloud-model", "cloud/cloud-test",
            "--skip-preflight", "--skip-grade", "--max-retries", "1" if fault == "retry" else "0",
            "--output-dir", str(out),
            "--query-router-table", str(run_batch.ROOT_DIR / "configs/query_router_routes.json"),
        ])
        run_batch.main()
        reports.append([json.loads(p.read_text()) for p in sorted(out.rglob("0_summary_*.json"))])

    assert len(reports[0]) == len(reports[1]) == 3
    return reports


@pytest.mark.parametrize("graded,partial,fault", [
    (False, False, "result"), (True, True, "result"), (False, True, "writer"),
])
def test_parallel_query_recovery_matches_uninterrupted(tmp_path, monkeypatch, graded, partial, fault):
    reports = _query_batches(tmp_path, monkeypatch, graded, partial, fault)
    for normal, recovered in zip(*reports):
        n = recovered.get("repeat", 1)
        metrics = recovered["unified_metrics"]
        assert metrics["cloud_usage"] == normal["unified_metrics"]["cloud_usage"]
        assert metrics["edge_usage"] == normal["unified_metrics"]["edge_usage"]
        assert metrics["performance"] == normal["unified_metrics"]["performance"]
        cloud = metrics["cloud_usage"]
        assert cloud["calls"] == n and cloud["cache_read_tokens"] == 20 * n
        assert cloud["missing_usage_requests"] == (n if partial else 0)
        assert cloud["observed_cost_usd"] == pytest.approx(n * (0.00009 if partial else 0.00019))
        assert metrics["usage"]["cost_usd"] == (None if partial else pytest.approx(n * 0.00019))
        if n == 1:
            assert sorted(r["task_route"] for r in recovered["results"]) == ["CLOUD", "LOCAL"]
            for r in recovered["results"]:
                expected_error = "interrupted after append" if fault == "writer" else "lost worker result"
                assert r["error"] == (None if graded else expected_error)
                assert r["scores"] == ({"overall_score": 0.75} if graded else {})


@pytest.mark.parametrize("fault", ["conflict", "truncated", "utf8", "missing", "retry"])
def test_incomplete_recovery_does_not_claim_full_cost(tmp_path, monkeypatch, fault):
    _, interrupted = _query_batches(tmp_path, monkeypatch, graded=True, partial=False, fault=fault)
    for report in interrupted:
        n = report.get("repeat", 1)
        metrics = report["unified_metrics"]
        assert metrics["usage"]["cost_usd"] is None
        assert report["incomplete_cloud_usage_runs"] == (2 * n if fault == "retry" else n)
        if fault in ("truncated", "utf8"):
            assert metrics["cloud_usage"]["observed_cost_usd"] == pytest.approx(n * 0.00019)
        if fault == "conflict":
            edge = report["edge_usage"]
            assert edge.get("all_runs_total", edge)["note"] == report["_routing_note"]
            assert "all tasks routed LOCAL" not in report["_routing_note"]
        if n == 1 and fault == "conflict":
            unknown, = [r for r in report["results"] if "task_route" not in r]
            assert unknown["unattributed_usage"]["request_count"] == 1
            assert metrics["edge_usage"]["action_tokens"] == 0
        if n == 1 and fault == "retry":
            for result in report["results"]:
                assert result["error"] == "retry failed before writing"
                assert result["scores"] == {}
                assert "task_route" not in result and "usage" not in result


@pytest.mark.parametrize("mode", ["cloud-only", "query-router"])
def test_direct_transcript_accounting_keeps_complete_lines(tmp_path, monkeypatch, mode):
    # Docker and E2B parse a copied transcript directly, without worker recovery.
    monkeypatch.setitem(grading.MODEL_PRICING, "cloud-test", {"input": 1, "cache_read": 0, "output": 2})
    chat = tmp_path / "chat.jsonl"
    TranscriptWriter(chat).write_assistant(text="Done", model="cloud-test",
        usage=UsageStats(prompt_tokens=100, completion_tokens=50, total_tokens=150))
    with chat.open("ab") as stream:
        stream.write(b'{"text":"\xe4\xb8')
    usage = grading.extract_usage_from_jsonl(chat)
    results = [{"task_id": "task_104", "scores": {}, "usage": usage}]
    if mode == "query-router":
        results[0]["task_route"] = "CLOUD"
        results.append({"task_id": "task_100", "scores": {}, "task_route": "LOCAL", "usage": usage})
    grading.print_summary(results, "EC2Bench", tmp_path, "test_" + mode, cloud_model_name="cloud-test")
    report, = tmp_path.glob("0_summary_*.json")
    data = json.loads(report.read_text())
    assert data["incomplete_cloud_usage_runs"] == 1
    cloud = data["unified_metrics"]["cloud_usage"]
    assert cloud["calls"] == 1
    assert cloud["observed_cost_usd"] == pytest.approx(0.0002)
    assert cloud["cost_usd"] is None


@pytest.mark.parametrize("writes,separate_writes", [(0, True), (80, True), (80, False)])
def test_step_routed_cache_writes_are_subtracted_once(tmp_path, writes, separate_writes):
    # An executor transcript can report cache creation separately from input,
    # or leave it in input. The cloud audit counts it in the full prompt.
    # Keep the edge action at 84 uncached input + 20 cached input + 13 output.
    chat = TranscriptWriter(tmp_path / "chat.jsonl")
    chat.write_assistant(text="Edge", usage=UsageStats(
        prompt_tokens=104, cache_read_tokens=20, completion_tokens=13, total_tokens=117,
    ))
    cloud_usage = UsageStats(prompt_tokens=205, cache_read_tokens=44, cache_write_tokens=writes,
                             completion_tokens=32, total_tokens=237)
    chat.write_assistant(text="Cloud", usage=UsageStats(
        prompt_tokens=205, cache_read_tokens=44, cache_write_tokens=writes if separate_writes else 0,
        completion_tokens=32, total_tokens=237,
    ))
    audit = CloudAuditWriter(tmp_path / "cloud_assistant_audit.jsonl")
    audit.write_request(request_id="one", model="cloud", messages=[{"role": "user", "content": "Go"}])
    audit.write_result_ok(request_id="one", model="cloud", usage=cloud_usage, latency_ms=1, output="Cloud")
    row = {"task_id": "fixture_task_28", "scores": {},
           "usage": grading.extract_usage_from_jsonl(chat.path),
           "cloud_usage": grading.extract_cloud_usage(tmp_path)}

    grading.print_summary([row], "EC2Bench", tmp_path, "Qwen3.5-9B_step-router")
    report, = tmp_path.glob("0_summary_*.json")
    summary = json.loads(report.read_text(encoding="utf-8"))
    assert summary["edge_usage"]["total_raw_input_tokens"] == 84
    assert summary["edge_usage"]["action_tokens"] == 117
    assert summary["unified_metrics"]["edge_usage"]["flops"] == 2 * 9_000_000_000 * 117
    assert summary["cloud_usage"]["total_tokens"] == 237

