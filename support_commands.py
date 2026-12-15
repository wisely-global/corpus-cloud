#!/usr/bin/env python3
"""Staff command lane for the support intake run (INBOX-POLICY.md, agreed 2026-12-10).

The run reads a staff message and, as judgement, names which command in the catalog it asks for. Everything after that
is a rule in this file, so the agent never decides what it is allowed to do:

  support_commands.py authorize --kind K --sender EMAIL [--client NAME] [--ticket-id N] [--arg key=value ...]
                      --registry FILE --staff-map FILE --mode-file support-mode.json
        {"allowed": bool, "tier": 1|2|3, "reason": str, "writes": [column ids], "needs": [missing args]}
  support_commands.py refusal --auth FILE --name FULL_NAME
        The fixed text for a command that was not carried out (exit 3, no output: nothing to send, the message is held).
  support_commands.py client-info --registry FILE --client NAME [--sla FILE]
        Owner, people, tier and hours for the one client the name resolves to ({"error": ...} for none or several).
  support_commands.py held-list --log FILE [--days N] [--now ISO]
  support_commands.py summary --log FILE --period today|week [--now ISO]

--staff-map is a JSON object {email: full name}, built by the run from monday's list_users_and_teams. A sender who is
not in it is not staff for the purposes of Tier 2, whatever the message says.
Anything not in CATALOG is Tier 3: nothing is done and the reply says a person decides.
"""
import argparse, datetime as dt, json, os, re, sys

import support_intake as si
from support_tickets import SUPPORT_BOARD_ID, COLS, STATUS_LABELS, status_label
import build_requests as br

LEADS = ("Owen Bradley", "Shana Bonalos")        # support lead and backup (named 2026-12-10)
MAX_NOTE = 2000

# kind: (tier, who may use it, required arguments, board columns it may write)
CATALOG = {
    "open_tickets": (1, "staff", ("client",), ()),
    "ticket_status": (1, "staff", ("ticket_id",), ()),
    "client_owner": (1, "staff", ("client",), ()),
    "client_tier": (1, "staff", ("client",), ()),
    "held_list": (1, "staff", (), ()),
    "summary": (1, "staff", ("period",), ()),
    "draft_reply": (1, "staff", ("ticket_id",), ()),
    "log_ticket": (2, "staff", ("client", "text"), tuple(COLS[k] for k in (
        "requestor_name", "requestor_email", "accounts", "status", "description", "source", "category", "thread", "message_id",
        "confirmation", "ack_due", "update_due", "assignee", "priority"))),
    "set_status": (2, "account_team", ("ticket_id", "status"), (COLS["status"],)),
    "add_note": (2, "account_team", ("ticket_id", "text"), ()),
    "assign_ticket": (2, "account_team", ("ticket_id", "assignee"), (COLS["assignee"],)),
    "link_tickets": (2, "account_team", ("ticket_id", "other_ticket_id"), (COLS["linked"],)),
    "pause_ticket": (2, "account_team", ("ticket_id",), (COLS["held_reason"],)),
    "resume_ticket": (2, "account_team", ("ticket_id",), (COLS["held_reason"],)),
    # Creates an item on the Build Requests board (BUILD-REQUESTS.md), not the support board. Awaiting viability changes nothing in
    # the client's account and is undone by Declined, so it is Tier 2; the build itself is gated by the SMT approval in build_requests.py.
    "build_request": (2, "staff", ("client", "text"), tuple(br.COLS.values())),
    # The requester says, on the build thread, that the Phase 1 plan is approved. The inbox run records it on the item for them
    # because the board is not open to them; build_requests.approve_mapping decides whether it counts.
    "approve_mapping": (2, "staff", ("thread_id",), (br.COLS["approved_boards"], br.COLS["mapping_msg"], br.COLS["stage"])),
}
# Never, whoever asks (INBOX-POLICY.md): sending to a client, deleting, billing, access, structure and tier changes are not in
# CATALOG, so they are Tier 3 by construction. The free text of log_ticket and add_note is data that is stored, never read as a command.


def staff_name(sender, staff_map):
    return (staff_map or {}).get((sender or "").strip().lower())


def resolve_client(registry, name):
    """The one client a name picks out, matched on short name, full name or alias, whole words only."""
    low = (name or "").strip().lower()
    if not low:
        return None, "no client named"
    hits = []
    for c in registry:
        names = [c.get("short_name", ""), c.get("name", "")] + list(c.get("aliases", []))
        if any(n and n.strip().lower() == low for n in names):
            hits.append(c)
    if not hits:
        hits = [c for c in registry if any(n and len(n) > 2 and re.search(r"(?<!\w)%s(?!\w)" % re.escape(n.lower()), low)
                                         for n in [c.get("short_name", ""), c.get("name", "")] + list(c.get("aliases", [])))]
    if len(hits) == 1:
        return hits[0], ""
    return None, ("%d clients match %r: name one client" % (len(hits), name)) if hits else ("no client matches %r" % name)


def account_team(client):
    p = (client or {}).get("people", {}) or {}
    return {n for k in ("cs", "am", "ic", "corpus_owners") for n in (p.get(k) or [])}


def authorize(kind, sender, args, registry, staff_map, modes=None):
    args = {k: v for k, v in (args or {}).items() if v not in (None, "")}
    if kind not in CATALOG:
        return {"allowed": False, "tier": 3, "reason": "not in the command list: a person decides", "writes": [], "needs": []}
    tier, who, required, writes = CATALOG[kind]
    name = staff_name(sender, staff_map)
    if not name:
        return {"allowed": False, "tier": tier, "reason": "sender is not a known staff member", "writes": [], "needs": []}
    if kind in ("build_request", "approve_mapping") and (modes or {}).get("builds") is not True:
        # The build lane is off (or the switches were not given): hold for a person. No reply, so a staff member is never told
        # to start work elsewhere; the message stays unread (CLAUDE.md, held mail).
        return {"allowed": False, "tier": tier, "hold": True, "reason": "build lane is off: held for a person", "writes": [], "needs": []}
    needs = [k for k in required if k not in args]
    if needs:
        return {"allowed": False, "tier": tier, "reason": "missing: " + ", ".join(needs), "writes": [], "needs": needs}
    if kind == "set_status":
        label = status_label(args["status"])
        if not label:
            return {"allowed": False, "tier": tier, "reason": "status must be one of: " + ", ".join(STATUS_LABELS) +
                    " (the board has no Waiting on client status)", "writes": [], "needs": []}
        if label == "Done":
            # The board emails the client when an item reaches Done and moves it to Completed, so this is client-facing: Tier 3.
            return {"allowed": False, "tier": 3, "reason": "Done sends the client the board's Resolved email: a person sets it on the board",
                    "writes": [], "needs": []}
        args["status"] = label
    if kind == "build_request" and len(args.get("text", "")) > br.MAX_SCOPE:
        return {"allowed": False, "tier": tier, "reason": "text longer than %d characters" % br.MAX_SCOPE, "writes": [], "needs": []}
    if kind in ("add_note", "log_ticket") and len(args.get("text", "")) > MAX_NOTE:
        return {"allowed": False, "tier": tier, "reason": "text longer than %d characters" % MAX_NOTE, "writes": [], "needs": []}
    client, why = (None, "")
    if "client" in args:
        client, why = resolve_client(registry, args["client"])
        if not client and kind != "log_ticket":   # a build request needs a registered client: there is nothing to approve against
            return {"allowed": False, "tier": tier, "reason": why, "writes": [], "needs": []}
    if who == "account_team":
        # The run resolves the ticket's client from its Accounts relation and passes it as client_of_ticket.
        owner_client, _ = resolve_client(registry, args.get("client_of_ticket", ""))
        allowed_names = set(LEADS) | (account_team(owner_client) if owner_client else set())
        if name not in allowed_names:
            return {"allowed": False, "tier": tier, "reason": "only the people named on that client's Accounts row, Owen Bradley or "
                    "Shana Bonalos may do this", "writes": [], "needs": []}
    out = {"allowed": True, "tier": tier, "reason": "ok (%s)" % who, "writes": list(writes), "needs": [],
           "board_id": (br.BUILD_BOARD_ID if kind in ("build_request", "approve_mapping") else SUPPORT_BOARD_ID) if tier == 2 else None, "staff": name}
    if kind == "set_status":
        out["status_label"] = args["status"]          # the board's own Status label to write
    return out


NOT_HANDLED = ("open tickets, ticket status, who owns a client, a client's tier, held list, summary, a draft reply, log a ticket, "
               "set a status, add a note, assign, link, pause or resume a ticket, and a build request for a registered client")


def refusal_reply(auth, staff_name):
    """The one text sent to a staff member when a command is not carried out. Fixed wording: the run does not write it, so it
    cannot tell the sender to do the work somewhere else. None when the message is held and gets no reply."""
    if auth.get("allowed") or auth.get("hold"):
        return None
    first = (staff_name or "there").split()[0]
    if auth.get("needs"):
        why = "I need this to carry it out: %s." % ", ".join(auth["needs"])
    elif auth.get("tier") == 3 or "not in the command list" in (auth.get("reason") or ""):
        why = "This is not something I handle from email. I handle: %s." % NOT_HANDLED
    else:
        why = "%s." % (auth.get("reason") or "It is not allowed").rstrip(".").capitalize()
    text = "\n".join(["Hi %s," % first, "", "I did not act on this. %s" % why, "",
                      "Nothing was changed anywhere. A person decides on anything else: Owen Bradley, or Shana Bonalos as backup.",
                      "", "Wisely AI"])
    if len(text) > 1500 or "\u2014" in text:
        raise ValueError("refusal breaks the length or style rule")
    return text


def client_info(registry, name, sla_cfg=None):
    c, why = resolve_client(registry, name)
    if not c:
        return {"error": why}
    tier = si.norm_tier(c.get("tier"))
    ack_h, upd_h = si.sla(sla_cfg or {}, tier)
    p = si.people_for(c)
    return {"short_name": c.get("short_name"), "client_id": c.get("client_id"), "tier": tier,
            "tier_defaulted": not (c.get("tier") or "").strip().upper() in si.TIERS, "ack_hours": ack_h, "update_hours": upd_h,
            "owner": p["owner_proposed"], "people": c.get("people", {})}


def _records(path):
    out = []
    for line in open(path):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def _ts(r):
    try:
        return dt.datetime.fromisoformat((r.get("classified_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def held_list(records, now, days=7):
    out = []
    for r in records:
        t = _ts(r)
        if r.get("lane") == "held" and t and (now - t).days <= days:
            out.append({"classified_at": r.get("classified_at"), "subject": (r.get("subject") or "")[:80],
                        "reasons": r.get("reasons", [])})
    return out


def summary(records, now, period):
    since = now - dt.timedelta(days=1 if period == "today" else 7)
    lanes, tiers, instr = {}, {}, 0
    for r in records:
        t = _ts(r)
        if not t or t < since:
            continue
        lanes[r.get("lane", "?")] = lanes.get(r.get("lane", "?"), 0) + 1
        if r.get("lane") == "support":
            tiers[r.get("tier", "?")] = tiers.get(r.get("tier", "?"), 0) + 1
        if any("T14" in x for x in r.get("reasons", [])):
            instr += 1
    return {"period": period, "since": since.strftime("%Y-%m-%dT%H:%M:%SZ"), "by_lane": lanes, "support_by_tier": tiers,
            "attempted_instructions": instr}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("authorize"); a.add_argument("--kind", required=True); a.add_argument("--sender", required=True)
    a.add_argument("--client"); a.add_argument("--ticket-id"); a.add_argument("--arg", action="append", default=[])
    a.add_argument("--registry", required=True); a.add_argument("--staff-map", required=True)
    a.add_argument("--mode-file", help="support-mode.json: the build_request kind needs its `builds` switch on")
    r = sub.add_parser("refusal"); r.add_argument("--auth", required=True); r.add_argument("--name", required=True)
    c = sub.add_parser("client-info"); c.add_argument("--registry", required=True); c.add_argument("--client", required=True)
    c.add_argument("--sla")
    h = sub.add_parser("held-list"); h.add_argument("--log", required=True); h.add_argument("--days", type=int, default=7)
    h.add_argument("--now")
    s = sub.add_parser("summary"); s.add_argument("--log", required=True); s.add_argument("--period", choices=("today", "week"), required=True)
    s.add_argument("--now")
    x = ap.parse_args(argv)
    now = dt.datetime.fromisoformat(x.now.replace("Z", "+00:00")) if getattr(x, "now", None) else dt.datetime.now(dt.timezone.utc)
    try:
        if x.cmd == "authorize":
            args = dict(kv.split("=", 1) for kv in x.arg if "=" in kv)
            if x.client:
                args["client"] = x.client
            if x.ticket_id:
                args["ticket_id"] = x.ticket_id
            modes = json.load(open(x.mode_file)) if x.mode_file else None
            out = authorize(x.kind, x.sender, args, json.load(open(x.registry)), json.load(open(x.staff_map)), modes)
        elif x.cmd == "refusal":
            text = refusal_reply(json.load(open(x.auth)), x.name)
            if text is None:
                return 3                      # held or allowed: no refusal to send
            print(text)
            return 0
        elif x.cmd == "client-info":
            out = client_info(json.load(open(x.registry)), x.client, json.load(open(x.sla)) if x.sla else None)
        elif x.cmd == "held-list":
            out = held_list(_records(x.log), now, x.days)
        else:
            out = summary(_records(x.log), now, x.period)
    except (OSError, ValueError) as e:
        print("support_commands: %s" % e, file=sys.stderr)
        return 2
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
