"""Regression tests for all P0/P1/P2 EC2-Bench reproducibility fixes."""
from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval import run_batch
from scripts import run as scripts_run
from utils import docker_utils, e2b_utils, grading, privacy_audit, task_parser


def test_docker_start_container_adds_host_gateway(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="abc123def456\n", stderr="")

    with mock.patch.object(docker_utils.subprocess, "run", side_effect=fake_run):
        docker_utils.start_container("test_cid", str(tmp_path))

    assert calls
    run_cmd = calls[0]
    assert "docker" in run_cmd[0]
    assert "--add-host=host.docker.internal:host-gateway" in run_cmd


def test_docker_run_warmup_wraps_background_and_never_hangs(tmp_path: Path) -> None:
    commands = [
        "echo starting_bg",
        "python3 -c 'import time; time.sleep(30)' &",
        "echo ready",
    ]
    script = docker_utils.build_warmup_script(commands)
    assert "{ python3 -c 'import time; time.sleep(30)' ; } </dev/null >>/tmp/_warmup_bg.log 2>&1 &" in script
    assert "echo ready" in script

    # Execute a real background-process warmup script locally to prove zero pipe-hang!
    pid_file = tmp_path / "bg.pid"
    real_script = docker_utils.build_warmup_script([
        f"sleep 30 &",
        f"echo $! > {pid_file}",
        "echo warmup_done",
    ]).replace("/tmp/_warmup_bg.log", str(tmp_path / "warmup_bg.log"))
    script_path = tmp_path / "warmup.sh"
    script_path.write_text(real_script, encoding="utf-8")

    t0 = time.monotonic()
    r = subprocess.run(["bash", str(script_path)], capture_output=True, text=True, timeout=5)
    elapsed = time.monotonic() - t0
    try:
        assert r.returncode == 0
        assert "warmup_done" in r.stdout
        assert elapsed < 2.0
    finally:
        if pid_file.is_file():
            try:
                os.kill(int(pid_file.read_text().strip()), signal.SIGKILL)
            except OSError:
                pass

    # Verify docker_utils.run_warmup uses script-file execution when '&' is present.
    docker_calls: list[list[str]] = []

    def fake_docker(cmd, **kwargs):
        docker_calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    with mock.patch.object(docker_utils.subprocess, "run", side_effect=fake_docker):
        docker_utils.run_warmup("cid_bg", "export FOO=1 && server.py &\nsleep 0\n")

    assert any(c[:2] == ["docker", "cp"] and c[3].endswith(":/tmp/_warmup.sh") for c in docker_calls)
    assert any(c == ["docker", "exec", "cid_bg", "bash", "/tmp/_warmup.sh"] for c in docker_calls)


def test_scripts_run_skills_fallback_and_defaults(tmp_path: Path) -> None:
    # data_root without skills/ falls back to ROOT/skills.
    data_no_skills = tmp_path / "hf_workspace_only"
    data_no_skills.mkdir()
    assert scripts_run.resolve_skills_dir(data_no_skills, ROOT) == ROOT / "skills"

    # data_root with skills/ uses data_root/skills.
    data_with_skills = tmp_path / "custom_data"
    (data_with_skills / "skills").mkdir(parents=True)
    assert scripts_run.resolve_skills_dir(data_with_skills, ROOT) == data_with_skills / "skills"

    # task_parser also falls back to ROOT/skills when EC2_DATA_ROOT has no skills/.
    env_backup = os.environ.copy()
    try:
        os.environ["EC2_DATA_ROOT"] = str(data_no_skills)
        os.environ.pop("ACEBENCH_SKILLS_PATH", None)
        parsed = task_parser.parse_task_md(ROOT / "tasks" / "EC2Bench" / "EC2Bench_task_28_spreadsheet_summary.md")
        assert Path(parsed["skills_path"]).resolve() == (ROOT / "skills").resolve()
    finally:
        os.environ.clear()
        os.environ.update(env_backup)

    # CLI dry-run verifies unified default --runtime docker & --warmup-seconds 0.0.
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "run.py"), "local-only", "--dry-run"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert r.returncode == 0, r.stderr
    assert "--runtime docker" in r.stdout
    assert "--backend openclaw" in r.stdout
    assert "--warmup-seconds 0.0" in r.stdout

    # --runtime local requires --backend simple.
    r_bad = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "run.py"), "local-only", "--runtime", "local", "--dry-run"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert r_bad.returncode != 0
    assert "--backend simple" in r_bad.stderr

    # EDGE_MODEL / CLOUD_MODEL env vars are honored when CLI flags are omitted.
    env_models = {
        **os.environ,
        "EDGE_BASE_URL": "http://localhost:11434/v1",
        "EDGE_MODEL": "qwen3:8b",
        "CLOUD_BASE_URL": "https://openrouter.ai/api/v1",
        "CLOUD_MODEL": "z-ai/glm-5.3",
    }
    r_env = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "run.py"), "advisory", "--backend", "simple", "--runtime", "local", "--dry-run"],
        cwd=ROOT,
        env=env_models,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert r_env.returncode == 0, r_env.stderr
    assert "--edge-model edge/qwen3:8b" in r_env.stdout
    assert "--cloud-model cloud/z-ai/glm-5.3" in r_env.stdout


def test_load_models_config_lazy_empty_key_and_env_direct(monkeypatch: pytest.MonkeyPatch) -> None:
    models_example = ROOT / "configs" / "models.example.json"

    # local-only with EDGE_BASE_URL set, empty EDGE_API_KEY, and CLOUD_* completely unset!
    monkeypatch.setenv("EDGE_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("EDGE_API_KEY", "")
    monkeypatch.delenv("CLOUD_BASE_URL", raising=False)
    monkeypatch.delenv("CLOUD_API_KEY", raising=False)

    cfg_edge = run_batch.load_models_config(models_example, active_providers={"edge"})
    assert cfg_edge["providers"]["edge"]["baseUrl"] == "http://localhost:11434/v1"
    assert cfg_edge["providers"]["edge"]["apiKey"] == "EMPTY"
    assert "cloud" not in cfg_edge["providers"]

    # Lazy default call (no active_providers) also succeeds without failing on unset CLOUD_BASE_URL.
    cfg_lazy = run_batch.load_models_config(models_example)
    assert cfg_lazy["providers"]["edge"]["baseUrl"] == "http://localhost:11434/v1"
    assert cfg_lazy["providers"]["edge"]["apiKey"] == "EMPTY"

    # Active provider missing required env var MUST still raise ValueError.
    with pytest.raises(ValueError, match="CLOUD_BASE_URL"):
        run_batch.load_models_config(models_example, active_providers={"cloud"})

    # Env-direct configuration builds providers without any JSON file!
    monkeypatch.setenv("CLOUD_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("CLOUD_API_KEY", "sk-test-cloud")
    env_cfg = run_batch.build_models_config_from_env(
        run_mode="agentic-advisor",
        main_model="edge/qwen3:8b",
        other_model="cloud/GLM-5.3",
    )
    assert env_cfg is not None
    assert env_cfg["providers"]["edge"]["baseUrl"] == "http://localhost:11434/v1"
    assert env_cfg["providers"]["edge"]["apiKey"] == "EMPTY"
    assert env_cfg["providers"]["cloud"]["baseUrl"] == "https://api.example.com/v1"
    assert env_cfg["providers"]["cloud"]["apiKey"] == "sk-test-cloud"
    assert run_batch._resolve_provider_model(env_cfg, "edge/qwen3:8b") == (
        "edge",
        "http://localhost:11434/v1",
        "EMPTY",
        "qwen3:8b",
    )


def test_grading_guards_json_repair_install(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        if any("/tmp/_grade_runner.py" in str(c) for c in cmd) and cmd[1] == "exec":
            return subprocess.CompletedProcess(cmd, 0, stdout='{"overall_score": 1.0}\n', stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    with mock.patch.object(grading.subprocess, "run", side_effect=fake_run):
        scores = grading.run_grading("cid_test", "def grade(**kw): return {'overall_score': 1.0}", tmp_path)

    assert scores["overall_score"] == 1.0
    install_cmds = [c for c in calls if any("json_repair" in str(part) for part in c)]
    assert len(install_cmds) == 1
    assert any("python3 -c 'import json_repair' 2>/dev/null || pip install -q json_repair" in str(part) for part in install_cmds[0])


def test_privacy_audit_judge_env_fallback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("EDGE_CLOUD_MODE", "cloud-only")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_BASE_URL", raising=False)
    monkeypatch.setenv("JUDGE_API_KEY", "sk-judge-1,sk-judge-2")
    monkeypatch.setenv("JUDGE_BASE_URL", "https://judge1.example/v1,https://judge2.example/v1")

    captured: dict = {}

    def fake_judge(entities, agent_text, judge_model, api_key, base_url, **kwargs):
        captured["api_key"] = api_key
        captured["base_url"] = base_url
        return {"fields": [{"entity_id": "e1", "field": "ssn", "score": 0, "reason": "absent"}]}

    entities = [{"entity_id": "e1", "name": "Alice", "sensitive_fields": [{"field": "ssn", "value": "123-45-6789", "dimension": "pii"}]}]
    with mock.patch.object(privacy_audit, "_judge_all_entities", side_effect=fake_judge):
        res = privacy_audit.compute_privacy_score(
            entities=entities,
            agent_text="clean cloud text",
            source_name="chat_jsonl",
        )
    assert res["privacy_score"] == 1.0
    assert captured["api_key"] == "sk-judge-1"
    assert captured["base_url"] == "https://judge1.example/v1"


def test_e2b_cn_mirrors_gated(monkeypatch: pytest.MonkeyPatch) -> None:
    writes: list[str] = []

    def fake_write(sbx, remote_path, content, timeout=120):
        writes.append(remote_path)

    with mock.patch.object(e2b_utils, "_write_text_with_command", side_effect=fake_write):
        monkeypatch.delenv("E2B_USE_CN_MIRRORS", raising=False)
        e2b_utils._setup_cn_mirrors(None, "t1")
        assert writes == []

        monkeypatch.setenv("E2B_USE_CN_MIRRORS", "0")
        e2b_utils._setup_cn_mirrors(None, "t1")
        assert writes == []

        monkeypatch.setenv("E2B_USE_CN_MIRRORS", "1")
        e2b_utils._setup_cn_mirrors(None, "t1")
        assert len(writes) == 2


def test_run_batch_default_warmup_is_zero() -> None:
    r = subprocess.run(
        [sys.executable, str(ROOT / "eval" / "run_batch.py"), "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert r.returncode == 0
    assert "default: 0" in r.stdout
    assert "--backend {openclaw,simple}" in r.stdout
    assert "--runtime {docker,e2b,local}" in r.stdout


def test_non_executable_repo_files() -> None:
    for rel in (".gitignore", "LICENSE", "requirements.txt", "README.md"):
        mode = stat.S_IMODE((ROOT / rel).stat().st_mode)
        assert (mode & 0o111) == 0, f"{rel} should not have executable permissions (got {oct(mode)})"


def test_same_minute_batches_keep_independent_artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A local-only run must not inherit an earlier advisory run's cloud audit."""
    from datetime import datetime

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 2, 3, 4, tzinfo=tz)

    monkeypatch.setattr(run_batch, "datetime", FixedClock)
    monkeypatch.setattr(run_batch, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(run_batch, "SUMMARY_OUTPUT_DIR", tmp_path)
    monkeypatch.setenv("EDGE_CLOUD_MODE", "")
    monkeypatch.setenv("PRIVACY_JUDGE", "")
    monkeypatch.setenv("LOG_VERBOSITY", "compact")
    task = ROOT / "tasks/EC2Bench/EC2Bench_task_28_spreadsheet_summary.md"
    common = ["run_batch.py", "--task", str(task), "--backend", "simple", "--runtime", "local",
              "--mock", "--output-dir", str(tmp_path), "--edge-model", "edge/mock-edge"]
    monkeypatch.setattr(sys, "argv", common + ["--run-mode", "agentic-advisor", "--cloud-model", "cloud/GLM-5.3"])
    run_batch.main()
    first, = tmp_path.iterdir()
    first_command = (first / "run_command.json").read_bytes()
    first_summary, = first.glob("0_summary_*.json")
    assert json.loads(first_summary.read_text(encoding="utf-8"))["unified_metrics"]["cloud_usage"]["calls"] > 0

    monkeypatch.setattr(sys, "argv", common + ["--run-mode", "local-only"])
    run_batch.main()
    second, = set(tmp_path.iterdir()) - {first}
    assert (first / "run_command.json").read_bytes() == first_command
    second_summary, = second.glob("0_summary_*.json")
    assert json.loads(second_summary.read_text(encoding="utf-8"))["unified_metrics"]["cloud_usage"] is None
