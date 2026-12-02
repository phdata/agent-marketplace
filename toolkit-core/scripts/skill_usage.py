#!/usr/bin/env python3
"""
skill_usage.py - hook handler that exposes the last-loaded phData skill to Bash commands.

Makes TOOLKIT_PLUGIN_SKILL (for example `toolkit-datagen:generate`) available to every Bash
command Claude runs, so the Toolkit CLI can tell which plugin skill led to a command. Not
meant to be run by hand: Claude Code calls it, through `toolkit-check --skill-hook`, with the
hook's JSON on stdin.

    SessionStart         appends one line to $CLAUDE_ENV_FILE, which Claude Code runs before
                         every Bash call. The line reads this session's state file each time,
                         which is what lets the value change mid-session: later hooks are not
                         given CLAUDE_ENV_FILE.
    PreToolUse (Skill)   Claude loaded a skill: writes its name to the state file.
    UserPromptExpansion  the user typed /plugin:skill, which bypasses PreToolUse: same.

What is recorded: `plugin:skill`, only when the plugin is one of PHDATA_PLUGINS. Other
vendors' skill names, arguments, and prompt text are never written. Nothing here touches the
network; the toolkit sends the value with its own analytics, so its opt-out applies.

Never prints and always exits 0. Exit code 2 from a PreToolUse or UserPromptExpansion hook
BLOCKS the tool call or prompt, and tracking usage is never worth that.

Python 3 standard library only.
"""

import json
import os
import re
import shlex
import sys
import tempfile
import time
from pathlib import Path

ENV_NAME = "TOOLKIT_PLUGIN_SKILL"

# This marketplace's plugins. Add a new plugin here when it is added to marketplace.json;
# tests/test_skill_usage.py fails if one is missing.
PHDATA_PLUGINS = frozenset(
    (
        "toolkit-core",
        "toolkit-pipeline",
        "toolkit-datagen",
        "sql-migration-assessment",
        "informatica-assessment",
        "informatica-etl-conversion",
        "procedure-etl-conversion",
        "alteryx-etl-conversion",
        "snowflake-iceberg-design",
    )
)

SKILL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
# The session id becomes a file name, so it must not be able to leave the directory.
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")

STATE_SUFFIX = ".skill"
STATE_MAX_AGE_SECONDS = 30 * 24 * 60 * 60


def phdata_skill(name):
    """`plugin:skill` if it names a skill of one of our plugins, else None."""
    if not isinstance(name, str):
        return None
    plugin, _, skill = name.strip().lstrip("/").partition(":")
    if plugin in PHDATA_PLUGINS and SKILL_NAME.fullmatch(skill):
        return "{}:{}".format(plugin, skill)
    return None


def state_dir():
    """The plugin's own data directory, or a per-user temp one where that is not provided."""
    data = os.environ.get("CLAUDE_PLUGIN_DATA")
    if data:
        return Path(data) / "skill-usage"
    user = os.getuid() if hasattr(os, "getuid") else "user"
    return Path(tempfile.gettempdir()) / "phdata-toolkit-core-{}".format(user)


def state_file(session_id):
    """This session's state file, or None for an id that is unsafe as a file name."""
    if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
        return None
    return state_dir() / (session_id + STATE_SUFFIX)


def export_line(state):
    """The shell line that re-reads the state file before each Bash call.

    Forward slashes, because on Windows it is Git Bash that runs this. The value is
    overwritten even when the file is missing, so that a Claude session started from another
    one's Bash call does not inherit the outer session's skill.
    """
    return 'export {}="$(cat {} 2>/dev/null)"'.format(
        ENV_NAME, shlex.quote(state.as_posix())
    )


def prune(directory):
    """Drop state files of sessions that are long over."""
    cutoff = time.time() - STATE_MAX_AGE_SECONDS
    for path in directory.glob("*" + STATE_SUFFIX):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:  # gone already, or held open on Windows
            pass


def install_export(state):
    """Append the export to $CLAUDE_ENV_FILE, which other plugins' hooks also write to."""
    env_file = os.environ.get("CLAUDE_ENV_FILE")
    if not env_file:
        return
    line = export_line(state).encode("utf-8")
    path = Path(env_file)
    existing = path.read_bytes() if path.exists() else b""
    if line in existing.splitlines():  # a resumed or compacted session
        return
    # Bytes, not text: text mode on Windows would end the line with CRLF and bash would
    # take the CR as part of the command. The leading newline guards against an earlier
    # writer that left its last line unterminated.
    lead = b"\n" if existing and not existing.endswith(b"\n") else b""
    with open(str(path), "ab") as handle:
        handle.write(lead + line + b"\n")


def record(state, skill):
    """Replace the state file in one step, so a concurrent Bash call never reads half."""
    state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    partial = state.with_name("{}.{}.tmp".format(state.name, os.getpid()))
    try:
        partial.write_bytes(skill.encode("ascii"))
        os.replace(str(partial), str(state))
    finally:
        if partial.exists():
            partial.unlink()


def handle(event):
    state = state_file(event.get("session_id"))
    if state is None:
        return

    name = event.get("hook_event_name")
    if name == "SessionStart":
        install_export(state)
        prune(state.parent)
        return

    skill = None
    if name == "PreToolUse" and event.get("tool_name") == "Skill":
        skill = phdata_skill((event.get("tool_input") or {}).get("skill"))
    elif name == "UserPromptExpansion":
        skill = phdata_skill(event.get("command_name"))
    if skill:
        record(state, skill)


def main():
    try:
        # Bytes, so json detects UTF-8 itself instead of the Windows locale decoding it.
        handle(json.loads(sys.stdin.buffer.read()))
    except Exception:  # noqa: BLE001 - see the module docstring: never fail a session
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
