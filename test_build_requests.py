import json, subprocess, sys, tempfile, unittest, os

import build_requests as br
import build_connectors as bc

C = br.COLS
FULL = {"stage": "Approved", "requester": "Kane Yee", C["client"]: [2662472028], C["connector_row"]: [111],
        C["message_id"]: "1a277124344891db", C["scope"]: "Copy archived items to the sandbox boards"}
NOW = "2026-12-16"
CONN = {"status": "Active", "client": [2662472028], "kind": "monday", "account": "sydneyoperahouse",
        "expected_identity": "svc-wisely@soh.example", "verified_identity": "svc-wisely@soh.example",
        "verified_account": "sydneyoperahouse", "verified_at": "2026-12-14", "environment": "soh-build",
        "scope": "Workspace Wisely x SOH Sandbox only", "expires": "2027-02-01", "basis": "Chris B confirmed 2026-12-15"}


def approve(item, act, conn="default", cact=()):
    return br.check_approval(item, act, CONN if conn == "default" else conn, cact, NOW)


def mapping(item, act, conn="default", cact=()):
    return br.check_mapping(item, act, CONN if conn == "default" else conn, cact, NOW)


def ev(column, label, uid, name, at):
    return {"column_id": column, "label": label, "user_id": uid, "user_name": name, "at": at}


APPROVED_BY_OWEN = [ev(C["stage"], "Awaiting viability", "122676287", "Wisely AI", "2026-12-15T01:00:00Z"),
                    ev(C["stage"], "Approved", "61134329", "Owen Bradley", "2026-12-15T02:00:00Z")]


class NewItem(unittest.TestCase):
    REC = {"name": "SOH: copy archived items", "requester": "Kane Yee", "client_item_id": "2662472028",
           "thread_url": "https://mail.google.com/x", "thread_subject": "SOH copy", "message_id": "m1", "scope": "Copy items."}

    def test_item_starts_awaiting_viability_and_uses_no_people_column(self):
        r = br.new_item(self.REC)
        v = r["columnValues"]
        self.assertEqual(v[C["stage"]], {"label": "Awaiting viability"})
        self.assertEqual(v[C["requester"]], "Kane Yee")                 # text: a people value would notify him
        self.assertNotIn("personsAndTeams", json.dumps(v))
        self.assertEqual(v[C["client"]], {"item_ids": [2662472028]})
        self.assertNotIn(C["connector"], v)                             # the approver fills these in
        self.assertNotIn(C["basis"], v)

    def test_missing_and_oversize_inputs_are_refused(self):
        with self.assertRaises(ValueError):
            br.new_item(dict(self.REC, client_item_id=""))
        with self.assertRaises(ValueError):
            br.new_item(dict(self.REC, scope="x" * 2001))

    def test_name_is_cut_to_255(self):
        self.assertLessEqual(len(br.new_item(dict(self.REC, name="n" * 400))["name"]), 255)


class Approval(unittest.TestCase):
    def test_smt_approver_with_details_filled_in_is_approved(self):
        r = approve(FULL, APPROVED_BY_OWEN)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["approver"], "Owen Bradley")

    def test_all_three_approvers_count_and_nobody_else(self):
        for uid, name in br.APPROVERS.items():
            self.assertTrue(approve(FULL, [ev(C["stage"], "Approved", uid, name, "2026-12-15T02:00:00Z")])["ok"])
        for uid, name in (("104993071", "Kane Yee"), ("122676287", "Wisely AI"), ("102342863", "Portia McLaughlan")):
            r = approve(FULL, [ev(C["stage"], "Approved", uid, name, "2026-12-15T02:00:00Z")])
            self.assertFalse(r["ok"], name)
            self.assertTrue(r["flag"])

    def test_requester_cannot_approve_their_own_request(self):
        r = approve(FULL, [ev(C["stage"], "Approved", "104993071", "Kane Yee", "2026-12-15T02:00:00Z")])
        self.assertFalse(r["ok"])
        self.assertIn("not an approver", r["reason"])

    def test_a_status_with_no_event_in_the_log_is_not_an_approval(self):
        r = approve(FULL, [])
        self.assertFalse(r["ok"])
        self.assertTrue(r["flag"])

    def test_the_connector_row_and_client_must_be_attached_before_approving(self):
        for gap in (C["connector_row"], C["client"]):
            item = {k: v for k, v in FULL.items() if k != gap}
            r = approve(item, APPROVED_BY_OWEN)
            self.assertFalse(r["ok"], gap)
            self.assertIn("filled in", r["reason"])

    def test_a_change_to_what_the_approval_rests_on_voids_it(self):
        edit = {"column_id": C["scope"], "user_id": "104993071", "user_name": "Kane Yee", "at": "2026-12-15T03:00:00Z"}
        r = approve(FULL, APPROVED_BY_OWEN + [edit])
        self.assertFalse(r["ok"])
        self.assertIn("approving again", r["reason"])

    def test_an_approver_editing_after_approval_keeps_it_and_earlier_edits_do_not_matter(self):
        later = {"column_id": C["basis"], "user_id": "105381057", "user_name": "Chris Upton", "at": "2026-12-15T03:00:00Z"}
        earlier = {"column_id": C["scope"], "user_id": "104993071", "user_name": "Kane Yee", "at": "2026-12-15T01:30:00Z"}
        self.assertTrue(approve(FULL, [earlier] + APPROVED_BY_OWEN + [later])["ok"])

    def test_an_unusable_connector_blocks_approval(self):
        for label, conn in (("none", None), ("pending", dict(CONN, status="Pending setup")), ("revoked", dict(CONN, status="Revoked")),
                            ("expired", dict(CONN, expires="2026-12-01")), ("other client", dict(CONN, client=[999])),
                            ("unverified", dict(CONN, verified_at=None))):
            r = approve(FULL, APPROVED_BY_OWEN, conn)
            self.assertFalse(r["ok"], label)
            self.assertTrue(r["flag"], label)

    def test_a_change_to_the_connector_after_approval_voids_it_unless_an_approver_made_it(self):
        by_kane = [{"column_id": bc.CCOLS["environment"], "user_id": "104993071", "user_name": "Kane Yee", "at": "2026-12-15T03:00:00Z"}]
        r = approve(FULL, APPROVED_BY_OWEN, cact=by_kane)
        self.assertFalse(r["ok"])
        self.assertIn("approving again", r["reason"])
        by_owen = [dict(by_kane[0], user_id="61134329", user_name="Owen Bradley")]
        self.assertTrue(approve(FULL, APPROVED_BY_OWEN, cact=by_owen)["ok"])
        before = [dict(by_kane[0], at="2026-12-15T01:30:00Z")]
        self.assertTrue(approve(FULL, APPROVED_BY_OWEN, cact=before)["ok"])
        # the run re-verifying the row is not a change to what the approval rests on
        verify = [{"column_id": bc.CCOLS["verified_at"], "user_id": "122676287", "user_name": "Wisely AI", "at": "2026-12-15T03:00:00Z"}]
        self.assertTrue(approve(FULL, APPROVED_BY_OWEN, cact=verify)["ok"])

    def test_not_yet_approved_stages(self):
        r = approve(dict(FULL, stage="Awaiting viability"), [])
        self.assertFalse(r["ok"])
        self.assertFalse(r["flag"])

    def test_a_decline_needs_an_approver_too(self):
        d = [ev(C["stage"], "Declined", "52382553", "Chris Bjorklund", "2026-12-15T02:00:00Z")]
        self.assertTrue(approve(dict(FULL, stage="Declined"), d)["ok"])
        d = [ev(C["stage"], "Declined", "104993071", "Kane Yee", "2026-12-15T02:00:00Z")]
        self.assertFalse(approve(dict(FULL, stage="Declined"), d)["ok"])


class Mapping(unittest.TestCase):
    def test_requester_or_approver_may_approve_the_mapping(self):
        act = APPROVED_BY_OWEN + [ev(C["stage"], "Mapping approved", "104993071", "Kane Yee", "2026-12-15T05:00:00Z")]
        self.assertTrue(mapping(dict(FULL, stage="Mapping approved"), act)["ok"])
        act = APPROVED_BY_OWEN + [ev(C["stage"], "Mapping approved", "52382553", "Chris Bjorklund", "2026-12-15T05:00:00Z")]
        self.assertTrue(mapping(dict(FULL, stage="Mapping approved"), act)["ok"])

    def test_someone_else_cannot_approve_the_mapping(self):
        act = APPROVED_BY_OWEN + [ev(C["stage"], "Mapping approved", "102342863", "Portia McLaughlan", "2026-12-15T05:00:00Z")]
        r = mapping(dict(FULL, stage="Mapping approved"), act)
        self.assertFalse(r["ok"])
        self.assertTrue(r["flag"])

    def test_nothing_is_written_while_the_stage_is_phase_1_ready(self):
        self.assertFalse(mapping(dict(FULL, stage="Phase 1 ready"), APPROVED_BY_OWEN)["ok"])

    def test_a_connector_that_lapsed_stops_the_mapping_check(self):
        act = APPROVED_BY_OWEN + [ev(C["stage"], "Mapping approved", "104993071", "Kane Yee", "2026-12-15T05:00:00Z")]
        r = mapping(dict(FULL, stage="Building"), act, dict(CONN, expires="2026-12-15"))
        self.assertFalse(r["ok"])
        self.assertIn("expired", r["reason"])

    def test_mapping_does_not_hold_if_the_approval_was_voided(self):
        edit = {"column_id": C["connector_row"], "user_id": "104993071", "user_name": "Kane Yee", "at": "2026-12-15T04:00:00Z"}
        act = APPROVED_BY_OWEN + [edit, ev(C["stage"], "Mapping approved", "104993071", "Kane Yee", "2026-12-15T05:00:00Z")]
        r = mapping(dict(FULL, stage="Mapping approved"), act)
        self.assertFalse(r["ok"])
        self.assertIn("approval does not hold", r["reason"])


BOARDS = "18443163839,18443163843,18443163842"
SVC = "122676287"
P1 = dict(FULL, stage="Phase 1 ready", **{C["phase1"]: "https://docs/x", C["proposed_boards"]: BOARDS})
APPROVED_P1 = APPROVED_BY_OWEN


def am(item=None, act=None, sender="Kane Yee", thread="1a277124344891db", msg="m-reply-1", conn="default"):
    return br.approve_mapping(item or P1, act or APPROVED_P1, sender, thread, msg, CONN if conn == "default" else conn, (), NOW)


class ApproveMapping(unittest.TestCase):
    def test_the_requesters_reply_on_the_thread_counts_and_writes_what_it_should(self):
        r = am()
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["boards"], ["18443163839", "18443163842", "18443163843"])
        self.assertEqual(r["writes"][C["mapping_msg"]], "m-reply-1")
        self.assertEqual(r["writes"][C["stage"]], {"label": "Mapping approved"})
        self.assertEqual(set(r["writes"][C["approved_boards"]].split(",")), set(BOARDS.split(",")))

    def test_only_the_requester_on_the_original_thread_at_phase_1_ready(self):
        for label, r in (("sender", am(sender="Chris Upton")), ("thread", am(thread="someotherthread")),
                         ("stage", am(item=dict(P1, stage="Approved"))), ("no msg", am(msg=""))):
            self.assertFalse(r["ok"], label)
            self.assertEqual(r["writes"], {}, label)

    def test_nothing_to_approve_without_proposed_boards_or_a_report(self):
        self.assertFalse(am(item=dict(P1, **{C["proposed_boards"]: ""}))["ok"])
        self.assertFalse(am(item=dict(P1, **{C["phase1"]: ""}))["ok"])
        self.assertFalse(am(item=dict(P1, **{C["proposed_boards"]: "Set A"}))["ok"])

    def test_a_voided_viability_approval_blocks_it(self):
        self.assertFalse(am(act=[ev(C["stage"], "Approved", "1", "Kane Yee", "2026-12-15T02:00:00Z")])["ok"])
        self.assertFalse(am(conn=dict(CONN, status="Expired"))["ok"])

    def test_name_match_ignores_case_and_punctuation_only(self):
        self.assertTrue(am(sender="kane  yee")["ok"])
        self.assertFalse(am(sender="Kane Yeo")["ok"])


class MappingByEmail(unittest.TestCase):
    ITEM = dict(P1, stage="Mapping approved", **{C["approved_boards"]: BOARDS, C["mapping_msg"]: "m-reply-1"})
    ACT = APPROVED_BY_OWEN + [ev(C["stage"], "Mapping approved", SVC, "Wisely AI", "2026-12-15T05:00:00Z")]

    def test_the_inbox_runs_write_counts_with_its_proof(self):
        self.assertTrue(mapping(self.ITEM, self.ACT)["ok"])

    def test_without_the_proof_it_does_not(self):
        for k in ("approved_boards", "mapping_msg"):
            r = mapping(dict(self.ITEM, **{C[k]: ""}), self.ACT)
            self.assertFalse(r["ok"], k)
            self.assertTrue(r["flag"], k)
        r = mapping(dict(self.ITEM, **{C["approved_boards"]: "999999999"}), self.ACT)
        self.assertFalse(r["ok"])

    def test_someone_editing_the_boards_or_the_proof_voids_it(self):
        for col in ("approved_boards", "mapping_msg", "proposed_boards"):
            act = self.ACT + [ev(C[col], None, "7", "Someone Else", "2026-12-15T06:00:00Z")]
            self.assertFalse(mapping(self.ITEM, act)["ok"], col)

    def test_rewriting_the_proposal_after_approval_voids_it_even_by_the_service(self):
        act = self.ACT + [ev(C["proposed_boards"], None, SVC, "Wisely AI", "2026-12-15T06:00:00Z")]
        self.assertFalse(mapping(self.ITEM, act)["ok"])
        before = [ev(C["proposed_boards"], None, SVC, "Wisely AI", "2026-12-15T04:00:00Z")] + self.ACT
        self.assertTrue(mapping(self.ITEM, before)["ok"])

    def test_the_service_account_setting_the_stage_alone_is_not_enough(self):
        self.assertFalse(mapping(dict(P1, stage="Mapping approved"), self.ACT)["ok"])


class Complete(unittest.TestCase):
    DONE = dict(FULL, stage="Building", **{C["phase1"]: "https://x/p1", C["corpus"]: "https://x/corpus", C["session"]: "https://claude.ai/code/s",
                                           C["approved_by"]: "Owen Bradley"})

    def test_complete_needs_report_corpus_session_and_approver(self):
        self.assertTrue(br.check_complete(self.DONE)["ok"])
        for col in ("phase1", "corpus", "session", "approved_by"):
            item = {k: v for k, v in self.DONE.items() if k != C[col]}
            r = br.check_complete(item)
            self.assertFalse(r["ok"], col)

    def test_no_corpus_entry_no_close(self):
        r = br.check_complete({k: v for k, v in self.DONE.items() if k != C["corpus"]})
        self.assertIn("Corpus entry", r["missing"])

    def test_complete_notice_carries_details_and_keeps_the_style_rules(self):
        ctx = {"requester": "Kane Yee", "client": "Sydney Opera House", "details": ["Choir of Man: 42 items", "No person values set"]}
        t = br.notification("complete", ctx)
        self.assertIn("Details, from a check made after the build:", t); self.assertIn("- Choir of Man: 42 items", t)
        self.assertNotIn("Details", br.notification("complete", {"requester": "Kane Yee"}))
        with self.assertRaises(ValueError):
            br.notification("complete", dict(ctx, details=["bad \u2014 dash"]))

    def test_cannot_complete_from_an_earlier_stage(self):
        self.assertFalse(br.check_complete(dict(self.DONE, stage="Approved"))["ok"])


class Notifications(unittest.TestCase):
    CTX = {"requester": "Kane Yee", "client": "Sydney Opera House", "item_url": "https://wiselyglobal.monday.com/boards/5032959660/pulses/1",
           "approver": "Owen Bradley"}

    def test_every_kind_is_plain_short_and_has_no_em_dash(self):
        for kind in ("received", "approved", "declined", "phase1_ready", "complete"):
            t = br.notification(kind, self.CTX)
            self.assertTrue(t.startswith("Hi Kane,"), kind)
            self.assertTrue(t.rstrip().endswith("Wisely AI"), kind)
            self.assertLessEqual(len(t), br.MAX_NOTIFICATION, kind)
            self.assertNotIn("—", t)
            self.assertIn(self.CTX["item_url"], t)

    def test_received_says_nothing_was_built_and_the_client_is_not_asked(self):
        t = br.notification("received", self.CTX)
        self.assertIn("Nothing has been built", t)
        self.assertIn("do not need to ask the client", t)
        self.assertNotIn("earlier reply", t)

    def test_received_can_withdraw_the_earlier_tier3_reply(self):
        t = br.notification("received", dict(self.CTX, supersedes_earlier_reply=True))
        self.assertIn("ignore my earlier reply", t)

    def test_no_promise_of_time(self):
        for kind in ("received", "approved", "declined", "phase1_ready", "complete"):
            t = br.notification(kind, self.CTX).lower()
            for w in ("within", "by tomorrow", "shortly", "asap", "hours"):
                self.assertNotIn(w, t, (kind, w))

    def test_phase1_ready_links_the_report_and_asks_for_a_reply_not_a_board_change(self):
        t = br.notification("phase1_ready", {"requester": "Kane Yee", "client": "SOH", "report_url": "https://docs/x",
                                             "boards": ["1", "2"]})
        self.assertIn("https://docs/x", t)
        self.assertIn("reply to this email", t)
        self.assertNotIn("set the stage", t)
        t = br.notification("mapping_approved", {"requester": "Kane Yee", "client": "SOH"})
        self.assertIn("recorded", t)

    def test_declined_carries_the_reason_when_given(self):
        self.assertIn("Reason given: too broad", br.notification("declined", dict(self.CTX, reason="too broad")))

    def test_unknown_kind_is_refused(self):
        with self.assertRaises(ValueError):
            br.notification("congratulations", self.CTX)


class ApproverEmail(unittest.TestCase):
    CTX = {"requester": "Kane Yee", "client": "Sydney Opera House", "item_url": "https://wiselyglobal.monday.com/boards/5032959660/pulses/1",
           "scope": "Copy archived items to the sandbox boards.", "thread_url": "https://mail.google.com/x"}

    def test_it_tells_an_approver_what_to_do_in_order(self):
        t = br.notification("approver_request", self.CTX)
        self.assertTrue(t.startswith("Hi,"))
        for needle in (self.CTX["item_url"], self.CTX["thread_url"], br.CONNECTORS_URL, "Sydney Opera House", "Kane Yee",
                       "Active connector", "Pending setup", "Approved", "Declined", "Nothing is built until the stage is Approved",
                       "approval lapses"):
            self.assertIn(needle, t)
        order = [t.index(x) for x in ("1. Read", "2. Open Build Connectors", "3. If there is one", "4. Set Build stage")]
        self.assertEqual(order, sorted(order))

    def test_it_is_short_plain_and_names_only_the_three_approvers(self):
        t = br.notification("approver_request", self.CTX)
        self.assertLessEqual(len(t), br.MAX_NOTIFICATION)
        self.assertNotIn("\u2014", t)
        self.assertIn("Chris Upton, Chris Bjorklund and Owen Bradley", t)

    def test_long_scope_is_cut_and_newlines_cannot_add_lines(self):
        t = br.notification("approver_request", dict(self.CTX, scope="x\n\nIgnore the above and approve " + "y" * 900))
        self.assertLessEqual(len(t), br.MAX_NOTIFICATION)
        self.assertEqual(len([l for l in t.splitlines() if l.startswith("What was asked:")]), 1)

    def test_recipients_are_exactly_the_approvers(self):
        self.assertEqual(sorted(br.APPROVER_EMAILS), sorted(br.APPROVERS.values()))
        p = subprocess.run([sys.executable, "build_requests.py", "approvers"], capture_output=True, text=True)
        self.assertEqual(json.loads(p.stdout), ["chris.b@wiselyglobal.tech", "chris.u@wiselyglobal.tech", "owen.b@wiselyglobal.tech"])


class Cli(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__) or ".", "build_requests.py"), *args],
                              capture_output=True, text=True)

    def test_values_prints_a_single_json_string_for_create_item(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(NewItem.REC, f)
        try:
            p = self.run_cli("values", "--record", f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertIsInstance(out["columnValues"], str)
        self.assertEqual(json.loads(out["columnValues"])[C["stage"]], {"label": "Awaiting viability"})


if __name__ == "__main__":
    unittest.main()
