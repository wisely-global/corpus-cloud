#!/usr/bin/env python3
"""Apply the fixes in patches/ to the installed client-corpus skill, only if missing (idempotent).
Python on purpose: the container has no `patch` tool. Usage: apply_skill_patches.py SKILL_DIR
Exit 0 ok / already applied, 3 could not apply."""
import ast, os, sys

HELPER = '''def norm_last_sweep(man: dict) -> dict:
    """last_sweep is a map of member to ISO time. An older manifest shape stores one bare
    ISO string (or a list); read it as {"legacy": TIME} and write the map back, so the
    old shape converts the first time a sweep touches the manifest."""
    ls = man.get("last_sweep")
    if isinstance(ls, dict):
        return ls
    if isinstance(ls, str) and ls.strip():
        ls = {"legacy": ls.strip()}
    elif isinstance(ls, (list, tuple)):
        ls = {"legacy-%d" % i: v for i, v in enumerate(ls) if isinstance(v, str) and v.strip()}
    else:
        ls = {}
    man["last_sweep"] = ls
    return ls


def merge_rows('''


def patch_sync(skill):
    p = os.path.join(skill, "scripts", "sync.py")
    s = open(p).read()
    if "def norm_last_sweep" in s:
        print("already applied")
        return 0
    olds = (s.count('(man.get("last_sweep") or {}).values()'), s.count('man.setdefault("last_sweep", {})[member] = U.iso(now)'))
    if olds == (0, 0):
        # The released skill (13.4 or later) no longer has the code this patch changes: the fix is upstream.
        print("fixed upstream: nothing to patch")
        return 0
    if s.count("def merge_rows(") != 1 or olds != (2, 1):
        print("sync.py is not the version the patch was written for; not patched", file=sys.stderr)
        return 3
    s = s.replace("def merge_rows(", HELPER, 1)
    s = s.replace('(man.get("last_sweep") or {}).values()', "norm_last_sweep(man).values()")
    s = s.replace('man.setdefault("last_sweep", {})[member] = U.iso(now)', "norm_last_sweep(man)[member] = U.iso(now)")
    ast.parse(s)
    open(p + ".tmp", "w").write(s)
    os.replace(p + ".tmp", p)
    print("applied")
    return 0


# demote.py reads the YEAR of a date-style Version line as the version number: `Version: 2026-08-21 v5` became
# `2027-08-21 v5` with corpus_version 2027 (CEDA, 3 Dec 2026), and Prime100 was next. This teaches it the date-style line (the
# version is the vN after the date; the line is rewritten to the `Version: N · DATE` form sync.py accepts), caps a version
# number at three digits, and refuses a Version line it cannot read instead of guessing.
DEMOTE_OLD_RE = 'VERSION_RE = re.compile(r"^Version:\\s*v?(\\d+)\\b(.*)$", re.M)'
DEMOTE_NEW_RE = '''VERSION_RE = re.compile(r"^Version:\\s*(?:\\d{4}-\\d{2}-\\d{2}\\s+)?v?(\\d{1,3})\\b(?![-\\d])(.*)$", re.M)
LEGACY_DATE_RE = re.compile(r"^Version:\\s*(\\d{4}-\\d{2}-\\d{2})\\s", re.M)


def version_rest(vm):
    """What follows the version number, in the `\\u00b7 DATE ...` form. A date-style line (`Version: 2026-08-21 v5 \\u00b7 ...`) carries
    its date before the number: put it back where the rest of the script expects it."""
    legacy = LEGACY_DATE_RE.match(vm.group(0))
    return " \\u00b7 %s%s" % (legacy.group(1), vm.group(2)) if legacy else vm.group(2)'''
DEMOTE_GUARD_OLD = '''    vm = VERSION_RE.search(original) if a.file == "current-state.md" else None
'''
DEMOTE_GUARD_NEW = DEMOTE_GUARD_OLD + '''    if a.file == "current-state.md" and vm is None and re.search(r"^Version:", original, re.M):
        raise Refused("malformed-version-line", "current-state.md has a Version line this script cannot read; fix it to `Version: N \\u00b7 YYYY-MM-DD`")
'''
DEMOTE_SUP_OLD = '''            rest = re.sub(r"supersedes v\\d+", "supersedes v%d" % n, d1.group(2))
'''
DEMOTE_SUP_NEW = DEMOTE_SUP_OLD + '''            rest = re.sub(r"(supersedes v%d \\()\\d{4}-\\d{2}-\\d{2}" % n, lambda m: m.group(1) + old_date, rest, count=1)
'''
DEMOTE_MATCH_OLD = "DOT_DATE.match(vm.group(2))"
DEMOTE_MATCH_NEW = "DOT_DATE.match(version_rest(vm))"


def patch_demote(skill):
    p = os.path.join(skill, "scripts", "demote.py")
    if not os.path.exists(p):
        print("no demote.py: nothing to patch")
        return 0
    s = open(p, encoding="utf-8").read()
    if "def version_rest" in s:
        print("demote.py already applied")
        return 0
    if DEMOTE_OLD_RE not in s:
        print("demote.py fixed upstream: nothing to patch")     # the buggy pattern is gone
        return 0
    if (s.count(DEMOTE_GUARD_OLD), s.count(DEMOTE_SUP_OLD), s.count(DEMOTE_MATCH_OLD)) != (1, 1, 2):
        print("demote.py has the year-as-version bug but is not the version the patch was written for; not patched", file=sys.stderr)
        return 3
    s = s.replace(DEMOTE_OLD_RE, DEMOTE_NEW_RE, 1).replace(DEMOTE_GUARD_OLD, DEMOTE_GUARD_NEW, 1)
    s = s.replace(DEMOTE_SUP_OLD, DEMOTE_SUP_NEW, 1).replace(DEMOTE_MATCH_OLD, DEMOTE_MATCH_NEW)
    ast.parse(s)
    open(p + ".tmp", "w", encoding="utf-8").write(s)
    os.replace(p + ".tmp", p)
    print("demote.py applied")
    return 0


# apply-pending fails every run, forever, on a delta somebody already applied by hand (Sydney Opera House 2026-11-17-aayushb-1630 and
# Service Foods 2026-11-17-owenb-1354: a maintainer's tidy folded the delta in, so its current_state is the live version and the check
# "Version must go 4 -> 5" can never pass). This teaches apply-pending to recognise that case and close the delta instead. It writes
# NOTHING to current-state / now / changelog / manifest: it only archives the delta files, closes the marker and clears the failure
# record. "Already applied" needs ALL of: the changelog has an entry for the delta (names its id, or has the exact heading and summary
# line apply writes), every manifest row it adds is live (gmail by fingerprint, others by type and id or title), a current_state in the
# delta has the live Version, the session log it names exists, and each register append is live; a delta with open_items is never
# matched. Anything else behaves exactly as before. Or: every part is already in archive/pending-applied/ with identical content.
APPLIED_ANCHOR_DEF = "def cmd_apply_pending(a) -> int:\n"
APPLIED_ANCHOR_CALL = """            res, code = run_close(a.kb, delta, None, a.dry_run, now, from_pending=True)
            if res.get("ok"):
"""
APPLIED_HELPER = r'''def _changelog_blocks(text: str) -> list:
    blocks, cur = [], None
    for ln in text.split("\n"):
        if ln.startswith("## "):
            cur = [ln]
            blocks.append(cur)
        elif cur is not None:
            cur.append(ln)
    return ["\n".join(b) for b in blocks]


def applied_by_hand(kb: str, delta: dict, ident: str, files: list):
    """Return a dict (id, why, rows, msg) when this pending delta is provably already live, else None (never guess)."""
    adir = os.path.join(kb, "archive", "pending-applied")
    try:
        if files and all(os.path.exists(os.path.join(adir, os.path.basename(p))) and
                         read_json(os.path.join(adir, os.path.basename(p))) == read_json(p) for p in files):
            return {"id": ident, "why": "already in archive/pending-applied", "rows": 0, "msg": "already in archive/pending-applied"}
        member, date = delta.get("member"), delta.get("date")
        if not member or not date or delta.get("trivial") or delta.get("open_items"):
            return None
        kind = delta.get("kind", "session")
        summary = " ".join((delta.get("summary") or "").split())
        idre = re.compile(r"(?<![\w-])%s(?![\w-])" % re.escape(ident))
        head = "## %s — %s (%s)" % (date, member, kind)
        blocks = _changelog_blocks(rd(kbp(kb, "changelog.md")))
        if not any(idre.search(b) or (summary and b.split("\n")[0] == head and ("- " + summary) in b.split("\n")) for b in blocks):
            return None
        errs, rows = validate_rows(delta.get("manifest_rows", []))
        if errs:
            return None
        man = json.loads(rd(kbp(kb, "source-manifest.json")))
        S = man.get("sources", [])
        for r in rows:
            if r["type"] == "gmail":
                ok = any(s.get("type") == "gmail" and s.get("fingerprint") == r["fingerprint"] for s in S)
            elif r.get("id"):
                ok = any(s.get("type") == r["type"] and s.get("id") == r["id"] for s in S)
            else:
                ok = any(s.get("type") == r["type"] and s.get("title") == r.get("title") for s in S)
            if not ok:
                return None
        dc = delta.get("current_state")
        if dc:
            new_cs = rd(dc["path"]) if dc.get("path") else dc["content"]
            nv, ov = version_of(new_cs), version_of(rd(kbp(kb, "current-state.md")))
            if not nv or not ov or nv[0] != ov[0]:
                return None
        slog = delta.get("session_log")
        if slog:
            fn = "%s-%s-%s.md" % (date, short_member(member), re.sub(r"[^a-z0-9-]", "-", slog["slug"].lower()))
            if not os.path.exists(os.path.join(kb, "session-logs", fn)):
                return None
        for ra in delta.get("register_appends", []):
            p = kbp(kb, ra["file"])
            if not os.path.exists(p) or ra["text"].strip("\n") not in rd(p):
                return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return {"id": ident, "why": "changelog entry and manifest rows live", "rows": len(rows),
            "msg": "matched changelog entry and %d manifest rows" % len(rows)}


def close_applied_by_hand(kb: str, delta: dict, ident: str, files: list, now: datetime) -> None:
    """Archive the delta files (never overwrite), close its marker as an applied delta's is, drop its failure record."""
    adir = os.path.join(kb, "archive", "pending-applied")
    os.makedirs(adir, exist_ok=True)
    for p in files:
        dest = os.path.join(adir, os.path.basename(p))
        n = 0
        while os.path.exists(dest):
            n += 1
            dest = os.path.join(adir, os.path.basename(p) + ".dup%d" % n)
        shutil.move(p, dest)
    if delta.get("marker"):
        cand = os.path.join(kb, "session-logs", os.path.basename(delta["marker"]))
        if os.path.exists(cand):
            when = U.parse_time(delta["closed_at"]) if delta.get("closed_at") else now
            close_marker(kb, cand, delta.get("date") or nz_today(when), nz_hm(when))
    fp = os.path.join(kb, "pending-failures.json")
    rec = read_json(fp) if os.path.exists(fp) else None
    if isinstance(rec, dict):
        left = [f for f in rec.get("failed", []) if f.get("id") != ident]
        if left:
            rec["failed"] = left
            wr(fp, json.dumps(rec, indent=1, ensure_ascii=False))
        else:
            os.remove(fp)


'''
APPLIED_CALL_NEW = """            hit = applied_by_hand(a.kb, delta, ident, g["files"])
            if hit:
                print("already applied: %s (%s)" % (ident, hit["msg"]), file=sys.stderr)
                already.append({"id": ident, "why": hit["why"], "manifest_rows": hit["rows"], "dry_run": bool(a.dry_run)})
                if not a.dry_run:
                    close_applied_by_hand(a.kb, delta, ident, g["files"], now)
                continue
""" + APPLIED_ANCHOR_CALL
APPLIED_INIT_OLD = "    applied, failed, waiting, others = [], [], [], []\n"
APPLIED_INIT_NEW = "    applied, failed, waiting, others, already = [], [], [], [], []\n"
APPLIED_OUT_OLD = '    out = {"applied": applied, "failed": failed, "waiting_for_parts": waiting, "unreadable": pf["bad"],'
APPLIED_OUT_NEW = '    out = {"applied": applied, "already_applied": already, "failed": failed, "waiting_for_parts": waiting, "unreadable": pf["bad"],'


def patch_applied(skill):
    p = os.path.join(skill, "scripts", "sync.py")
    if not os.path.exists(p):
        print("no sync.py: nothing to patch")
        return 0
    s = open(p, encoding="utf-8").read()
    if "def applied_by_hand" in s:
        print("sync.py already-applied patch already applied")
        return 0
    if "Version must go" not in s or "already applied:" in s:
        print("sync.py already-applied: fixed upstream: nothing to patch")
        return 0
    counts = (s.count(APPLIED_ANCHOR_DEF), s.count(APPLIED_ANCHOR_CALL), s.count(APPLIED_INIT_OLD), s.count(APPLIED_OUT_OLD))
    if counts != (1, 1, 1, 1) or not all(x in s for x in ("def close_marker(", "def read_json(", "def nz_hm(", "def short_member(")):
        print("sync.py has the hand-applied-delta failure but is not the version the patch was written for; not patched", file=sys.stderr)
        return 3
    s = s.replace(APPLIED_ANCHOR_DEF, APPLIED_HELPER + APPLIED_ANCHOR_DEF, 1)
    s = s.replace(APPLIED_ANCHOR_CALL, APPLIED_CALL_NEW, 1).replace(APPLIED_INIT_OLD, APPLIED_INIT_NEW, 1)
    s = s.replace(APPLIED_OUT_OLD, APPLIED_OUT_NEW, 1)
    ast.parse(s)
    open(p + ".tmp", "w", encoding="utf-8").write(s)
    os.replace(p + ".tmp", p)
    print("sync.py already-applied patch applied")
    return 0


def main():
    return patch_sync(sys.argv[1]) or patch_demote(sys.argv[1]) or patch_applied(sys.argv[1])


if __name__ == "__main__":
    sys.exit(main())
