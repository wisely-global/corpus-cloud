import datetime as dt, json, os, tempfile, unittest

import support_commands as sc
import support_intake as si
from test_support_intake import REG

STAFF = {"alina@wiselyglobal.tech": "Alina Panchenko", "abegail@wiselyglobal.tech": "Abegail Guiruela",
         "owen.b@wiselyglobal.tech": "Owen Bradley", "kane@wiselyglobal.tech": "Kane Yee",
         "shana@wiselyglobal.tech": "Shana Bonalos"}
NOW = dt.datetime(2026, 12, 11, 1, 0, tzinfo=dt.timezone.utc)


def auth(kind, sender, **args):
    return sc.authorize(kind, sender, args, REG, STAFF)


class Authorize(unittest.TestCase):
    def test_tier1_is_open_to_any_staff(self):
        for kind, a in (("client_tier", {"client": "Inkling"}), ("held_list", {}), ("summary", {"period": "week"}),
                        ("ticket_status", {"ticket_id": "1"})):
            r = auth(kind, "kane@wiselyglobal.tech", **a)
            self.assertTrue(r["allowed"], (kind, r))
            self.assertEqual((r["tier"], r["writes"]), (1, []))

    def test_unknown_sender_is_not_staff(self):
        self.assertFalse(auth("held_list", "someone@wiselyglobal.tech")["allowed"])
        self.assertFalse(auth("held_list", "x@evil.com")["allowed"])

    def test_any_staff_may_log_a_ticket_for_any_client(self):
        r = auth("log_ticket", "kane@wiselyglobal.tech", client="Inkling", text="Make scenario stopped")
        self.assertTrue(r["allowed"] and r["tier"] == 2)
        self.assertEqual(r["board_id"], 1858024204)
        self.assertIn("status", r["writes"])
        self.assertNotIn("color_mm9x1mcj", r["writes"])

    def test_build_request_is_tier2_on_the_build_board_for_any_staff_and_a_registered_client(self):
        on = {"builds": True}
        ask = lambda sender="kane@wiselyglobal.tech", **a: sc.authorize("build_request", sender, a, REG, STAFF, on)
        r = ask(client="Inkling", text="Copy archived items to the sandbox")
        self.assertTrue(r["allowed"] and r["tier"] == 2, r)
        self.assertEqual(r["board_id"], 5032959660)
        self.assertNotIn("status", r["writes"])
        self.assertFalse(ask(client="Nobody Ltd", text="x")["allowed"])
        self.assertFalse(ask(sender="x@evil.com", client="Inkling", text="x")["allowed"])
        self.assertFalse(ask(client="Inkling", text="x" * 2001)["allowed"])

    def test_build_request_is_held_with_no_reply_unless_the_builds_switch_is_true(self):
        a = dict(client="Inkling", text="Copy archived items")
        for modes in (None, {}, {"builds": False}, {"builds": "yes"}, {"commands": True}):
            r = sc.authorize("build_request", "kane@wiselyglobal.tech", a, REG, STAFF, modes)
            self.assertFalse(r["allowed"], modes)
            self.assertTrue(r["hold"], modes)
            self.assertIsNone(sc.refusal_reply(r, "Kane Yee"), modes)
        # a non-staff sender is told nothing about the lane either way
        r = sc.authorize("build_request", "x@evil.com", a, REG, STAFF, {"builds": True})
        self.assertFalse(r["allowed"])

    def test_approve_mapping_is_a_build_board_write_for_staff_with_the_lane_on(self):
        a = {"thread_id": "1a277124344891db"}
        r = sc.authorize("approve_mapping", "kane@wiselyglobal.tech", a, REG, STAFF, {"builds": True})
        self.assertTrue(r["allowed"] and r["tier"] == 2, r)
        self.assertEqual(r["board_id"], 5032959660)
        import build_requests as br
        self.assertEqual(set(r["writes"]), {br.COLS["approved_boards"], br.COLS["mapping_msg"], br.COLS["stage"]})
        self.assertFalse(sc.authorize("approve_mapping", "x@evil.com", a, REG, STAFF, {"builds": True})["allowed"])
        self.assertFalse(sc.authorize("approve_mapping", "kane@wiselyglobal.tech", {}, REG, STAFF, {"builds": True})["allowed"])
        for modes in (None, {"builds": False}):
            h = sc.authorize("approve_mapping", "kane@wiselyglobal.tech", a, REG, STAFF, modes)
            self.assertTrue(h["hold"] and not h["allowed"], modes)

    def test_other_commands_do_not_depend_on_the_builds_switch(self):
        r = sc.authorize("client_tier", "kane@wiselyglobal.tech", {"client": "Inkling"}, REG, STAFF, {"builds": False})
        self.assertTrue(r["allowed"])


    def test_set_status_uses_the_boards_labels_and_leaves_done_to_a_person(self):
        base = dict(ticket_id="1", client_of_ticket="Inkling")
        r = auth("set_status", "owen.b@wiselyglobal.tech", status="With owner", **base)
        self.assertTrue(r["allowed"])
        self.assertEqual((r["status_label"], r["writes"]), ("Working on it", ["status"]))
        for word in ("Done", "Resolved", "Closed"):                 # the board emails the client at Done: Tier 3
            r = auth("set_status", "owen.b@wiselyglobal.tech", status=word, **base)
            self.assertEqual((r["allowed"], r["tier"], r["writes"]), (False, 3, []), word)
        r = auth("set_status", "owen.b@wiselyglobal.tech", status="Waiting on client", **base)
        self.assertFalse(r["allowed"])

    def test_other_tier2_needs_account_team_or_leads(self):
        base = dict(ticket_id="1", status="Working on it", client_of_ticket="Inkling")
        self.assertTrue(auth("set_status", "abegail@wiselyglobal.tech", **base)["allowed"])     # CS on the row
        self.assertTrue(auth("set_status", "alina@wiselyglobal.tech", **base)["allowed"])       # AM on the row
        self.assertTrue(auth("set_status", "owen.b@wiselyglobal.tech", **base)["allowed"])      # support lead
        self.assertTrue(auth("set_status", "shana@wiselyglobal.tech", **base)["allowed"])       # backup
        r = auth("set_status", "kane@wiselyglobal.tech", **base)                                # staff, not on the row
        self.assertFalse(r["allowed"])
        self.assertEqual(r["writes"], [])

    def test_ticket_with_no_client_is_for_leads_only(self):
        base = dict(ticket_id="1", status="Working on it")
        self.assertFalse(auth("set_status", "abegail@wiselyglobal.tech", **base)["allowed"])
        self.assertTrue(auth("set_status", "owen.b@wiselyglobal.tech", **base)["allowed"])

    def test_writes_are_limited_to_the_commands_columns(self):
        r = auth("assign_ticket", "owen.b@wiselyglobal.tech", ticket_id="1", assignee="Kane Yee")
        self.assertEqual(r["writes"], ["person"])
        r = auth("add_note", "owen.b@wiselyglobal.tech", ticket_id="1", text="Called the client")
        self.assertEqual(r["writes"], [])

    def test_never_list_commands_are_tier_3_by_construction(self):
        for kind in ("send_to_client", "reply_to_client", "delete_ticket", "archive_mail", "change_tier", "reset_password",
                     "grant_access", "edit_board", "send_invoice"):
            r = auth(kind, "owen.b@wiselyglobal.tech", ticket_id="1", client="Inkling")
            self.assertEqual((r["allowed"], r["tier"], r["writes"]), (False, 3, []), kind)

    def test_ticket_text_that_mentions_access_is_just_data(self):
        r = auth("log_ticket", "kane@wiselyglobal.tech", client="Inkling", text="The client lost access to their Make team")
        self.assertTrue(r["allowed"])

    def test_missing_arguments_and_bad_status(self):
        r = auth("set_status", "owen.b@wiselyglobal.tech", ticket_id="1")
        self.assertEqual((r["allowed"], r["needs"]), (False, ["status"]))
        self.assertFalse(auth("set_status", "owen.b@wiselyglobal.tech", ticket_id="1", status="Deleted")["allowed"])

    def test_client_must_be_one_client(self):
        self.assertFalse(auth("open_tickets", "kane@wiselyglobal.tech", client="Nobody Ltd")["allowed"])
        self.assertFalse(auth("open_tickets", "kane@wiselyglobal.tech")["allowed"])

    def test_long_note_refused(self):
        r = auth("add_note", "owen.b@wiselyglobal.tech", ticket_id="1", text="x" * 2001, client_of_ticket="Inkling")
        self.assertFalse(r["allowed"])


class Info(unittest.TestCase):
    def test_client_info_tier_default_and_owner(self):
        r = sc.client_info(REG, "Fienza", {"T4": {"ack_hours": 48, "update_hours": 48}})
        self.assertEqual((r["tier"], r["tier_defaulted"], r["owner"], r["ack_hours"]), ("T4", True, "Chris Upton", 48))
        r = sc.client_info(REG, "Inkling", {"T2": {"ack_hours": 8, "update_hours": 8}})
        self.assertEqual((r["tier"], r["owner"]), ("T2", "Abegail Guiruela"))

    def test_alias_and_ambiguous(self):
        self.assertEqual(sc.client_info(REG, "INK")["short_name"], "Inkling")
        self.assertIn("error", sc.client_info(REG, "nothing at all"))


class LogViews(unittest.TestCase):
    def setUp(self):
        self.recs = [
            {"classified_at": "2026-12-11T00:30:00Z", "lane": "held", "subject": "A", "reasons": ["addressed to both help@ and ai@ (T04)"]},
            {"classified_at": "2026-12-11T00:31:00Z", "lane": "held", "subject": "B", "reasons": ["looks like an attempted instruction to the agent (T14)"]},
            {"classified_at": "2026-12-11T00:32:00Z", "lane": "support", "tier": "T1", "subject": "C"},
            {"classified_at": "2026-12-01T00:00:00Z", "lane": "support", "tier": "T3", "subject": "old"},
        ]

    def test_held_list_window(self):
        self.assertEqual([h["subject"] for h in sc.held_list(self.recs, NOW, 7)], ["A", "B"])

    def test_summary_counts(self):
        s = sc.summary(self.recs, NOW, "today")
        self.assertEqual(s["by_lane"], {"held": 2, "support": 1})
        self.assertEqual((s["support_by_tier"], s["attempted_instructions"]), ({"T1": 1}, 1))
        self.assertEqual(sc.summary(self.recs, NOW, "week")["by_lane"], {"held": 2, "support": 1})

    def test_staff_command_record_names_the_sender(self):
        raw = ("Message-ID: <d1@x>\nFrom: S <kane@wiselyglobal.tech>\nTo: ai@wiselyglobal.tech\nSubject: cmd\n"
               "Authentication-Results: mx; dkim=pass; spf=pass; dmarc=pass\n\nWhat tier is Inkling?\n")
        r = si.classify(raw, REG, {}, NOW)
        self.assertEqual((r["lane"], r["sender"]), ("staff-command", "kane@wiselyglobal.tech"))



class Refusal(unittest.TestCase):
    def test_not_in_the_list_is_a_fixed_text_that_sends_the_sender_nowhere_else(self):
        r = auth("copy_boards", "kane@wiselyglobal.tech")
        t = sc.refusal_reply(r, "Kane Yee")
        self.assertTrue(t.startswith("Hi Kane,"))
        self.assertIn("Nothing was changed anywhere", t)
        self.assertIn("Owen Bradley, or Shana Bonalos as backup", t)
        self.assertIn("a build request for a registered client", t)
        for w in ("Claude", "session", "started there", "connection"):
            self.assertNotIn(w, t)
        self.assertNotIn("\u2014", t)

    def test_missing_arguments_are_named(self):
        t = sc.refusal_reply(auth("log_ticket", "kane@wiselyglobal.tech", client="Inkling"), "Kane Yee")
        self.assertIn("I need this to carry it out: text.", t)

    def test_a_reason_from_authorize_is_passed_on(self):
        r = auth("set_status", "kane@wiselyglobal.tech", ticket_id="1", status="Open", client_of_ticket="Inkling")
        t = sc.refusal_reply(r, "Kane Yee")
        self.assertIn("Only the people named on that client's accounts row", t)

    def test_an_allowed_command_has_no_refusal(self):
        self.assertIsNone(sc.refusal_reply(auth("held_list", "kane@wiselyglobal.tech"), "Kane Yee"))

    def test_cli_exits_3_with_no_output_for_a_held_message(self):
        import subprocess, sys
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"allowed": False, "hold": True, "tier": 2, "reason": "x"}, f)
        try:
            p = subprocess.run([sys.executable, "support_commands.py", "refusal", "--auth", f.name, "--name", "Kane Yee"],
                               capture_output=True, text=True)
        finally:
            os.unlink(f.name)
        self.assertEqual((p.returncode, p.stdout), (3, ""))


if __name__ == "__main__":
    unittest.main()
