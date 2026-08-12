#!/usr/bin/env python3

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

import tui_agent_supervisor as supervisor


class SupervisorTest(unittest.TestCase):
    def test_refuses_symlinked_runtime_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory_name:
            directory = Path(directory_name)
            victim = directory / "victim"
            victim.mkdir(mode=0o755)
            runtime_root = directory / "runtime"
            runtime_root.symlink_to(victim)
            binary = directory / "codex"
            binary.write_text("#!/bin/sh\n", encoding="utf-8")
            binary.chmod(0o755)

            with mock.patch.object(supervisor, "binary_for", return_value=str(binary)), \
                 mock.patch.object(supervisor, "RUNTIME_ROOT", runtime_root):
                with self.assertRaisesRegex(SystemExit, "refusing unsafe runtime dir"):
                    supervisor.supervise("codex", [])
            self.assertEqual(victim.stat().st_mode & 0o777, 0o755)

    def test_session_start_does_not_claim_idle_during_compaction(self) -> None:
        session_id, idle, cwd = supervisor.event_state("codex", {
            "hook_event_name": "SessionStart",
            "session_id": "session-123",
            "cwd": "/project",
            "source": "compact",
        })
        self.assertEqual((session_id, idle, cwd), ("session-123", None, "/project"))

    def test_sigterm_before_spawn_does_not_launch_child(self) -> None:
        with tempfile.TemporaryDirectory() as directory_name:
            directory = Path(directory_name)
            binary = directory / "codex"
            binary.write_text("#!/bin/sh\ntouch \"$TEST_LAUNCHED\"\n", encoding="utf-8")
            binary.chmod(0o755)
            calls = 0

            def binary_for(_agent: str) -> str:
                nonlocal calls
                calls += 1
                if calls == 2:
                    os.kill(os.getpid(), supervisor.signal.SIGTERM)
                return str(binary)

            launched = directory / "launched"
            with mock.patch.object(supervisor, "binary_for", binary_for), \
                 mock.patch.object(supervisor, "RUNTIME_ROOT", directory / "runtime"), \
                 mock.patch.dict(os.environ, {"TEST_LAUNCHED": str(launched)}):
                self.assertEqual(supervisor.supervise("codex", []), 143)
            self.assertFalse(launched.exists())

    def test_sticky_options_do_not_repeat_prompt(self) -> None:
        self.assertEqual(
            supervisor.sticky_options("claude", ["--dangerously-skip-permissions", "fix it"]),
            ["--dangerously-skip-permissions"],
        )
        self.assertEqual(
            supervisor.sticky_options("codex", ["--model", "gpt-test", "do work"]),
            ["--model", "gpt-test"],
        )
        self.assertEqual(
            supervisor.sticky_options("codex", ["--image", "once.png", "describe it"]),
            [],
        )
        self.assertEqual(
            supervisor.sticky_options("grok", ["--worktree", "feature", "build it"]),
            [],
        )

    def test_binary_change_reloads_exact_session(self) -> None:
        with tempfile.TemporaryDirectory() as directory_name:
            directory = Path(directory_name)
            launcher = directory / "codex"
            ready = directory / "ready"
            stop = directory / "stop"
            resumed = directory / "resumed.json"
            first = directory / "codex-v1"
            second = directory / "codex-v2"
            project = Path(__file__).resolve().parent

            first_source = """\
                #!/usr/bin/env python3
                import json, os, subprocess, sys, time
                from pathlib import Path

                supervisor = os.environ["TEST_SUPERVISOR"]
                def event(name):
                    subprocess.run(
                        [sys.executable, supervisor, "hook", "codex"],
                        input=json.dumps({
                            "hook_event_name": name,
                            "session_id": "session-123",
                            "cwd": os.environ["TEST_GONE"] if name == "Stop" else os.getcwd(),
                        }),
                        text=True,
                        check=True,
                        env=os.environ,
                        stdout=subprocess.DEVNULL,
                    )

                event("SessionStart")
                event("UserPromptSubmit")
                Path(os.environ["TEST_READY"]).touch()
                while not Path(os.environ["TEST_STOP"]).exists():
                    time.sleep(0.05)
                event("Stop")
                time.sleep(30)
            """
            second_source = """\
                #!/usr/bin/env python3
                import json, os, sys
                from pathlib import Path
                Path(os.environ["TEST_RESUMED"]).write_text(json.dumps({
                    "args": sys.argv[1:],
                    "cwd": os.getcwd(),
                }))
            """
            first.write_text(textwrap.dedent(first_source), encoding="utf-8")
            second.write_text(textwrap.dedent(second_source), encoding="utf-8")
            first.chmod(0o755)
            second.chmod(0o755)
            launcher.symlink_to(first)

            environment = os.environ.copy()
            environment.update({
                "TEST_READY": str(ready),
                "TEST_STOP": str(stop),
                "TEST_RESUMED": str(resumed),
                "TEST_GONE": str(directory / "removed-worktree"),
                "TEST_SUPERVISOR": str(project / "tui_agent_supervisor.py"),
                "TUI_AGENT_SUPERVISOR_CODEX_BIN": str(launcher),
                "XDG_RUNTIME_DIR": str(directory / "runtime"),
            })
            process = subprocess.Popen(
                [sys.executable, str(project / "tui_agent_supervisor.py"), "codex"],
                cwd=directory,
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                deadline = time.monotonic() + 5
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(ready.exists(), "fake agent did not reach idle")

                launcher.unlink()
                launcher.symlink_to(second)
                time.sleep(0.6)
                self.assertIsNone(process.poll(), "agent reloaded during an active turn")
                self.assertFalse(resumed.exists())
                stop.touch()

                self.assertEqual(process.wait(timeout=10), 0)
                result = json.loads(resumed.read_text())
                self.assertEqual(result["args"], ["resume", "session-123"])
                self.assertEqual(result["cwd"], str(Path.home()))
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)
                if process.stderr:
                    process.stderr.close()


if __name__ == "__main__":
    unittest.main()
