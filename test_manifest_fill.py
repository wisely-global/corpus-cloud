#!/usr/bin/env python3
"""Tests for manifest_fill.py. Run: python3 -m unittest test_manifest_fill"""
import json, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import manifest_fill as mf

FULL = {"type": "drive", "id": "d0", "title": "Full.docx", "location": "Docs", "modifiedTime": "2026-10-01T00:00:00Z", "ingested": "2026-10-02"}
GAP = {"type": "drive", "id": "d1", "title": "Brief.docx", "ingested": "2026-11-01", "note": "kept, with é and a \"quote\""}
GAP2 = {"type": "drive", "id": "d2", "ingested": "2026-11-02"}
GMAIL = {"type": "gmail", "fingerprint": "abc", "ingested": "2026-11-03", "seen_in": [{"mailbox": "a@b.c", "thread": "t"}]}


def manifest(rows, tail=True):
    """The layout sync.py dump_manifest writes."""
    head = ['"schema_version": 2', '"corpus_version": 4', '"last_activity": "2026-11-20"']
    body = ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
    return "{\n" + ",\n".join(head + ['"sources": [\n%s\n]' % body]) + "\n}\n"


META = {
    "d1": {"name": "Brief.docx", "modifiedTime": "2026-11-20T01:23:45.123456789Z", "path": "Proposals/2026/Brief.docx"},
    "d2": {"name": "Plan.pdf", "modifiedTime": "2026-11-21T02:00:00Z", "path": "Plan.pdf"},
    "d9": {"name": "Gone.pdf", "modifiedTime": "2026-11-21T02:00:00Z", "path": "Gone.pdf", "trashed": True},
}


class Plan(unittest.TestCase):
    def test_fills_only_missing_fields_of_rows_in_the_map(self):
        edits, skipped = mf.plan_edits([FULL, GAP, GMAIL], META)
        self.assertEqual(skipped, [])
        self.assertEqual(edits, [{"index": 1, "id": "d1", "unresolved": [],
                                  "set": {"location": "Proposals/2026", "modifiedTime": "2026-11-20T01:23:45Z"}}])

    def test_title_comes_from_the_name_and_a_root_file_has_no_location_to_give(self):
        edits, _ = mf.plan_edits([GAP2], META)
        self.assertEqual(edits[0]["set"], {"title": "Plan.pdf", "modifiedTime": "2026-11-21T02:00:00Z"})
        self.assertEqual(edits[0]["unresolved"], ["location"])      # reported, not guessed

    def test_ingested_is_never_invented(self):
        row = {"type": "drive", "id": "d1"}
        edits, _ = mf.plan_edits([row], META)
        self.assertNotIn("ingested", edits[0]["set"])
        self.assertEqual(edits[0]["unresolved"], ["ingested"])

    def test_unknown_trashed_and_idless_rows_are_skipped_and_reported(self):
        rows = [{"type": "drive", "id": "zzz", "title": "x"}, {"type": "drive", "id": "d9"}, {"type": "drive", "title": "x", "ingested": "2026-01-01"}]
        edits, skipped = mf.plan_edits(rows, META)
        self.assertEqual(edits, [])
        self.assertEqual([(s["index"], s["why"]) for s in skipped], [(0, "not-found"), (1, "trashed"), (2, "no-id")])

    def test_complete_and_non_drive_rows_are_left_alone(self):
        self.assertEqual(mf.plan_edits([FULL, GMAIL], META), ([], []))

    def test_existing_values_are_never_overwritten(self):
        row = dict(GAP, location="Old/Place")
        edits, _ = mf.plan_edits([row], META)
        self.assertEqual(list(edits[0]["set"]), ["modifiedTime"])


class Apply(unittest.TestCase):
    def test_edits_only_the_planned_lines_and_keeps_the_layout(self):
        rows = [FULL, GAP, GMAIL, GAP2]
        text = manifest(rows)
        edits, _ = mf.plan_edits(rows, META)
        new = mf.apply_edits(text, edits)
        a, b = text.split("\n"), new.split("\n")
        self.assertEqual(len(a), len(b))
        self.assertEqual([i for i, (x, y) in enumerate(zip(a, b)) if x != y], [6, 8])
        for i, (x, y) in enumerate(zip(a, b)):
            if x == y:
                continue
            self.assertEqual(x.endswith(","), y.endswith(","))
            self.assertTrue(y.startswith(x.rstrip(",")[:-1]))       # existing keys and order unchanged, new keys appended
        got = json.loads(new)
        self.assertEqual(got["sources"][1]["location"], "Proposals/2026")
        self.assertEqual(got["sources"][1]["note"], GAP["note"])
        self.assertEqual(got["sources"][3]["title"], "Plan.pdf")
        self.assertEqual({k: v for k, v in got.items() if k != "sources"}, {k: v for k, v in json.loads(text).items() if k != "sources"})
        self.assertIn("é", new)                                  # not re-escaped
        self.assertTrue(new.endswith("}\n"))

    def test_no_edits_returns_the_text_unchanged(self):
        t = manifest([FULL])
        self.assertIs(mf.apply_edits(t, []), t)

    def test_idempotent_second_plan_finds_nothing(self):
        rows = [GAP]
        new = mf.apply_edits(manifest(rows), mf.plan_edits(rows, META)[0])
        rows2 = json.loads(new)["sources"]
        self.assertEqual(mf.plan_edits(rows2, META), ([], []))

    def test_indented_rows_and_a_last_row_without_a_comma(self):
        text = '{\n"sources": [\n  %s,\n  %s\n]\n}\n' % (json.dumps(GAP), json.dumps(GAP2))
        edits, _ = mf.plan_edits([GAP, GAP2], META)
        new = mf.apply_edits(text, edits)
        lines = new.split("\n")
        self.assertTrue(lines[2].startswith("  {") and lines[2].endswith("},"))
        self.assertTrue(lines[3].startswith("  {") and lines[3].endswith("}"))

    def test_refuses_a_layout_it_does_not_understand(self):
        edits, _ = mf.plan_edits([GAP], META)
        pretty = json.dumps({"sources": [GAP]}, indent=1)            # one row over many lines
        with self.assertRaises(mf.ManifestFillError):
            mf.apply_edits(pretty, edits)
        with self.assertRaises(mf.ManifestFillError):
            mf.apply_edits("not json", edits)
        two = manifest([GAP]).replace('"sources": [', '"sources": [\n', 1)   # blank line: rows and lines disagree
        with self.assertRaises(mf.ManifestFillError):
            mf.apply_edits(two, edits)

    def test_refuses_stale_or_overwriting_edits(self):
        text = manifest([GAP])
        edits, _ = mf.plan_edits([GAP], META)
        with self.assertRaises(mf.ManifestFillError):
            mf.apply_edits(text, [dict(edits[0], id="other")])
        with self.assertRaises(mf.ManifestFillError):
            mf.apply_edits(text, [dict(edits[0], set={"title": "New"})])      # title already present
        with self.assertRaises(mf.ManifestFillError):
            mf.apply_edits(text, [dict(edits[0], set={"ingested": "2026-12-01"})])
        with self.assertRaises(mf.ManifestFillError):
            mf.apply_edits(text, [edits[0], edits[0]])


if __name__ == "__main__":
    unittest.main()
