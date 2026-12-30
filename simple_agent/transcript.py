"""Evaluation-contract transcript, cloud audit, and router usage writers."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from simple_agent.llm import ToolCall, UsageStats


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class TranscriptWriter:
    """Write OpenClaw-compatible ``chat.jsonl`` transcripts.

    Matches the exact schema expected by ``utils/grading.py`` (``extract_usage_from_jsonl``),
    ``utils/privacy_audit.py`` (``_load_chat_jsonl_full``), and inline task ``grade()``
    functions across EC2-Bench.

    Critical invariant: ``usage.input`` stores **non-cached** input tokens
    (``max(prompt_tokens - cacheRead - cacheWrite, 0)``) so cached tokens are
    never double-counted by ``grading.py``.
    """

    def __init__(self, path: Path | str, *, truncate: bool = True) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if truncate:
            self.path.write_text("", encoding="utf-8")

    def _append(self, message: dict[str, Any]) -> None:
        record = {
            "type": "message",
            "timestamp": _iso_now(),
            "message": message,
        }
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def write_user(self, text: str) -> None:
        self._append({"role": "user", "content": [{"type": "text", "text": text}]})

    def write_assistant(
        self,
        *,
        text: str = "",
        thinking: str = "",
        tool_calls: list[ToolCall] | None = None,
        usage: UsageStats | None = None,
        stop_reason: str = "stop",
        model: str = "",
        error_message: str | None = None,
    ) -> None:
        content: list[dict[str, Any]] = []
        if thinking:
            content.append({"type": "thinking", "thinking": thinking})
        if text:
            content.append({"type": "text", "text": text})
        for tc in tool_calls or []:
            content.append(
                {
                    "type": "toolCall",
                    "id": tc.id,
                    "name": tc.name,
                    "arguments": tc.arguments,
                }
            )
        if not content:
            content.append({"type": "text", "text": ""})

        u = usage or UsageStats(usage_recorded=False)
        usage_block = {
            "input": u.non_cached_input_tokens,
            "output": u.completion_tokens,
            "cacheRead": u.cache_read_tokens,
            "cacheWrite": u.cache_write_tokens,
            "totalTokens": u.total_tokens,
            "cost": {"total": 0.0},
        }
        msg: dict[str, Any] = {
            "role": "assistant",
            "content": content,
            "stopReason": "error" if error_message else ("toolUse" if tool_calls else stop_reason),
            "usage": usage_block,
        }
        if not u.usage_recorded:
            msg["usage_recorded"] = False
        if model:
            msg["model"] = model
        if error_message:
            msg["errorMessage"] = error_message
        self._append(msg)

    def write_tool_result(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        content: str,
        is_error: bool = False,
    ) -> None:
        self._append(
            {
                "role": "toolResult",
                "toolCallId": tool_call_id,
                "toolName": tool_name,
                "isError": bool(is_error),
                "content": [{"type": "text", "text": content}],
            }
        )

    def render_for_advisor(self) -> str:
        """Render ``chat.jsonl`` in the exact segment format used by Cloud Advisor."""
        if not self.path.is_file():
            return ""
        rendered: list[str] = []
        for raw_line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not raw_line.strip():
                continue
            try:
                entry = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            if entry.get("type") != "message":
                continue
            msg = entry.get("message") or {}
            role = msg.get("role")
            content = msg.get("content")
            if role == "user":
                text = _extract_text(content)
                if text:
                    rendered.append(f"[USER]\n{text.strip()}")
            elif role == "assistant":
                thinking_parts: list[str] = []
                text_parts: list[str] = []
                tc_lines: list[str] = []
                if isinstance(content, str):
                    text_parts.append(content)
                elif isinstance(content, list):
                    for block in content:
                        if not isinstance(block, dict):
                            continue
                        btype = block.get("type")
                        if btype == "thinking" and block.get("thinking"):
                            thinking_parts.append(str(block["thinking"]).strip())
                        elif btype == "text" and block.get("text"):
                            text_parts.append(str(block["text"]).strip())
                        elif btype == "toolCall" and block.get("name"):
                            args_str = json.dumps(block.get("arguments") or {}, ensure_ascii=False)
                            tc_lines.append(f"{block['name']}({args_str})")
                if thinking_parts:
                    rendered.append("[ASSISTANT thinking]\n" + "\n".join(thinking_parts))
                if text_parts:
                    rendered.append("[ASSISTANT]\n" + "\n".join(text_parts))
                if tc_lines:
                    rendered.append("[ASSISTANT tool_call]\n" + "\n".join(tc_lines))
            elif role == "toolResult":
                text = _extract_text(content) or "(empty)"
                tname = msg.get("toolName") or "tool"
                err_tag = " ERROR" if msg.get("isError") else ""
                rendered.append(f"[TOOL_RESULT {tname}{err_tag}]\n{text}")
        return "\n\n".join(rendered)


def _extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(item.get("text", ""))
            for item in content
            if isinstance(item, dict) and item.get("text")
        )
    return ""


class CloudAuditWriter:
    """Write paired request/result events to ``cloud_assistant_audit.jsonl``.

    Matches ``utils/privacy_audit.py:read_cloud_audit_records`` and
    ``utils/grading.py:extract_cloud_usage``.
    """

    def __init__(self, path: Path | str, *, truncate: bool = True) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if truncate and self.path.exists():
            self.path.unlink()

    def _append(self, record: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            fh.flush()

    def write_request(
        self,
        *,
        request_id: str,
        model: str,
        messages: list[dict[str, Any]],
        query: str = "",
    ) -> None:
        record: dict[str, Any] = {
            "event": "request",
            "request_id": request_id,
            "timestamp": _iso_now(),
            "model": model,
            "input": messages,
        }
        if query:
            record["query"] = query
        self._append(record)

    def write_result_ok(
        self,
        *,
        request_id: str,
        model: str,
        usage: UsageStats,
        latency_ms: int,
        output: str,
        output_tool_calls: list[dict[str, Any]] | None = None,
        decision: str = "cloud",
        query: str = "",
    ) -> None:
        record: dict[str, Any] = {
            "event": "result",
            "request_id": request_id,
            "status": "ok",
            "usage_recorded": bool(usage.usage_recorded),
            "timestamp": _iso_now(),
            "model": model,
            "decision": decision,
            "prompt_tokens": usage.prompt_tokens,
            "completion_tokens": usage.completion_tokens,
            "total_tokens": usage.total_tokens,
            "cache_read_tokens": usage.cache_read_tokens,
            "cache_write_tokens": usage.cache_write_tokens,
            "latency_ms": int(latency_ms),
            "output": output,
            "output_tool_calls": list(output_tool_calls or []),
        }
        if query:
            record["query"] = query[:200]
        self._append(record)

    def write_result_error(
        self,
        *,
        request_id: str,
        error_type: str,
        model: str = "",
    ) -> None:
        record: dict[str, Any] = {
            "event": "result",
            "request_id": request_id,
            "status": "error",
            "usage_recorded": False,
            "timestamp": _iso_now(),
            "error_type": error_type,
        }
        if model:
            record["model"] = model
        self._append(record)

    def write_signal_emitted(self, tool: str = "escalate") -> None:
        self._append({"timestamp": _iso_now(), "tool": tool, "event": "signal_emitted"})


class RouterUsageWriter:
    """Write ``router_usage.json`` and query-router decision markers."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.judge_calls = 0
        self.judge_input_tokens = 0
        self.judge_output_tokens = 0

    def record_probe(self, usage: UsageStats) -> None:
        self.judge_calls += 1
        self.judge_input_tokens += usage.prompt_tokens
        self.judge_output_tokens += usage.completion_tokens
        self.flush()

    def to_dict(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        block = {
            "calls": self.judge_calls,
            "input_tokens": self.judge_input_tokens,
            "output_tokens": self.judge_output_tokens,
            "total_tokens": self.judge_input_tokens + self.judge_output_tokens,
        }
        out: dict[str, Any] = {"judge": dict(block), "total": dict(block)}
        if extra:
            out.update(extra)
        return out

    def flush(self, extra: dict[str, Any] | None = None) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.to_dict(extra), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def write_query_route(
        self,
        *,
        decision: str,
        reason: str,
        info: dict[str, Any] | None,
        route_marker_path: Path | str,
        task_route_path: Path | str | None = None,
        router_name: str = "simple-query-router",
        edge_model: str = "",
        cloud_model: str = "",
        judge_usage: UsageStats | None = None,
    ) -> None:
        decision = decision.strip().upper()
        if decision not in ("LOCAL", "CLOUD"):
            raise ValueError(f"Invalid query-router decision: {decision!r}")

        marker = Path(route_marker_path)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(f"{decision}\n", encoding="utf-8")

        if judge_usage is not None and (judge_usage.prompt_tokens > 0 or judge_usage.completion_tokens > 0):
            self.record_probe(judge_usage)

        info = dict(info or {})
        self.flush(
            extra={
                "router": router_name,
                "decision": decision,
                "reason": reason,
                "score": info.get("score"),
                "threshold": info.get("threshold"),
            }
        )

        if task_route_path is not None:
            tr_path = Path(task_route_path)
            tr_path.parent.mkdir(parents=True, exist_ok=True)
            tr_path.write_text(
                json.dumps(
                    {
                        "decision": decision,
                        "reason": reason,
                        "router": router_name,
                        "router_kind": "query-router",
                        "task_score": info.get("score"),
                        "table_threshold": info.get("threshold"),
                        "edge_model": edge_model,
                        "cloud_model": cloud_model,
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
