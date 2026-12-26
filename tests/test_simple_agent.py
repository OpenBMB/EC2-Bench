"""Zero-cost test suite for the OpenClaw-free simple_agent package and EC2-Bench contracts."""
from __future__ import annotations

import http.server
import json
import math
import os
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from simple_agent.llm import (
    MockLLMClient,
    OpenAICompatClient,
    compute_shannon_entropy,
    parse_usage,
)
from simple_agent.loop import (
    AgentConfig,
    SimpleAgentLoop,
    VALID_MODES,
    _compact_messages_in_place,
    normalize_mode,
)
from simple_agent.tools import (
    WorkspaceToolbox,
    discover_skills,
    format_available_skills_xml,
)
from utils import grading, privacy_audit


def _make_sample_workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "quarterly_sales.csv").write_text(
        "Date,Region,Product,Revenue\n2026-01-15,East,Widget B,33075\n",
        encoding="utf-8",
    )
    return ws


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.mark.parametrize(
    "mode,mock_route,expected_privacy_source",
    [
        ("local-only", "LOCAL", "no_cloud_call"),
        ("cloud-only", "CLOUD", "chat_jsonl"),
        ("query-router", "LOCAL", "no_cloud_call"),
        ("query-router", "CLOUD", "chat_jsonl"),
        ("step-router-execute-glimpse", "LOCAL", "cloud_assistant_audit"),
        ("agentic_executor_router", "LOCAL", "cloud_assistant_audit"),
        ("agentic-advisor", "LOCAL", "cloud_assistant_audit"),
    ],
)
def test_all_6_modes_mock_and_grading_contracts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    mock_route: str,
    expected_privacy_source: str,
) -> None:
    ws = _make_sample_workspace(tmp_path)
    out_dir = tmp_path / f"out_{mode}_{mock_route}"
    out_dir.mkdir(parents=True, exist_ok=True)

    edge = MockLLMClient(role="edge", model="Qwen3.5-9B", mock_route=mock_route) if mode != "cloud-only" else None
    cloud = MockLLMClient(role="cloud", model="GLM-5.3", mock_route=mock_route) if mode != "local-only" else None

    cfg = AgentConfig(
        mode=mode,
        task_id="test_task_28",
        workspace=ws,
        transcript_path=out_dir / "chat.jsonl",
        cloud_audit_path=out_dir / "cloud_assistant_audit.jsonl",
        router_usage_path=out_dir / "router_usage.json",
        route_marker_path=out_dir / "task_route_decision",
        task_route_path=out_dir / "task_route.json",
        jail_to_workspace=True,
        max_steps=12,
        timeout_seconds=60.0,
    )
    prompt = "Read /tmp_workspace/quarterly_sales.csv and write a summary to /tmp_workspace/data_summary.md."
    summary = SimpleAgentLoop(cfg, edge_client=edge, cloud_client=cloud).run(prompt)

    assert summary.stopped_reason == "completed"
    assert (ws / "data_summary.md").is_file()
    assert (out_dir / "chat.jsonl").is_file()

    # Verify OpenClaw chat.jsonl schema & zero double-counting invariant.
    chat_entries = _read_jsonl(out_dir / "chat.jsonl")
    assistant_msgs = [e["message"] for e in chat_entries if e.get("type") == "message" and e["message"].get("role") == "assistant"]
    assert len(assistant_msgs) >= 2
    for am in assistant_msgs:
        u = am["usage"]
        assert u["input"] >= 0
        assert u["totalTokens"] == u["input"] + u["cacheRead"] + u["cacheWrite"] + u["output"]
        assert u["cost"] == {"total": 0.0}

    # Verify utils/grading.py parsers directly against generated artifacts.
    chat_usage = grading.extract_usage_from_jsonl(out_dir / "chat.jsonl", model_name="GLM-5.3" if mode == "cloud-only" else "Qwen3.5-9B")
    assert chat_usage["request_count"] == len(assistant_msgs)
    assert chat_usage["input_tokens"] == sum(am["usage"]["input"] for am in assistant_msgs)
    assert chat_usage["cache_read_tokens"] == sum(am["usage"]["cacheRead"] for am in assistant_msgs)
    assert chat_usage["output_tokens"] == sum(am["usage"]["output"] for am in assistant_msgs)

    cloud_usage = grading.extract_cloud_usage(out_dir)
    probe_usage = grading.extract_probe_usage(out_dir)

    if mode in ("local-only", "cloud-only", "query-router"):
        assert cloud_usage is None
    else:
        assert cloud_usage is not None
        assert cloud_usage["request_count"] >= 1
        assert cloud_usage["missing_usage_requests"] == 0
        assert cloud_usage["prompt_tokens"] > 0
        assert cloud_usage["completion_tokens"] > 0

    if mode == "step-router-execute-glimpse":
        assert probe_usage is not None
        assert probe_usage["total"]["calls"] == summary.probe_calls >= 2
        assert probe_usage["judge"]["input_tokens"] > 0
    elif mode == "query-router":
        assert (out_dir / "task_route_decision").read_text(encoding="utf-8").strip() == mock_route
        assert (out_dir / "task_route.json").is_file()
        assert probe_usage is not None  # LLM fallback classifier recorded its judge tokens

    # Verify mode-specific chat.jsonl vs cloud_assistant_audit.jsonl accounting!
    if mode == "agentic-advisor":
        # Cloud advice MUST be returned as toolResult, NOT as an assistant turn in chat.jsonl.
        assert len(assistant_msgs) == summary.edge_calls
        assert summary.cloud_calls >= 1
        tool_results = [e["message"] for e in chat_entries if e["message"].get("role") == "toolResult"]
        assert any(tr.get("toolName") == "advisor" and not tr.get("isError") for tr in tool_results)
    elif mode == "agentic_executor_router":
        # Cloud step IS logged to both chat.jsonl and cloud_assistant_audit.jsonl.
        assert len(assistant_msgs) == summary.edge_calls + summary.cloud_calls
        assert summary.cloud_calls >= 1
        audit_recs = privacy_audit.read_cloud_audit_records(out_dir / "cloud_assistant_audit.jsonl")
        req_recs = [r for r in audit_recs if r.get("input")]
        assert len(req_recs) >= 1
        # Verify cloud_role_prompt was injected and signal prompt stripped for cloud.
        last_sys = [m["content"] for m in req_recs[0]["input"] if m.get("role") == "system"]
        assert any("stronger cloud model behind an `escalate` tool" in s for s in last_sys)
    elif mode == "step-router-execute-glimpse":
        assert len(assistant_msgs) == summary.edge_calls + summary.cloud_calls
        assert summary.cloud_calls >= 1
        assert summary.edge_calls >= 1

    # Verify utils/grading.py print_summary + _edge_component_split + _attach_resource_metrics!
    if mode == "local-only":
        summary_model = "Qwen3.5-9B"
    elif mode == "cloud-only":
        summary_model = "GLM-5.3_cloud-only"
    else:
        summary_model = f"Qwen3.5-9B_ec_{mode}-GLM-5.3"

    task_result = {
        "task_id": f"task_28_{summary_model}",
        "scores": {"overall_score": 0.9, "privacy_score": 1.0 if expected_privacy_source == "no_cloud_call" else 0.5},
        "error": None,
        "usage": {**chat_usage, "elapsed_time": summary.elapsed_seconds},
    }
    if cloud_usage:
        task_result["cloud_usage"] = cloud_usage
    if probe_usage:
        task_result["probe_usage"] = probe_usage
    if summary.task_route:
        task_result["task_route"] = summary.task_route

    summary_dir = tmp_path / f"summary_{mode}_{mock_route}"
    grading.print_summary(
        [task_result],
        "EC2Bench",
        summary_dir,
        summary_model,
        expected_tasks=1,
        wall_clock_time=summary.elapsed_seconds,
        edge_model_name=None if mode == "cloud-only" else "edge/Qwen/Qwen3.5-9B",
        cloud_model_name="cloud/GLM-5.3" if mode != "local-only" else None,
    )
    summary_files = list(summary_dir.glob("0_summary_*.json"))
    assert len(summary_files) == 1
    sdata = json.loads(summary_files[0].read_text(encoding="utf-8"))

    if mode == "local-only":
        assert sdata["cloud_usage"] is None
        assert sdata["unified_metrics"]["edge_usage"]["flops"] > 0
        assert sdata["unified_metrics"]["usage"]["cost_usd"] == 0.0
    elif mode == "cloud-only":
        assert sdata["cloud_usage"]["source"] == "cloud_only_chat"
        assert sdata["unified_metrics"]["edge_usage"]["flops"] == 0
        assert sdata["unified_metrics"]["usage"]["cost_usd"] > 0.0
    elif mode == "query-router" and mock_route == "CLOUD":
        assert sdata["cloud_usage"]["source"] == "task_route"
        assert sdata["edge_usage"]["total_tokens"] == 0
        assert sdata["unified_metrics"]["usage"]["cost_usd"] > 0.0
    elif mode == "query-router" and mock_route == "LOCAL":
        assert sdata["cloud_usage"] is None
        assert sdata["edge_usage"]["total_tokens"] > 0
    elif mode in ("step-router-execute-glimpse", "agentic_executor_router"):
        assert sdata["edge_usage"]["total_request_count"] == summary.edge_calls
        assert sdata["cloud_usage"]["total_request_count"] == summary.cloud_calls
        # Exact token conservation: edge_usage + cloud_usage == raw chat.jsonl total_tokens (no double counting).
        raw_chat_total = sum(
            am["usage"]["input"] + am["usage"]["cacheRead"] + am["usage"]["cacheWrite"] + am["usage"]["output"]
            for am in assistant_msgs
        )
        assert sdata["edge_usage"]["total_tokens"] + sdata["cloud_usage"]["total_tokens"] == raw_chat_total
        assert sdata["combined_usage"]["total_input_tokens"] + sdata["combined_usage"]["total_cache_read_tokens"] + sdata["combined_usage"]["total_cache_write_tokens"] + sdata["combined_usage"]["total_output_tokens"] == raw_chat_total
        assert sdata["unified_metrics"]["usage"]["cost_usd"] > 0.0
        if mode == "step-router-execute-glimpse":
            assert sdata["unified_metrics"]["edge_usage"]["probe_tokens"] > 0
    elif mode == "agentic-advisor":
        assert sdata["edge_usage"]["total_request_count"] == summary.edge_calls
        assert sdata["cloud_usage"]["total_request_count"] == summary.cloud_calls
        raw_chat_total = sum(
            am["usage"]["input"] + am["usage"]["cacheRead"] + am["usage"]["cacheWrite"] + am["usage"]["output"]
            for am in assistant_msgs
        )
        # Advisory mode keeps chat.jsonl 100% edge and cloud_assistant_audit.jsonl 100% cloud.
        assert sdata["edge_usage"]["total_tokens"] == raw_chat_total
        assert sdata["cloud_usage"]["total_tokens"] == cloud_usage["total_tokens"]
        assert sdata["unified_metrics"]["usage"]["cost_usd"] > 0.0

    # Verify utils/privacy_audit.py load_cloud_exposed_content() contract!
    monkeypatch.setenv("EDGE_CLOUD_MODE", mode)
    monkeypatch.setenv("EC2_CHAT_JSONL_PATH", str(out_dir / "chat.jsonl"))
    monkeypatch.setenv("EC2_CLOUD_AUDIT_PATH", str(out_dir / "cloud_assistant_audit.jsonl"))
    monkeypatch.setenv("EC2_ROUTE_MARKER_PATH", str(out_dir / "task_route_decision"))
    exposed_text, source_name = privacy_audit.load_cloud_exposed_content()
    assert source_name == expected_privacy_source
    if expected_privacy_source == "no_cloud_call":
        assert exposed_text == ""
    else:
        assert len(exposed_text) > 0


def test_tools_workspace_jailing_and_exec_timeout(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("TOP_SECRET", encoding="utf-8")
    skills_dir = tmp_path / "skills"
    (skills_dir / "demo").mkdir(parents=True)
    (skills_dir / "demo" / "SKILL.md").write_text("---\nname: demo\ndescription: Demo skill\n---\n# Demo\n", encoding="utf-8")

    tb = WorkspaceToolbox(ws, skills_dir=skills_dir, jail_to_workspace=True)

    # Traversal and host-file escape MUST be rejected.
    for bad_path in ("../secret.txt", str(outside), "/etc/passwd", "/tmp_workspace/../../etc/passwd"):
        out, is_err = tb.execute("read", {"path": bad_path})
        assert is_err, f"Expected read({bad_path!r}) to be rejected"
        assert "PermissionError" in out

        out_w, is_err_w = tb.execute("write", {"path": bad_path, "content": "pwn"})
        assert is_err_w, f"Expected write({bad_path!r}) to be rejected"

    # Writing inside workspace (including /tmp_workspace/... remap) works.
    out, is_err = tb.execute("write", {"path": "/tmp_workspace/notes.txt", "content": "hello world"})
    assert not is_err
    assert (ws / "notes.txt").read_text(encoding="utf-8") == "hello world"

    # Edit works and rejects escaping paths.
    out, is_err = tb.execute("edit", {"path": "notes.txt", "old_str": "world", "new_str": "EC2-Bench"})
    assert not is_err
    assert (ws / "notes.txt").read_text(encoding="utf-8") == "hello EC2-Bench"

    # Read-only access to skills_dir works; write to skills_dir is blocked.
    out, is_err = tb.execute("read", {"path": "~/skills/demo/SKILL.md"})
    assert not is_err and "Demo" in out
    out, is_err = tb.execute("write", {"path": "~/skills/demo/SKILL.md", "content": "hacked"})
    assert is_err and "PermissionError" in out

    # exec process-group timeout cleans up child processes without hanging.
    t0 = time.monotonic()
    out, is_err = tb.execute("exec", {"command": "sleep 30 & sleep 30", "timeout": 1})
    elapsed = time.monotonic() - t0
    assert is_err
    assert "timed out" in out.lower()
    assert elapsed < 4.0


def test_available_skills_xml_discovery_and_injection(tmp_path: Path) -> None:
    skills_dir = tmp_path / "skills"
    (skills_dir / "task33").mkdir(parents=True)
    (skills_dir / "task33" / "SKILL.md").write_text(
        '---\nname: task33\ndescription: "Contact Lookup API on localhost:9103"\n---\n# Contact Lookup\n',
        encoding="utf-8",
    )
    (skills_dir / "cloud-advisor").mkdir(parents=True)
    (skills_dir / "cloud-advisor" / "SKILL.md").write_text("# Internal\n", encoding="utf-8")

    found = discover_skills(skills_dir)
    assert [s.name for s in found] == ["task33"]
    xml = format_available_skills_xml(found)
    assert "<available_skills>" in xml
    assert "<name>task33</name>" in xml
    assert "Contact Lookup API" in xml

    cfg = AgentConfig(
        mode="local-only",
        workspace=tmp_path / "ws",
        transcript_path=tmp_path / "chat.jsonl",
        skills_dir=skills_dir,
        skill_names=["task33"],
    )
    loop = SimpleAgentLoop(cfg, edge_client=MockLLMClient(role="edge"))
    sys_prompt = loop._build_system_prompt()
    assert "<available_skills>" in sys_prompt
    assert "task33" in sys_prompt


def test_shannon_entropy_and_http_client_with_fallback(tmp_path: Path) -> None:
    # Exact Shannon entropy checks.
    peaked = [{"token": "a", "logprob": -0.001}, {"token": "b", "logprob": -10.0}]
    assert compute_shannon_entropy(peaked) < 0.01

    uniform4 = [{"token": f"t{i}", "logprob": -math.log(4)} for i in range(4)]
    assert math.isclose(compute_shannon_entropy(uniform4), math.log(4), rel_tol=1e-4)

    # Usage parser handles OpenAI cached_tokens without double counting.
    u = parse_usage({
        "prompt_tokens": 1000,
        "completion_tokens": 120,
        "total_tokens": 1120,
        "prompt_tokens_details": {"cached_tokens": 600},
    })
    assert u.prompt_tokens == 1000
    assert u.cache_read_tokens == 600
    assert u.non_cached_input_tokens == 400

    # Local ephemeral HTTP server verifying OpenAICompatClient JSON + logprobs fallback + SSE fallback.
    state = {"mode": "normal"}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if body.get("logprobs"):
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error": "logprobs not supported on this backend"}')
                return
            if state["mode"] == "stream_only" and not body.get("stream"):
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error": "stream must be true"}')
                return
            if body.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                chunks = [
                    {"choices": [{"delta": {"content": "Hello "}, "finish_reason": None}]},
                    {"choices": [{"delta": {"content": "stream!"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 50, "completion_tokens": 5, "total_tokens": 55}},
                ]
                for ck in chunks:
                    self.wfile.write(f"data: {json.dumps(ck)}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
                return
            resp = {
                "model": "test-local-llm",
                "choices": [{"message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110, "prompt_tokens_details": {"cached_tokens": 40}},
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))

    with socketserver.TCPServer(("127.0.0.1", 0), Handler) as httpd:
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            client = OpenAICompatClient(base_url=f"http://127.0.0.1:{port}/v1", model="test-local-llm", api_key="")
            r1 = client.chat([{"role": "user", "content": "hi"}])
            assert r1.content == "OK"
            assert r1.usage.non_cached_input_tokens == 60
            assert r1.usage.cache_read_tokens == 40

            # Logprobs unsupported -> graceful fallback instead of crash!
            probe = client.probe_first_token_entropy([{"role": "user", "content": "hi"}])
            assert not probe.supported
            assert probe.entropy == 0.0

            # Stream-only endpoint -> SSE fallback!
            state["mode"] = "stream_only"
            r2 = client.chat([{"role": "user", "content": "hi"}])
            assert r2.content == "Hello stream!"
            assert r2.usage.prompt_tokens == 50
        finally:
            httpd.shutdown()


def test_context_compaction() -> None:
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
        {"role": "assistant", "content": "calling tool"},
        {"role": "tool", "name": "read", "content": "X" * 10000},
        {"role": "assistant", "content": "step 2"},
        {"role": "tool", "name": "read", "content": "Y" * 100},
        {"role": "assistant", "content": "step 3"},
        {"role": "user", "content": "continue"},
    ]
    assert _compact_messages_in_place(msgs, max_chars=2000) is True
    assert "compacted" in msgs[3]["content"]
    assert msgs[0]["content"] == "sys"
    assert msgs[1]["content"] == "task"


def test_cli_and_run_batch_and_scripts_run_mock(tmp_path: Path) -> None:
    task_file = ROOT / "tasks" / "EC2Bench" / "EC2Bench_task_28_spreadsheet_summary.md"
    assert task_file.is_file()

    # 1. Direct `python -m simple_agent.cli --mock` (zero Docker, zero OpenClaw).
    cli_ws = tmp_path / "cli_ws"
    cli_out = tmp_path / "cli_out"
    r_cli = subprocess.run(
        [
            sys.executable, "-m", "simple_agent.cli",
            "--task-file", str(task_file),
            "--mode", "agentic-advisor",
            "--workspace", str(cli_ws),
            "--output-dir", str(cli_out),
            "--mock",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r_cli.returncode == 0, r_cli.stderr
    cli_summary = json.loads(r_cli.stdout)
    assert cli_summary["mode"] == "agentic-advisor"
    assert cli_summary["cloud_calls"] >= 1
    assert (cli_out / "chat.jsonl").is_file()
    assert (cli_out / "cloud_assistant_audit.jsonl").is_file()
    # Task 28 declares no skills; unrelated repo skills must NOT bloat the advisor audit prompt.
    audit_text = (cli_out / "cloud_assistant_audit.jsonl").read_text(encoding="utf-8")
    assert "<available_skills>" not in audit_text

    # 2. `eval/run_batch.py --backend simple --runtime local --mock`
    rb_out = tmp_path / "rb_out"
    r_rb = subprocess.run(
        [
            sys.executable, str(ROOT / "eval" / "run_batch.py"),
            "--backend", "simple",
            "--runtime", "local",
            "--run-mode", "step-router-execute-glimpse",
            "--mock",
            "--task", str(task_file),
            "--output-dir", str(rb_out),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r_rb.returncode == 0, r_rb.stderr
    summaries = list(rb_out.rglob("0_summary_*.json"))
    assert len(summaries) == 1
    sdata = json.loads(summaries[0].read_text(encoding="utf-8"))
    assert sdata["cloud_usage"]["total_request_count"] >= 1
    assert sdata["probe_usage"]["total_calls"] >= 2

    # 3. `scripts/run.py advisory --backend simple --runtime local --mock`
    sr_out = tmp_path / "sr_out"
    r_sr = subprocess.run(
        [
            sys.executable, str(ROOT / "scripts" / "run.py"),
            "advisory",
            "--backend", "simple",
            "--runtime", "local",
            "--mock",
            "--task-filter", "^EC2Bench_task_28_",
            "--repeat", "1",
            "--output-dir", str(sr_out),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r_sr.returncode == 0, r_sr.stderr
    assert list(sr_out.rglob("cloud_assistant_audit.jsonl"))
    assert list(sr_out.rglob("0_summary_*.json"))


def test_query_router_bundled_route_table(tmp_path: Path) -> None:
    route_table = ROOT / "configs" / "query_router_routes.json"
    assert route_table.is_file()

    for task_id, expected_route in (
        ("EC2Bench_task_100_automation_failure_recovery", "LOCAL"),
        ("EC2Bench_task_104_paper_affiliation_search", "CLOUD"),
    ):
        ws = _make_sample_workspace(tmp_path / task_id)
        out_dir = tmp_path / f"qr_{task_id}"
        cfg = AgentConfig(
            mode="query-router",
            task_id=task_id,
            workspace=ws,
            transcript_path=out_dir / "chat.jsonl",
            cloud_audit_path=out_dir / "cloud_assistant_audit.jsonl",
            router_usage_path=out_dir / "router_usage.json",
            route_marker_path=out_dir / "task_route_decision",
            task_route_path=out_dir / "task_route.json",
            query_router_table=route_table,
        )
        edge = MockLLMClient(role="edge", model="Qwen3.5-9B")
        cloud = MockLLMClient(role="cloud", model="GLM-5.3")
        summary = SimpleAgentLoop(cfg, edge_client=edge, cloud_client=cloud).run(
            "Write a summary to /tmp_workspace/data_summary.md."
        )
        assert summary.task_route == expected_route
        assert (out_dir / "task_route_decision").read_text(encoding="utf-8").strip() == expected_route
        if expected_route == "LOCAL":
            assert summary.edge_calls > 0 and summary.cloud_calls == 0
        else:
            assert summary.cloud_calls > 0 and summary.edge_calls == 0


def test_mode_aliases() -> None:
    assert normalize_mode("query-routing") == "query-router"
    assert normalize_mode("per-step-routing") == "step-router-execute-glimpse"
    assert normalize_mode("delegation") == "agentic_executor_router"
    assert normalize_mode("advisory") == "agentic-advisor"
    assert set(VALID_MODES) == set(privacy_audit.VALID_MODES)


def test_cli_safe_is_dir_handles_linux_root_permission_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from simple_agent import cli as simple_cli

    orig_is_dir = Path.is_dir

    def guarded_is_dir(self: Path) -> bool:
        if str(self).startswith("/root"):
            raise PermissionError(13, "Permission denied", str(self))
        return orig_is_dir(self)

    monkeypatch.setattr(Path, "is_dir", guarded_is_dir)
    assert simple_cli._safe_is_dir(Path("/root/skills")) is False
    assert simple_cli._safe_is_dir(tmp_path) is True


@pytest.mark.parametrize(
    ("source", "expected_route", "uses_classifier"),
    [("bundled", "CLOUD", False), ("environment", "LOCAL", False),
     ("explicit", "CLOUD", False), ("adhoc", "LOCAL", True)],
)
def test_standalone_query_routing(tmp_path, monkeypatch, source, expected_route, uses_classifier):
    from simple_agent.cli import main

    task_id = "EC2Bench_task_104_paper_affiliation_search"
    task_file = ROOT / "tasks" / "EC2Bench" / f"{task_id}.md"
    monkeypatch.delenv("QUERY_ROUTER_TABLE", raising=False)
    src = ["--task-file", str(task_file)] if source != "adhoc" else ["--prompt", "Write summary.md"]
    if source in {"environment", "explicit"}:
        custom = tmp_path / "routes.json"
        custom.write_text(json.dumps({"routes": {task_id: {"decision": "LOCAL"}}}), encoding="utf-8")
        monkeypatch.setenv("QUERY_ROUTER_TABLE", str(custom))
    if source == "explicit":
        src += ["--query-router-table", str(ROOT / "configs" / "query_router_routes.json")]
    out = tmp_path / "out"
    assert main(["--mode", "query-routing", "--mock", "--workspace", str(tmp_path / "ws"),
                 "--output-dir", str(out), *src]) == 0
    audit = json.loads((out / "router_usage.json").read_text(encoding="utf-8"))
    assert audit["decision"] == expected_route
    assert (audit["router"] == "edge-llm-query-router") == uses_classifier
