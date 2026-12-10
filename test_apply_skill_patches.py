#!/usr/bin/env python3
"""Tests for the demote.py and already-applied patches in apply_skill_patches.py, against a temp copy of the installed client-corpus skill.
Run: python3 -m unittest test_apply_skill_patches   (skips when the skill is not installed)."""
import contextlib, glob, io, json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SKILLS = sorted(glob.glob(os.path.expanduser("~/.claude/plugins/synced/*/client-corpus*/skills/client-corpus")))
SKILL = SKILLS[-1] if SKILLS else None
TODAY = "2026-12-03"
sys.path.insert(0, HERE)
import apply_skill_patches as APS  # noqa: E402


def unpatched(src):
    """The installed skill is patched in place by container-setup.sh, so reverse the already-applied patch to get the
    pristine file these tests need. A file that was never patched comes back unchanged."""
    return (src.replace(APS.APPLIED_HELPER + APS.APPLIED_ANCHOR_DEF, APS.APPLIED_ANCHOR_DEF, 1)
               .replace(APS.APPLIED_CALL_NEW, APS.APPLIED_ANCHOR_CALL, 1)
               .replace(APS.APPLIED_INIT_NEW, APS.APPLIED_INIT_OLD, 1)
               .replace(APS.APPLIED_OUT_NEW, APS.APPLIED_OUT_OLD, 1))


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


CS_V4 = "# Acme: Current State\nVersion: 4 \u00b7 2026-11-01 \u00b7 supersedes v3\n\n## Engagement\nBuild.\n"
CL0 = "# Acme: Changelog\nAppend-only, newest first.\n\n## 2026-11-01 \u2014 a@x.com (session)\n- opened 09:00 \u00b7 closed 10:00\n- first\n"
IDENT = "2026-11-17-aayushb-1630"
ROWS = [{"type": "drive", "id": "d%d" % i, "title": "Doc%d.docx" % i, "location": "Docs", "modifiedTime": "2026-11-10T00:00:00Z",
         "ingested": "2026-11-17"} for i in (1, 2)]
SUMMARY = "Folded the board pack into the engagement picture."
REG = {"file": "decision-register.md", "text": "- D9: adopt the phased plan."}
MARKER = "open-aayushb-2026-11-17-1500.md"


@unittest.skipUnless(SKILL and os.path.exists(os.path.join(SKILL, "scripts", "sync.py")), "client-corpus skill not installed")
class AlreadyAppliedPatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.td = tempfile.TemporaryDirectory()
        cls.skill = os.path.join(cls.td.name, "skill")
        shutil.copytree(SKILL, cls.skill)
        cls.first = apply(cls.skill)
        cls.sync_py = os.path.join(cls.skill, "scripts", "sync.py")
        sys.path.insert(0, os.path.join(cls.skill, "scripts"))
        import sync
        cls.sync = sync

    @classmethod
    def tearDownClass(cls):
        sys.path.remove(os.path.join(cls.skill, "scripts"))
        cls.td.cleanup()

    def delta(self, **kw):
        d = {"member": "aayushb@x.com", "date": "2026-11-17", "closed_at": "2026-11-17T03:30:00Z", "summary": SUMMARY,
             "marker": MARKER, "current_state": {"content": CS_V4}, "manifest_rows": ROWS, "register_appends": [REG],
             "session_log": {"slug": "board-pack", "did": "x"}}
        d.update(kw)
        return d

    def kb(self, live_rows=ROWS, changelog=True, delta=None, two_parts=True, names_id=False):
        """A KB where the delta was folded in by hand: live v4, entry in the changelog, rows, register, session log, open marker."""
        S = self.sync
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        kb = td.name
        delta = delta or self.delta()
        cl = CL0
        if changelog:
            entry = "## 2026-11-17 \u2014 aayushb@x.com (session)\n- %s\n- Changed: current-state v4 (1,000 \u2192 1,100 bytes)\n" % SUMMARY
            if names_id:
                entry = "## 2026-11-25 \u2014 maintainer (tidy)\n- Folded in %s by hand.\n" % IDENT
            cl = CL0.split("\n## ", 1)[0] + "\n" + entry + "\n## " + CL0.split("\n## ", 1)[1]
        man = {"client": "Acme", "schema_version": 2, "corpus_version": 4, "last_activity": "2026-11-17", "sources": [dict(r) for r in live_rows]}
        files = {"now.md": "# Acme: Now\n", "current-state.md": CS_V4, "changelog.md": cl, "source-manifest.json": S.dump_manifest(man),
                 "decision-register.md": "# Decision register\n\n## Added 2026-11-17\n\n" + REG["text"] + "\n",
                 "session-logs/2026-11-17-aayushb-board-pack.md": "# log\n", "session-logs/" + MARKER: "opened 2026-11-17 15:00\n"}
        for n, t in files.items():
            os.makedirs(os.path.dirname(os.path.join(kb, n)), exist_ok=True)
            open(os.path.join(kb, n), "w", encoding="utf-8").write(t)
        if two_parts:
            base = {k: v for k, v in delta.items() if k not in ("current_state", "manifest_rows", "register_appends")}
            parts = [dict(base, current_state=delta["current_state"]), {"manifest_rows": delta["manifest_rows"], "register_appends": delta["register_appends"]}]
        else:
            parts = [delta]
        for i, d in enumerate(parts):
            name = "pending-%s%s.json" % (IDENT, "-p%d" % (i + 1) if len(parts) > 1 else "")
            json.dump({"pending": 2, "id": IDENT, "part": i + 1, "parts": len(parts), "delta": d}, open(os.path.join(kb, name), "w"))
        json.dump({"as_at": "2026-11-26T01:00:00Z", "failed": [{"id": IDENT, "errors": ["current-state.md Version must go 4 -> 5 (got 4)"]}]},
                  open(os.path.join(kb, "pending-failures.json"), "w"))
        return kb

    def snap(self, kb):
        return {n: open(os.path.join(kb, n), "rb").read() for n in ("now.md", "current-state.md", "changelog.md", "source-manifest.json",
                                                                       "decision-register.md")}

    def run_sync(self, kb, *extra):
        r = subprocess.run([sys.executable, self.sync_py, "apply-pending", "--kb", kb, "--now", "2026-11-26T02:00:00Z"] + list(extra),
                           capture_output=True, text=True)
        return r.returncode, json.loads(r.stdout), r.stderr

    def pend(self, kb):
        return sorted(f for f in os.listdir(kb) if f.startswith("pending-") and f != "pending-failures.json")

    def assert_untouched_failure(self, kb, before, out, code):
        self.assertEqual(code, 1)
        self.assertEqual(out["already_applied"], [])
        self.assertIn("Version must go", out["failed"][0]["errors"][0])
        self.assertEqual(self.snap(kb), before)
        self.assertTrue(self.pend(kb))
        self.assertTrue(os.path.exists(os.path.join(kb, "session-logs", MARKER)))

    def test_patch_applies_once_is_idempotent_and_leaves_sync_tests_green(self):
        self.assertEqual(self.first.returncode, 0, self.first.stderr)
        self.assertIn("def applied_by_hand", open(self.sync_py).read())
        again = apply(self.skill)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("already-applied patch already applied", again.stdout)
        t = subprocess.run([sys.executable, os.path.join(self.skill, "scripts", "test_sync.py")], capture_output=True, text=True)
        self.assertEqual(t.returncode, 0, t.stderr[-800:])

    def test_a_delta_already_applied_by_hand_is_closed_and_nothing_is_rewritten(self):
        kb = self.kb()
        before = self.snap(kb)
        code, out, err = self.run_sync(kb)
        self.assertEqual(code, 0, out)
        self.assertEqual([x["id"] for x in out["already_applied"]], [IDENT])
        self.assertEqual((out["applied"], out["failed"]), ([], []))
        self.assertIn("already applied: %s (matched changelog entry and 2 manifest rows)" % IDENT, err)
        self.assertEqual(self.snap(kb), before)
        self.assertEqual(self.pend(kb), [])
        self.assertEqual(sorted(os.listdir(os.path.join(kb, "archive", "pending-applied"))), ["pending-%s-p%d.json" % (IDENT, i) for i in (1, 2)])
        self.assertFalse(os.path.exists(os.path.join(kb, "session-logs", MARKER)))
        self.assertIn("closed 2026-11-17", open(os.path.join(kb, "archive", "markers", MARKER.replace("open-", "closed-"))).read())
        self.assertFalse(os.path.exists(os.path.join(kb, "pending-failures.json")))
        self.assertFalse(os.path.exists(os.path.join(kb, "archive", "current-state 2026-11-01 v4.md")))

    def test_second_run_is_a_no_op(self):
        kb = self.kb()
        self.run_sync(kb)
        before = self.snap(kb)
        code, out, err = self.run_sync(kb)
        self.assertEqual((code, out["already_applied"], out["failed"]), (0, [], []))
        self.assertEqual(self.snap(kb), before)
        self.assertNotIn("already applied", err)

    def test_forced_sync_clears_only_its_own_failure_record(self):
        kb = self.kb()
        rec = json.load(open(os.path.join(kb, "pending-failures.json")))
        rec["failed"].append({"id": "other", "errors": ["x"]})
        json.dump(rec, open(os.path.join(kb, "pending-failures.json"), "w"))
        code, out, _ = self.run_sync(kb, "--force", "--member", "aayushb@x.com")
        self.assertEqual(code, 0, out)
        self.assertEqual([f["id"] for f in json.load(open(os.path.join(kb, "pending-failures.json")))["failed"]], ["other"])

    def test_the_entry_may_name_the_id_instead_of_copying_the_summary(self):
        kb = self.kb(changelog=True, names_id=True)
        code, out, err = self.run_sync(kb)
        self.assertEqual((code, [x["id"] for x in out["already_applied"]]), (0, [IDENT]), out)

    def test_dry_run_reports_but_moves_nothing(self):
        kb = self.kb()
        before = self.snap(kb)
        code, out, _ = self.run_sync(kb, "--dry-run")
        self.assertEqual([x["id"] for x in out["already_applied"]], [IDENT])
        self.assertTrue(out["already_applied"][0]["dry_run"])
        self.assertEqual(self.snap(kb), before)
        self.assertEqual(len(self.pend(kb)), 2)
        self.assertTrue(os.path.exists(os.path.join(kb, "pending-failures.json")))
        self.assertTrue(os.path.exists(os.path.join(kb, "session-logs", MARKER)))

    def test_only_some_rows_live_behaves_as_today(self):
        kb = self.kb(live_rows=ROWS[:1])
        before = self.snap(kb)
        code, out, err = self.run_sync(kb)
        self.assert_untouched_failure(kb, before, out, code)
        self.assertNotIn("already applied", err)

    def test_changelog_matches_but_rows_do_not(self):
        kb = self.kb(live_rows=[])
        before = self.snap(kb)
        code, out, _ = self.run_sync(kb)
        self.assert_untouched_failure(kb, before, out, code)

    def test_rows_live_but_no_changelog_entry(self):
        kb = self.kb(changelog=False)
        before = self.snap(kb)
        code, out, _ = self.run_sync(kb)
        self.assert_untouched_failure(kb, before, out, code)

    def test_missing_session_log_or_register_text_or_other_version_is_not_enough(self):
        for tweak in ("log", "register", "version"):
            kb = self.kb()
            if tweak == "log":
                os.remove(os.path.join(kb, "session-logs", "2026-11-17-aayushb-board-pack.md"))
            elif tweak == "register":
                open(os.path.join(kb, "decision-register.md"), "w").write("# Decision register\n")
            else:
                open(os.path.join(kb, "current-state.md"), "w", encoding="utf-8").write(CS_V4.replace("Version: 4", "Version: 5"))
            before = self.snap(kb)
            code, out, _ = self.run_sync(kb)
            self.assertEqual(out["already_applied"], [], tweak)
            self.assertEqual(self.snap(kb), before, tweak)
            self.assertTrue(self.pend(kb), tweak)

    def test_a_delta_with_open_items_is_never_matched(self):
        kb = self.kb(delta=self.delta(open_items={"add": []}))
        code, out, _ = self.run_sync(kb)
        self.assertEqual(out["already_applied"], [])

    def test_a_delta_already_in_pending_applied_is_just_closed(self):
        kb = self.kb(live_rows=[], changelog=False, two_parts=False)
        os.makedirs(os.path.join(kb, "archive", "pending-applied"))
        shutil.copy(os.path.join(kb, "pending-%s.json" % IDENT), os.path.join(kb, "archive", "pending-applied"))
        code, out, err = self.run_sync(kb)
        self.assertEqual((code, [x["id"] for x in out["already_applied"]]), (0, [IDENT]), out)
        self.assertEqual(self.pend(kb), [])
        self.assertEqual(len(os.listdir(os.path.join(kb, "archive", "pending-applied"))), 2)   # the copy was kept, not overwritten
        self.assertFalse(os.path.exists(os.path.join(kb, "pending-failures.json")))

    def test_skipped_when_fixed_upstream_and_refused_when_the_code_moved(self):
        for label, edit, want in (("upstream", lambda s: s.replace("Version must go", "Version is wrong"), 0),
                                  ("moved", lambda s: s.replace("run_close(a.kb, delta, None, a.dry_run, now, from_pending=True)",
                                                                "run_close(a.kb, delta, None, a.dry_run, now, True)"), 3)):
            sk = os.path.join(self.td.name, label)
            shutil.copytree(SKILL, sk)
            p = os.path.join(sk, "scripts", "sync.py")
            src = edit(unpatched(open(p, encoding="utf-8").read()))
            open(p, "w", encoding="utf-8").write(src)
            r = apply(sk)
            self.assertEqual(r.returncode, want, r.stderr)
            self.assertEqual(open(p, encoding="utf-8").read(), src)     # untouched either way
            self.assertNotIn("def applied_by_hand", open(p, encoding="utf-8").read(), label)
            if label == "upstream":
                self.assertIn("fixed upstream", r.stdout)


if __name__ == "__main__":
    unittest.main()
