#!/usr/bin/env python3
"""Install or remove the supervisor's shell functions and lifecycle hooks."""

from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent
SUPERVISOR = ROOT / "tui_agent_supervisor.py"
PLUGIN = ROOT / "opencode_plugin.js"
LOCAL_BIN = Path.home() / ".local/bin"
COMMAND_LINK = LOCAL_BIN / "tui-agent-supervisor"
ALIASES = Path.home() / ".bash_aliases"
CODEX_HOOKS = Path.home() / ".codex/hooks.json"
CLAUDE_SETTINGS = Path.home() / ".claude/settings.json"
GROK_HOOKS = Path.home() / ".grok/hooks/tui-agent-supervisor.json"
OPENCODE_PLUGIN = Path.home() / ".config/opencode/plugins/tui-agent-supervisor.js"
BEGIN = "# >>> tui-agent-supervisor >>>"
END = "# <<< tui-agent-supervisor <<<"
SHELL_BLOCK = f"""{BEGIN}
codex() {{ "$HOME/.local/bin/tui-agent-supervisor" codex "$@"; }}
claude() {{ "$HOME/.local/bin/tui-agent-supervisor" claude "$@"; }}
grok() {{ "$HOME/.local/bin/tui-agent-supervisor" grok "$@"; }}
opencode() {{ "$HOME/.local/bin/tui-agent-supervisor" opencode "$@"; }}
{END}"""


def hook_command(agent: str) -> str:
    return f"/usr/bin/python3 {shlex.quote(str(SUPERVISOR))} hook {agent}"


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def save_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    destination = path.resolve() if path.is_symlink() else path
    mode = destination.stat().st_mode if destination.exists() else None
    temporary = destination.with_name(f".{destination.name}.tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    if mode is not None:
        os.chmod(temporary, mode)
    temporary.replace(destination)


def hook_entry(agent: str) -> dict[str, Any]:
    return {
        "hooks": [{
            "type": "command",
            "command": hook_command(agent),
            "timeout": 5,
        }]
    }


def merge_hooks(path: Path, agent: str, events: tuple[str, ...], remove: bool = False) -> None:
    config = load_json(path)
    hooks = config.setdefault("hooks", {})
    command = hook_command(agent)
    for event in events:
        entries = hooks.setdefault(event, [])
        entries[:] = [
            entry for entry in entries
            if not any(handler.get("command") == command for handler in entry.get("hooks", []))
        ]
        if not remove:
            entries.append(hook_entry(agent))
        if not entries:
            hooks.pop(event, None)
    if not hooks:
        config.pop("hooks", None)
    if remove and not config and path in {CODEX_HOOKS, GROK_HOOKS}:
        path.unlink(missing_ok=True)
    else:
        save_json(path, config)


def install_link(link: Path, target: Path) -> None:
    link.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if link.is_symlink() and link.resolve() == target.resolve():
        return
    if link.exists() or link.is_symlink():
        raise RuntimeError(f"refusing to replace existing {link}")
    link.symlink_to(target)


def remove_link(link: Path, target: Path) -> None:
    if link.is_symlink() and link.resolve() == target.resolve():
        link.unlink()


def update_aliases(remove: bool = False) -> None:
    text = ALIASES.read_text(encoding="utf-8") if ALIASES.exists() else ""
    start = text.find(BEGIN)
    end = text.find(END)
    if start >= 0 and end >= start:
        text = (text[:start] + text[end + len(END):]).strip("\n")
    if not remove:
        text = f"{text}\n\n{SHELL_BLOCK}".strip("\n")
    if remove and not text:
        ALIASES.unlink(missing_ok=True)
    else:
        ALIASES.write_text(text + "\n" if text else "", encoding="utf-8")


def install() -> None:
    SUPERVISOR.chmod(0o755)
    install_link(COMMAND_LINK, SUPERVISOR)
    install_link(OPENCODE_PLUGIN, PLUGIN)
    merge_hooks(CODEX_HOOKS, "codex", ("SessionStart", "UserPromptSubmit", "Stop"))
    merge_hooks(CLAUDE_SETTINGS, "claude", ("SessionStart", "UserPromptSubmit", "Stop", "StopFailure"))
    merge_hooks(GROK_HOOKS, "grok", ("SessionStart", "UserPromptSubmit", "Stop", "StopFailure"))
    update_aliases()
    print("Installed. New Bash shells will supervise codex, claude, grok, and opencode.")


def uninstall() -> None:
    remove_link(COMMAND_LINK, SUPERVISOR)
    remove_link(OPENCODE_PLUGIN, PLUGIN)
    merge_hooks(CODEX_HOOKS, "codex", ("SessionStart", "UserPromptSubmit", "Stop"), True)
    merge_hooks(CLAUDE_SETTINGS, "claude", ("SessionStart", "UserPromptSubmit", "Stop", "StopFailure"), True)
    merge_hooks(GROK_HOOKS, "grok", ("SessionStart", "UserPromptSubmit", "Stop", "StopFailure"), True)
    update_aliases(True)
    print("Uninstalled. Existing supervised processes were not interrupted.")


def check() -> int:
    problems = []
    if not COMMAND_LINK.is_symlink() or COMMAND_LINK.resolve() != SUPERVISOR:
        problems.append(f"missing command link: {COMMAND_LINK}")
    if not OPENCODE_PLUGIN.is_symlink() or OPENCODE_PLUGIN.resolve() != PLUGIN:
        problems.append(f"missing OpenCode plugin: {OPENCODE_PLUGIN}")
    aliases = ALIASES.read_text(encoding="utf-8") if ALIASES.exists() else ""
    if SHELL_BLOCK not in aliases:
        problems.append(f"missing shell functions: {ALIASES}")
    for path, agent, events in (
        (CODEX_HOOKS, "codex", ("SessionStart", "UserPromptSubmit", "Stop")),
        (CLAUDE_SETTINGS, "claude", ("SessionStart", "UserPromptSubmit", "Stop", "StopFailure")),
        (GROK_HOOKS, "grok", ("SessionStart", "UserPromptSubmit", "Stop", "StopFailure")),
    ):
        hooks = load_json(path).get("hooks", {})
        command = hook_command(agent)
        for event in events:
            if not any(
                any(handler.get("command") == command for handler in entry.get("hooks", []))
                for entry in hooks.get(event, [])
            ):
                problems.append(f"missing {agent} {event} hook: {path}")
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    print("Installation is complete.")
    return 0


def main() -> int:
    action = sys.argv[1] if len(sys.argv) == 2 else ""
    if action == "install":
        install()
        return 0
    if action == "uninstall":
        uninstall()
        return 0
    if action == "check":
        return check()
    print("usage: ./install.py install|uninstall|check", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
