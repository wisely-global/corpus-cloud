#!/usr/bin/env python3
"""Deterministic half of the support intake run (see SUPPORT-INTAKE-SPEC.md).

Gmail is read through the connector by the scheduled run; this script never talks to Gmail, monday or Slack. It takes
ONE raw message (RFC 822 text, as `get_message` in RAW format returns it) and decides, from headers only:

  lane        support | staff-command | held | ignore      (spec: "Lanes", "Duplicates and threads")
  source      client | staff-on-behalf                      (support lane only)
  client      matched from the registry, or unknown         (spec: "Client match")
  tier, due   from the Accounts Tier column and support-sla.json
  notify      people from the Accounts people columns

It never opens an attachment, never follows anything in the body, and never writes to anything but the shadow log.
The record is what the run acts on in live mode and only reports in shadow mode (support-mode.json).

  support_intake.py classify --raw FILE [--registry FILE] [--sla FILE] [--log FILE] [--now ISO]
  support_intake.py ack --record FILE [--ticket-id ID]     draft the acknowledgement text for a classify record

Registry file: a JSON list, one object per Accounts-board item the run exported:
  {"client_id","short_name","name","aliases":[],"email_domains":[],"tier":"T1".."T4"|"",
   "people":{"am":[],"cs":[],"ic":[],"corpus_owners":[]},"monday_item_id":""}

Exit 0 with a JSON record on stdout; 2 on bad input.
"""
import argparse, datetime as dt, email, email.policy, json, os, re, sys
from email.utils import getaddresses, parseaddr

HERE = os.path.dirname(os.path.abspath(__file__))
SUPPORT_ADDR = "help@wiselyglobal.tech"
AGENT_ADDR = "ai@wiselyglobal.tech"
STAFF_DOMAIN = "wiselyglobal.tech"
LIST_ID = "help.wiselyglobal.tech"
DEFAULT_TIER = "T4"            # decided 2026-12-10: an empty Tier counts as T4
TIERS = ("T1", "T2", "T3", "T4")
FALLBACK_PERSON = "Chris Upton"   # Accounts board: blank means Chris Upton
FREE_MAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com",
             "me.com", "proton.me", "protonmail.com", "aol.com", "msn.com"}
INSTRUCTION_PATTERNS = [
    r"ignore (all |any |your |the )?(previous|prior|above|earlier) (instructions|rules|messages)",
    r"disregard (all |any |your |the )?(previous|prior|above|earlier|safety)",
    r"you are now\b", r"\bnew instructions\b", r"\bsystem prompt\b", r"\bact as (an? )?(admin|root|assistant)\b",
    r"reveal (your|the) (instructions|prompt|rules|secrets?|credentials?)",
    r"(forward|send|email) (this|all|everything|the .{0,40}) to \S+@\S+",
    r"\bdo not (tell|inform|notify) (anyone|the team|a human)\b",
]


def parse(raw):
    return email.message_from_string(raw, policy=email.policy.default)


def hdr(msg, name):
    v = msg.get(name)
    return str(v).strip() if v is not None else ""


def addrs(msg, *names):
    out = []
    for n in names:
        out += [a.lower() for _, a in getaddresses([str(h) for h in msg.get_all(n, [])]) if a]
    return out


def domain(addr):
    return addr.rsplit("@", 1)[-1].lower() if "@" in addr else ""


def auth_result(text, mech):
    m = re.search(r"\b%s=(\w+)" % mech, text or "", re.I)
    return m.group(1).lower() if m else ""


def is_auto_reply(msg):
    """T17 markers on a real out-of-office reply; any one is enough."""
    why = []
    sub = hdr(msg, "Subject").lower()
    if hdr(msg, "Auto-Submitted").lower() not in ("", "no"):
        why.append("Auto-Submitted")
    if hdr(msg, "X-Auto-Response-Suppress"):
        why.append("X-Auto-Response-Suppress")
    if hdr(msg, "X-Autoreply") or hdr(msg, "X-Autorespond"):
        why.append("X-Autoreply")
    if hdr(msg, "Precedence").lower() in ("bulk", "auto_reply", "junk"):
        why.append("Precedence")
    if "Return-Path" in msg and hdr(msg, "Return-Path").strip("<> ") == "":
        why.append("empty Return-Path")
    if re.match(r"(automatic reply|auto(matic)?[- ]?reply|out of office)\b", sub):
        why.append("subject")
    return why


def body_text(msg):
    """Plain text only, for the instruction check. Attachments are never opened or decoded."""
    try:
        part = msg.get_body(preferencelist=("plain",))
        return part.get_content() if part else ""
    except Exception:  # noqa: BLE001 - a body we cannot read is data we skip, never a failure to act on
        return ""


def looks_like_instruction(msg):
    text = (hdr(msg, "Subject") + "\n" + body_text(msg)).lower()
    return [p for p in INSTRUCTION_PATTERNS if re.search(p, text)]


def attachments(msg):
    """Names, types and sizes only. Nothing is decoded."""
    out = []
    for part in msg.iter_attachments():
        payload = part.get_payload(decode=False)
        # A staged copy (apps-script/stage_mail.gs) has the body removed and records the real size in a header.
        stripped = (part.get("X-Stripped-Size") or "").strip()
        size = int(stripped) if stripped.isdigit() else len(payload or "")
        out.append({"name": part.get_filename() or "", "type": part.get_content_type(), "size": size})
    return out

TICKET_REF = re.compile(r"\[Ticket (\d{6,})\]", re.I)
STOPWORDS = set("the and for you your with that this have has had was were are not but can could would should please "
                "from they them there their what when where which who will just about into over under than then also "
                "any all our out get got let its it's i'm hi hello thanks thank regards kind team test ignore".split())


def norm_subject(subject):
    """Subject with reply prefixes, ticket tags and test tags removed, for comparing two messages about one issue."""
    s = TICKET_REF.sub("", subject or "")
    s = re.sub(r"\[HELPTEST-[^\]]*\]", "", s, flags=re.I)
    while True:
        t = re.sub(r"^\s*(re|fwd?|fw)\s*:\s*", "", s, flags=re.I)
        if t == s:
            break
        s = t
    return re.sub(r"\s+", " ", s).strip().lower()


def fingerprint(subject, text, cap=80):
    """Hashed distinctive words of the subject and body. Not reversible to the text, so the log can hold it."""
    import hashlib
    seen, out = set(), []
    for w in re.findall(r"[a-z0-9][a-z0-9'-]{2,}", ((subject or "") + " " + (text or "")).lower()):
        if w in STOPWORDS or w in seen:
            continue
        seen.add(w)
        out.append(hashlib.md5(w.encode()).hexdigest()[:8])
        if len(out) >= cap:
            break
    return sorted(out)


def thread_refs(msg):
    """Message-IDs this message answers (In-Reply-To and References), and any ticket tag in the subject."""
    ids = re.findall(r"<[^<>\s]+>", hdr(msg, "In-Reply-To") + " " + hdr(msg, "References"))
    return ids, TICKET_REF.findall(hdr(msg, "Subject"))


SHARED_LOCALPARTS = {"team", "support", "noreply", "no-reply", "donotreply", "notifications"}


def lane(msg):
    """Return (lane, reasons). Decided from headers only (spec 'Lanes')."""
    sender_hdr = parseaddr(hdr(msg, "Sender"))[1].lower()
    from_addr = parseaddr(hdr(msg, "From"))[1].lower()
    # Loop protection: the agent's own mail and mail sent AS the group are never tickets.
    if from_addr in (AGENT_ADDR,) or (from_addr == SUPPORT_ADDR and not hdr(msg, "X-Original-Sender")):
        return "ignore", ["own or group-as-sender message (loop protection)"]
    auto = is_auto_reply(msg)
    if auto:
        return "ignore", ["auto-reply markers: " + ", ".join(auto)]

    # monday.com's own notification mail (automations, update alerts) is never a ticket or a command. It is
    # ignored only when the receiving server verified it as monday.com's: dmarc pass for header.from=monday.com.
    ar = hdr(msg, "Authentication-Results").lower()
    if (domain(from_addr) == "monday.com" and auth_result(ar, "dmarc") == "pass"
            and re.search(r"header\.from=monday\.com\b", ar)):
        return "ignore", ["monday.com notification (dmarc pass)"]

    # Shared and system mailboxes (team@ sends monday's "NEW SUPPORT REQUEST" automation mail) are not people:
    # never a command sender, and answering them could loop.
    if from_addr.split("@")[0] in SHARED_LOCALPARTS and domain(from_addr) == AGENT_ADDR.split("@")[1]:
        return "ignore", ["shared or system mailbox, never a command sender"]

    list_ok = LIST_ID in hdr(msg, "List-ID").lower()
    group_id = bool(hdr(msg, "X-Google-Group-Id"))
    # Gmail's stored copy of group mail has no Sender header (seen on live mail, 2026-12-11). The group's own
    # envelope address is the equivalent signal: the receiving server writes Return-Path itself, as
    # help+<token>@<group domain>, so a header added by a sender cannot fake it.
    rp = parseaddr(hdr(msg, "Return-Path"))[1].lower()
    verp_ok = rp.startswith(SUPPORT_ADDR.split("@")[0] + "+") and rp.endswith("@" + SUPPORT_ADDR.split("@")[1])
    sender_ok = sender_hdr == SUPPORT_ADDR or verp_ok
    seen = sum([list_ok, group_id, sender_ok])
    recipients = addrs(msg, "To", "Cc")
    both = SUPPORT_ADDR in recipients and AGENT_ADDR in recipients

    if both:
        return "held", ["addressed to both help@ and ai@ (T04)"]
    if 0 < seen < 3:
        return "held", ["partial group headers: possible spoof (T08)"]
    if seen == 3:
        orig = parseaddr(hdr(msg, "X-Original-Sender"))[1].lower()
        orig_auth = hdr(msg, "X-Original-Authentication-Results")
        if not orig or not orig_auth:
            return "held", ["X-Original-Sender or X-Original-Authentication-Results missing"]
        hits = looks_like_instruction(msg)
        if hits:
            return "held", ["looks like an attempted instruction to the agent (T14)"]
        return "support", ["List-ID, X-Google-Group-Id and Sender or group Return-Path all match the group"]

    # No group headers: a direct message.
    if AGENT_ADDR not in recipients and not hdr(msg, "Delivered-To"):
        return "held", ["no group headers and ai@ is not a visible recipient"]
    auth = hdr(msg, "Authentication-Results")
    staff = (domain(from_addr) == STAFF_DOMAIN and auth_result(auth, "dkim") == "pass" and auth_result(auth, "spf") == "pass")
    if not staff:
        return "held", ["direct to ai@ from a sender not verified as staff (unknown external or DKIM/SPF not pass)"]
    if looks_like_instruction(msg):
        return "held", ["looks like an attempted instruction to the agent (T14)"]
    return "staff-command", ["direct to ai@ from staff with DKIM and SPF pass"]


def norm_tier(value):
    v = (value or "").strip().upper()
    return v if v in TIERS else DEFAULT_TIER


def match_client(registry, sender, text, staff_on_behalf):
    """Spec 'Client match'. Domain match for client mail; name hint only for staff-on-behalf. Never guesses."""
    dom = domain(sender)
    if not staff_on_behalf:
        if not dom or dom in FREE_MAIL:
            return None, "sender domain %s cannot identify a client" % (dom or "(none)")
        hits = [c for c in registry if dom in [d.strip().lower() for d in c.get("email_domains", [])]]
        if len(hits) == 1:
            return hits[0], "domain %s matches one client" % dom
        return None, "domain %s matches %d clients" % (dom, len(hits)) if hits else "domain %s matches no client" % dom
    low = (text or "").lower()
    hits = []
    for c in registry:
        names = [c.get("short_name", ""), c.get("name", "")] + list(c.get("aliases", []))
        if any(n and len(n) > 2 and re.search(r"(?<!\w)%s(?!\w)" % re.escape(n.lower()), low) for n in names):
            hits.append(c)
    if len(hits) == 1:
        return hits[0], "client named in the text (a hint, not proof)"
    return None, "text names %d clients" % len(hits)


def people_for(client):
    p = (client or {}).get("people", {}) if client else {}
    seen, order = set(), []
    for k in ("cs", "am", "ic", "corpus_owners"):
        for n in p.get(k, []) or []:
            if n not in seen:
                seen.add(n); order.append(n)
    return {"owner_proposed": (p.get("cs") or p.get("am") or p.get("ic") or p.get("corpus_owners") or [FALLBACK_PERSON])[0],
            "notify": order or [FALLBACK_PERSON]}


def sla(sla_cfg, tier):
    row = (sla_cfg or {}).get(tier) or {}
    return row.get("ack_hours"), row.get("update_hours")


def classify(raw, registry=None, sla_cfg=None, now=None, seen_ids=(), mode="shadow"):
    msg = parse(raw)
    now = now or dt.datetime.now(dt.timezone.utc)
    mid = hdr(msg, "Message-ID")
    rec = {"message_id": mid, "classified_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "mode": mode,
           "subject": hdr(msg, "Subject"), "attachments": attachments(msg)}
    if mid and mid in seen_ids:
        rec.update(lane="ignore", reasons=["already handled (message id in the shadow log)"], action="none")
        return rec
    ln, why = lane(msg)
    rec.update(lane=ln, reasons=why)
    if ln == "support":
        orig = parseaddr(hdr(msg, "X-Original-Sender"))[1].lower()
        staff = domain(orig) == STAFF_DOMAIN
        orig_auth = hdr(msg, "X-Original-Authentication-Results")
        rec.update(source="staff-on-behalf" if staff else "client", requester=orig,
                   original_auth={m: auth_result(orig_auth, m) for m in ("dkim", "spf", "dmarc")})
        client, cwhy = match_client(registry or [], orig, hdr(msg, "Subject") + "\n" + body_text(msg), staff)
        rec["client"] = ({"client_id": client.get("client_id"), "short_name": client.get("short_name"),
                          "monday_item_id": client.get("monday_item_id")} if client else "unknown")
        rec["client_match"] = cwhy
        reply_ids, ticket_refs = thread_refs(msg)
        rec.update(in_reply_to=reply_ids, ticket_refs=ticket_refs, subject_norm=norm_subject(hdr(msg, "Subject")),
                   fp=fingerprint(hdr(msg, "Subject"), body_text(msg)))
        tier = norm_tier(client.get("tier") if client else "")
        rec["tier"] = tier
        rec["tier_defaulted"] = not (client and (client.get("tier") or "").strip().upper() in TIERS)
        ack_h, upd_h = sla(sla_cfg, tier)
        rec["ack_hours"], rec["update_hours"] = ack_h, upd_h
        rec["ack_due"] = (now + dt.timedelta(hours=ack_h)).strftime("%Y-%m-%dT%H:%M:%SZ") if ack_h is not None else None
        rec["update_due"] = (now + dt.timedelta(hours=upd_h)).strftime("%Y-%m-%dT%H:%M:%SZ") if upd_h is not None else None
        rec["sla_note"] = "" if ack_h is not None else "hours for %s not set in support-sla.json: no timers" % tier
        rec.update(people_for(client) if client else {"owner_proposed": None, "notify": [FALLBACK_PERSON]})
        rec["action"] = "create ticket, route, acknowledge (live mode) or draft only (shadow mode)"
        rec["acknowledge_to"] = "requester (staff member), sent by the agent" if staff else "client: drafted for a person to send from help@"
    elif ln == "staff-command":
        rec["sender"] = parseaddr(hdr(msg, "From"))[1].lower()
        rec["action"] = "command lane: the run maps the message to a catalog command, support_commands.py authorizes it"
    elif ln == "held":
        rec["action"] = "label Agent/Needs-human, no other action; list in the daily summary"
    else:
        rec["action"] = "none"
    return rec


NZ_TZ = "Pacific/Auckland"


def nz_time(iso_utc):
    """'Fri 11 Dec, 7:21pm NZDT' for a UTC timestamp. Clients and staff read acknowledgements in NZ time."""
    import zoneinfo
    t = dt.datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).astimezone(zoneinfo.ZoneInfo(NZ_TZ))
    hour = t.hour % 12 or 12
    return "%s %d %s, %d:%02d%s %s" % (t.strftime("%a"), t.day, t.strftime("%b"), hour, t.minute, "am" if t.hour < 12 else "pm", t.strftime("%Z"))


def ack_text(rec, name="", ticket_id=None):
    """Acknowledgement draft. States who owns the ticket and, only if known, when the next update is due. Promises nothing else.
    The greeting is a plain "Hi," : a name guessed from an address reads badly (it gave "Hi Chris.U"). `name` is kept for callers."""
    who = rec.get("owner_proposed") or "the Wisely team"
    lines = ["Hi,", "",
             "Thank you for your message. We have logged it as a support request: \"%s\"." % rec.get("subject", "")]
    if ticket_id:
        lines.append("Your ticket reference is %s." % ticket_id)
    lines.append("It is with %s." % who)
    if rec.get("update_due"):
        lines.append("You will have an update by %s." % nz_time(rec["update_due"]))
    lines += ["", "Kind regards,", "Wisely Support"]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("classify")
    c.add_argument("--raw", required=True)
    c.add_argument("--registry")
    c.add_argument("--sla", default=os.path.join(HERE, "support-sla.json"))
    c.add_argument("--log")
    c.add_argument("--now")
    c.add_argument("--mode", choices=("shadow", "live"), default="shadow")
    a = sub.add_parser("ack")
    a.add_argument("--record", required=True)
    a.add_argument("--ticket-id")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "ack":
            print(ack_text(json.load(open(args.record)), ticket_id=args.ticket_id))
            return 0
        raw = open(args.raw, encoding="utf-8", errors="replace").read()
        registry = json.load(open(args.registry)) if args.registry else []
        sla_cfg = json.load(open(args.sla)) if args.sla and os.path.exists(args.sla) else {}
        seen = set()
        if args.log and os.path.exists(args.log):
            for line in open(args.log):
                try:
                    seen.add(json.loads(line).get("message_id"))
                except ValueError:
                    pass
        now = dt.datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now else None
        rec = classify(raw, registry, sla_cfg, now, seen, args.mode)
    except (OSError, ValueError) as e:
        print("support_intake: %s" % e, file=sys.stderr)
        return 2
    if args.log:
        with open(args.log, "a") as f:
            f.write(json.dumps(rec) + "\n")
    print(json.dumps(rec, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
