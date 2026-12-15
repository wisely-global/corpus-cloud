import json, os, subprocess, sys, tempfile, unittest

import build_connectors as bc

NOW = "2026-12-16"
CONN = {"status": "Active", "client": [2662472028], "kind": "monday", "account": "sydneyoperahouse",
        "expected_identity": "svc-wisely@soh.example", "verified_identity": "svc-wisely@soh.example",
        "verified_account": "sydneyoperahouse", "verified_at": "2026-12-14", "environment": "soh-build",
        "scope": "Workspace Wisely x SOH Sandbox only", "expires": "2027-02-01", "basis": "Chris B confirmed 2026-12-15"}
ITEM = {"client": [2662472028]}


def check(conn=None, item=ITEM, **kw):
    return bc.check_connector(CONN if conn is None else conn, item, NOW, **kw)


class Check(unittest.TestCase):
    def test_a_verified_active_unexpired_connector_for_the_same_client_passes(self):
        r = check()
        self.assertTrue(r["ok"], r)

    def test_each_rule_refuses_on_its_own(self):
        cases = {
            "not active": dict(CONN, status="Pending setup"),
            "revoked": dict(CONN, status="Revoked"),
            "expired status": dict(CONN, status="Expired"),
            "different client": dict(CONN, client=[1]),
            "past expiry": dict(CONN, expires="2026-12-15"),
            "no expiry": dict(CONN, expires=None),
            "never verified": dict(CONN, verified_at=None),
            "stale verification": dict(CONN, verified_at="2026-10-01", expires="2026-12-20"),
            "expiry too far after verification": dict(CONN, expires="2027-06-01"),
            "wrong verified identity": dict(CONN, verified_identity="someone@else.example"),
            "wrong verified account": dict(CONN, verified_account="othercorp"),
            "no environment": dict(CONN, environment=""),
            "no basis": dict(CONN, basis=""),
            "no account": dict(CONN, account=""),
            "no expected identity": dict(CONN, expected_identity=""),
            "bad kind": dict(CONN, kind="zapier"),
        }
        for label, conn in cases.items():
            self.assertFalse(check(conn)["ok"], label)

    def test_expiry_today_is_still_usable_and_yesterday_is_not(self):
        self.assertTrue(bc.check_connector(dict(CONN, expires="2026-12-16"), ITEM, NOW)["ok"])
        self.assertFalse(bc.check_connector(dict(CONN, expires="2026-12-15"), ITEM, NOW)["ok"])

    def test_a_staff_members_own_address_is_not_a_service_account(self):
        r = check(staff_emails=["Svc-Wisely@soh.example"])
        self.assertFalse(r["ok"])
        self.assertIn("dedicated service account", " ".join(r["reasons"]))

    def test_request_without_a_client_or_no_row_is_refused(self):
        self.assertFalse(bc.check_connector(CONN, {}, NOW)["ok"])
        self.assertFalse(bc.check_connector(None, ITEM, NOW)["ok"])

    def test_client_ids_given_as_strings_still_match(self):
        self.assertTrue(bc.check_connector(dict(CONN, client=["2662472028"]), ITEM, NOW)["ok"])


ME = {"data": {"me": {"id": "9", "name": "Wisely build", "email": "svc-wisely@soh.example", "is_admin": False, "is_guest": False,
                      "is_view_only": False, "account": {"id": "1", "slug": "sydneyoperahouse", "name": "Sydney Opera House"}}}}
ROW = {"expected_identity": "svc-wisely@soh.example", "account": "sydneyoperahouse"}


class Verify(unittest.TestCase):
    def test_matching_member_account_is_verified_and_the_row_values_are_returned(self):
        r = bc.verify_identity(ME, ROW, NOW)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["writes"][bc.CCOLS["verified_identity"]], "svc-wisely@soh.example")
        self.assertEqual(r["writes"][bc.CCOLS["verified_account"]], "sydneyoperahouse")
        self.assertEqual(r["writes"][bc.CCOLS["verified_at"]], {"date": "2026-12-16"})

    def test_a_different_person_or_account_is_refused_and_nothing_is_written(self):
        person = json.loads(json.dumps(ME)); person["data"]["me"]["email"] = "kane.y@wiselyglobal.tech"
        other = json.loads(json.dumps(ME)); other["data"]["me"]["account"]["slug"] = "someoneelse"
        for label, who in (("person", person), ("account", other)):
            r = bc.verify_identity(who, ROW, NOW)
            self.assertFalse(r["ok"], label)
            self.assertEqual(r["writes"], {}, label)

    def test_scope_is_optional_on_a_connector(self):
        self.assertTrue(bc.check_connector(dict(CONN, scope=""), ITEM, NOW)["ok"])

    def test_admin_is_accepted_but_noted(self):
        who = json.loads(json.dumps(ME)); who["data"]["me"]["is_admin"] = True
        r = bc.verify_identity(who, ROW, NOW)
        self.assertTrue(r["ok"])
        self.assertTrue(r["notes"] and "admin" in r["notes"][0])
        self.assertEqual(bc.verify_identity(ME, ROW, NOW)["notes"], [])

    def test_guest_and_view_only_are_refused(self):
        for flag in ("is_guest", "is_view_only"):
            who = json.loads(json.dumps(ME)); who["data"]["me"][flag] = True
            self.assertFalse(bc.verify_identity(who, ROW, NOW)["ok"], flag)

    def test_an_empty_or_error_answer_is_refused(self):
        for who in ({}, {"data": {"me": None}}, {"errors": [{"message": "Not Authenticated"}]}):
            r = bc.verify_identity(who, ROW, NOW)
            self.assertFalse(r["ok"])
            self.assertEqual(r["writes"], {})

    def test_comparison_ignores_case(self):
        who = json.loads(json.dumps(ME)); who["data"]["me"]["email"] = "SVC-Wisely@SOH.example"
        self.assertTrue(bc.verify_identity(who, ROW, NOW)["ok"])


class NewRow(unittest.TestCase):
    REC = {"name": "monday-SOH", "client_item_id": "2662472028", "kind": "monday", "account": "sydneyoperahouse",
           "expected_identity": "svc-wisely@soh.example", "environment": "soh-build", "scope": "Sandbox workspace only",
           "expires": "2027-02-01", "basis": "Chris B confirmed"}

    def test_a_row_starts_pending_setup_and_unverified(self):
        v = bc.new_row(self.REC)["columnValues"]
        self.assertEqual(v[bc.CCOLS["status"]], {"label": "Pending setup"})
        for k in ("verified_identity", "verified_account", "verified_at"):
            self.assertNotIn(bc.CCOLS[k], v)

    def test_missing_fields_bad_kind_and_bad_date_are_refused(self):
        for bad in (dict(self.REC, environment=""), dict(self.REC, kind="zapier"), dict(self.REC, expires="soon")):
            with self.assertRaises(ValueError):
                bc.new_row(bad)

    def test_cli_check_and_verify(self):
        d = tempfile.mkdtemp()
        def w(name, obj):
            p = os.path.join(d, name)
            with open(p, "w") as f:
                json.dump(obj, f)
            return p
        run = lambda *a: subprocess.run([sys.executable, "build_connectors.py", *a], capture_output=True, text=True)
        p = run("check", "--connector", w("c.json", CONN), "--item", w("i.json", ITEM), "--now", NOW)
        self.assertEqual((p.returncode, json.loads(p.stdout)["ok"]), (0, True), p.stderr)
        p = run("verify", "--whoami", w("m.json", ME), "--connector", w("r.json", ROW), "--now", NOW)
        self.assertTrue(json.loads(p.stdout)["ok"])
        p = run("values", "--record", w("n.json", dict(self.REC, kind="x")))
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
