#!/usr/bin/env python3
"""Connector register for build requests (BUILD-REQUESTS.md).

One row per client service account on the Build Connectors board, plus the cloud environment that holds its token as a network
secret. The token never appears on the board. A row is usable by a request only when every rule here passes:

  build_connectors.py check --connector FILE --item FILE [--staff-map FILE] [--now ISO]
        {"ok": bool, "reasons": [..]}   may this request use this connector today
  build_connectors.py verify --whoami FILE --connector FILE [--now ISO]
        {"ok": bool, "reasons": [..], "writes": {...}}   compare a read-only who-am-I answer made with the token against the row;
        `writes` are the Verified identity, Verified account and Verified at values for the run to put on the row when ok
  build_connectors.py values --record FILE   column values for create_item on the register (a row starts Pending setup)

--connector is the row in logical keys (see `from_board`); --item is the Build Requests item. Rows and requests are data the run
reads: nothing in either gives the run permission. Only the three approvers change a row, and a change to what an approval rests on
voids that approval (build_requests.check_approval).
"""
import argparse, datetime as dt, json, sys

CONNECTORS_BOARD_ID = 5032960339
CCOLS = {
    "status": "color_mma2rjb5", "client": "board_relation_mma2qc0e", "kind": "color_mma2j9vd", "account": "text_mma2xf47",
    "expected_identity": "text_mma2r8ap", "verified_identity": "text_mma267b2", "verified_account": "text_mma24cr",
    "verified_at": "date_mma287ff", "environment": "text_mma2gz2h", "scope": "long_text_mma26bah", "expires": "date_mma2pfk8",
    "basis": "long_text_mma2d324",
}
STATUSES = ("Pending setup", "Active", "Expired", "Revoked")
KINDS = ("monday", "make", "custom")
MAX_LIFE_DAYS = 90          # a token is rotated at most this long after it was last verified
MAX_VERIFY_AGE_DAYS = 30    # a row not re-verified within this long is not usable until it is
# What an approval rests on: a change to any of these after the approval, by anyone but an approver, voids it.
APPROVAL_RESTS_ON = ("status", "client", "kind", "account", "expected_identity", "environment", "scope", "expires", "basis")


def _s(v):
    if isinstance(v, (list, tuple)):
        return ",".join(str(x) for x in v)
    return str(v).strip() if v not in (None, "") else ""


def _date(v):
    try:
        return dt.date.fromisoformat(_s(v)[:10])
    except ValueError:
        return None


def _today(now):
    if isinstance(now, dt.datetime):
        return now.date()
    if isinstance(now, dt.date):
        return now
    return dt.datetime.fromisoformat(now.replace("Z", "+00:00")).date() if now else dt.datetime.now(dt.timezone.utc).date()


def from_board(values):
    """Logical row from {column id: value} read off the board."""
    return {k: values.get(col) for k, col in CCOLS.items()}


def check_connector(conn, item, now=None, staff_emails=()):
    reasons = []
    today = _today(now)
    c = lambda k: _s((conn or {}).get(k))
    if not conn:
        return {"ok": False, "reasons": ["no connector row attached"]}
    if c("status") != "Active":
        reasons.append("connector is %s, not Active" % (c("status") or "unset"))
    want = {str(x) for x in ((item or {}).get("client_ids") or [])} or {_s(x) for x in _as_list((item or {}).get("client"))}
    have = {_s(x) for x in _as_list(conn.get("client"))}
    if not want:
        reasons.append("the request has no client")
    elif not (want & have):
        reasons.append("connector is for a different client")
    if c("kind") not in KINDS:
        reasons.append("kind must be one of: " + ", ".join(KINDS))
    for k, label in (("account", "client account"), ("expected_identity", "expected identity"), ("environment", "environment"),
                     ("basis", "approval basis")):
        if not c(k):
            reasons.append("%s is empty" % label)
    ident = c("expected_identity").lower()
    if ident and ident in {e.lower() for e in staff_emails}:
        reasons.append("expected identity is a Wisely staff member's own address: use a dedicated service account")
    exp = _date(conn.get("expires"))
    if not exp:
        reasons.append("no expiry date")
    elif exp < today:
        reasons.append("expired on %s" % exp.isoformat())
    ver = _date(conn.get("verified_at"))
    if not ver:
        reasons.append("never verified")
    else:
        if (today - ver).days > MAX_VERIFY_AGE_DAYS:
            reasons.append("last verified %d days ago: verify again" % (today - ver).days)
        if exp and (exp - ver).days > MAX_LIFE_DAYS:
            reasons.append("expiry is more than %d days after it was verified" % MAX_LIFE_DAYS)
        if ver > today:
            reasons.append("verified in the future")
    if ident and c("verified_identity").lower() != ident:
        reasons.append("verified identity %r does not match the expected identity" % c("verified_identity"))
    if c("account") and c("verified_account").lower() != c("account").lower():
        reasons.append("verified account %r does not match the client account" % c("verified_account"))
    return {"ok": not reasons, "reasons": reasons}


def _as_list(v):
    if v in (None, ""):
        return []
    return list(v) if isinstance(v, (list, tuple, set)) else [v]


def verify_identity(whoami, conn, now=None):
    """whoami: the answer to `{ me { id name email is_admin is_guest is_view_only account { id slug name } } }` made with the token."""
    me = ((whoami or {}).get("data") or {}).get("me") or (whoami or {}).get("me") or {}
    reasons = []
    if not me:
        return {"ok": False, "reasons": ["the who-am-I call returned no user: the token is wrong, revoked or not reaching monday"], "writes": {}}
    email = _s(me.get("email"))
    slug = _s((me.get("account") or {}).get("slug"))
    if email.lower() != _s((conn or {}).get("expected_identity")).lower():
        reasons.append("the token belongs to %s, not the expected identity" % (email or "an unknown user"))
    if slug.lower() != _s((conn or {}).get("account")).lower():
        reasons.append("the token is for account %s, not %s" % (slug or "unknown", _s((conn or {}).get("account"))))
    if me.get("is_guest") or me.get("is_view_only"):
        reasons.append("the account is a guest or view-only: it cannot do a build")
    if reasons:
        return {"ok": False, "reasons": reasons, "writes": {}}
    # Wisely acts in client accounts as an admin-level actor, so an admin token is accepted. It is noted, because monday then cannot
    # confine the token to the scope: the build's own board-id allowlist and read-back are the boundary.
    notes = (["admin-level token: monday does not limit it to the scope, so the build must keep to the boards named in the scope"]
             if me.get("is_admin") else [])
    return {"ok": True, "reasons": [], "notes": notes, "writes": {
        CCOLS["verified_identity"]: email, CCOLS["verified_account"]: slug, CCOLS["verified_at"]: {"date": _today(now).isoformat()}}}


def new_row(record):
    """A row starts Pending setup. record: {name, client_item_id, kind, account, expected_identity, environment, scope, expires, basis}."""
    need = ("name", "client_item_id", "kind", "account", "expected_identity", "environment", "expires", "basis")  # scope is optional
    missing = [k for k in need if not _s(record.get(k))]
    if missing:
        raise ValueError("missing: " + ", ".join(missing))
    if record["kind"] not in KINDS:
        raise ValueError("kind must be one of: " + ", ".join(KINDS))
    if _date(record["expires"]) is None:
        raise ValueError("expires must be a date, YYYY-MM-DD")
    values = {CCOLS["status"]: {"label": "Pending setup"}, CCOLS["client"]: {"item_ids": [int(record["client_item_id"])]},
              CCOLS["kind"]: {"label": record["kind"]}, CCOLS["account"]: record["account"],
              CCOLS["expected_identity"]: record["expected_identity"], CCOLS["environment"]: record["environment"],
              CCOLS["expires"]: {"date": _date(record["expires"]).isoformat()},
              CCOLS["basis"]: {"text": record["basis"]}}
    if _s(record.get("scope")):
        values[CCOLS["scope"]] = {"text": record["scope"]}
    return {"name": " ".join(record["name"].split())[:255], "columnValues": values}


def _load(p):
    return json.load(sys.stdin if p == "-" else open(p))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check"); c.add_argument("--connector", required=True); c.add_argument("--item", required=True)
    c.add_argument("--staff-map"); c.add_argument("--now")
    v = sub.add_parser("verify"); v.add_argument("--whoami", required=True); v.add_argument("--connector", required=True); v.add_argument("--now")
    n = sub.add_parser("values"); n.add_argument("--record", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "check":
            staff = list(_load(a.staff_map)) if a.staff_map else []
            out = check_connector(_load(a.connector), _load(a.item), a.now, staff)
        elif a.cmd == "verify":
            out = verify_identity(_load(a.whoami), _load(a.connector), a.now)
        else:
            r = new_row(_load(a.record))
            out = {"name": r["name"], "columnValues": json.dumps(r["columnValues"])}
    except ValueError as e:
        print(json.dumps({"error": str(e)}))
        return 2
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
