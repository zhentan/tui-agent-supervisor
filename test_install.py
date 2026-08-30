#!/usr/bin/env python3

import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import install


class InstallTest(unittest.TestCase):
    def test_installed_hook_requires_a_python_executable(self) -> None:
        with tempfile.TemporaryDirectory() as directory_name:
            directory = Path(directory_name)
            alternate_python = directory / "python3"
            alternate_python.symlink_to(sys.executable)
            tail = [str(install.SUPERVISOR), "hook", "codex"]

            self.assertTrue(install.is_installed_supervisor_hook(
                shlex.join([str(alternate_python), *tail]), "codex"
            ))
            self.assertFalse(install.is_installed_supervisor_hook(
                shlex.join(["/usr/bin/false", *tail]), "codex"
            ))
            self.assertFalse(install.is_installed_supervisor_hook(
                shlex.join([str(directory / "missing/python3"), *tail]), "codex"
            ))
            self.assertFalse(install.is_installed_supervisor_hook(
                shlex.join([str(alternate_python), "-I", *tail]), "codex"
            ))

    def test_atomic_write_preserves_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as directory_name:
            directory = Path(directory_name)
            target = directory / "target"
            target.write_text("old\n", encoding="utf-8")
            link = directory / "link"
            link.symlink_to(target)

            install.atomic_write_text(link, "new\n")

            self.assertTrue(link.is_symlink())
            self.assertEqual(target.read_text(), "new\n")
            self.assertFalse((directory / ".target.tmp").exists())

    def test_install_is_idempotent_and_uninstall_preserves_user_files(self) -> None:
        project = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as directory_name:
            home = Path(directory_name)
            bashrc = home / ".bashrc"
            zsh_source = home / "zsh-source"
            zshrc = home / "zsh/.zshrc"
            aliases = home / ".bash_aliases"
            bashrc.write_text("# user bash config\n", encoding="utf-8")
            zshrc.parent.mkdir()
            zsh_source.write_text("# user zsh config\n", encoding="utf-8")
            zshrc.symlink_to(zsh_source)
            aliases.write_text(
                "# user alias\n# >>> tui-agent-supervisor >>>\nold wrapper\n"
                "# <<< tui-agent-supervisor <<<\n",
                encoding="utf-8",
            )
            environment = os.environ.copy()
            environment.update({
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / "config"),
                "ZDOTDIR": str(home / "zsh"),
            })

            hooks = home / ".codex/hooks.json"
            hooks.parent.mkdir()
            legacy_hook = (
                f"/opt/legacy/bin/python3 "
                f"{shlex.quote(str(project / 'tui_agent_supervisor.py'))} hook codex"
            )
            hooks.write_text(json.dumps({"hooks": {"SessionStart": [
                {"hooks": [{"command": legacy_hook}]},
                {"hooks": [{"command": "keep-me"}]},
            ]}}), encoding="utf-8")

            fish = home / "config/fish/functions/codex.fish"
            fish.parent.mkdir(parents=True)
            fish.write_text("function codex; echo custom; end\n", encoding="utf-8")

            def run(action: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, str(project / "install.py"), action],
                    env=environment,
                    text=True,
                    capture_output=True,
                    check=False,
                )

            self.assertNotEqual(run("install").returncode, 0)
            self.assertFalse((home / ".local/bin/tui-agent-supervisor").exists())
            self.assertEqual(fish.read_text(), "function codex; echo custom; end\n")
            fish.unlink()

            self.assertEqual(run("install").returncode, 0)
            self.assertEqual(run("install").returncode, 0)
            alternate_python = home / "bin/python3"
            alternate_python.parent.mkdir()
            alternate_python.symlink_to(sys.executable)
            hook_config = json.loads(hooks.read_text())
            installed_handler = hook_config["hooks"]["SessionStart"][-1]["hooks"][0]
            installed_command = shlex.split(installed_handler["command"])
            installed_handler["command"] = shlex.join(
                [str(alternate_python), *installed_command[1:]]
            )
            hooks.write_text(json.dumps(hook_config), encoding="utf-8")
            checked = run("check")
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertEqual(bashrc.read_text().count("# >>> tui-agent-supervisor >>>"), 1)
            self.assertEqual(zshrc.read_text().count("# >>> tui-agent-supervisor >>>"), 1)
            self.assertEqual(aliases.read_text(), "# user alias\n")
            commands = [
                handler["command"]
                for entry in json.loads(hooks.read_text())["hooks"]["SessionStart"]
                for handler in entry["hooks"]
            ]
            self.assertNotIn(legacy_hook, commands)
            self.assertEqual(commands.count("keep-me"), 1)
            for agent in ("codex", "claude", "grok", "opencode"):
                function = home / "config/fish/functions" / f"{agent}.fish"
                self.assertIn(f"function {agent}\n", function.read_text())
                self.assertIn(" $argv\n", function.read_text())

            self.assertEqual(run("uninstall").returncode, 0)
            self.assertEqual(bashrc.read_text(), "# user bash config\n")
            self.assertTrue(zshrc.is_symlink())
            self.assertEqual(zsh_source.read_text(), "# user zsh config\n")
            self.assertEqual(aliases.read_text(), "# user alias\n")
            self.assertFalse((home / "config/fish/functions/codex.fish").exists())


if __name__ == "__main__":
    unittest.main()
