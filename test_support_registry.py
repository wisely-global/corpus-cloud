#!/usr/bin/env python3
"""Tests for support_registry.py. Run: python3 test_support_registry.py"""
import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import support_registry as sr  # noqa: E402
import support_intake as si  # noqa: E402

ITEMS = [
    {"id": "1", "name": "South Wairarapa District Council (Waiti Waters)", "column_values": {
        "color_mm2q7c7e": "T2", "multiple_person_mm2vz904": "Shana Bonalos, Kane Yee", "multiple_person_mm2sd5ve": "Portia McLaughlan",
        "multiple_person_mm2v8377": None, "multiple_person_mm9m79qf": None, "text_mm8pgmx8": "CL-0139", "text_mm8pevdf": "Waitī Waters",
        "long_text_mm8p327p": "swdc, Waiti Waters", "text_mm8p8wzp": "WaitiWaters.co.nz, @swdc.govt.nz"}},
    {"id": "2", "name": "Not a client", "column_values": {"text_mm8pgmx8": None}},
    {"id": "3", "name": "Blank Tier Co", "column_values": {"text_mm8pgmx8": "CL-0001", "text_mm8p8wzp": "blank.co"}},
]


class Registry(unittest.TestCase):
    def test_fields_split_and_normalised(self):
        reg, skipped = sr.registry(ITEMS)
        self.assertEqual((len(reg), skipped), (2, 1))
        c = reg[0]
        self.assertEqual(c["people"]["cs"], ["Shana Bonalos", "Kane Yee"])
        self.assertEqual(c["email_domains"], ["waitiwaters.co.nz", "swdc.govt.nz"])
        self.assertEqual(c["aliases"], ["swdc", "Waiti Waters"])
        self.assertEqual(c["tier"], "T2")

    def test_registry_drives_the_classifier(self):
        reg, _ = sr.registry(ITEMS)
        msg = ("Message-ID: <x@y>\nFrom: A <a@blank.co>\nTo: help@wiselyglobal.tech\nSubject: s\nList-ID: <help.wiselyglobal.tech>\n"
               "X-Google-Group-Id: 1\nSender: help@wiselyglobal.tech\nX-Original-Sender: a@blank.co\n"
               "X-Original-Authentication-Results: mx; dkim=pass; spf=pass; dmarc=pass\n\nhi\n")
        rec = si.classify(msg, reg, {})
        self.assertEqual(rec["client"]["client_id"], "CL-0001")
        self.assertEqual(rec["tier"], "T4")
        self.assertTrue(rec["tier_defaulted"])

    def test_cli_and_bad_input(self):
        with tempfile.TemporaryDirectory() as d:
            src, out = os.path.join(d, "b.json"), os.path.join(d, "r.json")
            json.dump({"items": ITEMS}, open(src, "w"))
            p = subprocess.run([sys.executable, os.path.join(HERE, "support_registry.py"), "from-board", "--file", src, "--out", out],
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(json.loads(p.stdout)["clients"], 2)
            json.dump({"items": [ITEMS[1]]}, open(src, "w"))
            p = subprocess.run([sys.executable, os.path.join(HERE, "support_registry.py"), "from-board", "--file", src, "--out", out],
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
