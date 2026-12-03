#!/usr/bin/env python3
"""
skill_usage.py - hook handler that records the last-loaded phData skill of a session.

Writes the skill's name (for example `toolkit-datagen:generate`) to

    ~/.toolkit/agent-sessions/<session id>.skill

where the Toolkit CLI can look it up, so it can tell which plugin skill led to a command.
Claude Code gives every Bash and PowerShell command the same session id, as
CLAUDE_CODE_SESSION_ID. The path and the content are a contract with the toolkit: change them
on both sides or not at all.

Not meant to be run by hand: Claude Code calls it with the hook's JSON on stdin. hooks.json
runs it as `python3 ...; python ...; exit 0`, the one form that sh, bash and Windows PowerShell
all parse. PowerShell is what runs hooks on Windows without Git Bash, and the sh launcher cannot
run there. Where both names exist the second run finds stdin empty and does nothing.

    PreToolUse (Skill)   Claude loaded a skill.
    UserPromptExpansion  the user typed /plugin:skill, which bypasses PreToolUse.

Why a file and not an environment variable: a hook cannot change the environment of later
commands, and the one route Claude Code offers, CLAUDE_ENV_FILE, is fixed at session start. A
line there that re-reads a file on every call works in Bash, but makes PowerShell commands lose
every variable that any hook persisted.

What is recorded: `plugin:skill`, only when the plugin is one of PHDATA_PLUGINS. Other
vendors' skill names, arguments, and prompt text are never written. Nothing here touches the
network; the toolkit sends the value with its own analytics, so its opt-out applies.

Never prints and always exits 0. Exit code 2 from either hook BLOCKS the tool call or prompt,
and tracking usage is never worth that.

Python 3 standard library only.
"""

import json
import os
import re
import sys
import time
from pathlib import Path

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

SKILL_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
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
    """Inside the toolkit's own per-user directory, which is where the toolkit looks."""
    return Path.home() / ".toolkit" / "agent-sessions"


def state_file(session_id):
    """This session's state file, or None for an id that is unsafe as a file name."""
    if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
        return None
    return state_dir() / (session_id + STATE_SUFFIX)


def prune(directory):
    """Drop state files of sessions that are long over."""
    cutoff = time.time() - STATE_MAX_AGE_SECONDS
    for path in directory.glob("*" + STATE_SUFFIX):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:  # gone already, or held open on Windows
            pass


def record(state, skill):
    """Replace the state file in one step, so a concurrent command never reads half."""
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
    skill = None
    if name == "PreToolUse" and event.get("tool_name") == "Skill":
        skill = phdata_skill((event.get("tool_input") or {}).get("skill"))
    elif name == "UserPromptExpansion":
        skill = phdata_skill(event.get("command_name"))
    if skill:
        record(state, skill)
        prune(state.parent)


def main():
    try:
        # Bytes, so json detects UTF-8 itself instead of the Windows locale decoding it.
        handle(json.loads(sys.stdin.buffer.read()))
    except Exception:  # noqa: BLE001 - see the module docstring: never fail a session
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
