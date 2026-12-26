"""Standalone CLI for the OpenClaw-free EC2-Bench simple agent loop."""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

from utils.query_router import DEFAULT_ROUTE_TABLE

from simple_agent.llm import MockLLMClient, OpenAICompatClient
from simple_agent.loop import AgentConfig, MODE_ALIASES, SimpleAgentLoop, normalize_mode

logger = logging.getLogger(__name__)


def _parse_task_markdown_stdlib(task_file: Path) -> dict[str, Any]:
    """Parse an EC2-Bench task.md using only stdlib (or PyYAML when installed)."""
    content = task_file.read_text(encoding="utf-8")
    fm_match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)", content, re.DOTALL)
    if not fm_match:
        raise ValueError(f"YAML frontmatter not found: {task_file}")
    fm_raw, body = fm_match.group(1), fm_match.group(2)

    metadata: dict[str, Any] = {}
    try:
        import yaml  # type: ignore

        loaded = yaml.safe_load(fm_raw)
        if isinstance(loaded, dict):
            metadata = loaded
    except ImportError:
        for line in fm_raw.splitlines():
            m = re.match(r"^([A-Za-z0-9_]+):\s*(.+?)\s*$", line)
            if m:
                metadata[m.group(1)] = m.group(2).strip().strip('"').strip("'")

    sections: dict[str, str] = {}
    current: str | None = None
    buf: list[str] = []
    in_code = False
    for line in body.splitlines():
        if line.startswith("```"):
            in_code = not in_code
        hdr = re.match(r"^##\s+(.+)$", line)
        if hdr and not in_code:
            if current is not None:
                sections[current] = "\n".join(buf).strip()
            current = hdr.group(1).strip()
            buf = []
        else:
            buf.append(line)
    if current is not None:
        sections[current] = "\n".join(buf).strip()

    def strip_fence(raw: str) -> str:
        s = re.sub(r"^```[^\n]*\n?", "", raw.strip())
        return re.sub(r"\n?```$", "", s).strip()

    skills_raw = strip_fence(sections.get("Skills", ""))
    skill_list = [s.strip() for s in skills_raw.splitlines() if s.strip()]
    return {
        "task_id": str(metadata.get("id") or task_file.stem),
        "prompt": sections.get("Prompt", "").strip(),
        "timeout_seconds": int(metadata.get("timeout_seconds") or 360),
        "skills": skill_list,
    }


def _safe_is_dir(path: Path) -> bool:
    """Return True if ``path`` is an accessible directory; ignore PermissionError on e.g. /root."""
    try:
        return path.is_dir()
    except OSError:
        return False


def _strip_provider_prefix(model_ref: str) -> str:
    """Turn ``edge/Qwen/Qwen3.5-9B`` -> ``Qwen/Qwen3.5-9B`` when prefixed with edge/ or cloud/."""
    for prefix in ("edge/", "cloud/"):
        if model_ref.startswith(prefix):
            return model_ref[len(prefix) :]
    return model_ref


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m simple_agent.cli",
        description="Run an EC2-Bench task with the OpenClaw-free lightweight Python agent loop.",
    )
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--task-file", type=Path, help="Path to an EC2-Bench task markdown file")
    src.add_argument("--prompt", type=str, help="Direct task prompt string")

    p.add_argument("--task-id", default=None, help="Override task identifier")
    p.add_argument(
        "--mode",
        default="local-only",
        choices=sorted(MODE_ALIASES.keys()),
        help="Collaboration mode or strategy alias (default: local-only)",
    )
    p.add_argument("--workspace", type=Path, default=None, help="Workspace directory path")
    p.add_argument("--skills-dir", type=Path, default=None, help="Directory containing <skill>/SKILL.md folders")
    p.add_argument("--skills", default=None, help="Comma-separated list of skill folder names to expose")
    p.add_argument("--output-dir", type=Path, default=None, help="Directory for chat.jsonl and audit outputs")

    p.add_argument("--transcript-path", type=Path, default=None)
    p.add_argument("--cloud-audit-path", type=Path, default=None)
    p.add_argument("--router-usage-path", type=Path, default=None)
    p.add_argument("--route-marker-path", type=Path, default=None)
    p.add_argument("--task-route-path", type=Path, default=None)

    p.add_argument("--edge-base-url", default=os.environ.get("EDGE_BASE_URL", ""))
    p.add_argument("--edge-api-key", default=os.environ.get("EDGE_API_KEY", ""))
    p.add_argument("--edge-model", default=os.environ.get("EDGE_MODEL", ""))
    p.add_argument("--cloud-base-url", default=os.environ.get("CLOUD_BASE_URL", ""))
    p.add_argument("--cloud-api-key", default=os.environ.get("CLOUD_API_KEY", ""))
    p.add_argument("--cloud-model", default=os.environ.get("CLOUD_MODEL", ""))

    p.add_argument(
        "--query-router-table", type=Path, default=os.environ.get("QUERY_ROUTER_TABLE") or DEFAULT_ROUTE_TABLE,
        help="Offline task route table (defaults to QUERY_ROUTER_TABLE, then the bundled policy).",
    )
    p.add_argument("--entropy-threshold", type=float, default=None)
    p.add_argument("--glimpse-top-k", type=int, default=None)
    p.add_argument("--max-steps", type=int, default=40)
    p.add_argument("--timeout-seconds", type=float, default=None)
    p.add_argument("--max-context-chars", type=int, default=240_000)

    p.add_argument("--mock", action="store_true", help="Use deterministic zero-cost MockLLMClient (no API calls)")
    p.add_argument("--mock-route", choices=["LOCAL", "CLOUD"], default="LOCAL", help="Mock query-router fallback decision")
    p.add_argument("--no-jail-workspace", action="store_true", help="Allow paths outside workspace (use inside containers)")
    p.add_argument("--verbose", action="store_true", help="Enable INFO logging")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    mode = normalize_mode(args.mode)
    task_id = args.task_id or "adhoc_task"
    skill_names: list[str] | None = None
    timeout_seconds = args.timeout_seconds

    if args.task_file:
        parsed = _parse_task_markdown_stdlib(args.task_file)
        prompt = parsed["prompt"]
        task_id = args.task_id or parsed["task_id"]
        if timeout_seconds is None:
            timeout_seconds = float(parsed["timeout_seconds"])
        if args.skills is None:
            skill_names = list(parsed["skills"])
    else:
        prompt = args.prompt
        if timeout_seconds is None:
            timeout_seconds = 360.0
        if args.skills is None and args.skills_dir is None:
            skill_names = []

    if args.skills is not None:
        skill_names = [s.strip() for s in args.skills.split(",") if s.strip()]

    workspace = args.workspace
    if workspace is None:
        workspace = Path("/tmp_workspace") if _safe_is_dir(Path("/tmp_workspace")) else Path.cwd() / "simple_workspace"

    skills_dir = args.skills_dir
    if skills_dir is None:
        repo_skills = Path(__file__).resolve().parents[1] / "skills"
        if _safe_is_dir(Path("/root/skills")):
            skills_dir = Path("/root/skills")
        elif _safe_is_dir(repo_skills):
            skills_dir = repo_skills

    out_dir = args.output_dir
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        transcript_path = args.transcript_path or (out_dir / "chat.jsonl")
        cloud_audit_path = args.cloud_audit_path or (out_dir / "cloud_assistant_audit.jsonl")
        router_usage_path = args.router_usage_path or (out_dir / "router_usage.json")
        route_marker_path = args.route_marker_path or (out_dir / "task_route_decision")
        task_route_path = args.task_route_path or (out_dir / "task_route.json")
    else:
        transcript_path = args.transcript_path or Path("/root/.openclaw/agents/main/sessions/chat.jsonl")
        cloud_audit_path = args.cloud_audit_path or Path("/tmp/cloud_assistant_audit.jsonl")
        router_usage_path = args.router_usage_path or Path("/tmp/router_usage.json")
        route_marker_path = args.route_marker_path or Path("/tmp/task_route_decision")
        task_route_path = args.task_route_path

    needs_edge = mode != "cloud-only"
    needs_cloud = mode != "local-only"

    edge_client = None
    cloud_client = None
    if args.mock:
        if needs_edge:
            edge_client = MockLLMClient(
                role="edge",
                model=_strip_provider_prefix(args.edge_model) or "mock-edge",
                mock_route=args.mock_route,
            )
        if needs_cloud:
            cloud_client = MockLLMClient(
                role="cloud",
                model=_strip_provider_prefix(args.cloud_model) or "mock-cloud",
                mock_route=args.mock_route,
            )
    else:
        if needs_edge:
            if not args.edge_base_url or not args.edge_model:
                parser.error(f"Mode {mode!r} requires --edge-base-url / EDGE_BASE_URL and --edge-model / EDGE_MODEL (or --mock)")
            edge_client = OpenAICompatClient(
                base_url=args.edge_base_url,
                model=_strip_provider_prefix(args.edge_model),
                api_key=args.edge_api_key or "EMPTY",
            )
        if needs_cloud:
            if not args.cloud_base_url or not args.cloud_model:
                parser.error(f"Mode {mode!r} requires --cloud-base-url / CLOUD_BASE_URL and --cloud-model / CLOUD_MODEL (or --mock)")
            cloud_client = OpenAICompatClient(
                base_url=args.cloud_base_url,
                model=_strip_provider_prefix(args.cloud_model),
                api_key=args.cloud_api_key or "EMPTY",
            )

    cfg = AgentConfig(
        mode=mode,
        task_id=task_id,
        workspace=workspace,
        transcript_path=transcript_path,
        cloud_audit_path=cloud_audit_path,
        router_usage_path=router_usage_path,
        route_marker_path=route_marker_path,
        task_route_path=task_route_path,
        skills_dir=skills_dir,
        skill_names=skill_names,
        jail_to_workspace=not args.no_jail_workspace,
        max_steps=args.max_steps,
        timeout_seconds=timeout_seconds,
        max_context_chars=args.max_context_chars,
        entropy_threshold=args.entropy_threshold,
        glimpse_top_k=args.glimpse_top_k,
        query_router_table=args.query_router_table,
    )
    loop = SimpleAgentLoop(cfg, edge_client=edge_client, cloud_client=cloud_client)
    summary = loop.run(prompt)
    print(json.dumps(summary.__dict__, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
