"""Pure-stdlib OpenAI-compatible LLM client and deterministic mock client."""
from __future__ import annotations

import json
import logging
import math
import re
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

RETRYABLE_HTTP_STATUS = {408, 429, 500, 502, 503, 504}


@dataclass
class ToolCall:
    """Normalized tool call returned by an LLM."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    raw_arguments: str = ""


@dataclass
class UsageStats:
    """Normalized token usage statistics from a single LLM invocation.

    ``prompt_tokens`` is always the FULL prompt token count (including cache
    reads and cache writes). ``non_cached_input_tokens`` subtracts cache reads
    and writes so OpenClaw-compatible ``chat.jsonl`` entries never double-count.
    """

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    usage_recorded: bool = True

    @property
    def non_cached_input_tokens(self) -> int:
        return max(self.prompt_tokens - self.cache_read_tokens - self.cache_write_tokens, 0)


@dataclass
class LLMResponse:
    """Normalized chat completion response."""

    content: str = ""
    reasoning: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = "stop"
    usage: UsageStats = field(default_factory=UsageStats)
    model: str = ""
    latency_ms: int = 0
    raw: dict[str, Any] | None = None


@dataclass
class ProbeResult:
    """First-token Shannon entropy probe result for per-step routing."""

    entropy: float
    top_token: str = ""
    usage: UsageStats = field(default_factory=lambda: UsageStats(usage_recorded=False))
    supported: bool = True
    top_logprobs: list[dict[str, Any]] = field(default_factory=list)
    reason: str = ""


def parse_usage(usage_dict: dict[str, Any] | None) -> UsageStats:
    """Parse OpenAI/vLLM/Ollama/OpenRouter usage dicts into UsageStats."""
    if not isinstance(usage_dict, dict) or not usage_dict:
        return UsageStats(usage_recorded=False)

    has_prompt = "prompt_tokens" in usage_dict and usage_dict["prompt_tokens"] is not None
    has_completion = "completion_tokens" in usage_dict and usage_dict["completion_tokens"] is not None
    prompt_tokens = int(usage_dict.get("prompt_tokens") or 0)
    completion_tokens = int(usage_dict.get("completion_tokens") or 0)
    total_tokens = int(usage_dict.get("total_tokens") or 0)

    ptd = usage_dict.get("prompt_tokens_details")
    if not isinstance(ptd, dict):
        ptd = {}

    cache_read = int(
        ptd.get("cached_tokens")
        or usage_dict.get("cache_read_input_tokens")
        or usage_dict.get("cache_read_tokens")
        or 0
    )
    cache_write = int(
        ptd.get("cache_creation_tokens")
        or usage_dict.get("cache_creation_input_tokens")
        or usage_dict.get("cache_write_tokens")
        or (
            int(usage_dict.get("claude_cache_creation_5_m_tokens") or 0)
            + int(usage_dict.get("claude_cache_creation_1_h_tokens") or 0)
        )
        or 0
    )

    if total_tokens <= 0 and (prompt_tokens > 0 or completion_tokens > 0):
        total_tokens = prompt_tokens + completion_tokens

    return UsageStats(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        usage_recorded=bool(has_prompt and has_completion),
    )


def compute_shannon_entropy(top_logprobs: list[dict[str, Any]]) -> float:
    """Compute exact Shannon entropy H = -sum(p_i * log(p_i + 1e-12)) from top_logprobs.

    Mirrors ``skills/cloud-router/privacy_proxy.py:_glimpse_first_token`` so
    per-step thresholds from ``configs/per_step_thresholds.json`` remain calibrated.
    """
    if not top_logprobs:
        return float("inf")
    logprob_vals: list[float] = []
    for item in top_logprobs:
        if not isinstance(item, dict):
            continue
        val = item.get("logprob")
        if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
            logprob_vals.append(float(val))
    if not logprob_vals:
        return float("inf")
    # Shift by max logprob for numerical stability before exponentiation.
    max_lp = max(logprob_vals)
    probs = [math.exp(x - max_lp) for x in logprob_vals]
    total = sum(probs)
    if total <= 0.0 or not math.isfinite(total):
        return float("inf")
    norm_probs = [p / total for p in probs]
    return -sum(p * math.log(p + 1e-12) for p in norm_probs)


def _parse_tool_arguments(raw_args: Any) -> tuple[dict[str, Any], str]:
    if isinstance(raw_args, dict):
        return dict(raw_args), json.dumps(raw_args, ensure_ascii=False)
    raw_str = "" if raw_args is None else str(raw_args)
    if not raw_str.strip():
        return {}, ""
    try:
        parsed = json.loads(raw_str)
        if isinstance(parsed, dict):
            return parsed, raw_str
        return {"_value": parsed}, raw_str
    except json.JSONDecodeError:
        return {"_raw": raw_str}, raw_str


def _parse_chat_completion_json(resp_json: dict[str, Any], default_model: str, latency_ms: int) -> LLMResponse:
    choices = resp_json.get("choices") or []
    choice0 = choices[0] if choices else {}
    msg = choice0.get("message") or {}
    content = msg.get("content")
    if isinstance(content, list):
        content = "\n".join(
            p.get("text", "") for p in content if isinstance(p, dict) and isinstance(p.get("text"), str)
        )
    content_str = content if isinstance(content, str) else ""
    reasoning_str = str(msg.get("reasoning_content") or msg.get("reasoning") or "")

    tool_calls: list[ToolCall] = []
    for idx, tc in enumerate(msg.get("tool_calls") or []):
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function") or {}
        name = str(fn.get("name") or tc.get("name") or "")
        if not name:
            continue
        args_dict, raw_args = _parse_tool_arguments(fn.get("arguments"))
        tc_id = str(tc.get("id") or f"call_{uuid.uuid4().hex[:12]}_{idx}")
        tool_calls.append(ToolCall(id=tc_id, name=name, arguments=args_dict, raw_arguments=raw_args))

    finish_reason = str(choice0.get("finish_reason") or ("tool_calls" if tool_calls else "stop"))
    usage = parse_usage(resp_json.get("usage"))
    model = str(resp_json.get("model") or default_model)
    return LLMResponse(
        content=content_str,
        reasoning=reasoning_str,
        tool_calls=tool_calls,
        finish_reason=finish_reason,
        usage=usage,
        model=model,
        latency_ms=latency_ms,
        raw=resp_json,
    )


def _retry_after_seconds(headers: Any) -> float:
    if not headers:
        return 0.0
    value = headers.get("Retry-After") or headers.get("retry-after")
    if not value:
        return 0.0
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 0.0


class OpenAICompatClient:
    """Zero-dependency OpenAI-compatible Chat Completions HTTP client.

    Works with Ollama, vLLM, SGLang, LM Studio, OpenAI, OpenRouter, DeepSeek,
    GLM, and Qwen endpoints using only Python's standard library.
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "EMPTY",
        *,
        timeout: float = 180.0,
        max_retries: int = 3,
        retry_backoffs: tuple[float, ...] = (1.5, 4.0, 10.0),
        extra_headers: dict[str, str] | None = None,
        max_tokens: int = 8192,
        temperature: float | None = None,
    ) -> None:
        if not base_url:
            raise ValueError("base_url must be non-empty")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key or "EMPTY"
        self.timeout = float(timeout)
        self.max_retries = max(0, int(max_retries))
        self.retry_backoffs = retry_backoffs
        self.extra_headers = dict(extra_headers or {})
        self.max_tokens = int(max_tokens)
        self.temperature = temperature

    def _endpoint_url(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return f"{self.base_url}/chat/completions"

    def _build_headers(self, *, accept: str = "application/json") -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": accept,
            "User-Agent": "ec2-bench-simple-agent/1.0",
        }
        headers.update(self.extra_headers)
        return headers

    def _post_json(self, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
        url = self._endpoint_url()
        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = self._build_headers()
        last_exc: Exception | None = None

        for attempt in range(self.max_retries + 1):
            t0 = time.monotonic()
            req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                latency_ms = round((time.monotonic() - t0) * 1000)
                return json.loads(raw), latency_ms
            except urllib.error.HTTPError as exc:
                err_body = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="replace")[:1000]
                except Exception:
                    pass
                last_exc = RuntimeError(f"HTTP {exc.code} from {url}: {err_body}")
                if exc.code in RETRYABLE_HTTP_STATUS and attempt < self.max_retries:
                    backoff = self.retry_backoffs[min(attempt, len(self.retry_backoffs) - 1)]
                    delay = max(backoff, _retry_after_seconds(exc.headers))
                    logger.warning(
                        "[llm] %s transient HTTP %s (attempt %d/%d), retrying in %.1fs",
                        self.model, exc.code, attempt + 1, self.max_retries + 1, delay,
                    )
                    time.sleep(delay)
                    continue
                raise last_exc from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    delay = self.retry_backoffs[min(attempt, len(self.retry_backoffs) - 1)]
                    logger.warning(
                        "[llm] %s network error (%s, attempt %d/%d), retrying in %.1fs",
                        self.model, type(exc).__name__, attempt + 1, self.max_retries + 1, delay,
                    )
                    time.sleep(delay)
                    continue
                raise
        raise last_exc or RuntimeError("LLM request failed")

    def _post_stream(self, payload: dict[str, Any]) -> LLMResponse:
        """Fallback for endpoints that require ``stream=True``."""
        url = self._endpoint_url()
        stream_payload = dict(payload)
        stream_payload["stream"] = True
        stream_payload.setdefault("stream_options", {"include_usage": True})
        body_bytes = json.dumps(stream_payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=body_bytes, headers=self._build_headers(accept="text/event-stream"), method="POST"
        )
        t0 = time.monotonic()
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tc_accum: dict[int, dict[str, str]] = {}
        finish_reason = "stop"
        usage_dict: dict[str, Any] = {}
        model_name = self.model

        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str or data_str == "[DONE]":
                    continue
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                if chunk.get("model"):
                    model_name = str(chunk["model"])
                if isinstance(chunk.get("usage"), dict):
                    usage_dict = chunk["usage"]
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                c0 = choices[0]
                if c0.get("finish_reason"):
                    finish_reason = str(c0["finish_reason"])
                delta = c0.get("delta") or {}
                if isinstance(delta.get("content"), str):
                    content_parts.append(delta["content"])
                r_txt = delta.get("reasoning_content") or delta.get("reasoning")
                if isinstance(r_txt, str):
                    reasoning_parts.append(r_txt)
                for tc in delta.get("tool_calls") or []:
                    if not isinstance(tc, dict):
                        continue
                    idx = int(tc.get("index", 0))
                    slot = tc_accum.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    if tc.get("id"):
                        slot["id"] = str(tc["id"])
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] += str(fn["name"])
                    if fn.get("arguments"):
                        slot["arguments"] += str(fn["arguments"])

        latency_ms = round((time.monotonic() - t0) * 1000)
        tool_calls: list[ToolCall] = []
        for idx in sorted(tc_accum):
            slot = tc_accum[idx]
            if not slot["name"]:
                continue
            args_dict, raw_args = _parse_tool_arguments(slot["arguments"])
            tc_id = slot["id"] or f"call_{uuid.uuid4().hex[:12]}_{idx}"
            tool_calls.append(ToolCall(id=tc_id, name=slot["name"], arguments=args_dict, raw_arguments=raw_args))

        return LLMResponse(
            content="".join(content_parts),
            reasoning="".join(reasoning_parts),
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            usage=parse_usage(usage_dict),
            model=model_name,
            latency_ms=latency_ms,
        )

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": int(max_tokens if max_tokens is not None else self.max_tokens),
            "stream": False,
        }
        temp = self.temperature if temperature is None else temperature
        if temp is not None:
            payload["temperature"] = temp
        if tools:
            payload["tools"] = tools
        if tool_choice is not None:
            payload["tool_choice"] = tool_choice

        try:
            resp_json, latency_ms = self._post_json(payload)
            return _parse_chat_completion_json(resp_json, self.model, latency_ms)
        except RuntimeError as exc:
            msg = str(exc).lower()
            if "http 400" in msg and "stream" in msg:
                logger.info("[llm] %s requires streaming; retrying with SSE fallback", self.model)
                return self._post_stream(payload)
            raise

    def probe_first_token_entropy(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        top_k: int = 20,
    ) -> ProbeResult:
        """Probe the edge endpoint for 1 token with top-k logprobs and compute H."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": 1,
            "temperature": 0.0,
            "stream": False,
            "logprobs": True,
            "top_logprobs": int(top_k),
        }
        if tools:
            payload["tools"] = tools
        if tool_choice is not None:
            payload["tool_choice"] = tool_choice

        try:
            resp_json, _ = self._post_json(payload)
        except RuntimeError as exc:
            msg = str(exc).lower()
            # Gracefully degrade when local endpoints (e.g. Ollama / proxy) do not support logprobs.
            if any(code in msg for code in ("http 400", "http 422", "logprobs", "top_logprobs")):
                logger.warning("[probe] Endpoint %s does not support logprobs (%s); falling back to local", self.model, msg[:160])
                return ProbeResult(
                    entropy=0.0,
                    top_token="",
                    usage=UsageStats(usage_recorded=False),
                    supported=False,
                    reason="logprobs_unsupported_fallback_local",
                )
            raise

        choice0 = (resp_json.get("choices") or [{}])[0]
        msg_obj = choice0.get("message") or {}
        usage = parse_usage(resp_json.get("usage"))
        lp = choice0.get("logprobs") or {}
        content_lp = lp.get("content") or lp.get("reasoning_content") or []

        top_token = ""
        if content_lp and isinstance(content_lp[0], dict):
            top_token = str(content_lp[0].get("token") or "")
        if not top_token:
            top_token = str(msg_obj.get("content") or msg_obj.get("reasoning") or "")

        if not content_lp or not isinstance(content_lp[0], dict):
            logger.warning("[probe] Endpoint %s returned empty logprobs; falling back to local", self.model)
            return ProbeResult(
                entropy=0.0,
                top_token=top_token,
                usage=usage,
                supported=False,
                reason="logprobs_missing_fallback_local",
            )

        top_lps = content_lp[0].get("top_logprobs") or []
        if not top_lps:
            logger.warning("[probe] Endpoint %s returned no top_logprobs; falling back to local", self.model)
            return ProbeResult(
                entropy=0.0,
                top_token=top_token,
                usage=usage,
                supported=False,
                reason="top_logprobs_missing_fallback_local",
            )

        entropy = compute_shannon_entropy(top_lps)
        if not math.isfinite(entropy):
            return ProbeResult(
                entropy=0.0,
                top_token=top_token,
                usage=usage,
                supported=False,
                top_logprobs=list(top_lps),
                reason="non_finite_entropy_fallback_local",
            )

        return ProbeResult(
            entropy=entropy,
            top_token=top_token,
            usage=usage,
            supported=True,
            top_logprobs=list(top_lps),
            reason=f"H={entropy:.4f}",
        )


def _extract_target_filename(messages: list[dict[str, Any]]) -> str:
    """Heuristically detect a requested output filename from the prompt."""
    for m in messages:
        if m.get("role") == "user" and isinstance(m.get("content"), str):
            text = m["content"]
            # Prefer paths explicitly mentioned after write/save/output verbs.
            write_match = re.search(
                r"(?:write|save|output|report)[^.\n]{0,60}?/tmp_workspace/([A-Za-z0-9_.\-/]+\.(?:md|txt|json|csv))",
                text,
                flags=re.IGNORECASE,
            )
            if write_match:
                return write_match.group(1)
            matches = re.findall(r"/tmp_workspace/([A-Za-z0-9_.\-/]+\.(?:md|txt|json|csv))", text)
            if matches:
                for candidate in reversed(matches):
                    if candidate.endswith((".md", ".txt")):
                        return candidate
                return matches[-1]
    return "mock_output.md"


class MockLLMClient:
    """Deterministic zero-cost offline LLM client for end-to-end verification.

    Exercises tool calls (`list_dir`, `read`, `write`), collaborative tools
    (`advisor`, `escalate`), first-token entropy probes (`top_logprobs`),
    and cached token accounting with zero API cost.
    """

    def __init__(
        self,
        *,
        role: str = "edge",
        model: str | None = None,
        scripted_responses: list[LLMResponse] | None = None,
        probe_entropies: list[float] | None = None,
        mock_route: str = "LOCAL",
    ) -> None:
        self.role = role
        self.model = model or (f"mock-{role}")
        self._scripted = list(scripted_responses) if scripted_responses is not None else None
        self._probe_entropies = list(probe_entropies) if probe_entropies is not None else None
        self.mock_route = mock_route.upper()
        self.chat_calls = 0
        self.probe_calls = 0

    def _tool_names(self, tools: list[dict[str, Any]] | None) -> set[str]:
        names: set[str] = set()
        for t in tools or []:
            if isinstance(t, dict):
                fn = t.get("function") or {}
                if fn.get("name"):
                    names.add(str(fn["name"]))
        return names

    def _called_tools(self, messages: list[dict[str, Any]]) -> list[str]:
        called: list[str] = []
        for m in messages:
            if m.get("role") == "assistant":
                for tc in m.get("tool_calls") or []:
                    fn = (tc or {}).get("function") or {}
                    if fn.get("name"):
                        called.append(str(fn["name"]))
        return called

    def _first_readable_file(self, messages: list[dict[str, Any]]) -> str | None:
        for m in reversed(messages):
            if m.get("role") == "tool" and m.get("name") == "list_dir":
                text = str(m.get("content") or "")
                for line in text.splitlines():
                    line = line.strip()
                    if line.startswith("[file] "):
                        fname = line[len("[file] "):].strip()
                        if fname.endswith((".csv", ".md", ".txt", ".json", ".py", ".yaml", ".yml")):
                            return fname
        return None

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        self.chat_calls += 1
        if self._scripted is not None and self._scripted:
            resp = self._scripted.pop(0)
            if not resp.model:
                resp.model = self.model
            return resp

        # Handle query-router classification prompts cleanly.
        sys_text = " ".join(str(m.get("content") or "") for m in messages if m.get("role") == "system")
        if "QUERY_ROUTER_CLASSIFIER" in sys_text:
            decision = "CLOUD" if self.mock_route == "CLOUD" else "LOCAL"
            return LLMResponse(
                content=decision,
                finish_reason="stop",
                usage=UsageStats(prompt_tokens=140, completion_tokens=4, total_tokens=144, cache_read_tokens=0),
                model=self.model,
                latency_ms=5,
            )

        # Handle cloud advisor prompt (no tools).
        if self.role == "cloud" and ("EXTERNAL ADVISOR" in str(messages[-1].get("content") or "") or "advisor" in sys_text.lower() and not tools):
            target = _extract_target_filename(messages)
            advice = (
                "1. Inspect any input files in the workspace.\n"
                f"2. Write the complete structured summary to `{target}` using the `write` tool.\n"
                "3. Confirm the file was written and provide a concise final response."
            )
            return LLMResponse(
                content=advice,
                reasoning="Reviewed executor transcript and prepared actionable plan.",
                finish_reason="stop",
                usage=UsageStats(
                    prompt_tokens=420,
                    completion_tokens=65,
                    total_tokens=485,
                    cache_read_tokens=120,
                    cache_write_tokens=0,
                ),
                model=self.model,
                latency_ms=25,
            )

        available = self._tool_names(tools)
        called = self._called_tools(messages)
        target_file = _extract_target_filename(messages)

        # Realistic token usage with cache reads on subsequent turns so accounting invariants are exercised.
        base_prompt = 260 + 60 * len(messages)
        cache_read = 100 if len(messages) >= 3 else 0
        usage = UsageStats(
            prompt_tokens=base_prompt,
            completion_tokens=48,
            total_tokens=base_prompt + 48,
            cache_read_tokens=cache_read,
            cache_write_tokens=0,
        )

        # Step 1: Orient workspace via list_dir.
        if "list_dir" in available and "list_dir" not in called:
            return LLMResponse(
                reasoning="Start by inspecting files in the workspace.",
                tool_calls=[ToolCall(id=f"mock_tc_{self.chat_calls}", name="list_dir", arguments={"path": "."})],
                finish_reason="tool_calls",
                usage=usage,
                model=self.model,
                latency_ms=12,
            )

        # Step 2 (collaborative modes): Exercise advisor() or escalate() once before writing.
        if self.role == "edge" and "advisor" in available and "advisor" not in called:
            return LLMResponse(
                reasoning="Consulting cloud advisor before writing deliverable.",
                tool_calls=[ToolCall(id=f"mock_tc_{self.chat_calls}", name="advisor", arguments={})],
                finish_reason="tool_calls",
                usage=usage,
                model=self.model,
                latency_ms=10,
            )

        if self.role == "edge" and "escalate" in available and "escalate" not in called:
            return LLMResponse(
                reasoning="Escalating substantive deliverable step to cloud executor.",
                tool_calls=[ToolCall(id=f"mock_tc_{self.chat_calls}", name="escalate", arguments={})],
                finish_reason="tool_calls",
                usage=usage,
                model=self.model,
                latency_ms=10,
            )

        # Step 3: Read a discovered file if present and not yet read.
        if "read" in available and "read" not in called:
            readable = self._first_readable_file(messages)
            if readable:
                return LLMResponse(
                    reasoning=f"Reading workspace file {readable}.",
                    tool_calls=[ToolCall(id=f"mock_tc_{self.chat_calls}", name="read", arguments={"path": readable})],
                    finish_reason="tool_calls",
                    usage=usage,
                    model=self.model,
                    latency_ms=12,
                )

        # Step 4: Write the deliverable once.
        if "write" in available and "write" not in called:
            body = (
                f"# Mock Deliverable ({self.model})\n\n"
                "Generated by EC2-Bench `simple_agent` in `--mock` verification mode.\n"
                f"Target artifact: `{target_file}`\n"
            )
            return LLMResponse(
                reasoning=f"Writing deliverable to {target_file}.",
                tool_calls=[
                    ToolCall(
                        id=f"mock_tc_{self.chat_calls}",
                        name="write",
                        arguments={"path": target_file, "content": body},
                    )
                ],
                finish_reason="tool_calls",
                usage=usage,
                model=self.model,
                latency_ms=18,
            )

        # Final step: Complete with text response.
        return LLMResponse(
            content=f"Completed task in mock mode using {self.model}. Output written to `{target_file}`.",
            reasoning="Deliverable has been written; summarizing completion.",
            finish_reason="stop",
            usage=usage,
            model=self.model,
            latency_ms=10,
        )

    def probe_first_token_entropy(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        top_k: int = 20,
    ) -> ProbeResult:
        self.probe_calls += 1
        probe_usage = UsageStats(
            prompt_tokens=180 + 25 * len(messages),
            completion_tokens=1,
            total_tokens=181 + 25 * len(messages),
            cache_read_tokens=0,
            cache_write_tokens=0,
        )
        if self._probe_entropies is not None and self._probe_entropies:
            h_val = float(self._probe_entropies.pop(0))
            return ProbeResult(
                entropy=h_val,
                top_token="mock",
                usage=probe_usage,
                supported=True,
                top_logprobs=[{"token": "mock", "logprob": -0.1}],
                reason=f"mock_H={h_val:.4f}",
            )

        # Default pattern: step 1 confident (LOCAL), step 2 uncertain (CLOUD), step 3+ confident (LOCAL).
        if self.probe_calls == 2:
            # Uniform across top_k tokens -> H = ln(top_k) (~2.9957 for k=20 > default thresholds).
            k = max(2, int(top_k))
            lp = -math.log(k)
            top_lps = [{"token": f"tok_{i}", "logprob": lp} for i in range(k)]
        else:
            # Peaked distribution -> H ~ 0.09 (<= thresholds -> LOCAL).
            top_lps = [
                {"token": "Let", "logprob": -0.02},
                {"token": "I", "logprob": -4.6},
                {"token": "First", "logprob": -5.2},
            ]
        entropy = compute_shannon_entropy(top_lps)
        return ProbeResult(
            entropy=entropy,
            top_token=top_lps[0]["token"],
            usage=probe_usage,
            supported=True,
            top_logprobs=top_lps,
            reason=f"H={entropy:.4f}",
        )
