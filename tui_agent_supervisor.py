#!/usr/bin/env python3
"""Restart local coding-agent TUIs on a new binary, between turns."""

from __future__ import annotations

import fcntl
import json
import os
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable


AGENTS = {"codex", "claude", "grok", "opencode"}
RUNTIME_ROOT = Path(os.environ.get("XDG_RUNTIME_DIR", tempfile.gettempdir())) / f"tui-agent-supervisor-{os.getuid()}"

# Only leading CLI options are retained across a reload. Positional prompts are
# deliberately omitted so they are not submitted twice.
VALUE_OPTIONS = {
    "codex": {
        "-c", "--config", "--enable", "--disable", "--remote",
        "--remote-auth-token-env", "-i", "--image", "-m", "--model",
        "--local-provider", "-p", "--profile", "-s", "--sandbox", "-C",
        "--cd", "--add-dir", "-a", "--ask-for-approval",
    },
    "claude": {
        "--add-dir", "--agent", "--agents", "--betas", "--debug-file",
        "--effort", "--fallback-model", "--file", "--from-pr", "--ide",
        "--include-partial-messages", "--input-format", "--json-schema",
        "--max-budget-usd", "--max-turns", "--mcp-config", "--model", "-n",
        "--name", "--output-format", "--permission-mode", "--plugin-dir",
        "--plugin-url", "--remote-control", "--remote-control-session-name-prefix",
        "-r", "--resume", "--session-id", "--setting-sources", "--settings",
        "--system-prompt", "--system-prompt-file", "-w", "--worktree",
    },
    "grok": {
        "--agent", "--agents", "--allow", "--cwd", "--debug-file", "--deny",
        "--disallowed-tools", "--json-schema", "--leader-socket", "-m", "--model",
        "--output-format", "--permission-mode", "--prompt-file", "--prompt-json",
        "-r", "--resume", "--reasoning-effort", "--rules", "--sandbox", "-s",
        "--session-id", "--system-prompt-override", "--tools", "-w", "--worktree",
        "--worktree-ref",
    },
    "opencode": {
        "--log-level", "--port", "--hostname", "--mdns-domain", "--cors", "-m",
        "--model", "-s", "--session", "--prompt", "--agent", "--replay-limit",
    },
}

DROP_OPTIONS = {
    "codex": {"--last", "-i", "--image"},
    "claude": {
        "-c", "--continue", "-r", "--resume", "--session-id", "--file",
        "--fork-session", "-w", "--worktree",
    },
    "grok": {
        "-c", "--continue", "-r", "--resume", "-s", "--session-id",
        "--fork-session", "--prompt-file", "--prompt-json", "-w", "--worktree",
        "--worktree-ref",
    },
    "opencode": {"-c", "--continue", "-s", "--session", "--fork", "--prompt"},
}


def binary_for(agent: str) -> str:
    override = os.environ.get(f"TUI_AGENT_SUPERVISOR_{agent.upper()}_BIN")
    binary = override or shutil.which(agent)
    if not binary:
        raise SystemExit(f"tui-agent-supervisor: {agent!r} is not installed")
    return os.path.abspath(binary)


def fingerprint(binary: str) -> dict[str, Any]:
    resolved = Path(binary).resolve(strict=True)
    stat = resolved.stat()
    return {
        "path": str(resolved),
        "device": stat.st_dev,
        "inode": stat.st_ino,
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "ctime_ns": stat.st_ctime_ns,
    }


def update_state(path: Path, change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    with path.open("r+", encoding="utf-8") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        state = json.load(file)
        change(state)
        file.seek(0)
        json.dump(state, file, separators=(",", ":"))
        file.truncate()
        file.flush()
        return state


def read_state(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as file:
        fcntl.flock(file, fcntl.LOCK_SH)
        return json.load(file)


def sticky_options(agent: str, args: list[str]) -> list[str]:
    values = VALUE_OPTIONS[agent]
    dropped = DROP_OPTIONS[agent]
    kept: list[str] = []
    index = 0
    while index < len(args):
        option = args[index]
        if option == "--" or not option.startswith("-"):
            break
        name = option.split("=", 1)[0]
        takes_value = name in values and "=" not in option
        value = args[index + 1] if takes_value and index + 1 < len(args) else None
        if name not in dropped:
            kept.append(option)
            if takes_value and value is not None:
                kept.append(value)
        index += 2 if takes_value and value is not None else 1
    return kept


def resume_command(agent: str, binary: str, session_id: str, sticky: list[str]) -> list[str]:
    if agent == "codex":
        return [binary, *sticky, "resume", session_id]
    if agent in {"claude", "grok"}:
        return [binary, *sticky, "--resume", session_id]
    return [binary, *sticky, "--session", session_id]


def event_state(agent: str, payload: dict[str, Any]) -> tuple[str | None, bool | None, str | None]:
    if agent == "opencode":
        event = payload.get("type")
        properties = payload.get("properties") or {}
        session_id = properties.get("sessionID")
        if event == "session.idle":
            return session_id, True, None
        if event == "session.status":
            status = properties.get("status") or {}
            return session_id, status.get("type") == "idle", None
        if event == "session.created":
            info = properties.get("info") or properties
            return info.get("id") or info.get("sessionID"), False, None
        return None, None, None

    event = payload.get("hook_event_name") or payload.get("hookEventName")
    session_id = payload.get("session_id") or payload.get("sessionId")
    cwd = payload.get("cwd") or payload.get("workspaceRoot")
    if event == "SessionStart" or event == "session_start":
        # SessionStart also fires after compaction, including mid-turn.
        return session_id, None, cwd
    if event == "UserPromptSubmit" or event == "user_prompt_submit":
        return session_id, False, cwd
    if event == "Stop" or event == "stop":
        if agent == "grok" and payload.get("reason") not in {None, "end_turn"}:
            return session_id, None, cwd
        return session_id, True, cwd
    if event == "StopFailure" or event == "stop_failure":
        return session_id, True, cwd
    return None, None, cwd


def hook(agent: str) -> int:
    state_name = os.environ.get("TUI_AGENT_SUPERVISOR_STATE")
    token = os.environ.get("TUI_AGENT_SUPERVISOR_TOKEN")
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        payload = {}

    if state_name and token:
        path = Path(state_name)
        try:
            session_id, idle, cwd = event_state(agent, payload)

            def apply(state: dict[str, Any]) -> None:
                if state.get("token") != token or state.get("agent") != agent:
                    return
                if session_id:
                    state["session_id"] = session_id
                if cwd:
                    state["cwd"] = cwd
                if idle is not None:
                    state["idle"] = idle

            update_state(path, apply)
        except Exception as error:  # Bookkeeping must never fail the host prompt.
            print(f"tui-agent-supervisor: hook state update skipped: {error}", file=sys.stderr)

    event = payload.get("hook_event_name") or payload.get("hookEventName")
    if agent == "codex" and event in {"Stop", "stop"}:
        print("{}")
    return 0


def supervise(agent: str, args: list[str]) -> int:
    binary = binary_for(agent)
    sticky = sticky_options(agent, args)
    token = secrets.token_hex(16)
    try:
        RUNTIME_ROOT.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        pass
    runtime_stat = RUNTIME_ROOT.lstat()
    if not stat.S_ISDIR(runtime_stat.st_mode) or runtime_stat.st_uid != os.getuid():
        raise SystemExit(f"tui-agent-supervisor: refusing unsafe runtime dir {RUNTIME_ROOT}")
    runtime_dir = Path(tempfile.mkdtemp(prefix=f"{agent}-", dir=RUNTIME_ROOT))
    state_path = runtime_dir / "state.json"
    state_path.write_text("{}", encoding="utf-8")
    state_path.chmod(0o600)

    state = {
        "agent": agent,
        "binary": binary,
        "child_pid": None,
        "cwd": os.getcwd(),
        "expected": fingerprint(binary),
        "generation": 0,
        "idle": False,
        "reload_requested": False,
        "session_id": None,
        "supervisor_pid": os.getpid(),
        "token": token,
    }
    state_path.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")

    environment = os.environ.copy()
    environment["TUI_AGENT_SUPERVISOR_STATE"] = str(state_path)
    environment["TUI_AGENT_SUPERVISOR_TOKEN"] = token
    environment["TUI_AGENT_SUPERVISOR_AGENT"] = agent
    environment["TUI_AGENT_SUPERVISOR_COMMAND"] = sys.executable
    environment["TUI_AGENT_SUPERVISOR_SCRIPT"] = str(Path(__file__).resolve())

    command = [binary, *args]
    exit_code = 0
    child: subprocess.Popen[Any] | None = None
    shutting_down = False
    shutdown_signal: int | None = None

    def forward_term(signum: int, _frame: Any) -> None:
        nonlocal shutting_down, shutdown_signal
        shutting_down = True
        shutdown_signal = signum
        if child and child.poll() is None:
            try:
                os.kill(child.pid, signum)
            except ProcessLookupError:
                pass

    old_handlers = {
        signal.SIGINT: signal.signal(signal.SIGINT, lambda *_: None),
        signal.SIGQUIT: signal.signal(signal.SIGQUIT, lambda *_: None),
        signal.SIGTERM: signal.signal(signal.SIGTERM, forward_term),
    }

    try:
        while True:
            current_binary = binary_for(agent)
            expected = fingerprint(current_binary)

            def reset(current: dict[str, Any]) -> None:
                current.update({
                    "binary": current_binary,
                    "child_pid": None,
                    "expected": expected,
                    "generation": current.get("generation", -1) + 1,
                    "idle": False,
                    "reload_requested": False,
                    "session_id": None,
                })

            update_state(state_path, reset)
            if shutting_down:
                break
            cwd = read_state(state_path)["cwd"]
            if not Path(cwd).is_dir():
                cwd = str(Path.home())
            child = subprocess.Popen(command, cwd=cwd, env=environment)
            if shutting_down:
                forward_term(shutdown_signal or signal.SIGTERM, None)
            update_state(state_path, lambda current: current.update(child_pid=child.pid))
            requested_at: float | None = None

            while child.poll() is None:
                # ponytail: stat polling avoids another dependency; use inotify
                # only if many simultaneous TUIs make this measurable.
                time.sleep(0.25)
                current = read_state(state_path)
                if shutting_down:
                    continue
                try:
                    changed = fingerprint(current["binary"]) != current["expected"]
                except FileNotFoundError:
                    changed = False  # package managers may briefly replace the launcher

                if changed and current.get("idle") and current.get("session_id"):
                    if not current.get("reload_requested"):
                        update_state(
                            state_path,
                            lambda value: value.update(reload_requested=True, idle=False),
                        )
                        print(
                            f"\n[tui-agent-supervisor] {agent} updated; reloading session "
                            f"{current['session_id']}…",
                            file=sys.stderr,
                            flush=True,
                        )
                        try:
                            os.kill(child.pid, signal.SIGTERM)
                        except ProcessLookupError:
                            pass
                        requested_at = time.monotonic()
                elif current.get("reload_requested") and requested_at is None:
                    requested_at = time.monotonic()

                if requested_at and time.monotonic() - requested_at > 5:
                    try:
                        os.kill(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

            exit_code = child.wait()
            current = read_state(state_path)
            if shutting_down or not current.get("reload_requested"):
                break

            session_id = current.get("session_id")
            if not session_id:
                break
            binary = binary_for(agent)
            command = resume_command(agent, binary, session_id, sticky)
    finally:
        for signum, handler in old_handlers.items():
            signal.signal(signum, handler)
        try:
            state_path.unlink()
            runtime_dir.rmdir()
        except FileNotFoundError:
            pass

    if shutdown_signal is not None:
        return 128 + shutdown_signal
    return exit_code if exit_code >= 0 else 128 - exit_code


def status() -> int:
    if not RUNTIME_ROOT.exists():
        print("No supervised agent sessions.")
        return 0
    rows = []
    for state_path in sorted(RUNTIME_ROOT.glob("*/state.json")):
        try:
            state = read_state(state_path)
            os.kill(state["supervisor_pid"], 0)
        except (FileNotFoundError, json.JSONDecodeError, KeyError, ProcessLookupError):
            continue
        rows.append(state)
    if not rows:
        print("No supervised agent sessions.")
        return 0
    for state in rows:
        mode = "idle" if state.get("idle") else "working"
        print(
            f"{state['agent']:<9} pid={str(state['child_pid']):<7} {mode:<7} "
            f"generation={state['generation']} cwd={state['cwd']}"
        )
    return 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] in {"-h", "--help"}:
        print("usage: tui-agent-supervisor AGENT [ARGS...]\n"
              "       tui-agent-supervisor status")
        return 0
    if argv[0] == "status":
        return status()
    if argv[0] == "hook" and len(argv) == 2 and argv[1] in AGENTS:
        return hook(argv[1])
    if argv[0] not in AGENTS:
        print(f"tui-agent-supervisor: unsupported agent {argv[0]!r}", file=sys.stderr)
        return 2
    return supervise(argv[0], argv[1:])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
