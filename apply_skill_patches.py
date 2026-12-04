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


def main():
    return patch_sync(sys.argv[1]) or patch_demote(sys.argv[1])


sys.exit(main())
