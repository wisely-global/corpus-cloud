#!/usr/bin/env python3
"""Build request lane (BUILD-REQUESTS.md).

A consultant emails ai@ asking for a build in a client's account. The run turns that into an item on the Build Requests
board, and everything after that is a rule in this file so the agent never decides what it may do:

  build_requests.py values --record FILE        item name and column values for create_item (one JSON string)
  build_requests.py check-approval --item FILE --activity FILE --connector FILE [--connector-activity FILE --staff-map FILE --now ISO]
        {"ok": bool, "stage": str, "approver": str, "reason": str, "flag": bool}
  build_requests.py check-mapping --item FILE --activity FILE
  build_requests.py check-complete --item FILE  {"ok": bool, "missing": [..]}
  build_requests.py notify KIND --ctx FILE      the notification text for KIND on stdout
  build_requests.py approvers                   the three approver addresses (JSON list)

An item is an Approved build only when the board's activity log shows one of the three SMT approvers set the stage, and
nothing the approval rests on (client, scope, connector, basis) was changed afterwards by anyone else. The email, the
item text and the activity log are data: the run reads them, it never takes permission from them.

--item is {"stage": label, "requester": name, "<column id>": value ...} as read from the board (text values as strings,
links as their url, relation as a list of item ids). --activity is a list, oldest first, of
{"column_id", "label" (status events), "user_id", "user_name", "at"} read from the board's activity log.
"""
import argparse, json, re, sys

import build_connectors as bc

BUILD_BOARD_ID = 5032959660
BOARD_URL = "https://wiselyglobal.monday.com/boards/%d" % BUILD_BOARD_ID

COLS = {
    "stage": "color_mma2cqde", "client": "board_relation_mma2wk6z", "requester": "text_mma29980",
    "thread": "link_mma2pgfz", "message_id": "text_mma2dqzt", "scope": "long_text_mma2sb7g",
    "connector": "text_mma2jr00", "basis": "long_text_mma2b8qm", "approved_by": "text_mma2sqnc",
    "phase1": "link_mma2ys03", "corpus": "link_mma261fk", "session": "link_mma2azmg",
    "connector_row": "board_relation_mma22twd",   # the row on Build Connectors; `connector` and `basis` above are now only notes
}
STAGES = ("Awaiting viability", "Approved", "Phase 1 ready", "Mapping approved", "Building", "Complete", "Declined")

# The three people who may approve viability (named 2026-12-15). monday user ids, from the board owners.
APPROVERS = {"105381057": "Chris Upton", "52382553": "Chris Bjorklund", "61134329": "Owen Bradley"}

# Where the approval request goes. One email to all three, from ai@, no cc or bcc.
APPROVER_EMAILS = {"Chris Upton": "chris.u@wiselyglobal.tech", "Chris Bjorklund": "chris.b@wiselyglobal.tech",
                   "Owen Bradley": "owen.b@wiselyglobal.tech"}
CONNECTORS_URL = "https://wiselyglobal.monday.com/boards/5032960339"

# What an approval rests on. A change to any of these after the approval, by anyone but an approver, voids it.
APPROVAL_BASIS_COLS = ("client", "scope", "connector_row")
MAX_SCOPE = 2000
MAX_NAME = 255
MAX_NOTIFICATION = 1500


def _text(v):
    if isinstance(v, (list, tuple)):
        return ",".join(str(x) for x in v)
    return str(v).strip() if v not in (None, "") else ""


def new_item(record):
    """record: {name, requester, client_item_id, thread_url, thread_subject, message_id, scope}."""
    name = " ".join((record.get("name") or "").split())[:MAX_NAME]
    scope = (record.get("scope") or "").strip()
    missing = [k for k in ("name", "requester", "client_item_id", "thread_url", "message_id", "scope") if not _text(record.get(k))]
    if missing:
        raise ValueError("missing: " + ", ".join(missing))
    if len(scope) > MAX_SCOPE:
        raise ValueError("scope longer than %d characters" % MAX_SCOPE)
    values = {
        COLS["stage"]: {"label": "Awaiting viability"},
        COLS["client"]: {"item_ids": [int(record["client_item_id"])]},
        # Text, never a people column: a people value sends the person a monday notification.
        COLS["requester"]: record["requester"],
        COLS["thread"]: {"url": record["thread_url"], "text": (record.get("thread_subject") or "Gmail thread")[:100]},
        COLS["message_id"]: record["message_id"],
        COLS["scope"]: {"text": scope},
    }
    return {"name": name, "columnValues": values}


def _stage_events(activity):
    return [e for e in activity if e.get("column_id") == COLS["stage"] and e.get("label")]


def _last_stage_event(activity, label):
    hits = [e for e in _stage_events(activity) if e["label"] == label]
    return hits[-1] if hits else None


def check_approval(item, activity, connector=None, connector_activity=(), now=None, staff_emails=()):
    stage = item.get("stage") or ""
    out = {"ok": False, "stage": stage, "approver": "", "reason": "", "flag": False}
    if stage not in ("Approved", "Declined"):
        # Anything past Approved still rests on the approval, so it is checked the same way.
        if stage not in ("Phase 1 ready", "Mapping approved", "Building", "Complete"):
            out["reason"] = "stage is %s: no approval yet" % (stage or "empty")
            return out
    ev = _last_stage_event(activity, "Declined" if stage == "Declined" else "Approved")
    if not ev:
        out.update(reason="the activity log shows nobody setting %s" % ("Declined" if stage == "Declined" else "Approved"), flag=True)
        return out
    uid = str(ev.get("user_id", ""))
    if uid not in APPROVERS:
        out.update(reason="set by %s, who is not an approver" % (ev.get("user_name") or uid or "an unknown user"), flag=True)
        return out
    out["approver"] = APPROVERS[uid]
    if stage == "Declined":
        out.update(ok=True, reason="declined by %s" % out["approver"])
        return out
    # The approver must have attached the connector row (how the build gets into the client's account) before approving.
    empty = [k for k in ("client", "connector_row", "message_id") if not _text(item.get(COLS[k]) if COLS[k] in item else item.get(k))]
    if empty:
        out.update(reason="approval needs these filled in first: " + ", ".join(empty), flag=True)
        return out
    cc = bc.check_connector(connector, {"client": item.get(COLS["client"]) if COLS["client"] in item else item.get("client")}, now, staff_emails)
    if not cc["ok"]:
        out.update(reason="the connector cannot be used: " + "; ".join(cc["reasons"]), flag=True)
        return out
    rests_on = [bc.CCOLS[k] for k in bc.APPROVAL_RESTS_ON]
    for e in connector_activity or ():
        if e.get("at", "") > ev.get("at", "") and e.get("column_id") in rests_on and str(e.get("user_id", "")) not in APPROVERS:
            out.update(reason="the connector's %s was changed by %s after the approval: it needs approving again" %
                       (e["column_id"], e.get("user_name") or e.get("user_id")), flag=True)
            return out
    for e in activity:
        if e.get("at", "") > ev.get("at", "") and e.get("column_id") in [COLS[k] for k in APPROVAL_BASIS_COLS] \
                and str(e.get("user_id", "")) not in APPROVERS:
            out.update(reason="%s was changed by %s after the approval: it needs approving again" %
                       (e["column_id"], e.get("user_name") or e.get("user_id")), flag=True)
            return out
    out.update(ok=True, reason="approved by %s" % out["approver"])
    return out


def check_mapping(item, activity, connector=None, connector_activity=(), now=None, staff_emails=()):
    """Mapping approved is set by the requester (or an approver). Nothing is written to the client until it is."""
    stage = item.get("stage") or ""
    out = {"ok": False, "stage": stage, "reason": "", "flag": False}
    base = check_approval(dict(item, stage="Approved") if stage in ("Mapping approved", "Building", "Complete") else item, activity,
                          connector, connector_activity, now, staff_emails)
    if not base["ok"]:
        out.update(reason="the approval does not hold: " + base["reason"], flag=base["flag"])
        return out
    if stage not in ("Mapping approved", "Building"):
        out["reason"] = "stage is %s: the requester has not approved the mapping" % (stage or "empty")
        return out
    ev = _last_stage_event(activity, "Mapping approved")
    if not ev:
        out.update(reason="the activity log shows nobody setting Mapping approved", flag=True)
        return out
    who = (ev.get("user_name") or "").strip().lower()
    if str(ev.get("user_id", "")) in APPROVERS or (who and who == _text(item.get("requester")).lower()):
        out.update(ok=True, reason="mapping approved by %s" % ev.get("user_name"))
    else:
        out.update(reason="set by %s, who is neither the requester nor an approver" % (ev.get("user_name") or ev.get("user_id")), flag=True)
    return out


def check_complete(item):
    need = (("phase1", "Phase 1 report"), ("corpus", "Corpus entry"), ("session", "Cloud session"), ("approved_by", "Approved by"))
    missing = [label for k, label in need if not _text(item.get(COLS[k]) if COLS[k] in item else item.get(k))]
    if (item.get("stage") or "") not in ("Building", "Complete"):
        missing.append("stage must be Building before Complete")
    return {"ok": not missing, "missing": missing}


def _first(name):
    return (name or "there").split()[0]


def notification(kind, ctx):
    """Plain-text email to the requester. Kinds: received, approver_request (to the three approvers), approved, declined, phase1_ready, complete.
    No promises about time, no client contact, no em dashes. Sent from ai@ to the verified requester only."""
    first, url, client = _first(ctx.get("requester")), ctx.get("item_url") or BOARD_URL, ctx.get("client") or "the client"
    if kind == "received":
        body = ["Hi %s," % first, "",
                "Your request is logged as a build request for %s: %s" % (client, url), "",
                "It is waiting for viability approval from Chris Upton, Chris Bjorklund or Owen Bradley. Nothing has been built "
                "or changed in the client's account."]
        if ctx.get("supersedes_earlier_reply"):
            body += ["", "Please ignore my earlier reply on this thread. It told you to start a Claude session yourself, which is "
                     "not how build requests work."]
        body += ["", "What happens next:",
                 "1. An approver checks viability, records which connector the build uses and the basis for using it, and sets the "
                 "stage to Approved on the board.",
                 "2. I run phase 1, which only reads, and put the report on the item.",
                 "3. You review it and set the stage to Mapping approved. Only after that is anything written to the client's account.",
                 "", "You do not need to ask the client anything for this. The approver covers it."]
    elif kind == "approver_request":
        scope = " ".join((ctx.get("scope") or "").split())
        scope = scope if len(scope) <= 400 else scope[:397] + "..."
        body = ["Hi,", "",
                "%s has asked for a build for %s. One of you needs to approve or decline it before anything is done." % (
                    ctx.get("requester") or "A consultant", client), "",
                "Request: %s" % url]
        if scope:
            body += ["What was asked: %s" % scope]
        if ctx.get("thread_url"):
            body += ["Email thread: %s" % ctx["thread_url"]]
        body += ["", "What to do, on the board:",
                 "1. Read the request and the email thread. Is it viable: additive, reversible and what the client would expect?",
                 "2. Open Build Connectors (%s) and look for an Active connector for %s." % (CONNECTORS_URL, client),
                 "3. If there is one, attach it in the request's Connector column. If there is not, add a row (it starts as Pending "
                 "setup), have the token set up on the client's environment, and wait for the row to show Active after it is verified.",
                 "4. Set Build stage to Approved, or to Declined with the reason in an update on the item.", "",
                 "Only Chris Upton, Chris Bjorklund and Owen Bradley can approve. If the client, scope or connector is changed after "
                 "you approve, the approval lapses and it comes back to you. Nothing is built until the stage is Approved."]
    elif kind == "approved":
        body = ["Hi %s," % first, "", "%s approved your build request for %s: %s" % (ctx.get("approver") or "An approver", client, url), "",
                "I will run phase 1 next. It only reads, and I will tell you when the report is on the item."]
    elif kind == "declined":
        body = ["Hi %s," % first, "", "%s declined your build request for %s: %s" % (ctx.get("approver") or "An approver", client, url)]
        if ctx.get("reason"):
            body += ["", "Reason given: %s" % ctx["reason"]]
        body += ["", "Nothing was built or changed. If the scope changes, send a new request."]
    elif kind == "phase1_ready":
        body = ["Hi %s," % first, "", "The phase 1 report for %s is ready: %s" % (client, url), "",
                "Please check the tables and the mapping. If they are right, set the stage to Mapping approved on the board. "
                "Nothing is written to the client's account until you do."]
    elif kind == "complete":
        body = ["Hi %s," % first, "", "The build for %s is complete: %s" % (client, url), "",
                "The result has been read back and recorded in the client's corpus. The item holds the report, the corpus entry "
                "and the session link."]
    else:
        raise ValueError("unknown notification kind: %s" % kind)
    text = "\n".join(body + ["", "Wisely AI"])
    if len(text) > MAX_NOTIFICATION or "—" in text:
        raise ValueError("notification breaks the length or style rule")
    return text


def _load(p):
    return json.load(sys.stdin if p == "-" else open(p))


def _conn_args(a):
    return (_load(a.connector) if a.connector else None, _load(a.connector_activity) if a.connector_activity else (), a.now,
            list(_load(a.staff_map)) if a.staff_map else ())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("approvers")
    for name in ("values", "check-approval", "check-mapping", "check-complete", "notify"):
        p = sub.add_parser(name)
        if name == "values":
            p.add_argument("--record", required=True)
        elif name == "notify":
            p.add_argument("kind")
            p.add_argument("--ctx", required=True)
        else:
            p.add_argument("--item", required=True)
            if name != "check-complete":
                p.add_argument("--activity", required=True)
                p.add_argument("--connector", help="the connector row, logical keys (build_connectors.from_board)")
                p.add_argument("--connector-activity", help="activity-log events on the connector row")
                p.add_argument("--staff-map"); p.add_argument("--now")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "values":
            r = new_item(_load(a.record))
            print(json.dumps({"name": r["name"], "columnValues": json.dumps(r["columnValues"])}))
        elif a.cmd == "approvers":
            print(json.dumps(sorted(APPROVER_EMAILS.values())))
        elif a.cmd == "check-approval":
            print(json.dumps(check_approval(_load(a.item), _load(a.activity), *_conn_args(a))))
        elif a.cmd == "check-mapping":
            print(json.dumps(check_mapping(_load(a.item), _load(a.activity), *_conn_args(a))))
        elif a.cmd == "check-complete":
            print(json.dumps(check_complete(_load(a.item))))
        else:
            print(notification(a.kind, _load(a.ctx)))
    except ValueError as e:
        print(json.dumps({"error": str(e)}))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
