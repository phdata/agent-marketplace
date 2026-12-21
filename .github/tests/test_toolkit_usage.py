"""
Unit tests for .github/scripts/toolkit_usage.py. Standard library only; run from anywhere with

    python3 -m unittest discover -s .github/tests
"""

import io
import json
import os
import shutil
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import toolkit_usage as tu  # noqa: E402


def md(text):
    return [(line, argv) for line, argv in tu.scan_markdown(textwrap.dedent(text))]


class Markdown(unittest.TestCase):
    def test_bash_fence(self):
        found = md("""\
            Run it:

            ```bash
            toolkit ds exec prod --file=q.sql 2>&1 | tee out.log
            $ toolkit init
            TOOLKIT_PROJECT_HOME=/p toolkit ds scan prod && toolkit agent discovery prod
            names=$(toolkit ds list); echo "$names"
            ```
            """)
        self.assertEqual(found, [
            (4, ["ds", "exec", "prod", "--file=q.sql"]),
            (5, ["init"]),
            (6, ["ds", "scan", "prod"]),
            (6, ["agent", "discovery", "prod"]),
            (7, ["ds", "list"]),
        ])

    def test_continuation_comment_and_placeholders(self):
        found = md("""\
            ```
            toolkit ds scan <source-ds> \\
                --filter 'PROD.FIN.*' \\
                --filter "$EXTRA"   # one per schema
            ```
            """)
        self.assertEqual(found, [(2, ["ds", "scan", "<source-ds>", "--filter", "PROD.FIN.*",
                                      "--filter", "$EXTRA"])])

    def test_powershell_continuation(self):
        found = md("```powershell\ntoolkit ds exec prod `\n  --file q.sql\n```\n")
        self.assertEqual(found, [(2, ["ds", "exec", "prod", "--file", "q.sql"])])

    def test_non_shell_fences_are_skipped(self):
        self.assertEqual(md("```yaml\ncmd: toolkit ds exec\n```\n```text\ntoolkit ds x\n```\n"), [])

    def test_toolkit_not_in_command_position(self):
        self.assertEqual(md("```bash\necho toolkit ds exec\ncd toolkit && ls\n```\n"), [])

    def test_inline_spans(self):
        found = md("""\
            The toolkit writes the rows; see `toolkit.conf` and `toolkit`.
            Then run `toolkit ds exec prod --format json` or `$ toolkit init`.
            A span that wraps: `toolkit agent discovery
            prod --resolve` works too.
            """)
        self.assertEqual(found, [
            (2, ["ds", "exec", "prod", "--format", "json"]),
            (2, ["init"]),
            (3, ["agent", "discovery", "prod", "--resolve"]),
        ])

    def test_unbalanced_quote_falls_back(self):
        self.assertEqual(md("Use `toolkit ds exec it's`.\n"), [(1, ["ds", "exec", "it's"])])


class Python(unittest.TestCase):
    def test_argv_lists(self):
        found = tu.scan_python(textwrap.dedent('''\
            """Reads what `toolkit ds lineage <ds>` wrote."""
            NAMES = ["toolkit", "toolkit.bat"]
            run(["toolkit", "init"])
            run([shutil.which("toolkit") or "toolkit", "ds", "list", wanted])
            run([str(binary), "admin", "shell"])
            run(["java", "-version"])
            '''))
        self.assertEqual(sorted(found), [
            (1, ["ds", "lineage", "<ds>"]),
            (3, ["init"]),
            (4, ["ds", "list", "<wanted>"]),
            (5, ["admin", "shell"]),
        ])


class Files(unittest.TestCase):
    def setUp(self):
        quiet = redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.root), True)
        plugin = self.root / "plug"
        (plugin / "skills" / "go").mkdir(parents=True)
        (plugin / "evals").mkdir()
        (plugin / "toolkit.json").write_text('{"version": "*"}')
        (plugin / "skills" / "go" / "SKILL.md").write_text(
            "```bash\ntoolkit ds exec prod --file q.sql\ntoolkit init\n```\n")
        (plugin / "README.md").write_text("`toolkit ds scan x`\n")
        (plugin / "evals" / "case.md").write_text("`toolkit ds scan x`\n")
        (self.root / "no-toolkit").mkdir()
        self.plugin = plugin

    def test_write_then_check(self):
        self.assertEqual(tu.main(["--root", str(self.root)]), 0)
        usage = json.loads((self.plugin / "toolkit-usage.json").read_text())
        self.assertEqual(usage["schemaVersion"], 1)
        self.assertEqual(usage["commands"], {
            # Leading bare words include the positional `prod`; the checker sorts that out.
            "ds exec prod": {"flags": ["--file"], "uses": [
                {"args": ["--file", "q.sql"], "at": "skills/go/SKILL.md:2"}]},
            "init": {"flags": [], "uses": [{"args": [], "at": "skills/go/SKILL.md:3"}]},
        })
        self.assertFalse(os.path.exists(self.root / "no-toolkit" / "toolkit-usage.json"))
        self.assertEqual(tu.main(["--root", str(self.root), "--check"]), 0)

        with open(self.plugin / "skills" / "go" / "SKILL.md", "a") as f:
            f.write("`toolkit ds scan prod`\n")
        self.assertEqual(tu.main(["--root", str(self.root), "--check"]), 1)

    def test_check_without_file(self):
        self.assertEqual(tu.main(["--root", str(self.root), "--check"]), 1)


if __name__ == "__main__":
    unittest.main()
