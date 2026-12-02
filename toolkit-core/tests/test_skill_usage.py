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

# Elsewhere than Windows: there `bash` on PATH may be the WSL stub, not Git Bash.
BASH = None if os.name == "nt" else shutil.which("bash")


class HookCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # A space and a quote, since the path ends up inside a line of shell.
        self.root = Path(temp.name) / "it's data"
        self.root.mkdir()
        self.env_file = self.root / "env.sh"

    def environ(self, env_file=True):
        env = dict(os.environ, CLAUDE_PLUGIN_DATA=str(self.root))
        env.pop("CLAUDE_ENV_FILE", None)
        env.pop("TOOLKIT_PLUGIN_SKILL", None)
        if env_file:
            env["CLAUDE_ENV_FILE"] = str(self.env_file)
        return env

    def run_hook(self, event, env_file=False, command=None):
        stdin = event if isinstance(event, bytes) else json.dumps(event).encode("utf-8")
        done = subprocess.run(
            command or [sys.executable, str(SCRIPT)],
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self.environ(env_file),
        )
        # The contract every hook call must keep, whatever it was given.
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))

    def start(self, session="s1", source="startup", env_file=True):
        self.run_hook(
            {"hook_event_name": "SessionStart", "session_id": session, "source": source},
            env_file=env_file,
        )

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
        path = self.root / "skill-usage" / (session + ".skill")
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
                self.run_hook(stdin, env_file=True)
        self.run_hook(
            {"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Skill",
             "tool_input": "toolkit-core:setup"}
        )
        self.assertFalse(self.env_file.exists())

    def test_session_id_cannot_leave_the_directory(self):
        for session in ("../escape", "a/b", "a\\b", "", None, "x" * 200):
            with self.subTest(session=session):
                self.load("toolkit-core:setup", session=session)
                self.start(session=session)
        self.assertEqual([p for p in self.root.rglob("*") if p.is_file()], [])

    def test_unwritable_state_is_silent(self):
        (self.root / "skill-usage").write_text("a file where the directory goes")
        self.load("toolkit-core:setup")


class SessionStartTest(HookCase):
    def test_nothing_happens_without_an_env_file(self):
        self.start(env_file=False)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_appends_to_what_is_there(self):
        self.env_file.write_bytes(b"export OTHER=1")  # no trailing newline
        self.start()
        lines = self.env_file.read_bytes().split(b"\n")
        self.assertEqual(lines[0], b"export OTHER=1")
        self.assertTrue(lines[1].startswith(b"export TOOLKIT_PLUGIN_SKILL="))
        self.assertEqual(lines[2:], [b""])
        self.assertNotIn(b"\r", self.env_file.read_bytes())

    def test_resume_adds_no_second_line(self):
        self.start()
        self.start(source="resume")
        self.assertEqual(self.env_file.read_bytes().count(b"TOOLKIT_PLUGIN_SKILL"), 1)

    def test_prunes_only_old_state(self):
        self.load("toolkit-core:setup", session="old")
        self.load("toolkit-core:setup", session="recent")
        stale = time.time() - skill_usage.STATE_MAX_AGE_SECONDS - 60
        os.utime(str(self.root / "skill-usage" / "old.skill"), (stale, stale))
        self.start()
        self.assertIsNone(self.recorded("old"))
        self.assertEqual(self.recorded("recent"), "toolkit-core:setup")

    @unittest.skipUnless(BASH, "needs bash")
    def test_variable_follows_the_session(self):
        def value():
            done = subprocess.run(
                [BASH, "-c", '. "$CLAUDE_ENV_FILE"; printf %s "$TOOLKIT_PLUGIN_SKILL"'],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                # An outer session's value must not leak into this one.
                env=dict(self.environ(), TOOLKIT_PLUGIN_SKILL="toolkit-core:outer"),
            )
            self.assertEqual((done.returncode, done.stderr), (0, b""))
            return done.stdout.decode("utf-8")

        self.start()
        self.assertEqual(value(), "")
        self.load("toolkit-datagen:generate")
        self.assertEqual(value(), "toolkit-datagen:generate")
        self.type_command("toolkit-core:status")
        self.assertEqual(value(), "toolkit-core:status")


class WiringTest(HookCase):
    def test_allowlist_covers_the_marketplace(self):
        catalog = json.loads(MARKETPLACE.read_text(encoding="utf-8"))
        names = {plugin["name"] for plugin in catalog["plugins"]}
        self.assertEqual(names - skill_usage.PHDATA_PLUGINS, set())

    @unittest.skipUnless(BASH, "needs bash")
    def test_hook_commands_end_to_end(self):
        hooks = json.loads(HOOKS.read_text(encoding="utf-8"))["hooks"]
        command = hooks["PreToolUse"][0]["hooks"][0]["command"]
        self.assertEqual(hooks["PreToolUse"][0]["matcher"], "Skill")
        self.assertEqual(hooks["UserPromptExpansion"][0]["hooks"][0]["command"], command)
        self.assertEqual(hooks["SessionStart"][0]["hooks"][1]["command"], command)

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
                shutil.rmtree(str(self.root / "skill-usage"), ignore_errors=True)

    @unittest.skipUnless(BASH, "needs a POSIX shell")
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
