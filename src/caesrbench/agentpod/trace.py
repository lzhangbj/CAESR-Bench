"""Agent trace collection for agent-in-Pod sessions.

``pull`` copies ``/logs/agent`` from the agent container into
``<evidence_dir>/agent_logs`` incrementally: only files whose size or mtime
changed since the previous pull are fetched. It is safe to call repeatedly
during a run and once more at the end (also after a failure).

``summarise`` writes ``<evidence_dir>/summary.json`` without model calls.

Only the public ``AgentPodEnvironment`` methods ``exec`` and ``download_paths`` (one tar
stream per pull; ``download_file`` per file when an environment lacks it) are used; they may be
sync or async. Paths in :data:`TRACE_EXCLUDE` are never pulled; their file count and bytes are
recorded in ``<evidence_dir>/trace_excluded.json``.

Files matching :data:`SKIP_PATTERNS` (e.g. Claude Code's ``sessions/*.key`` peer-token
files) are never copied to the host; their name, size and sha256 are recorded in the
pull result (``skipped``) and in ``<evidence_dir>/trace_skipped.json``.
"""

from __future__ import annotations

import asyncio
import fnmatch
import inspect
import json
import re
import shlex
import time
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

LOGS_DIR = "/logs/agent"
LOCAL_LOGS = "agent_logs"
MANIFEST = "trace_manifest.json"
MAX_PARSE_BYTES = 64 * 1024 * 1024
MAX_MESSAGE_CHARS = 4000
SKIPPED = "trace_skipped.json"
SKIP_PATTERNS = ("*.key",)        # matched against the file name


def skipped_file(rel: PurePosixPath) -> bool:
    return any(fnmatch.fnmatchcase(rel.name, pat) for pat in SKIP_PATTERNS)


async def _aw(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def _secrets(redact: Iterable[str]) -> list[bytes]:
    return sorted({s.encode() for s in redact if s and len(s) >= 6}, key=len, reverse=True)


def redact_bytes(data: bytes, secrets: list[bytes]) -> bytes:
    for s in secrets:
        data = data.replace(s, b"[REDACTED]")
    return data


def scan_and_redact(root: Path | str, redact: Iterable[str]) -> dict:
    """Search every regular file under ``root`` (or ``root`` itself) for each secret value.

    Hits are replaced by ``[REDACTED]`` in place. Returns only counts and relative file
    names (never a value): ``{"files_scanned": n, "hits": n, "files": {name: hits}}``.
    Symlinks are not followed. Values shorter than 6 characters are ignored (as in
    :func:`redact_bytes`).
    """
    root = Path(root)
    secrets = _secrets(redact)
    out: dict = {"files_scanned": 0, "hits": 0, "files": {}}
    if root.is_symlink() or not root.exists():
        return out
    paths = [root] if root.is_file() else sorted(p for p in root.rglob("*")
                                                    if p.is_file() and not p.is_symlink())
    for p in paths:
        out["files_scanned"] += 1
        if not secrets:
            continue
        try:
            data = p.read_bytes()
        except OSError:
            out["files"][p.name if p == root else p.relative_to(root).as_posix()] = "unreadable"
            continue
        n = sum(data.count(s) for s in secrets)
        if n:
            p.write_bytes(redact_bytes(data, secrets))
            out["files"][p.name if p == root else p.relative_to(root).as_posix()] = n
            out["hits"] += n
    return out


# Paths (relative to ``/logs/agent``, ``find -path`` patterns) that are not trace and are never
# pulled, per route. Their file count and bytes are recorded in ``trace_excluded.json``
# and in each pull result (``excluded``) instead.
#   opencode: ``snapshot/`` is OpenCode's git object store of the working tree (undo/revert); it is
#             not read by the trajectory conversion (``agent-*.stdout``) nor by the usage/effort
#             record (``opencode.db``). The route also turns the feature off (``snapshot: false``).
#   claude:   ``file-history/`` holds copies of files the agent edited (checkpoints); ``plugins/``
#             the plugin store. Neither is read by Harbor's converter (``projects/*/*.jsonl``).
#   codex, gemini: nothing bulky beside their session files (``sessions/``, ``gemini-tmp/``).
TRACE_EXCLUDE = {
    'opencode': ('opencode/xdg-data/opencode/snapshot',),
    'claude': ('sessions/file-history', 'sessions/plugins'),
    'codex': (),
    'gemini': (),
}
DEFAULT_EXCLUDE = tuple(sorted({p for v in TRACE_EXCLUDE.values() for p in v}))
EXCLUDED = "trace_excluded.json"
ROUND_MAX_BYTES = 128 << 20      # data per incremental round; larger changes wait (``deferred``)
ROUND_MAX_FILES = 20000          # files per round
FINAL_MAX_BYTES = 1 << 30        # data of the final pull
LIST_MAX = 50000                 # listed files per round (more: ``list_truncated``)
LIST_TIMEOUT = 60
_EXCL_RE = re.compile(r"[A-Za-z0-9._/*@+-]+")


def exclusions_for(route: str | None) -> tuple[str, ...]:
    """The exclusion list of ``route`` (every route's list for an unknown or fake route)."""
    return TRACE_EXCLUDE[route] if route in TRACE_EXCLUDE else DEFAULT_EXCLUDE


def listing_script(exclude: Iterable[str], list_max: int = LIST_MAX) -> str:
    """One shell script: per excluded path ``X <files> <bytes> <path>``, then ``<size> <mtime> <name>``
    of every regular file outside the excluded paths (links and special files are not listed),
    at most ``list_max + 1`` lines, then ``WB_LIST_END``."""
    excl = []
    for e in exclude:
        e = str(e).strip("/")
        if not e or ".." in e.split("/") or not _EXCL_RE.fullmatch(e):
            raise ValueError(f"bad trace exclusion {e!r}")
        excl.append(e)
    lines = [f"cd {shlex.quote(LOGS_DIR)} 2>/dev/null || {{ echo WB_LIST_END; exit 0; }}"]
    for e in excl:   # unquoted: a pattern expands here as in find -path (no spaces allowed)
        lines.append(f"for p in ./{e}; do [ -e \"$p\" ] || continue; "
                     "n=$(find \"$p\" -type f 2>/dev/null | wc -l | tr -d ' '); "
                     "b=$(du -sb \"$p\" 2>/dev/null | cut -f1); "
                     "echo \"X $n ${b:--} $p\"; done")
    prune = ""
    if excl:
        prune = "\\( " + " -o ".join(f"-path {shlex.quote('./' + e)}" for e in excl) + " \\) -prune -o "
    lines.append(f"find . {prune}-type f -exec stat -c '%s %Y %n' {{}} + 2>/dev/null | head -n {int(list_max) + 1}")
    lines.append("echo WB_LIST_END; exit 0")
    return "\n".join(lines) + "\n"


async def pull(env: Any, evidence_dir: Path | str, redact: Iterable[str] = (), *,
               exclude: Iterable[str] = DEFAULT_EXCLUDE, max_bytes: int = ROUND_MAX_BYTES,
               max_files: int = ROUND_MAX_FILES, timeout: float | None = None) -> dict:
    """Copy new or changed files of ``/logs/agent`` into ``evidence_dir``.

    One exec lists the tree (size and mtime of every regular file outside ``exclude``, plus the
    file count and bytes of each excluded path); the changed files then come in ONE tar stream
    (``env.download_paths``; an environment without it falls back to ``download_file`` per file).
    At most ``max_files`` files and ``max_bytes`` bytes (by the listed sizes, smallest first) are
    taken per call; the rest is reported as ``deferred`` and taken by a later call. ``timeout``:
    seconds for the tar stream. ``redact``: strings replaced by ``[REDACTED]`` in every copied
    file. Returns ``{"listed", "fetched", "bytes", "execs", "deferred", "deferred_bytes",
    "excluded", "errors", "skipped", "list_truncated"}``; never raises for a missing log directory
    or a failed copy (cancellation is passed on).
    """
    evidence = Path(evidence_dir)
    local_root = evidence / LOCAL_LOGS
    local_root.mkdir(parents=True, exist_ok=True)
    manifest_path = evidence / MANIFEST
    try:
        manifest = json.loads(manifest_path.read_text())
    except (OSError, ValueError):
        manifest = {}
    secrets = _secrets(redact)
    result: dict = {"listed": 0, "fetched": 0, "bytes": 0, "execs": 0, "deferred": 0, "deferred_bytes": 0,
                    "excluded": [], "errors": [], "skipped": [], "list_truncated": False}
    skipped_path = evidence / SKIPPED
    try:
        skipped_record = json.loads(skipped_path.read_text())
    except (OSError, ValueError):
        skipped_record = {}
    to_hash: list[tuple[str, str, str]] = []
    exclude = tuple(exclude)
    try:
        script = listing_script(exclude)
    except ValueError as exc:
        result["errors"].append(f"exclusions: {exc}")
        return result
    try:
        result["execs"] += 1
        res = await _aw(env.exec(script, timeout_sec=LIST_TIMEOUT))
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - trace collection is best effort
        result["errors"].append(f"list: {type(exc).__name__}")
        return result
    lines = (res.stdout or "").splitlines()
    if "WB_LIST_END" not in lines:
        result["errors"].append("list: incomplete listing")
    wanted: list[tuple[str, int, str]] = []
    n_files = 0
    for line in lines:
        if line == "WB_LIST_END":
            break
        if line.startswith("X "):
            parts = line.split(" ", 3)
            if len(parts) == 4:
                path = parts[3][2:] if parts[3].startswith("./") else parts[3]
                result["excluded"].append({"path": path,
                                           "files": int(parts[1]) if parts[1].isdigit() else None,
                                           "bytes": int(parts[2]) if parts[2].isdigit() else None})
            continue
        parts = line.split(" ", 2)
        if len(parts) != 3 or not parts[0].isdigit():
            continue
        n_files += 1
        if n_files > LIST_MAX:
            result["list_truncated"] = True
            break
        size, mtime, name = parts
        rel = PurePosixPath(name[2:] if name.startswith("./") else name)
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:
            continue
        result["listed"] += 1
        key = rel.as_posix()
        stamp = f"{size} {mtime}"
        if skipped_file(rel):
            if (skipped_record.get(key) or {}).get("stamp") != stamp:
                to_hash.append((key, size, stamp))
            continue
        if manifest.get(key) == stamp:
            continue
        wanted.append((key, int(size), stamp))
    # Smallest first, so many small trace files are never held up by one large one.
    wanted.sort(key=lambda w: (w[1], w[0]))
    take: list[tuple[str, int, str]] = []
    total = 0
    for item in wanted:
        if len(take) >= max_files or total + item[1] > max_bytes:
            result["deferred"] += 1
            result["deferred_bytes"] += item[1]
            continue
        take.append(item)
        total += item[1]
    if result["deferred"]:
        result["deferred_paths"] = [w[0] for w in wanted if w not in take][:20]
    stamps = {k: st for k, _, st in take}
    got: list[str] = []
    if take and hasattr(env, "download_paths"):
        try:
            result["execs"] += 1
            # Files may grow between the listing and the stream: the stream bound has headroom.
            dl = await _aw(env.download_paths(LOGS_DIR, [k for k, _, _ in take], local_root,
                                              max_bytes=2 * max_bytes + (1 << 20),
                                              max_members=len(take) + 16, timeout_sec=timeout))
            got = [n for n in (dl or {}).get("names") or [] if n in stamps]
            if (dl or {}).get("rc"):
                result["errors"].append(f"stream rc={dl['rc']}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            result["errors"].append(f"stream: {type(exc).__name__}: {str(exc)[:200]}")
    elif take:
        for key, _, _ in take:
            target = local_root / key
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                result["execs"] += 1
                await _aw(env.download_file(f"{LOGS_DIR}/{key}", target))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                result["errors"].append(f"{key}: {type(exc).__name__}")
                continue
            got.append(key)
    # Redaction reads and rewrites whole files: in a worker thread, so a large file never
    # holds the caller's event loop (the session loop runs beside the pull).
    done, size, errs = await asyncio.to_thread(_redact_received, local_root, got, secrets)
    for key in done:
        manifest[key] = stamps[key]
    result["fetched"] += len(done)
    result["bytes"] += size
    result["errors"].extend(errs)
    missing = len(take) - len(set(got))
    if missing:
        result["not_received"] = missing
    if to_hash:
        result["execs"] += 1
        await _record_skipped(env, to_hash, skipped_record, result)
        tmp = skipped_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(skipped_record, indent=1, sort_keys=True))
        tmp.replace(skipped_path)
    if result["excluded"]:
        _record_excluded(evidence, result["excluded"])
    tmp = manifest_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, indent=1, sort_keys=True))
    tmp.replace(manifest_path)
    return result


def _redact_received(local_root: Path, keys: list[str], secrets: list[bytes]):
    done, size, errors = [], 0, []
    for key in keys:
        target = local_root / key
        try:
            if secrets:
                target.write_bytes(redact_bytes(target.read_bytes(), secrets))
            size += target.stat().st_size
        except OSError as exc:
            errors.append(f"{key}: {type(exc).__name__}")
            continue
        done.append(key)
    return done, size, errors


def _record_excluded(evidence: Path, found: list[dict]) -> None:
    """``trace_excluded.json``: per excluded path the latest file count and bytes (never content)."""
    path = evidence / EXCLUDED
    try:
        rec = json.loads(path.read_text())
    except (OSError, ValueError):
        rec = {}
    now = round(time.time(), 3)
    for e in found:
        old = rec.get(e["path"]) or {}
        rec[e["path"]] = {"path": e["path"], "files": e["files"], "bytes": e["bytes"],
                          "first_seen_epoch": old.get("first_seen_epoch", now), "last_seen_epoch": now,
                          "reason": "not trace (trace.TRACE_EXCLUDE)"}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, indent=1, sort_keys=True))
    tmp.replace(path)


async def _record_skipped(env: Any, items: list[tuple[str, str, str]], record: dict, result: dict) -> None:
    """sha256 of each skipped file, computed inside the container (the content never leaves it)."""
    cmd = f"cd {shlex.quote(LOGS_DIR)} && sha256sum -- " + " ".join(shlex.quote(k) for k, _, _ in items)
    sums: dict[str, str] = {}
    try:
        res = await _aw(env.exec(cmd, timeout_sec=60))
        for line in (res.stdout or "").splitlines():
            digest, _, name = line.partition("  ")
            if len(digest) == 64 and name:
                sums[name[2:] if name.startswith("./") else name] = digest
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(f"skipped sha256: {type(exc).__name__}")
    for key, size, stamp in items:
        entry = {"path": key, "bytes": int(size), "sha256": sums.get(key), "stamp": stamp}
        record[key] = entry
        result["skipped"].append({k: entry[k] for k in ("path", "bytes", "sha256")})


def pull_sync(env: Any, evidence_dir: Path | str, redact: Iterable[str] = ()) -> dict:
    return asyncio.run(pull(env, evidence_dir, redact))


# --------------------------------------------------------------------------
# summary


def _iter_json_lines(path: Path):
    try:
        if path.stat().st_size > MAX_PARSE_BYTES:
            return
        with path.open("rb") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw.startswith(b"{"):
                    continue
                try:
                    obj = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    yield obj
    except OSError:
        return


def _claude_summary(records: list[dict]) -> dict | None:
    """Claude Code ``--output-format stream-json`` or session JSONL."""
    seen = False
    steps: set[str] = set()
    anon_steps = 0
    tools: set[str] = set()
    anon_tools = 0
    last_text = None
    result_text = None
    for rec in records:
        kind = rec.get("type")
        if kind == "result" and ("result" in rec or "num_turns" in rec):
            seen = True
            if isinstance(rec.get("result"), str):
                result_text = rec["result"]
            continue
        msg = rec.get("message")
        if kind != "assistant" or not isinstance(msg, dict):
            if kind in ("user", "system") and isinstance(msg, dict):
                seen = True
            continue
        seen = True
        mid = msg.get("id")
        if mid:
            steps.add(str(mid))
        else:
            anon_steps += 1
        content = msg.get("content")
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        texts = []
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                if block.get("id"):
                    tools.add(str(block["id"]))
                else:
                    anon_tools += 1
            elif block.get("type") == "text" and isinstance(block.get("text"), str):
                texts.append(block["text"])
        if texts:
            last_text = "\n".join(texts)
    if not seen:
        return None
    final = result_text if result_text is not None else last_text
    return {
        "format": "claude-code",
        "final_message": final[:MAX_MESSAGE_CHARS] if final else None,
        "steps": len(steps) + anon_steps,
        "tool_calls": len(tools) + anon_tools,
    }


_CODEX_NON_TOOL_ITEMS = ("agent_message", "reasoning", "todo_list", "error")


def _codex_summary(records: list[dict]) -> dict | None:
    """Codex ``codex exec --json`` event stream (``thread.started`` / ``item.*`` / ``turn.*``).

    Without a trajectory the model calls are not visible, so ``steps`` counts the distinct
    agent-message and tool items, and ``tool_calls`` the distinct tool items (command
    executions, file changes, MCP calls, web searches)."""
    items: dict[str, str] = {}
    anon = 0
    last_text = None
    seen = False
    for rec in records:
        kind = rec.get("type")
        if kind in ("thread.started", "turn.started", "turn.completed", "turn.failed"):
            seen = True
            continue
        if kind not in ("item.started", "item.updated", "item.completed"):
            continue
        item = rec.get("item")
        if not isinstance(item, dict):
            continue
        seen = True
        itype = str(item.get("type") or "")
        if item.get("id") is not None:
            items[str(item["id"])] = itype
        elif kind == "item.completed":
            anon += itype != "reasoning"
        if itype == "agent_message" and kind == "item.completed" and isinstance(item.get("text"), str):
            last_text = item["text"]
    if not seen:
        return None
    tools = sum(t not in _CODEX_NON_TOOL_ITEMS for t in items.values())
    messages = sum(t == "agent_message" for t in items.values())
    final = last_text.strip() if last_text else None
    return {
        "format": "codex",
        "final_message": final[:MAX_MESSAGE_CHARS] if final else None,
        "steps": tools + messages + anon,
        "tool_calls": tools,
    }


def _message_text(message: Any) -> str | None:
    if isinstance(message, str):
        return message
    if isinstance(message, list):
        parts = [p.get("text") for p in message if isinstance(p, dict) and isinstance(p.get("text"), str)]
        return "\n".join(parts) if parts else None
    return None


def _trajectory_summary(path: Path) -> dict | None:
    """Harbor's unified ATIF ``trajectory.json`` (any CLI): agent steps, their tool calls and
    the last non-empty agent message."""
    try:
        if not path.is_file() or path.stat().st_size > MAX_PARSE_BYTES:
            return None
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    steps = data.get("steps") if isinstance(data, dict) else None
    if not isinstance(steps, list):
        return None
    agent_steps = [s for s in steps if isinstance(s, dict) and s.get("source") == "agent"]
    final = None
    for step in agent_steps:
        text = _message_text(step.get("message"))
        if text and text.strip():
            final = text.strip()
    agent = data.get("agent") if isinstance(data.get("agent"), dict) else {}
    return {
        "format": str(agent.get("name") or "atif"),
        "final_message": final[:MAX_MESSAGE_CHARS] if final else None,
        "steps": len(agent_steps),
        "tool_calls": sum(len(s["tool_calls"]) for s in agent_steps if isinstance(s.get("tool_calls"), list)),
    }


def _fake_summary(records: list[dict]) -> dict | None:
    recs = [r for r in records if r.get("agent") == "caesrbench-fake-agent"]
    if not recs:
        return None
    actions = [r for r in recs if r.get("event") in ("run", "write", "submit")]
    messages = [r.get("text") for r in recs if r.get("event") == "message"]
    final = messages[-1] if messages else None
    return {
        "format": "caesrbench-fake-agent",
        "final_message": final[:MAX_MESSAGE_CHARS] if isinstance(final, str) else None,
        "steps": len(actions),
        "tool_calls": len(actions),
    }


def summarise(evidence_dir: Path | str, out_dir: Path | str | None = None) -> dict:
    """Write and return ``<out_dir or evidence_dir>/summary.json`` (no model calls).

    Step/tool counts and the final message come from Harbor's unified
    ``<evidence_dir>/trajectory.json`` when it is present and readable (same code for
    every CLI); otherwise from the native logs in ``agent_logs`` (Claude Code, Codex,
    fake agent). ``source`` says which one was used."""
    evidence = Path(evidence_dir)
    out = Path(out_dir) if out_dir is not None else evidence
    local_root = evidence / LOCAL_LOGS
    files = []
    paths = sorted(p for p in local_root.rglob("*") if p.is_file()) if local_root.is_dir() else []
    for path in paths:
        files.append({"path": path.relative_to(local_root).as_posix(), "bytes": path.stat().st_size})
    parsed = _trajectory_summary(evidence / "trajectory.json")
    source = "trajectory.json"
    if parsed is None:
        source = LOCAL_LOGS
        records: list[dict] = []
        for path in paths:
            records.extend(_iter_json_lines(path))
        parsed = (_claude_summary(records) or _codex_summary(records) or _fake_summary(records)
                  or {"format": "unknown", "final_message": None, "steps": None, "tool_calls": None})
        if parsed["format"] == "unknown":
            source = None
    try:
        result = json.loads((evidence / "result.json").read_text())
    except (OSError, ValueError):
        result = {}
    submission = result.get("submission") or {}
    summary = {
        **parsed,
        "source": source,
        "files": files,
        "wall_seconds": result.get("wall_seconds"),
        "budget_seconds": result.get("seconds"),
        "budget_used_fraction": result.get("budget_used_fraction"),
        "submit_seconds": submission.get("at_seconds"),
        "submission_mode": submission.get("mode"),
        "submission_valid": submission.get("valid"),
        "exit_reason": result.get("exit_reason"),
        "ended_by": result.get("ended_by"),
        "final": result.get("final"),
    }
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "summary.json.tmp"
    tmp.write_text(json.dumps(summary, indent=2, sort_keys=True))
    tmp.replace(out / "summary.json")
    return summary
