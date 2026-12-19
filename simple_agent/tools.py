"""OpenClaw-compatible workspace tools, path jailing, and SKILL.md discovery."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

DEFAULT_MAX_OUTPUT_CHARS = 20_000
DEFAULT_EXEC_TIMEOUT = 120
_INTERNAL_SKILL_DIRS = frozenset({"cloud-advisor", "cloud-router", "serper-search"})


@dataclass
class SkillInfo:
    """Metadata extracted from a task skill's ``SKILL.md``."""

    name: str
    description: str
    location: str
    abs_path: str


def _extract_frontmatter_field(content: str, field_name: str) -> str:
    fm_match = re.match(r"^---\s*\n([\s\S]*?)\n---", content)
    if not fm_match:
        return ""
    block = fm_match.group(1)
    m = re.search(rf"^{re.escape(field_name)}:\s*(.+?)\s*$", block, flags=re.MULTILINE)
    if not m:
        return ""
    return m.group(1).strip().strip('"').strip("'")


def _extract_skill_description(content: str) -> str:
    desc = _extract_frontmatter_field(content, "description")
    if desc:
        return desc[:200]
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("---"):
            continue
        return stripped[:200]
    return ""


def discover_skills(
    skills_dir: Path | str | None,
    skill_names: list[str] | None = None,
    *,
    location_prefix: str | None = None,
) -> list[SkillInfo]:
    """Scan ``skills_dir`` for ``*/SKILL.md`` definitions."""
    if not skills_dir:
        return []
    root = Path(skills_dir).expanduser().resolve()
    if not root.is_dir():
        return []

    filter_set = {s.strip() for s in skill_names if s and s.strip()} if skill_names is not None else None
    found: list[SkillInfo] = []

    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        if entry.name in _INTERNAL_SKILL_DIRS or entry.name.startswith("cloud-advisor"):
            continue
        if filter_set is not None and entry.name not in filter_set:
            continue
        skill_md = entry / "SKILL.md"
        if not skill_md.is_file():
            continue
        try:
            text = skill_md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        name = _extract_frontmatter_field(text, "name") or entry.name
        desc = _extract_skill_description(text)
        loc = (
            f"{location_prefix.rstrip('/')}/{entry.name}/SKILL.md"
            if location_prefix
            else str(skill_md)
        )
        found.append(SkillInfo(name=name, description=desc, location=loc, abs_path=str(skill_md)))
    return found


def format_available_skills_xml(skills: list[SkillInfo]) -> str:
    """Format discovered skills as OpenClaw-compatible ``<available_skills>`` XML."""
    if not skills:
        return ""
    blocks = []
    for s in skills:
        blocks.append(
            "\n".join(
                [
                    "  <skill>",
                    f"    <name>{xml_escape(s.name)}</name>",
                    f"    <description>{xml_escape(s.description)}</description>",
                    f"    <location>{xml_escape(s.location)}</location>",
                    "  </skill>",
                ]
            )
        )
    return "<available_skills>\n" + "\n".join(blocks) + "\n</available_skills>"


def _truncate_text(text: str, max_chars: int = DEFAULT_MAX_OUTPUT_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    head = max_chars // 2
    tail = max_chars - head
    omitted = len(text) - max_chars
    return f"{text[:head]}\n\n... [{omitted} chars truncated] ...\n\n{text[-tail:]}"


class WorkspaceToolbox:
    """OpenClaw-compatible workspace tool executor with optional local path jailing."""

    def __init__(
        self,
        workspace_root: Path | str,
        *,
        skills_dir: Path | str | None = None,
        jail_to_workspace: bool = True,
        serper_api_key: str | None = None,
        max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
        default_exec_timeout: int = DEFAULT_EXEC_TIMEOUT,
    ) -> None:
        self.workspace_root = Path(workspace_root).expanduser().resolve()
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self.skills_dir = Path(skills_dir).expanduser().resolve() if skills_dir else None
        self.jail_to_workspace = bool(jail_to_workspace)
        self.serper_api_key = (
            serper_api_key if serper_api_key is not None else os.environ.get("SERPER_API_KEY", "")
        ).strip()
        self.max_output_chars = int(max_output_chars)
        self.default_exec_timeout = int(default_exec_timeout)

    def resolve_path(self, raw_path: str, *, allow_write: bool = False) -> Path:
        """Resolve a tool path, enforcing strict workspace jailing when enabled."""
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError("Path must be a non-empty string")
        cleaned = raw_path.strip()

        # Map ~/skills/... or /root/skills/... to configured skills_dir when available.
        if self.skills_dir is not None:
            for prefix in ("~/skills/", "/root/skills/"):
                if cleaned.startswith(prefix):
                    rel_skill = cleaned[len(prefix):]
                    candidate = (self.skills_dir / rel_skill).resolve()
                    if not candidate.is_relative_to(self.skills_dir):
                        raise PermissionError(f"Path escapes skills directory: {raw_path!r}")
                    if allow_write:
                        raise PermissionError(f"Skills directory is read-only: {raw_path!r}")
                    return candidate

        # Map benchmark /tmp_workspace/... paths to the active workspace in local mode.
        if self.jail_to_workspace and str(self.workspace_root) != "/tmp_workspace":
            if cleaned == "/tmp_workspace":
                cleaned = "."
            elif cleaned.startswith("/tmp_workspace/"):
                cleaned = cleaned[len("/tmp_workspace/"):]

        p = Path(cleaned)
        candidate = (self.workspace_root / p).resolve() if not p.is_absolute() else p.resolve()

        if self.jail_to_workspace:
            if candidate.is_relative_to(self.workspace_root):
                return candidate
            if not allow_write and self.skills_dir is not None and candidate.is_relative_to(self.skills_dir):
                return candidate
            raise PermissionError(
                f"Access denied: path {raw_path!r} resolves outside workspace root {self.workspace_root}"
            )
        return candidate

    def tool_schemas(self, *, extra_tools: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        """Return OpenAI function-calling tool definitions."""
        schemas: list[dict[str, Any]] = [
            {
                "type": "function",
                "function": {
                    "name": "read",
                    "description": "Read text contents of a file (supports optional 1-based line offset and line limit).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "File path relative to workspace or absolute path."},
                            "offset": {"type": "integer", "description": "1-based starting line number (default 1)."},
                            "limit": {"type": "integer", "description": "Maximum number of lines to read (default 200)."},
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "write",
                    "description": "Create or overwrite a UTF-8 text file in the workspace.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "Target file path."},
                            "content": {"type": "string", "description": "Full text content to write."},
                        },
                        "required": ["path", "content"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "edit",
                    "description": "Replace an exact substring in an existing file.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "File path to edit."},
                            "old_str": {"type": "string", "description": "Exact existing text to replace."},
                            "new_str": {"type": "string", "description": "Replacement text."},
                        },
                        "required": ["path", "old_str", "new_str"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_dir",
                    "description": "List files and subdirectories inside a directory.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "Directory path (default '.')."},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "exec",
                    "description": "Execute a foreground bash command in the workspace directory.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "command": {"type": "string", "description": "Shell command to run."},
                            "timeout": {"type": "integer", "description": "Timeout in seconds (default 120)."},
                        },
                        "required": ["command"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "web_fetch",
                    "description": "Fetch text content from an HTTP/HTTPS URL.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "url": {"type": "string", "description": "HTTP or HTTPS URL to fetch."},
                            "max_chars": {"type": "integer", "description": "Maximum characters to return (default 16000)."},
                        },
                        "required": ["url"],
                    },
                },
            },
        ]
        if self.serper_api_key:
            schemas.append(
                {
                    "type": "function",
                    "function": {
                        "name": "web_search",
                        "description": "Search the web via Serper API and return top results.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "query": {"type": "string", "description": "Search query string."},
                                "num_results": {"type": "integer", "description": "Number of results (default 5)."},
                            },
                            "required": ["query"],
                        },
                    },
                }
            )
        if extra_tools:
            schemas.extend(extra_tools)
        return schemas

    def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        remaining_seconds: float | None = None,
    ) -> tuple[str, bool]:
        """Execute a workspace tool and return ``(output_text, is_error)``."""
        try:
            if name == "read":
                return self._tool_read(arguments), False
            if name == "write":
                return self._tool_write(arguments), False
            if name == "edit":
                return self._tool_edit(arguments), False
            if name == "list_dir":
                return self._tool_list_dir(arguments), False
            if name == "exec":
                return self._tool_exec(arguments, remaining_seconds=remaining_seconds)
            if name == "web_fetch":
                return self._tool_web_fetch(arguments), False
            if name == "web_search":
                return self._tool_web_search(arguments), False
            return f"Unknown tool: {name!r}", True
        except Exception as exc:
            return f"Error in tool `{name}`: {type(exc).__name__}: {exc}", True

    def _tool_read(self, args: dict[str, Any]) -> str:
        target = self.resolve_path(str(args.get("path", "")), allow_write=False)
        if not target.exists():
            raise FileNotFoundError(f"File not found: {target}")
        if target.is_dir():
            raise IsADirectoryError(f"Path is a directory (use list_dir): {target}")
        offset = max(1, int(args.get("offset") or 1))
        limit = max(1, min(2000, int(args.get("limit") or 200)))
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        selected = lines[offset - 1 : offset - 1 + limit]
        numbered = [f"{offset + i}: {line}" for i, line in enumerate(selected)]
        body = "\n".join(numbered)
        if offset - 1 + limit < len(lines):
            body += f"\n... ({len(lines) - (offset - 1 + limit)} more lines)"
        return _truncate_text(body, self.max_output_chars)

    def _tool_write(self, args: dict[str, Any]) -> str:
        target = self.resolve_path(str(args.get("path", "")), allow_write=True)
        content = args.get("content")
        if content is None:
            content = args.get("text") or args.get("file_text") or ""
        text = str(content)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return f"Wrote {len(text)} chars to {target}"

    def _tool_edit(self, args: dict[str, Any]) -> str:
        target = self.resolve_path(str(args.get("path", "")), allow_write=True)
        if not target.is_file():
            raise FileNotFoundError(f"File not found: {target}")
        old_str = args.get("old_str")
        if old_str is None:
            old_str = args.get("old_text")
        new_str = args.get("new_str")
        if new_str is None:
            new_str = args.get("new_text")
        if old_str is None or new_str is None:
            raise ValueError("edit requires old_str and new_str")
        old_s = str(old_str)
        new_s = str(new_str)
        content = target.read_text(encoding="utf-8", errors="replace")
        if old_s not in content:
            raise ValueError("old_str not found in file")
        updated = content.replace(old_s, new_s, 1)
        target.write_text(updated, encoding="utf-8")
        return f"Edited {target} (replaced 1 occurrence)"

    def _tool_list_dir(self, args: dict[str, Any]) -> str:
        raw_path = str(args.get("path") or ".")
        target = self.resolve_path(raw_path, allow_write=False)
        if not target.exists():
            raise FileNotFoundError(f"Directory not found: {target}")
        if not target.is_dir():
            raise NotADirectoryError(f"Path is not a directory: {target}")
        entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name))
        lines: list[str] = []
        for entry in entries[:200]:
            tag = "[dir]" if entry.is_dir() else "[file]"
            lines.append(f"{tag} {entry.name}")
        if len(entries) > 200:
            lines.append(f"... ({len(entries) - 200} more entries)")
        return "\n".join(lines) if lines else "(empty directory)"

    def _tool_exec(
        self, args: dict[str, Any], *, remaining_seconds: float | None = None
    ) -> tuple[str, bool]:
        command = str(args.get("command") or "").strip()
        if not command:
            return "Error: empty command", True
        req_timeout = int(args.get("timeout") or self.default_exec_timeout)
        timeout = max(1.0, float(req_timeout))
        if remaining_seconds is not None:
            timeout = max(1.0, min(timeout, float(remaining_seconds)))

        proc = subprocess.Popen(
            ["/bin/bash", "-c", command],
            cwd=str(self.workspace_root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                stdout, stderr = proc.communicate(timeout=0.5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                stdout, stderr = proc.communicate()
            output = f"Command timed out after {timeout:.1f}s.\n"
            if stdout:
                output += f"[stdout]\n{stdout}\n"
            if stderr:
                output += f"[stderr]\n{stderr}\n"
            return _truncate_text(output.strip(), self.max_output_chars), True

        parts: list[str] = [f"exit_code: {rc}"]
        if stdout:
            parts.append(f"[stdout]\n{stdout}")
        if stderr:
            parts.append(f"[stderr]\n{stderr}")
        return _truncate_text("\n".join(parts), self.max_output_chars), rc != 0

    def _tool_web_fetch(self, args: dict[str, Any]) -> str:
        url = str(args.get("url") or "").strip()
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise ValueError(f"Unsupported URL scheme {parsed.scheme!r}; only http/https allowed")
        max_chars = max(256, min(self.max_output_chars, int(args.get("max_chars") or 16000)))
        req = urllib.request.Request(url, headers={"User-Agent": "ec2-bench-simple-agent/1.0"})
        with urllib.request.urlopen(req, timeout=30.0) as resp:
            raw = resp.read(max_chars * 2).decode("utf-8", errors="replace")
        return _truncate_text(raw, max_chars)

    def _tool_web_search(self, args: dict[str, Any]) -> str:
        if not self.serper_api_key:
            raise RuntimeError("SERPER_API_KEY is not configured")
        query = str(args.get("query") or "").strip()
        if not query:
            raise ValueError("web_search requires a non-empty query")
        num_results = max(1, min(10, int(args.get("num_results") or 5)))
        payload = json.dumps({"q": query, "num": num_results}).encode("utf-8")
        req = urllib.request.Request(
            "https://google.serper.dev/search",
            data=payload,
            headers={"X-API-KEY": self.serper_api_key, "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        organic = data.get("organic") or []
        lines: list[str] = []
        for idx, item in enumerate(organic[:num_results], 1):
            title = item.get("title", "")
            link = item.get("link", "")
            snippet = item.get("snippet", "")
            lines.append(f"{idx}. {title}\n   URL: {link}\n   {snippet}")
        return "\n".join(lines) if lines else "No results found."
