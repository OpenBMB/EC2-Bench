"""In-process OpenClaw-free ReAct loop implementing all 6 EC2-Bench modes."""
from __future__ import annotations

import copy
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from simple_agent.llm import LLMResponse, ToolCall, UsageStats
from simple_agent.tools import (
    SkillInfo,
    WorkspaceToolbox,
    discover_skills,
    format_available_skills_xml,
)
from simple_agent.transcript import (
    CloudAuditWriter,
    RouterUsageWriter,
    TranscriptWriter,
)

logger = logging.getLogger(__name__)

VALID_MODES = (
    "local-only",
    "cloud-only",
    "query-router",
    "step-router-execute-glimpse",
    "agentic_executor_router",
    "agentic-advisor",
)

MODE_ALIASES = {
    "local-only": "local-only",
    "edge-only": "local-only",
    "cloud-only": "cloud-only",
    "query-router": "query-router",
    "query-routing": "query-router",
    "step-router-execute-glimpse": "step-router-execute-glimpse",
    "per-step-routing": "step-router-execute-glimpse",
    "agentic_executor_router": "agentic_executor_router",
    "delegation": "agentic_executor_router",
    "agentic-advisor": "agentic-advisor",
    "advisory": "agentic-advisor",
}

ESCALATE_ACK = (
    "Escalation acknowledged. The next single step will be handled by the stronger "
    "cloud model, which sees your full conversation and tools. After that step you "
    "will regain control — review its result and continue."
)

ADVISOR_SYSTEM = (
    "You are the advisor for a smaller executor agent. The executor runs inside a "
    "sandboxed Linux workspace (bash, Python3) and uses these tools: read / write / "
    "edit (files), list_dir, exec (bash), web_search, web_fetch. You see its full "
    "transcript: task prompt, every tool call, every result.\n\n"
    "Produce guidance only — a plan, a correction, or a stop signal. The executor "
    "will continue from your advice; you do NOT execute anything.\n\n"
    "**Respond in under 500 words. Use enumerated steps, not explanations.** If the "
    "executor is on track or done, say so in one line. If it should change course, "
    "give the corrected next steps. If it is stuck, diagnose the root cause and give "
    "ONE alternative.\n\n"
    "Be specific: exact tools, paths, and commands taken from the transcript. "
    "**Do NOT invent paths or commands.** If a pre-installed skill at "
    "`~/skills/<name>/SKILL.md` fits, instruct the executor to read that SKILL.md "
    "and follow it — you have not read those files yourself."
)

ADVISOR_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "advisor",
        "description": (
            "Ask a stronger reviewer model for guidance. Call it before substantive work "
            "(writing, editing, or committing to an interpretation), when stuck, when "
            "considering a change of approach, and before declaring the task done — at "
            "least twice per task. Takes NO parameters — your full conversation history "
            "is automatically forwarded."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
}

ESCALATE_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "escalate",
        "description": (
            "Ask a stronger model to perform your next single step. Call it before "
            "substantive work (writing, editing, or committing to an interpretation), "
            "when stuck, when considering a change of approach, and before declaring "
            "the task done — at least twice per task. Takes NO parameters — your full "
            "conversation history is automatically forwarded."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
}

_DEFAULT_PROMPTS: dict[str, dict[str, str]] = {
    "agentic-advisor": {
        "prompt": (
            "You have access to an `advisor` tool backed by a stronger reviewer model. "
            "It takes NO parameters — when you call advisor(), your entire conversation "
            "history is automatically forwarded. Call advisor before substantive work, "
            "when stuck, and before declaring the task complete."
        )
    },
    "agentic_executor_router": {
        "prompt": (
            "You have access to an `escalate` tool backed by a stronger executor model. "
            "It takes NO parameters — when you call escalate(), your entire conversation "
            "history is automatically forwarded and the stronger model executes your next "
            "single step before returning control to you."
        ),
        "cloud_role_prompt": (
            "You are the stronger cloud model behind an `escalate` tool. Perform the next "
            "single step using the same tools as the edge agent. Produce the actual action "
            "— a tool call, or the final answer if done. Escalation is not available to you."
        ),
    },
}

_DEFAULT_THRESHOLDS: dict[str, Any] = {
    "glimpse_top_k": 20,
    "entropy_thresholds": {
        "Qwen3.5-2B": 1.9040,
        "Qwen3.5-9B": 2.0043,
        "Qwen3.5-27B": 1.4550,
    },
}


def normalize_mode(mode: str) -> str:
    key = (mode or "local-only").strip().lower()
    if key in MODE_ALIASES:
        return MODE_ALIASES[key]
    raise ValueError(f"Unsupported collaboration mode {mode!r}; expected one of {VALID_MODES}")


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _load_prompts_config(prompts_path: Path | None = None) -> dict[str, dict[str, str]]:
    candidate = prompts_path or (_repo_root() / "configs" / "prompts.json")
    if candidate.is_file():
        try:
            loaded = json.loads(candidate.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                return loaded
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load prompts.json (%s); using built-in defaults", exc)
    return copy.deepcopy(_DEFAULT_PROMPTS)


def _load_thresholds_config(thresholds_path: Path | None = None) -> dict[str, Any]:
    candidate = thresholds_path or (_repo_root() / "configs" / "per_step_thresholds.json")
    if candidate.is_file():
        try:
            loaded = json.loads(candidate.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                return loaded
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load per_step_thresholds.json (%s); using built-in defaults", exc)
    return copy.deepcopy(_DEFAULT_THRESHOLDS)


def resolve_entropy_threshold(
    edge_model: str = "",
    explicit_threshold: float | None = None,
    thresholds_path: Path | None = None,
) -> tuple[float, int]:
    """Return ``(entropy_threshold, glimpse_top_k)`` for per-step routing."""
    cfg = _load_thresholds_config(thresholds_path)
    top_k = int(os.environ.get("GLIMPSE_TOP_K") or cfg.get("glimpse_top_k", 20))

    if explicit_threshold is not None:
        return float(explicit_threshold), top_k

    env_thresh = (os.environ.get("GLIMPSE_ENTROPY_THRESHOLD") or "").strip()
    if env_thresh:
        return float(env_thresh), top_k

    short = (edge_model or "").rsplit("/", 1)[-1]
    table = cfg.get("entropy_thresholds") or {}
    if short in table:
        return float(table[short]), top_k

    # Safe calibrated fallback matching Qwen3.5-9B.
    return 2.0043, top_k


@dataclass
class AgentConfig:
    """Configuration for a single SimpleAgentLoop run."""

    mode: str = "local-only"
    task_id: str = "task"
    workspace: Path = field(default_factory=lambda: Path("/tmp_workspace"))
    transcript_path: Path = field(
        default_factory=lambda: Path("/root/.openclaw/agents/main/sessions/chat.jsonl")
    )
    cloud_audit_path: Path = field(default_factory=lambda: Path("/tmp/cloud_assistant_audit.jsonl"))
    router_usage_path: Path = field(default_factory=lambda: Path("/tmp/router_usage.json"))
    route_marker_path: Path = field(default_factory=lambda: Path("/tmp/task_route_decision"))
    task_route_path: Path | None = None
    skills_dir: Path | None = None
    skill_names: list[str] | None = None
    skill_location_prefix: str | None = None
    jail_to_workspace: bool = True
    max_steps: int = 40
    timeout_seconds: float = 360.0
    max_context_chars: int = 240_000
    entropy_threshold: float | None = None
    glimpse_top_k: int | None = None
    query_router_table: Path | None = None
    prompts_path: Path | None = None
    thresholds_path: Path | None = None


@dataclass
class RunSummary:
    """Structured outcome returned by ``SimpleAgentLoop.run``."""

    mode: str
    steps: int
    edge_calls: int
    cloud_calls: int
    probe_calls: int
    final_text: str
    task_route: str | None = None
    stopped_reason: str = "completed"
    elapsed_seconds: float = 0.0
    transcript_path: str = ""
    cloud_audit_path: str | None = None
    router_usage_path: str | None = None


def _estimate_messages_chars(messages: list[dict[str, Any]]) -> int:
    total = 0
    for m in messages:
        content = m.get("content")
        if isinstance(content, str):
            total += len(content)
        elif content is not None:
            total += len(json.dumps(content, ensure_ascii=False, default=str))
        if m.get("tool_calls"):
            total += len(json.dumps(m["tool_calls"], ensure_ascii=False, default=str))
    return total


def _compact_messages_in_place(messages: list[dict[str, Any]], max_chars: int) -> bool:
    """Truncate oldest large tool results when context approaches ``max_chars``."""
    if max_chars <= 0 or _estimate_messages_chars(messages) <= max_chars:
        return False
    compacted = False
    # Preserve system prompt (0), initial user prompt (1), and the latest 4 messages.
    end_idx = max(2, len(messages) - 4)
    for idx in range(2, end_idx):
        msg = messages[idx]
        if msg.get("role") != "tool":
            continue
        text = str(msg.get("content") or "")
        if len(text) <= 1200:
            continue
        msg["content"] = (
            text[:500]
            + f"\n... [compacted {len(text) - 900} chars from earlier tool output] ...\n"
            + text[-400:]
        )
        compacted = True
        if _estimate_messages_chars(messages) <= max_chars:
            break
    return compacted


def _strip_signal_prompt(messages: list[dict[str, Any]], signal_prompt: str) -> list[dict[str, Any]]:
    """Strip the edge escalation instructions before forwarding messages to cloud."""
    if not signal_prompt:
        return copy.deepcopy(messages)
    cleaned_prompt = signal_prompt.strip()
    out: list[dict[str, Any]] = []
    stripped = False
    for m in messages:
        mc = copy.deepcopy(m)
        if not stripped and mc.get("role") == "user" and isinstance(mc.get("content"), str):
            if cleaned_prompt in mc["content"]:
                mc["content"] = mc["content"].replace(cleaned_prompt, "").replace("\n\n\n", "\n\n").strip()
                stripped = True
        out.append(mc)
    return out


def _assistant_message_for_api(resp: LLMResponse) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": resp.content or None}
    if resp.tool_calls:
        msg["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.name,
                    "arguments": tc.raw_arguments or json.dumps(tc.arguments, ensure_ascii=False),
                },
            }
            for tc in resp.tool_calls
        ]
    elif msg["content"] is None:
        msg["content"] = ""
    return msg


class SimpleAgentLoop:
    """Minimal, inspectable ReAct/tool-calling agent loop for all 6 EC2-Bench modes."""

    def __init__(
        self,
        config: AgentConfig,
        *,
        edge_client: Any = None,
        cloud_client: Any = None,
        toolbox: WorkspaceToolbox | None = None,
    ) -> None:
        self.config = config
        self.mode = normalize_mode(config.mode)
        self.edge_client = edge_client
        self.cloud_client = cloud_client
        self.prompts = _load_prompts_config(config.prompts_path)

        if self.mode == "local-only" and self.edge_client is None:
            raise ValueError("local-only mode requires edge_client")
        if self.mode == "cloud-only" and self.cloud_client is None:
            raise ValueError("cloud-only mode requires cloud_client")
        if self.mode in (
            "query-router",
            "step-router-execute-glimpse",
            "agentic_executor_router",
            "agentic-advisor",
        ):
            if self.edge_client is None or self.cloud_client is None:
                raise ValueError(f"{self.mode} mode requires both edge_client and cloud_client")

        self.toolbox = toolbox or WorkspaceToolbox(
            config.workspace,
            skills_dir=config.skills_dir,
            jail_to_workspace=config.jail_to_workspace,
        )
        self.skills: list[SkillInfo] = discover_skills(
            config.skills_dir,
            skill_names=config.skill_names,
            location_prefix=config.skill_location_prefix,
        )

    def _build_system_prompt(self) -> str:
        base = (
            "You are an expert in a restricted, non-interactive workspace environment. "
            f"Solve the task efficiently before the timeout ({int(self.config.timeout_seconds)}s). "
            "Run all processes in the foreground without user input or background services. "
            "Provide a complete, functional solution in a single pass with no placeholders."
        )
        if self.skills:
            skills_xml = format_available_skills_xml(self.skills)
            base += (
                "\n\nThe following task-specific skills are available. Read the relevant "
                "`SKILL.md` file with the `read` tool before calling local APIs or workflows:\n\n"
                + skills_xml
            )
        return base

    def _build_user_prompt(self, task_prompt: str) -> str:
        ec_entry = self.prompts.get(self.mode) or {}
        ec_prompt = (ec_entry.get("prompt") or "").strip()
        if ec_prompt:
            return f"{ec_prompt}\n\n{task_prompt.strip()}"
        return task_prompt.strip()

    def _decide_query_route(
        self,
        task_prompt: str,
        router_writer: RouterUsageWriter,
    ) -> tuple[str, str, dict[str, Any]]:
        """Decide LOCAL vs CLOUD for ``query-router`` (route table first, LLM fallback)."""
        table_path = self.config.query_router_table
        if table_path is not None and Path(table_path).is_file():
            try:
                from utils.query_router import decide as qr_decide, load_route_table as qr_load

                table = qr_load(table_path)
                decision, reason, info = qr_decide(self.config.task_id, table)
                router_writer.write_query_route(
                    decision=decision,
                    reason=reason,
                    info=info,
                    route_marker_path=self.config.route_marker_path,
                    task_route_path=self.config.task_route_path,
                    router_name=str(table.get("router") or "routellm-mf-query-level"),
                    edge_model=getattr(self.edge_client, "model", ""),
                    cloud_model=getattr(self.cloud_client, "model", ""),
                )
                return decision, reason, info
            except KeyError:
                logger.info(
                    "[%s] Task not in query-router table %s; falling back to edge LLM classifier",
                    self.config.task_id,
                    table_path,
                )

        # Standalone LLM query-router fallback when no table covers this task.
        clf_messages = [
            {
                "role": "system",
                "content": (
                    "QUERY_ROUTER_CLASSIFIER: Decide whether this workspace task can be solved "
                    "reliably by the small local edge model (LOCAL) or requires routing to the "
                    "stronger cloud model (CLOUD). Reply with exactly one word: LOCAL or CLOUD."
                ),
            },
            {"role": "user", "content": task_prompt[:4000]},
        ]
        resp: LLMResponse = self.edge_client.chat(clf_messages, max_tokens=16, temperature=0.0)
        text = (resp.content or "").strip().upper()
        decision = "CLOUD" if "CLOUD" in text and "LOCAL" not in text[:10] else "LOCAL"
        reason = f"edge_llm_classifier:{text[:40]!r}"
        info = {"score": None, "threshold": None}
        router_writer.write_query_route(
            decision=decision,
            reason=reason,
            info=info,
            route_marker_path=self.config.route_marker_path,
            task_route_path=self.config.task_route_path,
            router_name="edge-llm-query-router",
            edge_model=getattr(self.edge_client, "model", ""),
            cloud_model=getattr(self.cloud_client, "model", ""),
            judge_usage=resp.usage,
        )
        return decision, reason, info

    def _invoke_cloud_audited(
        self,
        cloud_audit: CloudAuditWriter,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        decision: str = "cloud",
        query: str = "",
    ) -> LLMResponse:
        """Call ``cloud_client`` with paired request/result entries in cloud audit log."""
        request_id = uuid.uuid4().hex
        cloud_model = getattr(self.cloud_client, "model", "cloud")
        cloud_audit.write_request(
            request_id=request_id,
            model=cloud_model,
            messages=messages,
            query=query,
        )
        try:
            resp: LLMResponse = self.cloud_client.chat(messages, tools=tools)
        except Exception as exc:
            cloud_audit.write_result_error(
                request_id=request_id,
                error_type=type(exc).__name__,
                model=cloud_model,
            )
            raise

        audit_tcs = [
            {"name": tc.name, "arguments": tc.raw_arguments or json.dumps(tc.arguments, ensure_ascii=False)}
            for tc in resp.tool_calls
        ]
        cloud_audit.write_result_ok(
            request_id=request_id,
            model=resp.model or cloud_model,
            usage=resp.usage,
            latency_ms=resp.latency_ms,
            output=resp.content,
            output_tool_calls=audit_tcs,
            decision=decision,
            query=query,
        )
        return resp

    def _run_advisor_call(
        self,
        transcript: TranscriptWriter,
        cloud_audit: CloudAuditWriter,
        executor_prompt: str,
    ) -> str:
        """Execute an ``advisor()`` cloud consultation (NOT written as assistant turn in chat.jsonl)."""
        skills_xml = format_available_skills_xml(self.skills)
        if skills_xml:
            skills_section = (
                "\n\n## Task-scoped skills (mirroring executor's <available_skills>)\n"
                "The advisor has NOT read any SKILL.md content. When suggesting one, instruct "
                "the executor to `read` the SKILL.md first.\n\n"
                + skills_xml
            )
        else:
            skills_section = (
                "\n\n## Skills the executor has access to\n"
                "_No task-specific skills installed for this run._"
            )

        advisor_system = (
            "## Executor's actual task prompt (verbatim)\n\n"
            f"```\n{executor_prompt.strip()}\n```\n\n---\n\n"
            "## Your role (advisor)\n"
            + ADVISOR_SYSTEM
            + skills_section
        )
        transcript_text = transcript.render_for_advisor()
        advisor_user = (
            "Below, between <executor_transcript> tags, is the executor agent's full "
            "conversation log so far — the user's task, every step the agent thought and did, "
            "every tool call it issued, and every tool result it received.\n\n"
            "You are an EXTERNAL ADVISOR — not part of this conversation, not its continuation. "
            "**Do NOT write the deliverable yourself**; do NOT continue the agent's last message. "
            "Your job is to give the executor a short plan / correction / stop-signal so it can "
            "finish the task itself.\n\n"
            "<executor_transcript>\n"
            + (transcript_text or "(empty — no chat history yet)")
            + "\n</executor_transcript>"
        )
        api_messages = [
            {"role": "system", "content": advisor_system},
            {"role": "user", "content": advisor_user},
        ]
        try:
            resp = self._invoke_cloud_audited(
                cloud_audit,
                api_messages,
                tools=None,
                decision="advisor",
            )
            plan = (resp.content or "").strip()
            return plan or "[Advisor Error] Cloud model returned empty advice. Continue without advisor guidance."
        except Exception as exc:
            logger.warning("[%s] Advisor call failed: %s", self.config.task_id, exc)
            return f"[Advisor Error] {type(exc).__name__}: {exc}. Continue without advisor guidance."

    def run(self, task_prompt: str) -> RunSummary:
        """Execute the full task trajectory and emit all EC2-Bench artifacts."""
        t_start = time.monotonic()
        deadline = t_start + float(self.config.timeout_seconds)

        transcript = TranscriptWriter(self.config.transcript_path, truncate=True)
        uses_audit = self.mode in (
            "step-router-execute-glimpse",
            "agentic_executor_router",
            "agentic-advisor",
        )
        cloud_audit = CloudAuditWriter(self.config.cloud_audit_path, truncate=True) if uses_audit else None
        router_writer = RouterUsageWriter(self.config.router_usage_path)

        task_route: str | None = None
        active_client = self.edge_client if self.mode != "cloud-only" else self.cloud_client

        if self.mode == "query-router":
            decision, reason, _info = self._decide_query_route(task_prompt, router_writer)
            task_route = decision
            active_client = self.cloud_client if decision == "CLOUD" else self.edge_client
            logger.info("[%s] query-router decided %s (%s)", self.config.task_id, decision, reason)

        entropy_threshold, glimpse_top_k = resolve_entropy_threshold(
            edge_model=getattr(self.edge_client, "model", ""),
            explicit_threshold=self.config.entropy_threshold,
            thresholds_path=self.config.thresholds_path,
        )
        if self.config.glimpse_top_k is not None:
            glimpse_top_k = int(self.config.glimpse_top_k)

        system_prompt = self._build_system_prompt()
        user_prompt = self._build_user_prompt(task_prompt)

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        transcript.write_user(user_prompt)

        extra_edge_tools: list[dict[str, Any]] = []
        if self.mode == "agentic-advisor":
            extra_edge_tools = [ADVISOR_TOOL_SCHEMA]
        elif self.mode == "agentic_executor_router":
            extra_edge_tools = [ESCALATE_TOOL_SCHEMA]

        base_tools = self.toolbox.tool_schemas()
        edge_tools = self.toolbox.tool_schemas(extra_tools=extra_edge_tools)

        signal_prompt = (self.prompts.get("agentic_executor_router") or {}).get("prompt", "")
        cloud_role_prompt = (self.prompts.get("agentic_executor_router") or {}).get("cloud_role_prompt", "")

        escalate_next_step = False
        edge_calls = 0
        cloud_calls = 0
        probe_calls = 0
        final_text = ""
        stopped_reason = "completed"
        steps = 0

        for step in range(1, max(1, int(self.config.max_steps)) + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                stopped_reason = "timeout"
                break

            steps = step
            _compact_messages_in_place(messages, self.config.max_context_chars)

            use_cloud_step = False
            step_tools = edge_tools if self.mode in ("agentic-advisor", "agentic_executor_router") else base_tools

            if self.mode == "cloud-only":
                resp = self.cloud_client.chat(messages, tools=base_tools)
                cloud_calls += 1
            elif self.mode == "local-only":
                resp = self.edge_client.chat(messages, tools=base_tools)
                edge_calls += 1
            elif self.mode == "query-router":
                resp = active_client.chat(messages, tools=base_tools)
                if task_route == "CLOUD":
                    cloud_calls += 1
                else:
                    edge_calls += 1
            elif self.mode == "step-router-execute-glimpse":
                probe = self.edge_client.probe_first_token_entropy(
                    messages, tools=base_tools, top_k=glimpse_top_k
                )
                probe_calls += 1
                router_writer.record_probe(probe.usage)
                use_cloud_step = bool(probe.supported and probe.entropy > entropy_threshold)
                if use_cloud_step:
                    assert cloud_audit is not None
                    resp = self._invoke_cloud_audited(
                        cloud_audit, messages, tools=base_tools, decision="cloud"
                    )
                    cloud_calls += 1
                else:
                    resp = self.edge_client.chat(messages, tools=base_tools)
                    edge_calls += 1
            elif self.mode == "agentic_executor_router":
                if escalate_next_step:
                    escalate_next_step = False
                    use_cloud_step = True
                    cloud_msgs = _strip_signal_prompt(messages, signal_prompt)
                    if cloud_role_prompt:
                        cloud_msgs.append({"role": "system", "content": cloud_role_prompt})
                    assert cloud_audit is not None
                    resp = self._invoke_cloud_audited(
                        cloud_audit, cloud_msgs, tools=base_tools, decision="cloud"
                    )
                    cloud_calls += 1
                else:
                    resp = self.edge_client.chat(messages, tools=edge_tools)
                    edge_calls += 1
            elif self.mode == "agentic-advisor":
                resp = self.edge_client.chat(messages, tools=edge_tools)
                edge_calls += 1
            else:
                raise RuntimeError(f"Unhandled mode: {self.mode}")

            # Record assistant turn in chat.jsonl (NOTE: advisor cloud consultations
            # are NOT recorded here — only inside _run_advisor_call -> cloud_audit!).
            transcript.write_assistant(
                text=resp.content,
                thinking=resp.reasoning,
                tool_calls=resp.tool_calls,
                usage=resp.usage,
                stop_reason=resp.finish_reason,
                model=resp.model,
            )
            messages.append(_assistant_message_for_api(resp))

            if not resp.tool_calls:
                final_text = resp.content
                stopped_reason = "completed"
                break

            # Execute each tool call and append toolResult records.
            for tc in resp.tool_calls:
                rem_tool = max(1.0, deadline - time.monotonic())
                if self.mode == "agentic-advisor" and tc.name == "advisor":
                    assert cloud_audit is not None
                    tool_out = self._run_advisor_call(transcript, cloud_audit, user_prompt)
                    is_err = tool_out.startswith("[Advisor Error]")
                    cloud_calls += 1
                elif self.mode == "agentic_executor_router" and tc.name == "escalate" and not use_cloud_step:
                    assert cloud_audit is not None
                    cloud_audit.write_signal_emitted("escalate")
                    escalate_next_step = True
                    tool_out = ESCALATE_ACK
                    is_err = False
                else:
                    tool_out, is_err = self.toolbox.execute(
                        tc.name, tc.arguments, remaining_seconds=rem_tool
                    )

                transcript.write_tool_result(
                    tool_call_id=tc.id,
                    tool_name=tc.name,
                    content=tool_out,
                    is_error=is_err,
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "name": tc.name,
                        "content": tool_out,
                    }
                )
        else:
            stopped_reason = "max_steps"

        elapsed = round(time.monotonic() - t_start, 3)
        return RunSummary(
            mode=self.mode,
            steps=steps,
            edge_calls=edge_calls,
            cloud_calls=cloud_calls,
            probe_calls=probe_calls,
            final_text=final_text,
            task_route=task_route,
            stopped_reason=stopped_reason,
            elapsed_seconds=elapsed,
            transcript_path=str(self.config.transcript_path),
            cloud_audit_path=str(self.config.cloud_audit_path) if uses_audit else None,
            router_usage_path=str(self.config.router_usage_path)
            if self.mode in ("query-router", "step-router-execute-glimpse")
            else None,
        )
