#!/usr/bin/env python3
"""Ticket-side rules for the support intake run (SUPPORT-INTAKE-SPEC.md, rollout phase 2).

Deterministic and offline: it never talks to Gmail, monday or Slack. The scheduled run calls the connectors and
uses this file to decide, so that what a ticket looks like, whether a message is a duplicate, and who may be sent
an acknowledgement are tested rules and not judgement.

  support_tickets.py candidates --log LOG [--open-ids FILE] [--now ISO] [--days N]
        Tickets this run created that are still open, from the dedupe log. --open-ids is a JSON list of ticket ids
        the board still shows as open; without it every logged ticket inside the window counts.
  support_tickets.py dedupe --record FILE --candidates FILE [--now ISO]
        reply | duplicate | possible | none, and which ticket.
  support_tickets.py values --record FILE --category C --thread-id T --message-id M --ack FILE [--description-file F]
        The columnValues JSON for monday create_item on the Support Requests board.
  support_tickets.py ack-route --record FILE --category C [--dedupe FILE]
        Who may be sent the acknowledgement, and by which route.
  support_tickets.py ticket-line --record FILE --ticket-id ID [--acked ai_direct|help_outbox|none]
        The log line to append once a ticket exists, so later runs find it.
  support_tickets.py outbox --record FILE --ticket-id ID --ack FILE
        The outbox entry the Apps Script sends from help@.
"""
import argparse, datetime as dt, json, os, re, sys

STAFF_DOMAIN = "wiselyglobal.tech"
SUPPORT_ADDR = "help@wiselyglobal.tech"
CATEGORIES = ("bug", "access", "how-to", "billing-commercial", "scope-change", "complaint", "security-incident", "other")
SENSITIVE = {"billing-commercial", "scope-change", "complaint", "security-incident"}
SUPPORT_BOARD_ID = 1858024204

# Support Requests board columns (spec "The ticket" and "Board changes needed"). The run checks them with get_board_info
# before the first write, and treats a missing id as an error.
COLS = {
    "requestor_name": "text8", "requestor_email": "text", "accounts": "board_relation_mm5yth5p",
    "priority": "status_1", "assignee": "person", "description": "long_text", "confirmation": "long_text_mm648yps",
    "status": "status", "source": "color_mm9xzs12",
    "category": "dropdown_mm9xpdp3", "thread": "link_mm9xq2t7", "message_id": "text_mm9xjzjk",
    "held_reason": "text_mm9xpm1g", "ack_due": "date_mm9xbt3f", "update_due": "date_mm9xx7zp",
    "last_owner_update": "date_mm9xt2e8", "resolution": "long_text_mm9xjz94", "linked": "board_relation_mm9x3gdc",
}
# The board's own Status column is the one source of truth (decided 2026-12-14). The earlier "Ticket status" column
# (color_mm9x1mcj) is retired: nothing reads or writes it. Its six values map onto the board's three labels, because the
# board's automations (group moves, the client "Resolved" email) watch Status.
#   Open            new, acknowledged
#   Working on it   with owner
#   Done            resolved, closed   (the board emails the client when an item reaches Done, so a person does this)
STATUS_LABELS = ("Open", "Working on it", "Done")
STATUS_ALIASES = {"new": "Open", "open": "Open", "acknowledged": "Open", "with owner": "Working on it",
                  "working on it": "Working on it", "resolved": "Done", "closed": "Done", "done": "Done"}


def status_label(name):
    """The board Status label for a lifecycle word, or None when the board has no such label (Waiting on client)."""
    return STATUS_ALIASES.get((name or "").strip().lower())


THREAD_URL = "https://mail.google.com/mail/u/0/#all/%s"

DUP_SAME_ISSUE = 0.75     # same client, this much of the issue text in common: a duplicate
DUP_POSSIBLE = 0.50       # worth a note on the ticket, still opened as its own
WINDOW_DAYS = 14


def _now(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else dt.datetime.now(dt.timezone.utc)


def _parse_ts(s):
    try:
        return dt.datetime.fromisoformat((s or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def jaccard(a, b):
    a, b = set(a or []), set(b or [])
    return len(a & b) / len(a | b) if a and b else 0.0


def log_records(text):
    """Every JSON object in the log text, whether written one per line or pretty-printed over several lines.
    Anything that is not a JSON object is skipped."""
    dec, i, out = json.JSONDecoder(), 0, []
    while True:
        while i < len(text) and text[i] in " \t\r\n":
            i += 1
        if i >= len(text):
            return out
        try:
            obj, j = dec.raw_decode(text, i)
        except ValueError:
            nl = text.find("\n", i)            # a damaged stretch: resume at the next line
            if nl < 0:
                return out
            i = nl + 1
            continue
        if isinstance(obj, dict):
            out.append(obj)
        i = j


def compact_log(text):
    """The log as one compact JSON object per line, in order."""
    return "".join(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n" for r in log_records(text))


def candidates_from_log(lines, open_ids=None, now=None, days=WINDOW_DAYS):
    """Open tickets this run created, newest data from the log. A record without a ticket id is not a ticket."""
    now = now or _now(None)
    keep = {}
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        tid = str(r.get("ticket_id") or "")
        if not tid or (open_ids is not None and tid not in {str(x) for x in open_ids}):
            continue
        made = _parse_ts(r.get("ticket_created") or r.get("classified_at"))
        if made and (now - made).days > days:
            continue
        new = {"client_id": (r.get("client") or {}).get("client_id") if isinstance(r.get("client"), dict) else None,
               "requester": r.get("requester", ""), "subject_norm": r.get("subject_norm", ""), "fp": r.get("fp", []),
               "created": r.get("ticket_created") or r.get("classified_at")}
        c = keep.setdefault(tid, {"ticket_id": tid, "client_id": None, "requester": "", "subject_norm": "", "fp": [],
                                  "message_ids": [], "created": None})
        for k, v in new.items():
            if v:                          # a later line (a reply, an acknowledgement) must not blank what the first set
                c[k] = v
        c["message_ids"] = sorted(set(c["message_ids"]) | {x for x in [r.get("message_id", "")] + list(r.get("later_message_ids", [])) if x})
    return list(keep.values())


def ticket_line(rec, ticket_id, now=None, **extra):
    """The log line that makes a created ticket findable by later runs (candidates, dedupe, replies)."""
    now = now or _now(None)
    line = {k: rec.get(k) for k in ("message_id", "requester", "subject_norm", "fp", "client", "lane")}
    line.update(ticket_id=str(ticket_id), ticket_created=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                classified_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"), record="ticket")
    line.update(extra)
    return line


def find_duplicate(rec, candidates, now=None):
    """Order matters: a reply on a known thread is never a new ticket, then the same sender repeating a subject, then
    the same issue from the same client in other words (T12). Staff-on-behalf mail compares like any other."""
    now = now or _now(None)
    refs = set(rec.get("in_reply_to") or [])
    tags = {str(t) for t in rec.get("ticket_refs") or []}
    for c in candidates:
        if str(c["ticket_id"]) in tags or refs & set(c.get("message_ids") or []):
            return {"kind": "reply", "ticket_id": c["ticket_id"], "score": 1.0,
                    "reason": "answers a message on that ticket (thread or ticket tag)"}
    client = rec.get("client") if isinstance(rec.get("client"), dict) else None
    best = None
    for c in candidates:
        made = _parse_ts(c.get("created"))
        if made and (now - made).days > WINDOW_DAYS:
            continue
        same_sender = bool(rec.get("requester")) and rec.get("requester") == c.get("requester")
        if same_sender and rec.get("subject_norm") and rec.get("subject_norm") == c.get("subject_norm"):
            return {"kind": "duplicate", "ticket_id": c["ticket_id"], "score": 1.0,
                    "reason": "same sender repeated the same subject"}
        same_client = bool(client and client.get("client_id") and client.get("client_id") == c.get("client_id"))
        if not (same_client or same_sender):
            continue            # no client and no sender in common: text alone is not enough
        score = jaccard(rec.get("fp"), c.get("fp"))
        if best is None or score > best[0]:
            best = (score, c)
    if best and best[0] >= DUP_SAME_ISSUE:
        return {"kind": "duplicate", "ticket_id": best[1]["ticket_id"], "score": round(best[0], 2),
                "reason": "same client, %d%% of the issue text in common" % round(best[0] * 100)}
    if best and best[0] >= DUP_POSSIBLE:
        return {"kind": "possible", "ticket_id": best[1]["ticket_id"], "score": round(best[0], 2),
                "reason": "same client, %d%% in common: a person should check" % round(best[0] * 100)}
    return {"kind": "none", "ticket_id": None, "score": round(best[0], 2) if best else 0.0, "reason": "no open ticket matches"}


def _date_time(iso):
    d = _parse_ts(iso)
    return {"date": d.strftime("%Y-%m-%d"), "time": d.strftime("%H:%M:%S")} if d else None


def ticket_values(rec, category, thread_id, message_id, ack, assignee_user_id=None, urgent=None, requester_name="",
                  description=""):
    """columnValues (a dict; the run serialises it once) for create_item on the Support Requests board."""
    if category not in CATEGORIES:
        raise ValueError("category %r is not one of %s" % (category, ", ".join(CATEGORIES)))
    if rec.get("lane") != "support":
        raise ValueError("only a support-lane record becomes a ticket")
    urgent = category in ("security-incident",) if urgent is None else urgent
    v = {
        COLS["requestor_name"]: requester_name or rec.get("requester", "").split("@")[0],
        COLS["requestor_email"]: rec.get("requester", ""),   # a plain text column on this board, not an Email column
        COLS["status"]: {"label": "Open"},
        COLS["source"]: {"label": rec.get("source", "client")},
        COLS["category"]: {"labels": [category]},
        COLS["thread"]: {"url": THREAD_URL % thread_id, "text": "Gmail thread"},
        COLS["message_id"]: message_id,
        COLS["confirmation"]: {"text": ack},
    }
    if description.strip():
        v[COLS["description"]] = {"text": description.strip()[:1500]}
    client = rec.get("client")
    if isinstance(client, dict) and client.get("monday_item_id"):
        v[COLS["accounts"]] = {"item_ids": [int(client["monday_item_id"])]}
    if urgent or category in SENSITIVE:
        v[COLS["priority"]] = {"label": "High"}
    if assignee_user_id:
        v[COLS["assignee"]] = {"personsAndTeams": [{"id": int(assignee_user_id), "kind": "person"}]}
    for key, col in (("ack_due", "ack_due"), ("update_due", "update_due")):
        dtm = _date_time(rec.get(key))
        if dtm:
            v[COLS[col]] = dtm
    return v


def ack_route(rec, category="other", dedupe=None):
    """Who may be sent the standard acknowledgement. Staff go from ai@ (approved in the spec); a client goes through
    the outbox, which the Apps Script sends from help@ once that alias exists. Nothing goes to a sender whose identity
    the original headers did not authenticate, so a forged From cannot make us write to a third party."""
    dedupe = dedupe or {"kind": "none"}
    if rec.get("lane") != "support":
        return {"route": "none", "reason": "not a support-lane message"}
    if dedupe.get("kind") in ("reply", "duplicate"):
        return {"route": "none", "reason": "%s of ticket %s: no new acknowledgement" % (dedupe["kind"], dedupe.get("ticket_id"))}
    who = (rec.get("requester") or "").lower()
    if not who or "@" not in who:
        return {"route": "none", "reason": "no verified requester address"}
    if who == SUPPORT_ADDR or who == "ai@" + STAFF_DOMAIN:
        return {"route": "none", "reason": "own address: loop protection"}
    auth = rec.get("original_auth") or {}
    if who.endswith("@" + STAFF_DOMAIN):
        if auth.get("dkim") != "pass":
            return {"route": "none", "reason": "staff sender without dkim=pass"}
        return {"route": "ai_direct", "to": who, "reason": "staff member who logged the ticket"}
    if auth.get("dkim") != "pass" or not (auth.get("spf") == "pass" or auth.get("dmarc") == "pass"):
        return {"route": "none", "reason": "client sender not authenticated (dkim and spf or dmarc): no acknowledgement"}
    return {"route": "help_outbox", "to": who, "reason": "client; sent from help@ by the Apps Script outbox"}


def outbox_entry(rec, ticket_id, ack, now=None):
    now = now or _now(None)
    subj = (rec.get("subject") or "(no subject)")
    subj = re.sub(r"^\s*(re\s*:\s*)+", "", subj, flags=re.I).strip()[:150]
    return {"id": "ack-%s" % ticket_id, "from": SUPPORT_ADDR, "to": rec["requester"],
            "subject": "Re: %s [Ticket %s]" % (subj, ticket_id), "body": ack, "ticketId": str(ticket_id),
            "createdAt": now.strftime("%Y-%m-%dT%H:%M:%SZ")}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("candidates"); c.add_argument("--log", required=True); c.add_argument("--open-ids")
    c.add_argument("--now"); c.add_argument("--days", type=int, default=WINDOW_DAYS)
    d = sub.add_parser("dedupe"); d.add_argument("--record", required=True); d.add_argument("--candidates", required=True)
    d.add_argument("--now")
    v = sub.add_parser("values"); v.add_argument("--record", required=True); v.add_argument("--category", required=True)
    v.add_argument("--thread-id", required=True); v.add_argument("--message-id", required=True)
    v.add_argument("--ack", required=True); v.add_argument("--assignee-user-id"); v.add_argument("--requester-name", default="")
    v.add_argument("--description-file")
    r = sub.add_parser("ack-route"); r.add_argument("--record", required=True); r.add_argument("--category", default="other")
    r.add_argument("--dedupe")
    t = sub.add_parser("ticket-line"); t.add_argument("--record", required=True); t.add_argument("--ticket-id", required=True)
    t.add_argument("--now"); t.add_argument("--acked", choices=("ai_direct", "help_outbox", "none"))
    k = sub.add_parser("log-compact"); k.add_argument("log")
    o = sub.add_parser("outbox"); o.add_argument("--record", required=True); o.add_argument("--ticket-id", required=True)
    o.add_argument("--ack", required=True); o.add_argument("--now")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "candidates":
            ids = json.load(open(a.open_ids)) if a.open_ids else None
            out = candidates_from_log([json.dumps(r) for r in log_records(open(a.log).read())], ids, _now(a.now), a.days)
        elif a.cmd == "dedupe":
            out = find_duplicate(json.load(open(a.record)), json.load(open(a.candidates)), _now(a.now))
        elif a.cmd == "values":
            out = ticket_values(json.load(open(a.record)), a.category, a.thread_id, a.message_id, open(a.ack).read().strip(),
                                a.assignee_user_id, requester_name=a.requester_name,
                                description=open(a.description_file).read() if a.description_file else "")
        elif a.cmd == "ticket-line":
            out = ticket_line(json.load(open(a.record)), a.ticket_id, _now(a.now), **({"acked": a.acked} if a.acked else {}))
        elif a.cmd == "log-compact":
            text = open(a.log).read()
            new = compact_log(text)
            open(a.log, "w").write(new)
            print("compacted: %d records" % new.count("\n"))
            return 0
        elif a.cmd == "ack-route":
            out = ack_route(json.load(open(a.record)), a.category, json.load(open(a.dedupe)) if a.dedupe else None)
        else:
            out = outbox_entry(json.load(open(a.record)), a.ticket_id, open(a.ack).read().strip(), _now(a.now))
    except (OSError, ValueError, KeyError) as e:
        print("support_tickets: %s" % e, file=sys.stderr)
        return 2
    # ticket-line output is appended to the log, which holds one object per line
    print(json.dumps(out, separators=(",", ":")) if a.cmd == "ticket-line" else json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
