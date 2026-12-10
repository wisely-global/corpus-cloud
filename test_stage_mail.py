#!/usr/bin/env python3
"""Tests for apps-script/stage_mail.gs (trimRaw, run under Node) and for how support_intake.py reads its output.
Skipped when node is not installed. Run: python3 test_stage_mail.py"""
import json, os, shutil, subprocess, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import support_intake as si  # noqa: E402

NODE = shutil.which("node")
CLI = os.path.join(HERE, "apps-script", "trim_cli.js")

GROUP_HEAD = (
    "Delivered-To: ai@wiselyglobal.tech\r\nReceived: by 2002:a05:6000 with SMTP id x; Thu, 10 Dec 2026 13:59:20 -0800\r\n"
    "Authentication-Results: mx.google.com; dkim=pass; spf=pass\r\n"
    "Message-ID: <att1@client.example>\r\nFrom: Cat <cat@client.example>\r\nTo: help@wiselyglobal.tech\r\n"
    "Subject: =?UTF-8?Q?Make_error_=E2=9D=97?=\r\nList-ID: <help.wiselyglobal.tech>\r\nX-Google-Group-Id: 378350487335\r\n"
    "Sender: help@wiselyglobal.tech\r\nX-Original-Sender: cat@client.example\r\n"
    "X-Original-Authentication-Results: mx.google.com; dkim=pass; spf=pass; dmarc=pass\r\n")

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
BIG = "QUJD" * 5000   # 15000 bytes once decoded


def multipart_raw():
    return (GROUP_HEAD + "MIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=\"MIX\"\r\n\r\n"
            "This is a multi-part message.\r\n"
            "--MIX\r\nContent-Type: multipart/alternative; boundary=\"ALT\"\r\n\r\n"
            "--ALT\r\nContent-Type: text/plain; charset=\"utf-8\"\r\n\r\nThe scenario stopped. Screenshot attached.\r\n"
            "--ALT\r\nContent-Type: text/html; charset=\"utf-8\"\r\n\r\n<p>The scenario stopped.</p>\r\n"
            "--ALT--\r\n"
            "--MIX\r\nContent-Type: image/png; name=\"error.png\"\r\nContent-Disposition: attachment; filename=\"error.png\"\r\n"
            "Content-Transfer-Encoding: base64\r\n\r\n" + PNG + "\r\n"
            "--MIX\r\nContent-Type: application/pdf; name=\"=?UTF-8?B?cmVwb3J0LnBkZg==?=\"\r\n"
            "Content-Disposition: attachment; filename=\"=?UTF-8?B?cmVwb3J0LnBkZg==?=\"\r\nContent-Transfer-Encoding: base64\r\n\r\n" + BIG + "\r\n"
            "--MIX--\r\n")


def trim(raw):
    p = subprocess.run([NODE, CLI], input=raw, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


@unittest.skipUnless(NODE, "node is not installed")
class Trim(unittest.TestCase):
    def test_attachment_bytes_are_removed_and_text_kept(self):
        r = trim(multipart_raw())
        self.assertNotIn(PNG, r["eml"])
        self.assertNotIn(BIG[:40], r["eml"])
        self.assertIn("The scenario stopped. Screenshot attached.", r["eml"])
        self.assertIn("<p>The scenario stopped.</p>", r["eml"])
        self.assertEqual([(a["name"], a["type"]) for a in r["attachments"]],
                         [("error.png", "image/png"), ("report.pdf", "application/pdf")])
        self.assertEqual(r["attachments"][1]["size"], 15000)
        self.assertLess(len(r["eml"]), len(multipart_raw()) // 3)

    def test_every_header_is_kept_verbatim(self):
        r = trim(multipart_raw())
        for line in GROUP_HEAD.split("\r\n"):
            if line:
                self.assertIn(line, r["eml"])

    def test_plain_message_is_unchanged(self):
        raw = GROUP_HEAD + "Content-Type: text/plain; charset=utf-8\r\n\r\nHello there\r\n"
        r = trim(raw)
        self.assertEqual(r["eml"], raw)
        self.assertEqual(r["attachments"], [])

    def test_single_part_image_is_stripped(self):
        raw = GROUP_HEAD + "Content-Type: image/png; name=\"a.png\"\r\nContent-Transfer-Encoding: base64\r\n\r\n" + PNG + "\r\n"
        r = trim(raw)
        self.assertNotIn(PNG, r["eml"])
        self.assertEqual(r["attachments"][0]["name"], "a.png")

    def test_lf_only_message(self):
        raw = multipart_raw().replace("\r\n", "\n")
        r = trim(raw)
        self.assertNotIn(PNG, r["eml"])
        self.assertEqual(len(r["attachments"]), 2)


@unittest.skipUnless(NODE, "node is not installed")
class ClassifierReadsTheStagedCopy(unittest.TestCase):
    REG = [{"client_id": "CL-1", "short_name": "Clientco", "name": "Clientco", "aliases": [], "email_domains": ["client.example"],
            "tier": "T2", "people": {"cs": ["Shana Bonalos"], "am": [], "ic": [], "corpus_owners": []}}]

    def test_lane_client_and_attachments_survive_trimming(self):
        eml = trim(multipart_raw())["eml"]
        rec = si.classify(eml, self.REG, {"T2": {"ack_hours": 8, "update_hours": 8}})
        self.assertEqual(rec["lane"], "support")
        self.assertEqual(rec["client"]["client_id"], "CL-1")
        names = [a["name"] for a in rec["attachments"]]
        self.assertEqual(names, ["error.png", "report.pdf"])
        self.assertEqual(rec["attachments"][1]["size"], 15000)   # from X-Stripped-Size, not the stub's length

    def test_lane_is_the_same_as_for_the_untrimmed_message(self):
        raw = multipart_raw()
        self.assertEqual(si.classify(raw, self.REG, {})["lane"], si.classify(trim(raw)["eml"], self.REG, {})["lane"])


if __name__ == "__main__":
    unittest.main()
