#!/usr/bin/env python3
"""Tests for the demote.py patch in apply_skill_patches.py, against a temp copy of the installed client-corpus skill.
Run: python3 -m unittest test_apply_skill_patches   (skips when the skill is not installed)."""
import contextlib, glob, io, json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SKILLS = sorted(glob.glob(os.path.expanduser("~/.claude/plugins/synced/*/client-corpus*/skills/client-corpus")))
SKILL = SKILLS[-1] if SKILLS else None
TODAY = "2026-12-03"


def apply(skill):
    return subprocess.run([sys.executable, os.path.join(HERE, "apply_skill_patches.py"), skill], capture_output=True, text=True)


@unittest.skipUnless(SKILL and os.path.exists(os.path.join(SKILL, "scripts", "test_demote.py")), "client-corpus skill not installed")
class DemotePatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.td = tempfile.TemporaryDirectory()
        cls.skill = os.path.join(cls.td.name, "skill")
        shutil.copytree(os.path.join(SKILL, "scripts"), os.path.join(cls.skill, "scripts"))
        cls.first = apply(cls.skill)
        sys.path.insert(0, os.path.join(cls.skill, "scripts"))
        import demote, test_demote
        cls.demote, cls.td_mod = demote, test_demote

    @classmethod
    def tearDownClass(cls):
        sys.path.remove(os.path.join(cls.skill, "scripts"))
        cls.td.cleanup()

    def kb(self, version_line, corpus_version):
        k = self.td_mod.Kb()
        self.addCleanup(k.td.cleanup)
        k.write("current-state.md", self.td_mod.big_current_state().replace(
            "Version: 4 · 2026-11-01 · supersedes v3 · maintained by client-corpus", version_line))
        k.write("source-manifest.json", '{\n  "corpus_version": %d,\n  "sources": [1, 2]\n}\n' % corpus_version)
        return k

    def apply_moves(self, k):
        stand = "## 1. Where things stand\nConclusions: 60 facts recorded between 2026-10-01 and 2026-10-28, up to $60,000.\n"
        spec = {"moves": [{"heading": "2. Board register", "dest": "board-register.md"}],
                "rewrites": [{"heading": "1. Where things stand", "text": stand}], "header_banners": True}
        return k.run("apply", "--kb", k.kb, "--file", "current-state.md", "--moves", k.moves(spec),
                     "--run-id", "run-t", "--today", TODAY, "--min-retain", "0.0")

    def test_patch_applies_once_and_is_idempotent(self):
        self.assertEqual(self.first.returncode, 0, self.first.stderr)
        again = apply(self.skill)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("already applied", again.stdout)

    def test_a_date_style_line_bumps_the_version_not_the_year(self):
        k = self.kb("Version: 2026-08-21 v2 · supersedes v1 (2026-08-21, archived) · maintained by client-corpus", 2)
        code, out = self.apply_moves(k)
        self.assertEqual(code, 0, out)
        new = k.read("current-state.md")
        self.assertIn("Version: 3 · %s · supersedes v2 (2026-08-21, archived)" % TODAY, new)
        self.assertNotIn("2027", new)
        self.assertIn('"corpus_version": 3', k.read("source-manifest.json"))
        self.assertTrue(os.path.exists(os.path.join(k.kb, "archive", "current-state 2026-08-21 v2.md")))

    def test_the_numbered_shape_still_works_and_corrects_the_supersedes_date(self):
        k = self.kb("Version: 4 · 2026-11-01 · supersedes v3 (2026-08-21, archived) · maintained by client-corpus", 4)
        code, out = self.apply_moves(k)
        self.assertEqual(code, 0, out)
        self.assertIn("Version: 5 · %s · supersedes v4 (2026-11-01, archived)" % TODAY, k.read("current-state.md"))
        self.assertIn('"corpus_version": 5', k.read("source-manifest.json"))

    def test_a_version_line_it_cannot_read_is_refused_not_guessed(self):
        k = self.kb("Version: 2026-08-21 · maintained by client-corpus", 2)
        before = k.read("current-state.md")
        code, out = self.apply_moves(k)
        self.assertNotEqual(code, 0)
        self.assertEqual(out.get("reason"), "malformed-version-line")
        self.assertEqual(k.read("current-state.md"), before)
        self.assertIn('"corpus_version": 2', k.read("source-manifest.json"))


if __name__ == "__main__":
    unittest.main()
