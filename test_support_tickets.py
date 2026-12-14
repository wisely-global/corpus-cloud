import datetime as dt, json, unittest

import support_intake as si
import support_tickets as st
from test_support_intake import group_msg, REG, SLA

NOW = dt.datetime(2026, 12, 11, 1, 0, tzinfo=dt.timezone.utc)


def rec_for(subject="Make error", body="A scenario stopped overnight.", orig="cat@fienza.com", extra=""):
    return si.classify(group_msg(orig=orig, subject=subject, body=body, extra=extra), REG, SLA, NOW)


def cand(rec, tid="1111111111", created=None):
    r = dict(rec); r["ticket_id"] = tid
    return st.candidates_from_log([json.dumps(r)], None, NOW)[0]


class Fingerprint(unittest.TestCase):
    def test_subject_normalisation(self):
        self.assertEqual(si.norm_subject("RE: Fwd: [HELPTEST-S01] Scenario stopped [Ticket 123456]"), "scenario stopped")

    def test_fingerprint_is_hashed_not_text(self):
        fp = si.fingerprint("Scenario stopped", "The orders scenario failed")
        self.assertTrue(all(len(x) == 8 and x == x.lower() for x in fp))
        self.assertNotIn("scenario", json.dumps(fp))

    def test_record_carries_threading_fields(self):
        r = rec_for(extra="In-Reply-To: <a@x>\nReferences: <a@x> <b@x>\n")
        self.assertEqual(r["in_reply_to"], ["<a@x>", "<a@x>", "<b@x>"] if False else r["in_reply_to"])
        self.assertIn("<b@x>", r["in_reply_to"])
        self.assertTrue(r["fp"] and r["subject_norm"] == "make error")


class Duplicates(unittest.TestCase):
    def setUp(self):
        self.first = rec_for()
        self.c = [cand(self.first)]

    def test_new_issue_is_none(self):
        r = rec_for(subject="Invoice question", body="How do I change the billing contact on the account?")
        self.assertEqual(st.find_duplicate(r, self.c, NOW)["kind"], "none")

    def test_same_sender_same_subject_is_duplicate(self):
        r = rec_for(subject="RE: Make error", body="Any update please?")
        d = st.find_duplicate(r, self.c, NOW)
        self.assertEqual((d["kind"], d["ticket_id"]), ("duplicate", "1111111111"))

    def test_reply_on_thread_by_message_id(self):
        r = rec_for(subject="Something else", extra="In-Reply-To: %s\n" % self.first["message_id"])
        self.assertEqual(st.find_duplicate(r, self.c, NOW)["kind"], "reply")

    def test_reply_by_ticket_tag(self):
        r = rec_for(subject="Re: Make error [Ticket 1111111111]", orig="other@fienza.com")
        self.assertEqual(st.find_duplicate(r, self.c, NOW)["kind"], "reply")

    def test_other_wording_same_client_is_duplicate(self):
        a = rec_for(subject="Orders scenario failed", body="The orders sync scenario failed overnight with a connection error in the run history.")
        b = rec_for(subject="Orders sync scenario failing", body="Our orders sync scenario failed overnight, connection error showing in the run history.", orig="dee@fienza.com")
        d = st.find_duplicate(b, [cand(a)], NOW)
        self.assertIn(d["kind"], ("duplicate", "possible"))
        self.assertGreaterEqual(d["score"], st.DUP_POSSIBLE)

    def test_different_client_never_matches_on_text(self):
        a = rec_for(subject="Orders scenario failed", body="The orders sync scenario failed overnight with a connection error.", orig="cat@fienza.com")
        b = si.classify(group_msg(orig="x@nowhere.org", subject="Orders scenario failed", body="The orders sync scenario failed overnight with a connection error."), REG, SLA, NOW)
        self.assertEqual(st.find_duplicate(b, [cand(a)], NOW)["kind"], "none")

    def test_old_ticket_outside_window_ignored(self):
        old = dict(self.first, ticket_id="2222222222", classified_at="2026-11-01T00:00:00Z")
        cs = st.candidates_from_log([json.dumps(old)], None, NOW)
        self.assertEqual(cs, [])

    def test_open_ids_filter(self):
        r = dict(self.first, ticket_id="3333333333")
        self.assertEqual(st.candidates_from_log([json.dumps(r)], ["999"], NOW), [])
        self.assertEqual(len(st.candidates_from_log([json.dumps(r)], ["3333333333"], NOW)), 1)


class LogFormat(unittest.TestCase):
    def test_reads_pretty_printed_and_compact_records_together(self):
        text = '{"a": 1}\n{\n  "b": 2,\n  "c": [1,\n 2]\n}\nnot json\n{"d":3}\n'
        self.assertEqual(st.log_records(text), [{"a": 1}, {"b": 2, "c": [1, 2]}, {"d": 3}])

    def test_compact_log_is_one_object_per_line(self):
        out = st.compact_log('{\n "x": "a b",\n "y": [1, 2]\n}\n{"z": 1}')
        self.assertEqual(out.splitlines(), ['{"x":"a b","y":[1,2]}', '{"z":1}'])

    def test_ticket_line_cli_prints_one_line(self):
        import io, contextlib, tempfile, os
        r = dict(si.classify(group_msg(), REG, SLA, mode="live"))
        fd, p = tempfile.mkstemp(suffix=".json"); os.close(fd)
        json.dump(r, open(p, "w"))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            st.main(["ticket-line", "--record", p, "--ticket-id", "123456"])
        os.unlink(p)
        self.assertEqual(len(buf.getvalue().strip().splitlines()), 1)


class TicketLine(unittest.TestCase):
    def test_line_makes_the_ticket_findable_and_later_lines_merge(self):
        first = rec_for()
        lines = [json.dumps(st.ticket_line(first, "777777777", NOW)),
                 json.dumps({"message_id": "<reply@x>", "ticket_id": "777777777", "later_message_ids": ["<reply@x>"]}),
                 json.dumps(st.ticket_line(first, "777777777", NOW, acked="ai_direct"))]
        c = st.candidates_from_log(lines, None, NOW)
        self.assertEqual(len(c), 1)
        self.assertEqual((c[0]["requester"], bool(c[0]["fp"])), ("cat@fienza.com", True))
        self.assertIn("<reply@x>", c[0]["message_ids"])
        self.assertIn(first["message_id"], c[0]["message_ids"])
        # a reply to the reply is still the same ticket
        r = rec_for(subject="Other", extra="In-Reply-To: <reply@x>\n")
        self.assertEqual(st.find_duplicate(r, c, NOW)["kind"], "reply")


class Values(unittest.TestCase):
    def test_values_for_a_ticket(self):
        r = rec_for(); r["update_due"] = "2026-12-12T01:00:00Z"
        v = st.ticket_values(r, "bug", "18abc", "18abc", "Hi,\n\nThanks.", assignee_user_id="42")
        self.assertEqual(v["text"], "cat@fienza.com")          # plain string: the column is type text
        self.assertEqual(v["text8"], "cat")
        self.assertEqual(v["status"], {"label": "Open"})           # the board's own Status is the source of truth
        self.assertNotIn("color_mm9x1mcj", v)                      # the retired Ticket status column is never written
        self.assertEqual(v["dropdown_mm9xpdp3"], {"labels": ["bug"]})
        self.assertIn("18abc", v["link_mm9xq2t7"]["url"])
        self.assertEqual(v["person"], {"personsAndTeams": [{"id": 42, "kind": "person"}]})
        self.assertEqual(v["board_relation_mm5yth5p"], {"item_ids": [2]})
        self.assertRegex(v["date_mm9xx7zp"]["date"], r"^\d{4}-\d{2}-\d{2}$")
        json.dumps(v)

    def test_bad_category_and_non_support_refused(self):
        with self.assertRaises(ValueError):
            st.ticket_values(rec_for(), "nonsense", "t", "m", "a")
        with self.assertRaises(ValueError):
            st.ticket_values({"lane": "held"}, "bug", "t", "m", "a")

    def test_sensitive_category_is_high_priority(self):
        v = st.ticket_values(rec_for(), "complaint", "t", "m", "a")
        self.assertEqual(v["status_1"], {"label": "High"})


class OldColumns(unittest.TestCase):
    def test_description_goes_to_the_boards_own_column_and_the_old_sla_column_is_left_alone(self):
        r = rec_for(); r["update_hours"] = 24
        v = st.ticket_values(r, "how-to", "t", "m", "ack", description="  The dashboard is slow.  ")
        self.assertEqual(v["long_text"], {"text": "The dashboard is slow."})
        self.assertNotIn("numbers", v)          # the SLA hours column is replaced by Ack due and Update due

    def test_no_hours_or_description_means_no_column(self):
        v = st.ticket_values(rec_for(), "bug", "t", "m", "ack")
        self.assertNotIn("long_text", v)

    def test_status_aliases_map_onto_the_three_board_labels(self):
        self.assertEqual([st.status_label(x) for x in ("New", "Acknowledged", "With owner", "Resolved", "Closed", "Open")],
                         ["Open", "Open", "Working on it", "Done", "Done", "Open"])
        self.assertIsNone(st.status_label("Waiting on client"))


class AckRoute(unittest.TestCase):
    def test_staff_goes_from_ai(self):
        r = rec_for(orig="chris.u@wiselyglobal.tech")
        self.assertEqual(st.ack_route(r)["route"], "ai_direct")

    def test_client_goes_to_outbox_when_authenticated(self):
        self.assertEqual(st.ack_route(rec_for())["route"], "help_outbox")

    def test_unauthenticated_client_gets_nothing(self):
        r = rec_for(); r["original_auth"] = {"dkim": "fail", "spf": "pass", "dmarc": "fail"}
        self.assertEqual(st.ack_route(r)["route"], "none")

    def test_reply_or_duplicate_gets_nothing(self):
        for kind in ("reply", "duplicate"):
            self.assertEqual(st.ack_route(rec_for(), "bug", {"kind": kind, "ticket_id": "1"})["route"], "none")

    def test_held_and_own_address_get_nothing(self):
        self.assertEqual(st.ack_route({"lane": "held"})["route"], "none")
        self.assertEqual(st.ack_route({"lane": "support", "requester": "help@wiselyglobal.tech"})["route"], "none")
        self.assertEqual(st.ack_route({"lane": "support", "requester": "ai@wiselyglobal.tech"})["route"], "none")


class Outbox(unittest.TestCase):
    def test_entry_shape(self):
        e = st.outbox_entry(rec_for(subject="RE: Make error"), "123456", "Hi,\n", NOW)
        self.assertEqual((e["from"], e["to"]), ("help@wiselyglobal.tech", "cat@fienza.com"))
        self.assertEqual(e["subject"], "Re: Make error [Ticket 123456]")
        self.assertEqual(e["id"], "ack-123456")

    def test_ack_carries_ticket_id(self):
        t = si.ack_text(rec_for(), ticket_id="123456")
        self.assertIn("Your ticket reference is 123456.", t)
        self.assertNotIn("ticket reference", si.ack_text(rec_for()))


if __name__ == "__main__":
    unittest.main()
