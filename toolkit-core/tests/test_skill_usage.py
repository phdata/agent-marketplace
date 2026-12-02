"""
Unit tests for scripts/skill_usage.py and the hooks that call it. Standard library only; run
from anywhere with

    python3 -m unittest discover -s toolkit-core/tests

Most tests run the script as Claude Code does: a subprocess with the hook's JSON on stdin.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN / "scripts" / "skill_usage.py"
LAUNCHER = PLUGIN / "scripts" / "toolkit-check"
HOOKS = PLUGIN / "hooks" / "hooks.json"
MARKETPLACE = PLUGIN.parent / ".claude-plugin" / "marketplace.json"

sys.dont_write_bytecode = True
sys.path.insert(0, str(PLUGIN / "scripts"))
import skill_usage  # noqa: E402


def find_bash():
    """The bash Claude Code runs hooks with: on Windows, the one that came with Git.

    Not whatever `bash` is on PATH there, which may be the WSL stub.
    """
    if os.name != "nt":
        return shutil.which("bash")
    # git may be in <Git>/cmd, <Git>/bin or, when run from Git Bash, <Git>/mingw64/bin.
    for parent in Path(shutil.which("git") or "").parents:
        bash = parent / "bin" / "bash.exe"
        if bash.is_file():
            return str(bash)
    return None


BASH = find_bash()


class HookCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "a home"
        self.root.mkdir()
        self.env_file = Path(temp.name) / "env.sh"
        # Spelled out rather than taken from the script: the toolkit reads this same path.
        self.states = self.root / ".toolkit" / "agent-sessions"

    def run_hook(self, event, command=None):
        stdin = event if isinstance(event, bytes) else json.dumps(event).encode("utf-8")
        done = subprocess.run(
            command or [sys.executable, str(SCRIPT)],
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=dict(
                os.environ,
                HOME=str(self.root),  # what Path.home() reads, and its Windows equivalent
                USERPROFILE=str(self.root),
                CLAUDE_ENV_FILE=str(self.env_file),
            ),
        )
        # The contract every hook call must keep, whatever it was given.
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))
        # One line there that is not a plain assignment costs PowerShell every variable.
        self.assertFalse(self.env_file.exists())

    def load(self, skill, session="s1", tool="Skill"):
        self.run_hook(
            {
                "hook_event_name": "PreToolUse",
                "session_id": session,
                "tool_name": tool,
                "tool_input": {"skill": skill, "args": "SECRET-ARGS"},
            }
        )

    def type_command(self, command, session="s1"):
        self.run_hook(
            {
                "hook_event_name": "UserPromptExpansion",
                "session_id": session,
                "expansion_type": "slash_command",
                "command_name": command,
                "command_args": "SECRET-ARGS",
                "prompt": "/{} SECRET-ARGS".format(command),
            }
        )

    def recorded(self, session="s1"):
        path = self.states / (session + ".skill")
        return path.read_text(encoding="utf-8") if path.exists() else None


class RecordingTest(HookCase):
    def test_model_invoked_skill(self):
        self.load("toolkit-datagen:generate")
        self.assertEqual(self.recorded(), "toolkit-datagen:generate")

    def test_typed_skill(self):
        self.type_command("toolkit-core:status")
        self.assertEqual(self.recorded(), "toolkit-core:status")

    def test_latest_skill_wins(self):
        self.load("toolkit-datagen:generate")
        self.type_command("toolkit-core:status")
        self.assertEqual(self.recorded(), "toolkit-core:status")

    def test_other_skills_are_not_recorded(self):
        for name in (
            "acme:deploy",
            "toolkit-core-extras:setup",
            "x-toolkit-core:setup",
            "generate",
            "toolkit-core",
            "toolkit-core:",
            "toolkit-core:setup now",
            "toolkit-core:setup\nSECRET",
            "toolkit-core:a:b",
            "",
            None,
            7,
        ):
            with self.subTest(name=name):
                self.load(name)
                self.assertIsNone(self.recorded())
        self.type_command("acme:deploy")
        self.assertIsNone(self.recorded())

    def test_other_skill_leaves_the_last_phdata_skill(self):
        self.load("toolkit-datagen:generate")
        self.load("acme:deploy")
        self.assertEqual(self.recorded(), "toolkit-datagen:generate")

    def test_other_tools_are_ignored(self):
        self.load("toolkit-core:setup", tool="Bash")
        self.assertIsNone(self.recorded())

    def test_sessions_do_not_mix(self):
        self.load("toolkit-datagen:generate", session="one")
        self.load("toolkit-core:setup", session="two")
        self.assertEqual(self.recorded("one"), "toolkit-datagen:generate")
        self.assertEqual(self.recorded("two"), "toolkit-core:setup")

    def test_only_the_name_is_stored(self):
        self.load("toolkit-datagen:generate")
        self.type_command("toolkit-core:status")
        files = [p for p in self.root.rglob("*") if p.is_file()]
        self.assertEqual([p.name for p in files], ["s1.skill"])
        self.assertEqual(files[0].read_bytes(), b"toolkit-core:status")


class RobustnessTest(HookCase):
    def test_bad_input_is_silent_and_exits_zero(self):
        for stdin in (b"", b"not json", b"[]", b"null", b"\xff\xfe\x00", b"{}"):
            with self.subTest(stdin=stdin):
                self.run_hook(stdin)
        self.run_hook(
            {"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Skill",
             "tool_input": "toolkit-core:setup"}
        )
        self.assertEqual(list(self.root.iterdir()), [])

    def test_session_id_cannot_leave_the_directory(self):
        for session in ("../escape", "a/b", "a\\b", "", None, "x" * 200):
            with self.subTest(session=session):
                self.load("toolkit-core:setup", session=session)
                self.type_command("toolkit-core:setup", session=session)
        self.assertEqual([p for p in self.root.rglob("*") if p.is_file()], [])

    def test_unwritable_state_is_silent(self):
        (self.root / ".toolkit").write_text("a file where the directory goes")
        self.load("toolkit-core:setup")


class PruneTest(HookCase):
    def test_prunes_only_old_state(self):
        self.load("toolkit-core:setup", session="old")
        self.load("toolkit-core:setup", session="recent")
        stale = time.time() - skill_usage.STATE_MAX_AGE_SECONDS - 60
        os.utime(str(self.states / "old.skill"), (stale, stale))
        self.load("toolkit-core:setup", session="new")
        self.assertIsNone(self.recorded("old"))
        self.assertEqual(self.recorded("recent"), "toolkit-core:setup")
        self.assertEqual(self.recorded("new"), "toolkit-core:setup")


class WiringTest(HookCase):
    def test_allowlist_covers_the_marketplace(self):
        catalog = json.loads(MARKETPLACE.read_text(encoding="utf-8"))
        names = {plugin["name"] for plugin in catalog["plugins"]}
        self.assertEqual(names - skill_usage.PHDATA_PLUGINS, set())

    def test_a_failing_hook_never_blocks(self):
        # On Windows without Git Bash, Claude Code runs these in PowerShell, where they cannot
        # parse, and a failed PreToolUse hook blocks EVERY skill unless it says otherwise.
        hooks = json.loads(HOOKS.read_text(encoding="utf-8"))["hooks"]
        for event in ("PreToolUse", "UserPromptExpansion"):
            for group in hooks[event]:
                for hook in group["hooks"]:
                    with self.subTest(event=event):
                        self.assertEqual(hook.get("onFailure"), "continue")

    @unittest.skipUnless(BASH, "needs bash (Git Bash on Windows)")
    def test_hook_commands_end_to_end(self):
        hooks = json.loads(HOOKS.read_text(encoding="utf-8"))["hooks"]
        command = hooks["PreToolUse"][0]["hooks"][0]["command"]
        self.assertEqual(hooks["PreToolUse"][0]["matcher"], "Skill")
        self.assertEqual(hooks["UserPromptExpansion"][0]["hooks"][0]["command"], command)

        event = {
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "tool_name": "Skill",
            "tool_input": {"skill": "toolkit-core:setup"},
        }
        for root, expected in ((PLUGIN, "toolkit-core:setup"), (self.root, None)):
            # The second root has no scripts at all: still silent, still exit 0.
            with self.subTest(root=root):
                line = 'CLAUDE_PLUGIN_ROOT="$1"; ' + command
                self.run_hook(event, command=[BASH, "-c", line, "hook", str(root)])
                self.assertEqual(self.recorded(), expected)
                shutil.rmtree(str(self.states), ignore_errors=True)

    @unittest.skipIf(os.name == "nt", "needs /bin/sh")
    def test_launcher_is_silent_without_python(self):
        done = subprocess.run(
            ["/bin/sh", str(LAUNCHER), "--skill-hook"],
            input=b"{}",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": str(self.root)},
        )
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))


if __name__ == "__main__":
    unittest.main()
