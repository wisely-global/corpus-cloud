#!/usr/bin/env python3
"""Mechanics of the hourly unattended corpus run in the cloud container.

The judgement parts of a run (reading Drive documents, summarising, composing sweep deltas,
reading the Accounts board, sending board write-backs, email and Slack) stay with the agent.
This tool does the repeated mechanical parts, in the order a run needs them, and prints JSON.

  begin [--mode changed|nightly]  (scheduled runs only: CORPUS_SCHEDULED_RUN=1) check rclone/skill, stage Wisely Shared Config, start the run record
  discover                   one Drive listing: files changed since the last run + pending syncs
                             (nightly: also every client with manifest activity in the last 90 days)
  stages-from-board --file F turn a saved Accounts board read into stages.json for the candidates
  plan --stages FILE         plan the run, stage the corpus folders it needs, preflight each client
  maintenance                nightly only: the clients the night's maintenance pass can fix (cap 6), staged
  requests                   nightly only: pending build requests (at most two a run)
  shadow CLIENT              nightly only: stage the client's shadow corpus folder for a build request
  apply-pending CLIENT       undo copies + apply a client's pending syncs (restores on a crash)
  undo CLIENT                undo copies before a sweep writes (safe to repeat)
  drive-diff CLIENT          the client's Drive files that are new or changed against its manifest
  demote CLIENT [--file F]   nightly only: demote an over-budget current-state.md or now.md (handles the undo copies)
  record-swept CLIENT        record a client as swept (builds the --file list from the undo folder)
  wrap CLIENT                after a client's writes: maintenance, brief.json, company index
  advise [--run ID|--hours N] [--conflicts brief|full] a plain-text "how to resolve" block (owner, what it means, commands) for the emails
  manifest-fill CLIENT [--apply]  fill title/location/modifiedTime on a client's Drive manifest rows from Drive (dry run by default)
  finish [--no-push]         finish the record, fold the tidy queue, push everything to Drive

Environment: STAGE_ROOT (as corpus_stage.py), SKILL_DIR (default: the installed client-corpus
skill), CORPUS_WORK (scratch folder, default ~/.corpus-work), GMAIL_SWEEP (on|off, default off). Exit 3 means stop and treat as an error.
"""
import argparse, glob, json, os, re, shutil, subprocess, sys, time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
KB = "Claude Project Knowledge Base"
CLIENTS = "Shared drives/Consulting | Clients"
OPS = "Shared drives/Consulting | Operations/Wisely Shared Config"
UNDO_FILES = ("now.md", "current-state.md", "changelog.md", "source-manifest.json")


def root():
    return os.path.expanduser(os.environ.get("STAGE_ROOT", "~/Library/CloudStorage/GoogleDrive-wisely-svc"))


def work():
    d = os.path.expanduser(os.environ.get("CORPUS_WORK", "~/.corpus-work"))
    os.makedirs(d, exist_ok=True)
    return d


def skill():
    d = os.environ.get("SKILL_DIR")
    if d:
        return d
    c = sorted(glob.glob(os.path.expanduser("~/.claude/plugins/synced/*/client-corpus*/skills/client-corpus")))
    return c[-1] if c else None


def runs_dir():
    return os.path.join(root(), OPS, "corpus-runs")


def kb_of(client):
    return os.path.join(root(), CLIENTS, client, KB)


def out(obj, code=0):
    print(json.dumps(obj, indent=1, ensure_ascii=False))
    sys.exit(code)


def sh(cmd, check=False, timeout=None):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError("%s failed (%d): %s" % (cmd[1] if len(cmd) > 1 else cmd[0], p.returncode, (p.stderr or p.stdout).strip()[-500:]))
    return p


def py(script, args):
    return sh([sys.executable, os.path.join(skill(), "scripts", script)] + args)


def jpy(script, args):
    p = py(script, args)
    try:
        return p.returncode, json.loads(p.stdout or "{}")
    except json.JSONDecodeError:
        return p.returncode, {"raw": (p.stdout + p.stderr).strip()[-500:]}


def rclone(args, timeout=None):
    b = os.environ.get("RCLONE_BIN") or shutil.which("rclone") or os.path.expanduser("~/.local/bin/rclone")
    cmd = [b] + args
    if os.environ.get("RCLONE_CONFIG"):
        cmd += ["--config", os.environ["RCLONE_CONFIG"]]
    return sh(cmd, timeout=timeout)


RCLONE_ATTEMPTS = int(os.environ.get("CORPUS_RCLONE_ATTEMPTS", "2"))
RCLONE_BACKOFF = (5, 15)


def rclone_retry(args, timeout, attempts=None):
    """rclone with a per-call timeout (the child is killed when it stalls) and a retry. A non-zero exit or a timeout
    is a failed attempt; after the last one raises RuntimeError. Returns the CompletedProcess of the first success."""
    attempts = attempts or RCLONE_ATTEMPTS
    last = ""
    for i in range(attempts):
        try:
            p = rclone(args, timeout=timeout)
            if p.returncode == 0:
                return p
            last = "exit %d: %s" % (p.returncode, (p.stderr or p.stdout or "").strip()[-300:])
        except subprocess.TimeoutExpired:
            last = "no result after %ds (killed)" % timeout
        if i < attempts - 1:
            time.sleep(RCLONE_BACKOFF[min(i, len(RCLONE_BACKOFF) - 1)])
    raise RuntimeError("rclone %s failed after %d attempts: %s" % (args[0], attempts, last))


def kb_titles(client):
    """`rclone lsjson` of a client's KB folder. A client with no KB folder yields [] (rclone prints a truncated "[" and
    "directory not found", which must not crash the run); any other rclone failure still raises."""
    p = rclone(["lsjson", "clients:%s/%s" % (client, KB), "--no-modtime"])
    if p.returncode != 0:
        if "directory not found" in p.stderr and "didn't find section" not in p.stderr and "Failed to create file system" not in p.stderr:
            return []
        raise RuntimeError("lsjson failed: " + p.stderr.strip()[-400:])
    return json.loads(p.stdout or "[]")


def stage(args):
    return sh([sys.executable, os.path.join(HERE, "corpus_stage.py")] + args)


def state():
    p = os.path.join(work(), "run.json")
    if not os.path.exists(p):
        out({"ok": False, "error": "no run started: run `begin` first"}, 3)
    return json.load(open(p))


def save(name, obj):
    json.dump(obj, open(os.path.join(work(), name), "w"), indent=1)


def load(name, default=None):
    p = os.path.join(work(), name)
    return json.load(open(p)) if os.path.exists(p) else default


def event(kind, detail):
    s = state()
    py("unattended.py", ["record", "event", "--runs-dir", runs_dir(), "--run-id", s["run_id"], "--kind", kind, "--detail", detail[:200]])


def record_client(client_short, outcome, reason=None, sources="", extra=None):
    s = state()
    a = ["record", "client", "--runs-dir", runs_dir(), "--run-id", s["run_id"], "--client", client_short, "--outcome", outcome]
    if reason:
        a += ["--reason", reason]
    if sources:
        a += ["--sources", sources]
    a += extra or []
    return jpy("unattended.py", a)


def gmail_on():
    """GMAIL_SWEEP=on lets a run sweep Gmail. Off by default: the service account's mailbox holds no Clients/* labels,
    so client email reaches the corpus through people's own sweeps (pending syncs), not through this task."""
    return os.environ.get("GMAIL_SWEEP", "off").strip().lower() in ("on", "1", "yes", "true")


def strip_gmail(plan):
    """Drop the gmail source from every planned and carried-over client (the carry-over is written to the run
    state by `record finish`, so a later hourly run must not inherit a source this task cannot read)."""
    for key in ("sweep_now", "carry_over"):
        for c in plan.get(key, []):
            if "sources" in c:
                c["sources"] = [x for x in c["sources"] if x != "gmail"]
    return plan


def folder_name(client):
    """Accept either the Drive folder name or the registry short name for a client (the sessions mixed them up once)."""
    cands = load("candidates.json", {}) or {}
    if client in cands:
        return client
    inv = {v: k for k, v in (load("shorts.json", {}) or {}).items()}
    return inv.get(client, client)


def short_of(client):
    return (load("shorts.json", {}) or {}).get(client, client)


# ---------------------------------------------------------------- begin
SCHEDULED_ENV = "CORPUS_SCHEDULED_RUN"


def scheduled_run_signal(a):
    """True only when the caller says it is the scheduled hourly or nightly run: env CORPUS_SCHEDULED_RUN=1 (put on the
    `R begin` line of the job prompts, not in cc-env.sh, which every session sources) or --i-am-the-scheduled-run."""
    return os.environ.get(SCHEDULED_ENV) == "1" or bool(getattr(a, "i_am_the_scheduled_run", False))


def cmd_begin(a):
    if not scheduled_run_signal(a):
        out({"ok": False, "error": "begin starts an org-wide run record and belongs to the scheduled hourly and nightly runs only; "
                                   "refusing because neither %s=1 nor --i-am-the-scheduled-run is present. For one client use tidy, "
                                   "queue-reconcile, manifest-fill or the skill's scripts (CLAUDE.md)." % SCHEDULED_ENV}, 3)
    probs = []
    if not skill() or not os.path.exists(os.path.join(skill(), "scripts", "unattended.py")):
        probs.append("client-corpus skill not available")
    try:
        remotes = rclone(["listremotes"]).stdout.split()
    except Exception as e:  # noqa: BLE001
        remotes, probs = [], probs + ["rclone not available: %s" % e]
    for r in ("clients:", "ops:"):
        if remotes and r not in remotes:
            probs.append("rclone remote %s missing" % r)
    if probs:
        out({"ok": False, "error": "; ".join(probs)}, 3)
    p = stage(["pull", "--fresh"])
    if p.returncode != 0:
        out({"ok": False, "error": "stage pull failed", "detail": (p.stdout + p.stderr)[-600:]}, 3)
    rc, d = jpy("unattended.py", ["record", "start", "--runs-dir", runs_dir(), "--mode", a.mode])
    if rc == 3:
        out({"ok": True, "stop": "another run started less than three hours ago is still in progress"}, 0)
    if rc != 0:
        out({"ok": False, "error": "record start failed", "detail": d}, 3)
    for f in glob.glob(os.path.join(work(), "*.json")):
        os.remove(f)
    save("run.json", {"run_id": d["run_id"], "since": d["since"], "mode": a.mode, "started": time.time(), "interrupted": d.get("interrupted", [])})
    out({"ok": True, "run_id": d["run_id"], "mode": a.mode, "since": d["since"], "interrupted": d.get("interrupted", [])})


# ---------------------------------------------------------------- discover
def parse_iso(t):
    return datetime.strptime(t[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)


def nightly_activity(ids, days=90):
    """Clients with a corpus whose source-manifest.json shows activity in the last `days` days.
    Reads each corpus client's manifest straight from Drive, in parallel (the index has no last_activity)."""
    from concurrent.futures import ThreadPoolExecutor
    idx = os.path.join(root(), OPS, "corpus-index.json")
    try:
        rows = json.load(open(idx)).get("clients", [])
    except Exception:  # noqa: BLE001
        rows = []
    cutoff = datetime.now(timezone.utc).timestamp() - days * 86400

    def one(r):
        name = r.get("folder_name")
        if not name or name not in ids:
            return None
        try:
            p = subprocess.run([os.environ.get("RCLONE_BIN") or shutil.which("rclone") or os.path.expanduser("~/.local/bin/rclone"),
                                "cat", "clients:%s/%s/source-manifest.json" % (name, KB)] +
                               (["--config", os.environ["RCLONE_CONFIG"]] if os.environ.get("RCLONE_CONFIG") else []),
                               capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return None     # stalled: not an activity candidate tonight
        if p.returncode != 0:
            return None
        try:
            la = (json.loads(p.stdout).get("last_activity") or "")[:10]
            t = datetime.strptime(la, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() if la else 0
        except Exception:  # noqa: BLE001
            return None
        return {"client": r.get("short") or name, "folder_name": name, "last_activity": la} if t >= cutoff else None

    with ThreadPoolExecutor(max_workers=8) as ex:
        return [x for x in ex.map(one, rows) if x]


def carried_over_folders(ids):
    """Drive folder names of the clients the last completed run carried over (corpus-runs/corpus-run-state.json).
    A carry-over entry names the client by registry short name or by folder name, so the corpus index maps
    short names back to folders. Only folders that exist on Drive (`ids`) are returned."""
    try:
        co = json.load(open(os.path.join(runs_dir(), "corpus-run-state.json"))).get("carry_over") or []
    except Exception:  # noqa: BLE001
        return []
    try:
        rows = json.load(open(os.path.join(root(), OPS, "corpus-index.json"))).get("clients", [])
    except Exception:  # noqa: BLE001
        rows = []
    by_short = {r["short"]: r["folder_name"] for r in rows if r.get("short") and r.get("folder_name")}
    found = []
    for e in co:
        name = e.get("client") if isinstance(e, dict) else e
        folder = name if name in ids else by_short.get(name)
        if folder in ids and folder not in found:
            found.append(folder)
    return found


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def watch_path():
    return os.path.join(runs_dir(), "pending-watch.json")


def write_pending_watch(pend, ids):
    """corpus-runs/pending-watch.json: what is waiting to be applied (and what failed), as of the last discover. It is how the
    07:00 summary (which reads only the run records) can say a sync has waited more than a day."""
    try:
        old = json.load(open(watch_path())).get("clients", {})
    except Exception:  # noqa: BLE001
        old = {}
    clients, failfile = {}, set()
    for e in pend:
        parts = e["Path"].split("/")
        if parts[0] not in ids or not parts[2].startswith("pending-") or not parts[2].endswith(".json"):
            continue
        if parts[2] == "pending-failures.json":
            failfile.add(parts[0])
        else:
            clients.setdefault(parts[0], {"waiting": [], "failed": []})["waiting"].append({"file": parts[2], "since": e["ModTime"][:19] + "Z"})
    for c in failfile:
        # A failed sync stays put as a pending file, so a failure list is open only while a pending file still waits
        # beside it. When a tidy folds the sync in by hand and archives the file, nothing rewrites the list; counting
        # it anyway re-raised the same "failed to apply" line every hour (Service Foods, Sydney Opera House).
        if clients.get(c, {}).get("waiting"):
            clients[c]["failed"] = old.get(c, {}).get("failed") or ["see pending-failures.json"]
    os.makedirs(runs_dir(), exist_ok=True)
    json.dump({"updated": now_iso(), "clients": clients}, open(watch_path(), "w"), indent=1)


def update_pending_watch():
    """At finish: syncs applied this run are no longer waiting; syncs that failed to apply are recorded as failed."""
    try:
        w = json.load(open(watch_path()))
    except Exception:  # noqa: BLE001
        return
    applied = set(load("applied-syncs.json", []))
    failed = load("failed-syncs.json", {})
    for c, v in list(w.get("clients", {}).items()):
        v["waiting"] = [x for x in v.get("waiting", []) if _pend_id(x["file"]) not in applied]
        if c in failed:
            v["failed"] = failed[c]
        if not v["waiting"] and not v.get("failed"):
            del w["clients"][c]
    json.dump(w, open(watch_path(), "w"), indent=1)


def split_top_folders(top):
    """({name: id} for client folders with a unique name, {name: [ids]} for names used by more than one folder).
    Two top-level folders with one name cannot be told apart by name, and a name-keyed map would silently keep
    the last one, so such a client is left out of the run (and reported) until a person merges or renames them."""
    by_name = {}
    for e in top:
        by_name.setdefault(e["Name"], []).append(e["ID"])
    return ({n: v[0] for n, v in by_name.items() if len(v) == 1}, {n: v for n, v in by_name.items() if len(v) > 1})


def compute_no_corpus(ids, files, dirs):
    """{folder name: {folder_id, files}} for client folders with no corpus folder and no shadow build under way. `files` are the
    drive listing's entries outside any corpus folder, `dirs` the client folders' subfolders (two levels). Duplicate-named
    folders are not in `ids`, so they never appear."""
    has_kb = {d["Path"].split("/")[0] for d in dirs if d.get("Path", "").endswith("/" + KB)}
    has_shadow = {d["Path"].split("/")[0] for d in dirs if d.get("Path", "").endswith("/" + KB + " (shadow)")}
    count, newest = {}, {}
    for e in files:
        parts = e["Path"].split("/")
        if len(parts) >= 2:
            count[parts[0]] = count.get(parts[0], 0) + 1
            newest[parts[0]] = max(newest.get(parts[0], ""), (e.get("ModTime") or "")[:10])
    return {n: {"folder_id": fid, "files": count.get(n, 0), "newest": newest.get(n) or None}
            for n, fid in ids.items() if n not in has_kb and n not in has_shadow}


FOLDER_MIME = "application/vnd.google-apps.folder"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"
# Native Google files are listed under the name rclone gives them (its default export formats), so titles stay what
# every earlier run recorded. Other Google types (forms, sites, vids...) have no export and were never listed.
EXPORT_EXT = {"application/vnd.google-apps.document": ".docx", "application/vnd.google-apps.spreadsheet": ".xlsx",
              "application/vnd.google-apps.presentation": ".pptx", "application/vnd.google-apps.drawing": ".svg"}
DRIVE_LIST_SECONDS = int(os.environ.get("CORPUS_DRIVE_LIST_SECONDS", "300"))


def drive_entries(items, drive_id, resolve=None):
    """Turn a flat Drive listing (drive_api.list_drive) into the shapes discover works with, the same ones
    `rclone lsjson` gave: (top, files, dirs2, skipped).
      top     [{Name, ID}] the top-level folders
      files   [{Path, Name, ID, ModTime, Size}] every file outside a corpus subfolder (KB/x/...) and outside a shadow corpus
      dirs2   [{Path}] folders one and two levels down
      skipped {"dangling_shortcuts": [paths], "folder_shortcuts": [paths]}   (maintainer information)
    A shortcut to a file is listed as rclone lists it: at the shortcut's place and name, with the target's modified
    time and the target's id (rclone gave "target<TAB>shortcut" as the id, which no Drive call accepts; the target id
    alone is what the callers need). `resolve(target_id)` fetches a target that is not on this drive; None means it is
    gone or out of reach, a dangling shortcut, which is listed as the shortcut itself and named in `skipped`.
    A shortcut to a folder is not followed (rclone would list inside it; the drive has none)."""
    by = {x["id"]: x for x in items}
    cache = {}

    def parts_of(x):
        if x["id"] in cache:
            return cache[x["id"]]
        chain, cur, seen = [], x, set()
        while True:
            chain.append(cur["name"].replace("/", "\uff0f"))       # rclone's stand-in for a slash in a name
            seen.add(cur["id"])
            parent = (cur.get("parents") or [None])[0]
            if parent == drive_id:
                res = list(reversed(chain))
                break
            if parent not in by or parent in seen:
                res = None                                          # not attached to the drive root: unreachable by path
                break
            cur = by[parent]
            if cur["id"] in cache:
                res = cache[cur["id"]] and cache[cur["id"]] + list(reversed(chain))
                break
        cache[x["id"]] = res
        return res

    top, files, dirs2, skipped = [], [], [], {"dangling_shortcuts": [], "folder_shortcuts": []}
    for x in items:
        parts = parts_of(x)
        if not parts:
            continue
        mime = x.get("mimeType", "")
        if mime == FOLDER_MIME:
            if len(parts) == 1:
                top.append({"Name": parts[0], "ID": x["id"]})
            if len(parts) <= 2:
                dirs2.append({"Path": "/".join(parts)})
            continue
        d = parts[:-1]
        if KB in d[:-1] or (KB + " (shadow)") in d:
            continue
        src = x
        if mime == SHORTCUT_MIME:
            det = x.get("shortcutDetails") or {}
            if det.get("targetMimeType") == FOLDER_MIME:
                skipped["folder_shortcuts"].append("/".join(parts))
                continue
            tid = det.get("targetId")
            src = by.get(tid) or (resolve(tid) if resolve and tid else None)
            if not src:
                skipped["dangling_shortcuts"].append("/".join(parts))
                src, mime = x, ""                                   # listed as the shortcut itself, as rclone does
            else:
                mime = src.get("mimeType", "")
        if mime.startswith("application/vnd.google-apps."):
            if mime not in EXPORT_EXT:
                continue
            parts = parts[:-1] + [parts[-1] + EXPORT_EXT[mime]]
        files.append({"Path": "/".join(parts), "Name": parts[-1], "ID": src["id"], "ModTime": src.get("modifiedTime") or "",
                      "Size": int(src["size"]) if mime not in EXPORT_EXT and src.get("size") is not None else -1})
    return top, files, dirs2, skipped


def rclone_listings():
    """The old route, kept only for an environment that has rclone remotes but no service-account key in its variables."""
    top = json.loads(rclone_retry(["lsjson", "clients:", "--dirs-only", "--no-modtime", "--no-mimetype"], 30).stdout)
    p = rclone_retry(["lsjson", "clients:", "-R", "--fast-list", "--files-only", "--no-mimetype",
                      "--filter", "- **/%s/*/**" % KB, "--filter", "- **/%s (shadow)/**" % KB, "--filter", "+ **"], 190)
    d = rclone_retry(["lsjson", "clients:", "-R", "--dirs-only", "--max-depth", "2", "--no-modtime", "--no-mimetype"], 60)
    return top, json.loads(p.stdout or "[]"), json.loads(d.stdout or "[]"), {}


def drive_listings():
    """(top, files, dirs2, skipped) for the Clients drive; raises RuntimeError when no listing could be had.

    One flat Drive API query, not `rclone lsjson -R --fast-list`. rclone asks for 50 folders' children per request and,
    when one such request comes back empty, takes it for a Drive bug and lists every remaining folder one request at a
    time. On this drive more than a quarter of the folders are empty, so that happened on every listing, and the same
    unchanged drive took anywhere from 37 s to over 7 minutes: the "discover timed out twice" runs of Dec 2026. The flat
    query costs about 65 requests and a minute whatever the folder tree looks like, and is cut off after
    DRIVE_LIST_SECONDS (300 s), inside the job prompts' 600 s command timeout."""
    if not (os.environ.get("GDRIVE_SA_JSON_B64") or os.environ.get("GDRIVE_SA_JSON")) or not os.environ.get("CLIENTS_DRIVE_ID"):
        return rclone_listings()
    import drive_api
    api = drive_api.DriveApi()
    items = api.list_drive(deadline=time.time() + DRIVE_LIST_SECONDS)
    return drive_entries(items, api.drive_id, api.get_listed)



DISCOVER_NEXT = "use the skill's connector route (unattended.md step 2) and record an unreachable event"
DISCOVER_FAILED = "discover_failed.json"


def discover_failed(s, err):
    """A failed Drive listing means this run never looked at its window. Remember the window's start so `finish` can
    leave the run state where it was: otherwise the record closes as complete, the next run asks only from this run's
    start, and what changed in between is not seen until the nightly activity sweep."""
    save(DISCOVER_FAILED, {"since": s["since"], "run_id": s["run_id"]})
    out({"ok": False, "error": "discover: %s" % err, "next": DISCOVER_NEXT,
         "since_kept": "finish will not move the since time forward, so the next run covers this window"}, 3)


def keep_since_after_failed_discover():
    """Called by finish once the record is closed. If this run's discover failed (and no later attempt worked), put the
    run state's last_completed_run_start back to this run's `since`, so the next run's window starts where this one's did.
    Returns the restored time, or None when nothing needed doing."""
    f = load(DISCOVER_FAILED)
    if not f:
        return None
    sp = os.path.join(runs_dir(), "corpus-run-state.json")
    try:
        st = json.load(open(sp))
    except Exception:  # noqa: BLE001
        return None
    if st.get("last_completed_run_id") != f.get("run_id"):
        return None                                     # the state was not moved by this run: leave it
    st["last_completed_run_start"] = f["since"]
    with open(sp + ".tmp", "w") as fh:
        fh.write(json.dumps(st, indent=1, sort_keys=True) + "\n")
    os.replace(sp + ".tmp", sp)
    os.remove(os.path.join(work(), DISCOVER_FAILED))
    return f["since"]


def cmd_discover(a):
    s = state()
    since = parse_iso(s["since"])
    # The three listings discover needs (top-level folders, every file outside the corpus subfolders, the client folders'
    # subfolders) come from ONE flat Drive API query. It yields the files changed since the last run and the pending
    # syncs (client/KB/pending-*.json), which are old files, so no age filter. See drive_listings for why not rclone.
    try:
        top, listing, dirs2, skipped = drive_listings()
    except RuntimeError as e:
        discover_failed(s, e)
    ids, dup_folders = split_top_folders(top)
    save("dup_folders.json", dup_folders)       # read by stages-from-board to build the conflict cards
    if os.path.exists(os.path.join(work(), DISCOVER_FAILED)):
        os.remove(os.path.join(work(), DISCOVER_FAILED))    # a retry within this run worked: the window is covered
    changed = [e for e in listing if KB not in e["Path"].split("/")[:-1]]
    pend = [e for e in listing if len(e["Path"].split("/")) == 3 and e["Path"].split("/")[1] == KB]
    # Every client folder that holds files and has no corpus (nor a shadow build in progress): `R build-requests` files a build for it.
    save("no_corpus.json", compute_no_corpus(ids, changed, dirs2))
    changes, byc = [], {}
    for e in changed:
        mt = parse_iso(e["ModTime"])
        if mt <= since:
            continue
        parts = e["Path"].split("/")
        cli = parts[0]
        if cli not in ids or len(parts) < 2:
            continue
        changes.append({"file_id": e["ID"], "title": parts[-1], "modified_time": e["ModTime"][:19] + "Z",
                        "client_folder_id": ids[cli], "client_folder_name": cli, "path": parts[:-1]})
        byc.setdefault(cli, {"changes": 0, "pending": []})["changes"] += 1
    for e in pend:
        parts = e["Path"].split("/")
        if parts[2].startswith("pending-") and parts[2].endswith(".json") and parts[2] != "pending-failures.json" and parts[0] in ids:
            byc.setdefault(parts[0], {"changes": 0, "pending": []})["pending"].append(parts[2])
    # Never guess which of two same-named folders is the client. Say so only when work is actually blocked
    # (a changed file since the last run or a pending sync under that name); an idle duplicate, such as an empty
    # template shell from a double create, is a maintainer note, not an error the hourly run re-raises every hour.
    for name, fids in sorted(dup_folders.items()):
        blocked = any(e["Path"].split("/")[0] == name and len(e["Path"].split("/")) > 1 and parse_iso(e["ModTime"]) > since for e in changed) \
            or any(e["Path"].split("/")[0] == name and e["Path"].split("/")[2].startswith("pending-") for e in pend)
        note = "%s: duplicate-titles: %d top-level client folders share this name (%s)" % (name, len(fids), ", ".join(f[:8] for f in fids))
        if blocked:
            record_client(name, "skipped", "duplicate-titles", "drive")
            event("maintainer-note", note)
        else:
            event("maintainer-note", note + " (idle: no changed files or pending syncs, so nothing is blocked)")
    # Carried-over clients must be candidates too: the registry is built from the candidates only, so a client
    # carried over from the last run with no new Drive change would otherwise get no registry row and be
    # dropped as no-registry-entry (and re-carried by the next nightly run, forever).
    for name in carried_over_folders(ids):
        byc.setdefault(name, {"changes": 0, "pending": []})
    write_pending_watch(pend, ids)
    activity = []
    if s.get("mode") == "nightly":
        activity = nightly_activity(ids)
        for row in activity:  # active clients join the candidates so their stage is looked up and gmail/monday swept
            byc.setdefault(row["folder_name"], {"changes": 0, "pending": []})
        save("activity.json", activity)
    save("changes.json", changes)
    save("candidates.json", {c: dict(v, folder_id=ids[c]) for c, v in byc.items()})
    npend = sum(len(v["pending"]) for v in byc.values())
    event("source", "drive (Drive API listing): %d files since last run, %d pending syncs" % (len(changes), npend))
    out({"ok": True, "mode": s.get("mode"), "files_changed": len(changes), "since": s["since"], "active_clients_90d": len(activity),
         "duplicate_folders": dup_folders or None, "shortcut_notes": {k: v for k, v in skipped.items() if v} or None,
         "clients": [{"folder_name": c, "folder_id": ids[c], "changed_files": v["changes"], "pending": v["pending"]} for c, v in sorted(byc.items())],
         "next": "look up each client's stage on the Accounts board (Account Status, Short name), write stages.json {folder_name: {short, stage}}, then run plan"})


# ---------------------------------------------------------------- plan
def cmd_plan(a):
    s = state()
    cands = load("candidates.json", {})
    stages = json.load(open(a.stages))
    missing = [c for c in cands if c not in stages]
    if missing:
        out({"ok": False, "error": "stage missing for: " + ", ".join(missing)}, 3)
    reg = [{"short_name": stages[c].get("short") or c, "stage": stages[c].get("stage", ""), "folder_id": v["folder_id"],
            "folder_name": c, "aliases": stages[c].get("aliases", [])} for c, v in cands.items()]
    save("registry.json", reg)
    save("shorts.json", {c: stages[c].get("short") or c for c in cands})
    rd = os.path.join(runs_dir(), "corpus-run-state.json")
    mode = s.get("mode", "changed")
    args = ["plan", "--changes", os.path.join(work(), "changes.json"), "--registry", os.path.join(work(), "registry.json"), "--mode", mode]
    if os.path.exists(rd):
        args += ["--state", rd]
    if mode == "nightly":
        act = [{"client": stages[r["folder_name"]].get("short") or r["folder_name"], "last_activity": r["last_activity"]} for r in load("activity.json", [])
               if r["folder_name"] in stages]
        save("activity-plan.json", act)
        args += ["--activity", os.path.join(work(), "activity-plan.json")]
    rc, plan = jpy("unattended.py", args)
    if rc != 0:
        out({"ok": False, "error": "plan failed", "detail": plan}, 3)
    if not gmail_on():
        strip_gmail(plan)
        event("source", "gmail: not swept by this task (owner setting); client email arrives through people's own sweeps")
    save("plan.json", plan)
    byshort = {r["short_name"]: r["folder_name"] for r in reg}
    sweep = [byshort.get(c["client"], c["client"]) for c in plan["sweep_now"]]
    sources_of = {byshort.get(c["client"], c["client"]): c.get("sources", []) for c in plan["sweep_now"]}
    stage_of = {r["folder_name"]: (r["stage"] or "") for r in reg}
    pend_only = [c for c, v in cands.items() if v["pending"] and c not in sweep and stage_of[c] in ("", "client", "past-client")]
    todo = list(dict.fromkeys(sweep + pend_only))
    if todo:
        cf = os.path.join(work(), "clients.txt")
        open(cf, "w").write("\n".join(todo) + "\n")
        p = stage(["pull", "--add", "--clients-file", cf])
        try:
            rep = {r["target"]: r for r in json.loads(p.stdout)["report"]}
        except Exception:  # noqa: BLE001
            out({"ok": False, "error": "client pull failed", "detail": (p.stdout + p.stderr)[-600:]}, 3)
    else:
        rep = {}
    result = []
    for c in todo:
        short = short_of(c)
        r = rep.get("client:" + c, {})
        entry = {"folder_name": c, "short": short, "sweep": c in sweep, "sources": sources_of.get(c, []), "pending": cands[c]["pending"]}
        if r.get("error"):
            reason = "duplicate-titles" if r["error"] == "duplicate-titles" else "write-failed"
            record_client(short, "skipped" if reason == "duplicate-titles" else "failed", reason, "drive")
            event("maintainer-note", "%s: %s: %s" % (short, r["error"], ", ".join(r.get("files", []))[:120]))
            entry.update(status="skipped", reason=r["error"], files=r.get("files"))
            result.append(entry)
            continue
        kb = kb_of(c)
        titles = kb_titles(c)
        tf = os.path.join(work(), "titles-%d.json" % len(result))
        json.dump([{"id": e["ID"], "title": e["Name"], "mimeType": e.get("MimeType", "")} for e in titles], open(tf, "w"))
        names = {e["Name"] for e in titles}
        bad_pending = invalid_pending_files(kb) if os.path.isdir(kb) else []
        if bad_pending:
            note_unreadable_pending(short, bad_pending)
            entry["pending_unreadable"] = [{"file": n, "why": w} for n, w in bad_pending]
        if not os.path.isdir(kb) or not titles:
            record_client(short, "skipped", "no-corpus", "drive")
            entry.update(status="skipped", reason="no-corpus")
        else:
            rc, pf = jpy("unattended.py", ["preflight", "--corpus", kb, "--titles", tf])
            if pf.get("verdict") == "skip":
                record_client(short, "skipped", pf.get("reason"), "drive")
                event("maintainer-note", "%s: %s: %s" % (short, pf.get("reason"), ", ".join(pf.get("detail") or [])[:120]))
                entry.update(status="skipped", reason=pf.get("reason"))
            else:
                _, om = jpy("unattended.py", ["open-marker", "--changelog", os.path.join(kb, "changelog.md"), "--markers-dir", os.path.join(kb, "session-logs")])
                if session_still_open(om, ended_session_markers(kb)):
                    record_client(short, "skipped", "session-open", "drive")
                    entry.update(status="skipped", reason="session-open")
                else:
                    try:
                        n = len(json.load(open(os.path.join(kb, "source-manifest.json"))).get("sources", []))
                    except Exception:  # noqa: BLE001
                        n = None
                    entry.update(status="ready", manifest_sources=n, stale_marker=bool(om.get("stale")), titles=tf, kb_files=sorted(names))
        result.append(entry)
    save("todo.json", result)
    out({"ok": True, "run_id": s["run_id"], "mode": mode, "plan_skipped": plan.get("skipped"), "unregistered": plan.get("unregistered"),
         "ambiguous": plan.get("ambiguous"), "carry_over": plan.get("carry_over"), "clients": result})


# ---------------------------------------------------------------- undo / apply
def undo_files(client):
    kb = kb_of(client)
    names = list(UNDO_FILES) + sorted(f for f in os.listdir(kb) if "register" in f and f.endswith((".md", ".tsv")))
    s = state()
    done, bad = [], []
    for f in names:
        if not os.path.isfile(os.path.join(kb, f)):
            continue
        rc, d = jpy("unattended.py", ["undo", "--corpus", kb, "--run-id", s["run_id"], "--file", os.path.join(kb, f)])
        (done if rc in (0, 3) else bad).append(f)
    return done, bad


def cmd_undo(a):
    done, bad = undo_files(a.client)
    out({"ok": not bad, "files": done, "failed": bad}, 0 if not bad else 3)


def _pend_id(fname):
    """pending-2026-11-17-aayushb-1630-p1.json -> 2026-11-17-aayushb-1630 (a multi-part sync is one id)."""
    import re
    return re.sub(r"-p\d+$", "", fname[len("pending-"):-len(".json")])


def invalid_pending_files(kb):
    """Root `pending-*.json` files in a staged KB that are not a readable delta envelope, as [(name, why)]. Read-only: nothing
    is moved or deleted. The test is the one the skill's `sync.py pending_files` applies (a JSON object holding "delta"), plus
    that "delta" is an object, so a file the skill would apply is never flagged. `pending-failures.json` is the failure record,
    not a delta. A hand-written note with no `{"pending":2,"id","part","parts","delta":{...}}` envelope is invisible to
    apply-pending, which only lists it as unreadable; this makes it a finding."""
    bad = []
    try:
        names = sorted(os.listdir(kb))
    except OSError:
        return bad
    for n in names:
        if not (n.startswith("pending-") and n.endswith(".json")) or n == "pending-failures.json":
            continue
        p = os.path.join(kb, n)
        if not os.path.isfile(p):
            continue
        try:
            obj = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError) as e:
            bad.append((n, "not readable JSON (%s)" % type(e).__name__))
            continue
        if not isinstance(obj, dict) or "delta" not in obj:
            bad.append((n, "no pending envelope: it has no \"delta\" (expected {\"pending\":2,\"id\",\"part\",\"parts\",\"delta\":{...}})"))
        elif not isinstance(obj["delta"], dict):
            bad.append((n, "its \"delta\" is not an object"))
    return bad


def note_unreadable_pending(short, bad):
    """One maintainer-note per client naming the files (names only, no content). The run record's reason list is the skill's
    closed set, which has no `pending-unreadable`, so the note is the carrier; `advise` reads it back."""
    if bad:
        event("maintainer-note", "%s: pending-unreadable: %s" % (short, "; ".join(n for n, _ in bad)[:140]))


def ended_session_markers(kb):
    """Names of open-*.md markers whose session has ended: a complete pending sync (every part present, closed_at
    set) names the marker, and applying it is what closes the marker. A user session that files a pending sync leaves
    its marker open, so without this the open-session skip would hold the client back for 24 hours and the pending
    sync that closes the marker would never run."""
    groups = {}
    for fn in sorted(os.listdir(kb)) if os.path.isdir(kb) else []:
        if not (fn.startswith("pending-") and fn.endswith(".json")) or fn == "pending-failures.json":
            continue
        try:
            env = json.load(open(os.path.join(kb, fn), encoding="utf-8"))
            part, parts, delta = int(env["part"]), int(env["parts"]), env["delta"]
        except (OSError, ValueError, KeyError, TypeError):
            continue  # unreadable or a different shape: leave it to apply-pending, and keep the skip
        g = groups.setdefault(_pend_id(fn), {"parts": parts, "have": set(), "delta": None})
        g["have"].add(part)
        if part == 1:
            g["delta"] = delta  # the light keys, marker and closed_at, travel in part 1
    ended = set()
    for g in groups.values():
        d = g["delta"] or {}
        if g["have"] == set(range(1, g["parts"] + 1)) and d.get("marker") and d.get("closed_at"):
            ended.add(os.path.basename(d["marker"]))
    return ended


def session_still_open(om, ended):
    """The skill's open-marker result says skip, but a marker that a complete pending sync is waiting to close is not
    a live session. Anything else keeps the skip: an in-changelog marker, a marker with no readable time, or a
    marker no complete pending sync names."""
    if not om.get("skip"):
        return False
    if om.get("undated"):
        return True
    return any(m.get("line") not in ended for m in om.get("open", []))


def closable_known_failures(kb):
    """Ids of pending syncs already recorded as failed that the patched sync.py (apply_skill_patches.py) finds were applied by
    hand, from a dry run that writes nothing. Without this, `fresh` below is empty for them and nothing ever closes them."""
    rc, d = jpy("sync.py", ["apply-pending", "--kb", kb, "--dry-run"])
    return [x["id"] for x in d.get("already_applied") or [] if x.get("id")]


def cmd_apply(a):
    s = state()
    kb = kb_of(a.client)
    short = short_of(a.client)
    pend = sorted(f for f in os.listdir(kb) if f.startswith("pending-") and f.endswith(".json") and f != "pending-failures.json")
    try:
        known = {x["id"] for x in json.load(open(os.path.join(kb, "pending-failures.json"))).get("failed", [])}
    except Exception:  # noqa: BLE001
        known = set()
    bad_pending = invalid_pending_files(kb)
    unreadable = [{"file": n, "why": w} for n, w in bad_pending]
    note_unreadable_pending(short, bad_pending)
    fresh = [f for f in pend if _pend_id(f) not in known and f not in {n for n, _ in bad_pending}]
    if not fresh and not (pend and closable_known_failures(kb)):
        out({"ok": True, "applied": [], "pending_unreadable": unreadable,
             "skipped": "no pending syncs" if not pend else "only syncs already recorded as failed or unreadable"})
    done, bad = undo_files(a.client)
    if bad:
        record_client(short, "failed", "undo-copy-failed", "drive")
        out({"ok": False, "error": "undo copy failed: " + ", ".join(bad)}, 3)
    rc, d = jpy("sync.py", ["apply-pending", "--kb", kb])
    if "applied" not in d:  # the script crashed or printed nothing usable (sync.py exits 1 when a sync is left failed, with JSON)
        restored = []
        for f in done:  # put back anything the crashed apply touched
            u = os.path.join(kb, "archive", "undo", s["run_id"], f)
            if os.path.isfile(u) and open(u, "rb").read() != open(os.path.join(kb, f), "rb").read():
                shutil.copy(u, os.path.join(kb, f))
                restored.append(f)
        record_client(short, "failed", "write-failed", "drive")
        event("maintainer-note", "%s: pending sync not applied: apply-pending error; restored %s" % (short, ",".join(restored) or "nothing"))
        out({"ok": False, "error": "apply-pending failed", "detail": (d.get("raw") or "")[-600:], "restored": restored}, 3)
    already = [x["id"] for x in d.get("already_applied") or []]  # applied by hand earlier: closed, nothing written
    save("applied-syncs.json", sorted(set(load("applied-syncs.json", [])) | {x["id"] for x in d["applied"]} | set(already)))
    if d.get("failed"):
        ff = load("failed-syncs.json", {})
        ff[a.client] = [f.get("id") for f in d["failed"]]
        save("failed-syncs.json", ff)
    new_fail = [f for f in d.get("failed", []) if f.get("id") not in known]
    if new_fail:  # a newly failed sync is news; one already in pending-failures.json is not repeated every run
        event("maintainer-note", "%s: pending sync failed to apply: %s" % (short, "; ".join("%s (%s)" % (f.get("id"), (f.get("errors") or [""])[0][:60]) for f in new_fail)))
    out({"ok": True, "applied": [x["id"] for x in d["applied"]], "already_applied": already, "failed": d.get("failed"), "pending_unreadable": unreadable, "new_failures": [f.get("id") for f in new_fail],
         "waiting": d.get("waiting_for_parts"),
         "board_payloads": [dict(id=x["id"], **{k: x["board_payload"][k] for k in ("boardId", "itemId", "columnValues")})
                            for x in d["applied"] if x.get("board_payload")],
         "board_queue": d.get("board_queue")})


def cmd_drive_diff(a):
    """Files in the client's Drive folder that are new or changed against the corpus manifest (the whole folder,
    as unattended.md step 4 asks; the change list only says which clients to visit)."""
    cands = load("candidates.json", {})
    fid = cands.get(a.client, {}).get("folder_id")
    kb = kb_of(a.client)
    try:
        man = json.load(open(os.path.join(kb, "source-manifest.json")))
    except Exception as e:  # noqa: BLE001
        out({"ok": False, "error": "manifest unreadable: %s" % e}, 3)
    known = {}
    for r in man.get("sources", []):
        if r.get("type") == "drive" and r.get("id"):
            known[r["id"]] = r.get("modifiedTime") or ""
    listing = json.loads(rclone(["lsjson", "clients:%s" % a.client, "-R", "--fast-list", "--files-only", "--no-mimetype",
                                 "--filter", "- %s/**" % KB, "--filter", "- **/%s/**" % KB, "--filter", "- %s (shadow)/**" % KB,
                                 "--filter", "- **/%s (shadow)/**" % KB, "--filter", "+ **"]).stdout or "[]")
    new, changed = [], []
    for e in listing:
        mt = e["ModTime"][:19] + "Z"
        row = {"file_id": e["ID"], "title": e["Path"].split("/")[-1], "path": e["Path"].split("/")[:-1], "modified_time": mt, "size": e.get("Size")}
        if e["ID"] not in known:
            new.append(row)
        elif known[e["ID"]] and mt > known[e["ID"]][:19] + "Z":
            changed.append(row)
    ls = man.get("last_sweep")
    vals = list(ls.values()) if isinstance(ls, dict) else ([ls] if isinstance(ls, str) else [])
    since = max([v[:19] + ("Z" if len(v) <= 10 or not v.endswith("Z") else "") if len(v) > 10 else v + "T00:00:00Z" for v in vals if v] or [""])
    since = since[:19] + "Z" if since else ""
    # The manifest keeps rows only for sources that contributed a fact, so most older files are simply
    # unrecorded and are not news. What a sweep reads: changed rows, plus files modified since the last sweep.
    recent = [r for r in changed + new if not since or r["modified_time"] > since]
    out({"ok": True, "client": a.client, "last_sweep": since or None, "drive_files": len(listing), "manifest_drive_rows": len(known),
         "to_read": recent, "older_ignored": len(changed) + len(new) - len(recent)})


def cmd_record_swept(a):
    s = state()
    kb = kb_of(a.client)
    ud = os.path.join(kb, "archive", "undo", s["run_id"])
    args = []
    if os.path.isdir(ud):
        for f in sorted(os.listdir(ud)):
            args += ["--file", "%s=%s/%s/archive/undo/%s/%s" % (f, a.client, KB, s["run_id"], f)]
    args += ["--board", a.board]
    shorts = load("shorts.json", {}) or {}
    if a.client not in shorts:
        out({"ok": False, "error": "unknown client folder name %r: use the Drive folder name from discover/plan" % a.client}, 3)
    rc, d = record_client(shorts[a.client], "swept", None, a.sources, args)
    out({"ok": rc == 0, "detail": d if rc else None}, 0 if rc == 0 else 3)


def cmd_wrap(a):
    kb = kb_of(a.client)
    idx = os.path.join(root(), OPS, "corpus-index.json")
    res = {}
    rc, d = jpy("sync.py", ["maintenance", "--kb", kb, "--rotate", "--propose"])
    res["maintenance"] = rc
    ent = {}
    try:
        ent = json.load(open(os.path.join(kb, "brief.json")))["client"]
    except Exception:  # noqa: BLE001
        ent = {"short": short_of(a.client), "aliases": [], "domains": [], "stage": "client", "folder_name": a.client}
    if a.item_id:
        ent["accounts_item_id"] = a.item_id
    ef = os.path.join(work(), "entry.json")
    json.dump(ent, open(ef, "w"))
    titles = kb_titles(a.client)
    tf = os.path.join(work(), "titles-wrap.json")
    json.dump([{"id": e["ID"], "title": e["Name"], "mimeType": e.get("MimeType", "")} for e in titles], open(tf, "w"))
    rc, d = jpy("sync.py", ["brief", "--kb", kb, "--entry", ef, "--titles", tf])
    res["brief"] = d.get("ok")
    rc, d = jpy("sync.py", ["index-update", "--kb", kb, "--index", idx])
    res["index"] = d.get("ok")
    out({"ok": all(v in (0, True) for v in res.values()), **res})


def status_map():
    """Optional status-map.json in Wisely Shared Config: {"Customer": "client"}. How a person answers an unknown-status card."""
    try:
        m = json.load(open(os.path.join(root(), OPS, "status-map.json")))
        return {k: v for k, v in m.items() if v in ("client", "past-client", "prospect")}
    except Exception:  # noqa: BLE001
        return {}


def _status_of(v, extra=None):
    label = v if isinstance(v, str) else ""
    m = {"Client": "client", "Past Client": "past-client", "Buying process": "prospect",
         "Customer": "prospect", "Partner / Vendor": "prospect"}      # Partner / Vendor: a supplier or partner, not a delivery client, so not swept or built. Customer = a won deal awaiting onboarding: not delivering yet, so not swept or built
    m.update(extra or {})
    return m.get(label, label)


def conflicts_path():
    return os.path.join(runs_dir(), "conflicts.json")


def conflict_cards():
    try:
        return json.load(open(conflicts_path())).get("cards", [])
    except Exception:  # noqa: BLE001
        return []


def build_conflict_cards(raw_items):
    """Derive every open conflict from the live board and Drive. Replaces the whole list each run, so a fixed
    conflict disappears by itself; only first_seen is carried over."""
    import corpus_conflicts as cc
    items = cc.parse_items(raw_items)
    dups = cc.duplicate_accounts(items)
    unknown = cc.unknown_statuses(items, status_map())
    dup_folders = load("dup_folders.json", {}) or {}
    facts, created = {}, {}
    wanted = {i["folder_id"] for g in dups for i in g if i["folder_id"]} | {f for ids in dup_folders.values() for f in ids}
    if wanted and os.environ.get("CLIENTS_DRIVE_ID"):
        try:
            import corpus_stage as cs, corpus_tidy as ct
            drive = ct.RcloneDrive(cs.rc)
            created = {r["id"]: r.get("createdTime") for r in drive.children(os.environ["CLIENTS_DRIVE_ID"]) if r.get("mimeType") == cc.FOLDER}
            for fid in wanted:            # the whole tree: real content sits in subfolders
                p = cs.rc(["lsjson", "clients:", "--drive-root-folder-id", fid, "-R", "--no-mimetype"], check=False)
                if p.returncode == 0:
                    facts[fid] = cc.folder_facts(json.loads(p.stdout or "[]") or [])
        except Exception:  # noqa: BLE001
            pass          # a card without folder counts is still a card
    by_folder = {i["folder_id"]: i for i in items if i["folder_id"]}
    cards = [cc.card_duplicate_accounts(g, facts, created) for g in dups]
    md = load("merge_details.json", {}) or {}
    cards += [cc.card_duplicate_folders(n, [{"id": f, "created": created.get(f), "facts": facts.get(f)} for f in ids], by_folder)
              for n, ids in sorted(dup_folders.items())]
    for c in cards:
        d = md.get(c.get("client")) if c["kind"] == "duplicate-folders" else None
        if d and d.get("conflicts"):
            c["facts"].append("Automatic merge: %d item(s) were moved into the board-linked folder. These %d file(s) exist in both folders with different content, so they were left in the other folder for a person to choose: %s%s" % (
                d.get("moved", 0), len(d["conflicts"]), "; ".join(d["conflicts"][:8]), " and %d more" % (len(d["conflicts"]) - 8) if len(d["conflicts"]) > 8 else ""))
            c["blocks"].append("Nothing else is blocked by the merge: everything without a clash has already been moved.")
    cards += [cc.card_unknown_status(label, its) for label, its in sorted(unknown.items())]
    cards = cc.merge_first_seen(conflict_cards(), cards, _nz_today())
    os.makedirs(runs_dir(), exist_ok=True)
    json.dump({"updated": now_iso(), "cards": cards}, open(conflicts_path(), "w"), indent=1)
    return cards


def board_rows_by_folder(items):
    """Accounts board items (a saved get_board_items_page read) -> ({folder_id: {short, stage, item_id, client_id}}, {folder ids that
    two items claim}). The stage is the board's Account Status through status-map.json."""
    from corpus_conflicts import folder_id_from_link
    byid, dupes = {}, set()
    for it in items:
        cv = it.get("column_values", {})
        fid = folder_id_from_link(cv.get("link_mm2vffc2"))
        if not fid:
            continue
        if fid in byid:
            dupes.add(fid)
        byid[fid] = {"short": cv.get("text_mm8pevdf") or it.get("name"), "stage": _status_of(cv.get("status"), status_map()),
                     "item_id": str(it.get("id")), "client_id": cv.get("text_mm8pgmx8")}
    return byid, dupes


def cmd_stages(a):
    """Parse a saved get_board_items_page result of the Accounts board into stages.json, matching on the
    Client Folder G Drive link's folder id. Stage for a client the board lacks falls back to client-list.md."""
    import re
    from corpus_conflicts import folder_id_from_link
    cands = load("candidates.json", {})
    raw = json.load(open(a.file))
    items = raw.get("items", raw) if isinstance(raw, dict) else raw
    byid, dupes = board_rows_by_folder(items)
    # A registered client (Client ID filled) whose board status is blank keeps the stage its corpus brief or the registry already
    # records, so a blank label does not stop it being swept. The board still wins wherever it states a stage.
    reg = {}
    try:
        for r in json.load(open(os.path.join(root(), OPS, "corpus-index.json"))).get("clients", []):
            if r.get("folder_name") and r.get("stage") in ("client", "past-client", "prospect"):
                reg[r["folder_name"]] = r["stage"]
    except Exception:  # noqa: BLE001
        pass
    from_registry = []
    for c, v in cands.items():
        b = byid.get(v["folder_id"])
        if b and not b["stage"] and b.get("client_id") and reg.get(c):
            b["stage"] = reg[c]
            from_registry.append(c)
    stages, missing, ambiguous = {}, [], []
    for c, v in cands.items():
        b = byid.get(v["folder_id"])
        if v["folder_id"] in dupes:
            ambiguous.append(c)
        elif b:
            stages[c] = b
        else:
            missing.append(c)
    fallback = {}
    if missing:
        lp = os.path.join(root(), OPS, "client-list.md")
        txt = open(lp, encoding="utf-8").read() if os.path.exists(lp) else ""
        for blk in re.split(r"\n### ", txt):
            did = re.search(r"- drive:.*\(([A-Za-z0-9_-]{20,})\)", blk)
            if did and did.group(1) in {cands[c]["folder_id"] for c in missing}:
                st = re.search(r"- stage:\s*(\S+)", blk)
                nm = blk.split("\n", 1)[0].strip("* ").strip()
                for c in missing:
                    if cands[c]["folder_id"] == did.group(1):
                        fallback[c] = {"short": nm, "stage": (st.group(1) if st else ""), "from_list": True}
    stages.update(fallback)
    missing = [c for c in missing if c not in fallback]
    json.dump(stages, open(os.path.join(work(), "stages.json"), "w"), indent=1)
    # The board's own view of every linked folder, so clients that have no corpus yet (not in `cands`) can be judged too.
    save("board_rows.json", {fid: row for fid, row in byid.items() if fid not in dupes})
    try:
        ncards = len(build_conflict_cards(items))
    except Exception as e:  # noqa: BLE001
        ncards = "cards not built: %s" % type(e).__name__
    out({"ok": not ambiguous and not missing, "matched": len(stages) - len(fallback), "from_client_list": sorted(fallback), "stage_from_registry": sorted(from_registry), "conflict_cards": ncards,
         "not_found": missing, "ambiguous": ambiguous, "stages_file": os.path.join(work(), "stages.json"),
         "next": "look up not_found clients on the board by name; ambiguous ones are skipped and recorded, never guessed" if (missing or ambiguous) else "run plan"},
        0 if not (missing or ambiguous) else 0)


RESOLVABLE_BY_LIVE_CHECK = ("mount-name-mismatch", "duplicate-titles", "pending-entry")


def live_preflight(c):
    """The skill's own preflight on the client's KB folder as it is on Drive now."""
    kb = kb_of(c)
    titles = kb_titles(c)
    if not os.path.isdir(kb) or not titles:
        return {"verdict": "skip", "reasons": ["no-corpus"]}
    tf = os.path.join(work(), "titles-live.json")
    json.dump([{"id": e["ID"], "title": e["Name"], "mimeType": e.get("MimeType", "")} for e in titles], open(tf, "w"))
    rc, pf = jpy("unattended.py", ["preflight", "--corpus", kb, "--titles", tf])
    return pf


def cmd_maintenance(a):
    s = state()
    if s.get("mode") != "nightly":
        out({"ok": False, "error": "maintenance is for nightly runs"}, 3)
    rc, d = jpy("unattended.py", ["maintenance-candidates", "--runs-dir", runs_dir(), "--cap", "6"])
    if rc != 0:
        out({"ok": False, "error": "maintenance-candidates failed", "detail": d}, 3)
    items = d.get("candidates") or d.get("items") or d.get("clients") or []
    try:  # maintenance-candidates names clients by short name; staging needs the Drive folder name
        rows = json.load(open(os.path.join(root(), OPS, "corpus-index.json"))).get("clients", [])
    except Exception:  # noqa: BLE001
        rows = []
    fold = {r.get("short"): r.get("folder_name") for r in rows}
    names = [i.get("folder_name") or fold.get(i.get("client")) or i.get("client") for i in items if isinstance(i, dict)]
    ids = {e["Name"]: e["ID"] for e in json.loads(rclone(["lsjson", "clients:", "--dirs-only", "--no-modtime", "--no-mimetype"]).stdout)}
    staged, notes = [], {}
    shorts = load("shorts.json", {}) or {}
    for i, n in zip(items, names):  # so `record-swept` and `wrap` accept a maintenance client the plan never listed
        if n and isinstance(i, dict):
            shorts.setdefault(n, i.get("client") or n)
    save("shorts.json", shorts)
    names = [n for n in names if n]
    if names:
        cf = os.path.join(work(), "maint-clients.txt")
        open(cf, "w").write("\n".join(names) + "\n")
        p = stage(["pull", "--add", "--clients-file", cf])
        try:
            rep_ = {r["target"]: r for r in json.loads(p.stdout)["report"]}
        except Exception:  # noqa: BLE001
            out({"ok": False, "error": "client pull failed", "detail": (p.stdout + p.stderr)[-500:]}, 3)
        for n in names:
            r = rep_.get("client:" + n, {})
            if r.get("error"):
                notes[n] = "not staged (%s): work this client through the Drive connector, as nightly-maintenance.md says" % r["error"]
            else:
                staged.append(n)
    # The queue row says what was true when it was raised. Check the live folder now: a row whose problem is gone
    # is resolved, not "needs a person" (Mondiale, Service Foods, Sydney Opera House and Serko were all left open this way).
    live, resolved = {}, []
    problem_of = {(i.get("folder_name") or fold.get(i.get("client")) or i.get("client")): i.get("problem") for i in items if isinstance(i, dict)}
    for n in staged:
        try:
            pf = live_preflight(n)
        except Exception as e:  # noqa: BLE001
            live[n] = {"verdict": "unknown", "error": type(e).__name__}
            continue
        live[n] = {"verdict": pf.get("verdict"), "reasons": pf.get("reasons"), "detail": (pf.get("detail") or [])[:5]}
        if pf.get("verdict") == "ok" and problem_of.get(n) in RESOLVABLE_BY_LIVE_CHECK:
            resolved.append(n)
    out({"ok": True, "raw": d, "staged": staged, "not_staged": notes, "live_check": live, "already_resolved": resolved,
         "next": "For each client in already_resolved the problem in its queue row no longer exists in the live folder: record it with `R record-swept CLIENT --board not-needed` "
                 "(or sweep it if it has new files). Never report it as needing a person.",
         "folder_ids": {n: ids.get(n) for n in names}})


def cmd_demote(a):
    """Nightly demotion for one client: demote.py plans the moves, dry-runs, then applies. demote.py takes its own
    undo copies and refuses if they exist, so any copy `undo` already made for this run is set aside first and put
    back afterwards when the script did not make its own."""
    s = state()
    if s.get("mode") != "nightly":
        out({"ok": False, "error": "demotion is for nightly runs"}, 3)
    kb = kb_of(a.client)
    plan_f, moves_f = os.path.join(work(), "demote-plan.json"), os.path.join(work(), "demote-moves.json")
    p = py("demote.py", ["plan", "--kb", kb, "--file", a.file, "--emit-moves", moves_f])
    try:
        pl = json.loads(p.stdout)
    except json.JSONDecodeError:
        out({"ok": False, "error": "demote plan failed", "detail": (p.stdout + p.stderr)[-400:]}, 3)
    if not pl.get("fails_budget"):
        out({"ok": True, "demoted": False, "note": "%s is within budget (%s of %s bytes)" % (a.file, pl.get("bytes"), pl.get("budget"))})
    if pl.get("rewrites_needed"):
        out({"ok": False, "demoted": False, "needs_rewrite": pl["rewrites_needed"],
             "note": "narrative sections must shrink as well as move: write the rewrites into the moves file (%s) as nightly-maintenance.md section 1 says, then run demote.py apply yourself" % moves_f}, 3)
    ud = os.path.join(kb, "archive", "undo", s["run_id"])
    held = os.path.join(work(), "held-undo-" + a.client.replace("/", "_"))
    os.makedirs(held, exist_ok=True)
    if os.path.isdir(ud):
        for f in os.listdir(ud):
            shutil.move(os.path.join(ud, f), os.path.join(held, f))
    base = ["apply", "--kb", kb, "--file", a.file, "--moves", moves_f, "--run-id", s["run_id"]]
    rc, dry = jpy("demote.py", base + ["--dry-run"])
    if not dry.get("ok"):
        restore = True
    else:
        rc, res = jpy("demote.py", base)
        restore = True
    if restore and os.path.isdir(held):
        os.makedirs(ud, exist_ok=True)
        for f in os.listdir(held):
            if not os.path.exists(os.path.join(ud, f)):
                shutil.move(os.path.join(held, f), os.path.join(ud, f))
    if not dry.get("ok"):
        out({"ok": False, "error": "demote dry run refused", "detail": dry}, 3)
    if not res.get("ok"):
        out({"ok": False, "error": "demote apply failed", "detail": res}, 3)
    out({"ok": True, "demoted": True, "file": a.file, "before": res.get("before"), "after": res.get("after"), "moved": res.get("moved"),
         "changelog_line": res.get("changelog_line"), "undo_folder": res.get("undo_folder"),
         "next": "put changelog_line in the client's changelog entry (sweep delta summary), then record and wrap"})


def cmd_requests(a):
    s = state()
    if s.get("mode") != "nightly":
        out({"ok": False, "error": "build requests are for nightly runs"}, 3)
    d = os.path.join(root(), OPS, "corpus-requests")
    reqs = []
    # oldest request first (a request filed on an earlier night builds before tonight's), every file looked at before the status filter
    for f in sorted(glob.glob(os.path.join(d, "build-request-*.json")), key=lambda p: (os.path.getmtime(p), p)):
        try:
            j = json.load(open(f))
        except Exception:  # noqa: BLE001
            continue
        if j.get("status") == "requested":
            reqs.append({"file": os.path.basename(f), "client": j.get("client"), "by": j.get("by")})
    out({"ok": True, "requested": reqs[:BUILD_REQUEST_CAP], "waiting": max(0, len(reqs) - BUILD_REQUEST_CAP)})


AI_EMAIL = "ai@wiselyglobal.tech"
BUILD_REQUEST_CAP = 10
MIN_FILES = 3              # fewer real files than this makes a thin corpus: not worth building yet
ACTIVE_DAYS = 365          # a folder with no change in this long is not a live engagement: no build request


def is_stale(newest, today, days=ACTIVE_DAYS):
    """True when the folder's newest file is more than `days` before `today` (YYYY-MM-DD). Unknown dates are not stale."""
    if not newest or not today:
        return False
    return (datetime.strptime(today, "%Y-%m-%d") - datetime.strptime(newest[:10], "%Y-%m-%d")).days > days


def build_request_decision(row, folder_files, has_request, filed, cap=BUILD_REQUEST_CAP, min_files=MIN_FILES, newest=None, today=None):
    """(file it?, why). The board decides identity (a Client with a Client ID, as `R promote` will also require); the folder
    must hold real files, so an empty template never becomes an empty corpus; one request per client, ever; a cap per night."""
    if not row or row.get("stage") != "client":
        return False, "the Accounts board does not say this is a Client"
    if not row.get("client_id"):
        return False, "the Accounts item has no Client ID"
    if folder_files < min_files:
        return False, "the folder holds fewer than %d files (an empty template or too thin to build)" % min_files
    if is_stale(newest, today):
        return False, "no activity in the last 12 months"
    if has_request:
        return False, "a build request already exists"
    if filed >= cap:
        return False, "tonight's cap of %d requests is reached" % cap
    return True, "ok"


def request_keys():
    """{name_key: status} of every build request on file, by the client name written in it."""
    import corpus_conflicts as cc
    out = {}
    for f in glob.glob(os.path.join(root(), OPS, "corpus-requests", "build-request-*.json")):
        try:
            j = json.load(open(f))
        except Exception:  # noqa: BLE001
            continue
        out[cc.name_key(j.get("client"))] = j.get("status")
    return out


def board_row(name, info, stages, board_rows):
    """The Accounts board row for a client folder: from stages.json when the client has a corpus, else straight from the board by folder id."""
    return stages.get(name) or (board_rows or {}).get(info.get("folder_id"))


def cmd_build_requests(a):
    """File a corpus build request for every Client on the Accounts board whose Drive folder holds files and has no corpus
    (POLICY.md, Corpus builds). The nightly builds them into the shadow folder and promotes each when its checks pass; no
    person approves. Needs `discover` and `stages-from-board` to have run."""
    import corpus_conflicts as cc
    import tempfile
    nc = load("no_corpus.json", None)
    if nc is None:
        out({"ok": False, "error": "no_corpus.json missing: run `discover` first"}, 3)
    stages, brows = load("stages.json", {}) or {}, load("board_rows.json", {}) or {}
    have = request_keys()
    filed, skipped, considered = [], {}, 0
    for name, info in sorted(nc.items(), key=lambda kv: -kv[1]["files"]):
        row = board_row(name, info, stages, brows)
        short = (row or {}).get("short") or name
        has_req = cc.name_key(short) in have or cc.name_key(name) in have
        ok, why = build_request_decision(row, info["files"], has_req, len(filed), a.cap, newest=info.get("newest"), today=_nz_today())
        if row and row.get("stage") == "client":
            considered += 1
        if not ok:
            skipped[why] = skipped.get(why, 0) + 1
            continue
        note = ("Filed automatically by the nightly run. Accounts board: item %s (Client ID %s), status Client. Drive folder \"%s\" (id %s) holds %d files and no corpus. "
                "Build into the shadow folder and promote with R promote when its checks pass (POLICY.md, Corpus builds). Sources: Drive and monday; "
                "Gmail only if a mailbox this task can read holds a Clients label, otherwise record it as not covered."
                % (row.get("item_id"), row.get("client_id"), name, info["folder_id"], info["files"]))
        tmp = tempfile.mkdtemp(prefix="breq-")
        try:
            rc, d = jpy("sync.py", ["request-build", "--out", tmp, "--client", short, "--by", AI_EMAIL, "--note", note])
            if rc != 0 or not d.get("file"):
                out({"ok": False, "error": "request-build failed", "detail": d}, 3)
            dest = os.path.join(root(), OPS, "corpus-requests")
            os.makedirs(dest, exist_ok=True)
            shutil.copy(d["file"], os.path.join(dest, os.path.basename(d["file"])))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        filed.append({"client": short, "folder": name, "files": info["files"]})
        event("maintainer-note", "%s: build requested automatically (%d files, no corpus, board says Client)" % (short, info["files"]))
    out({"ok": True, "filed": filed, "skipped": skipped, "clients_checked": considered, "cap": a.cap})


def seed_plan(nc, stages, board_ids, have, cap, today, board_rows=None):
    """Client IDs to seed. Rank every board Client that would be filed tonight (files, active, no request; with or without an ID),
    most files first; the first `cap` are the night's builds, and those without an ID are given the next `CL-NNNN` in the board's own sequence."""
    import corpus_conflicts as cc
    top = max([int(m.group(1)) for m in (re.match(r"^CL-(\d+)$", str(i or "")) for i in board_ids) if m] or [0])
    ranked = []
    for name, info in sorted(nc.items(), key=lambda kv: -kv[1]["files"]):
        row = board_row(name, info, stages, board_rows)
        if not row or row.get("stage") != "client" or not row.get("item_id") or row.get("from_list"):
            continue
        short = row.get("short") or name
        if info["files"] < MIN_FILES or is_stale(info.get("newest"), today) or cc.name_key(short) in have or cc.name_key(name) in have:
            continue
        ranked.append((name, info, row, short))
    plan = []
    for name, info, row, short in ranked[:cap]:
        if row.get("client_id"):
            continue
        top += 1
        plan.append({"folder": name, "item_id": row["item_id"], "short": short, "client_id": "CL-%04d" % top, "files": info["files"]})
    return plan


def cmd_seed_client_ids(a):
    """Plan Client IDs for board Clients that lack one (the ID is only used by the corpus process, so the run seeds it), or
    with --commit ITEM_ID... record the ones whose board write was read back, so build-requests sees them."""
    nc, stages = load("no_corpus.json", None), load("stages.json", {}) or {}
    if a.commit:
        plan = {p["item_id"]: p for p in (load("seed_plan.json", []) or [])}
        done, brows = [], load("board_rows.json", {}) or {}
        for rows in (stages, brows):
            for name, row in rows.items():
                p = plan.get(str(row.get("item_id")))
                if p and str(row.get("item_id")) in a.commit and not row.get("client_id"):
                    row["client_id"] = p["client_id"]
                    if not any(d["client_id"] == p["client_id"] for d in done):
                        done.append({"client": p["short"], "client_id": p["client_id"]})
        save("stages.json", stages)
        save("board_rows.json", brows)
        for d in done:
            event("maintainer-note", "%s: Client ID %s seeded on the Accounts board by the nightly run" % (d["client"], d["client_id"]))
        out({"ok": True, "committed": done, "not_committed": [i for i in a.commit if i not in plan]})
        return
    if nc is None or not a.file:
        out({"ok": False, "error": "needs no_corpus.json (run `discover`) and --file BOARD_EXPORT"}, 3)
    raw = json.load(open(a.file))
    items = raw.get("items", raw) if isinstance(raw, dict) else raw
    ids = [(it.get("column_values", {}) or {}).get("text_mm8pgmx8") for it in items]
    plan = seed_plan(nc, stages, ids, request_keys(), a.cap, _nz_today(), load("board_rows.json", {}) or {})
    save("seed_plan.json", plan)
    out({"ok": True, "assign": plan, "column": "text_mm8pgmx8 (Client ID)",
         "next": "write each client_id to its item with change_item_column_values (only that column), read the echo back, then run `R seed-client-ids --commit ITEM_ID...` for the ones that matched"})


MERGE_CAP = 300          # files moved per pair per night


def plan_folder_merge(linked_root, other_root, linked_entries, other_entries):
    """Merge a twin folder into the folder the board links, using only what a person would do by hand: move what the linked
    folder lacks, keep what it already has. Entries are `rclone lsjson -R` rows (Path, ID, IsDir, Size, Hashes).
    Returns {moves, identical, conflicts}. A file at the same path with the same content is `identical` (nothing to move: the
    twin keeps it when it is archived). Same path with different content, or a folder against a file, is a `conflict`
    (left where it is, named for a person). Moving a folder moves everything inside it, so nothing under it is listed."""
    def key(e):
        return e["Path"]
    L = {key(e): e for e in linked_entries}
    lid = {"": linked_root}
    lid.update({key(e): e["ID"] for e in linked_entries if e.get("IsDir")})
    oid = {"": other_root}
    oid.update({key(e): e["ID"] for e in other_entries if e.get("IsDir")})
    moves, identical, conflicts, moved_dirs = [], [], [], []
    for e in sorted(other_entries, key=lambda x: (x["Path"].count("/"), x["Path"])):
        path = key(e)
        if any(path.startswith(d + "/") for d in moved_dirs):
            continue
        parent = path.rsplit("/", 1)[0] if "/" in path else ""
        if parent in moved_dirs or parent not in lid:
            continue
        mine = L.get(path)
        if mine is None:
            moves.append({"path": path, "id": e["ID"], "is_dir": bool(e.get("IsDir")), "from": oid[parent], "to": lid[parent]})
            if e.get("IsDir"):
                moved_dirs.append(path)
        elif mine.get("IsDir") and e.get("IsDir"):
            continue                                  # same folder on both sides: look inside
        elif not mine.get("IsDir") and not e.get("IsDir"):
            h1, h2 = (mine.get("Hashes") or {}).get("md5"), (e.get("Hashes") or {}).get("md5")
            if h1 and h1 == h2 and mine.get("Size") == e.get("Size"):
                identical.append(path)
            else:
                conflicts.append(path)
        else:
            conflicts.append(path)
    return {"moves": moves, "identical": identical, "conflicts": conflicts}


def cmd_merge_folders(a):
    """Where two top-level Drive folders share a name and the Accounts board links exactly one, move what the other holds into the
    linked folder and archive the emptied twin inside it (POLICY.md, tier 2: the board decides which folder is the client's).
    Moves only, by Drive id through the Drive API, each read back; the first failed read-back stops everything. Files that
    collide by path with different content are left in the twin and named on the conflict card. Run after `discover`."""
    import corpus_conflicts as cc
    import corpus_stage as cs
    from drive_api import DriveApi
    dups = load("dup_folders.json", {}) or {}
    raw = json.load(open(a.file))
    items = cc.parse_items(raw.get("items", raw) if isinstance(raw, dict) else raw)
    linked_by = collections_defaultdict_list()
    for it in items:
        if it["folder_id"]:
            linked_by[it["folder_id"]].append(it)
    api = DriveApi()
    today = _nz_today()
    merged, skipped, details = [], {}, load("merge_details.json", {}) or {}

    def tree(fid):
        return json.loads(cs.rc(["lsjson", "clients:", "--drive-root-folder-id", fid, "-R", "--no-mimetype", "--hash"]).stdout or "[]")
    for name, fids in sorted(dups.items()):
        linked = [f for f in fids if f in linked_by]
        if len(fids) != 2 or len(linked) != 1 or len(linked_by[linked[0]]) != 1:
            skipped[name] = "the board does not link exactly one of the two folders"
            continue
        lroot, oroot = linked[0], [f for f in fids if f != linked[0]][0]
        plan = plan_folder_merge(lroot, oroot, tree(lroot), tree(oroot))
        if len(plan["moves"]) > MERGE_CAP:
            skipped[name] = "%d moves, over the cap of %d" % (len(plan["moves"]), MERGE_CAP)
            continue
        rec = {"client": name, "moved": [], "identical": plan["identical"], "conflicts": plan["conflicts"], "archived": False, "applied": bool(a.apply)}
        if a.apply:
            for m in plan["moves"]:
                r = api.move(m["id"], m["to"], m["from"])
                chk = api.get(m["id"])
                if m["to"] not in (r.get("parents") or []) or m["from"] in (r.get("parents") or []) or chk.get("trashed") or m["to"] not in (chk.get("parents") or []):
                    out({"ok": False, "error": "read-back failed for %s: %s" % (name, m["path"]), "merged": merged}, 3)
                rec["moved"].append(m["path"])
            if not plan["conflicts"]:
                left = [e for e in tree(oroot) if not e.get("IsDir")]
                left_paths = {e["Path"] for e in left}
                if left_paths - set(plan["identical"]):
                    skipped[name] = "the twin still holds files that were not planned: %s" % ", ".join(sorted(left_paths - set(plan["identical"]))[:3])
                    continue
                hold = api.find_folder(lroot, "Archived duplicate folders " + today) or api._call(
                    "POST", "https://www.googleapis.com/drive/v3/files?supportsAllDrives=true&fields=id",
                    {"name": "Archived duplicate folders " + today, "mimeType": cc.FOLDER, "parents": [lroot]})["id"]
                parent = api.get(oroot)["parents"][0]
                api.move(oroot, hold, parent)
                chk = api.get(oroot)
                if hold not in (chk.get("parents") or []) or parent in (chk.get("parents") or []) or chk.get("trashed"):
                    out({"ok": False, "error": "read-back failed archiving the twin of %s" % name, "merged": merged}, 3)
                rec["archived"] = True
                dups = {k: v for k, v in dups.items() if k != name}
            event("maintainer-note", "%s: duplicate folders merged into the board-linked folder (%d moved, %d identical, %d conflicts, twin %s)" % (
                name, len(rec["moved"]), len(plan["identical"]), len(plan["conflicts"]), "archived" if rec["archived"] else "left in place"))
        else:
            rec["moved"] = [m["path"] for m in plan["moves"]]
        details[name] = {"conflicts": plan["conflicts"], "moved": len(plan["moves"])}
        merged.append(rec)
    save("dup_folders.json", dups)
    save("merge_details.json", details)
    out({"ok": True, "mode": "apply" if a.apply else "dry-run", "merged": merged, "skipped": skipped})


def collections_defaultdict_list():
    import collections
    return collections.defaultdict(list)


RECONCILE_REASONS = ("mount-name-mismatch", "duplicate-titles", "pending-entry", "old-shape", "missing-core", "stage-unknown", "over-budget")
CORE_FILES = ("current-state.md", "source-manifest.json", "changelog.md")
KNOWN_STAGES = ("client", "past-client", "prospect")
# The skill's budget_check.py: current-state.md budget 13,000 B and it must publish with 2,000 B headroom (so 11,000);
# now.md hard cap 9,000 B with no headroom rule. Sizes only: the 40%-per-section cap needs the text and is not checked here.
HOT_CEILINGS = {"current-state.md": 13000 - 2000, "now.md": 9000}


def hot_files_within_ceiling(files):
    """(ok, why) from the Size of the KB's top-level current-state.md and now.md (now.md is optional). Anything unclear
    (no current-state.md, a name that appears twice or as `name (1).md`, a missing or negative Size) is not ok."""
    top = [e for e in files if "/" not in e["Path"]]
    notes = []
    for name, ceiling in HOT_CEILINGS.items():
        stem, ext = os.path.splitext(name)
        same = [e for e in top if e["Path"] == name or re.fullmatch(re.escape(stem) + r" \(\d+\)" + re.escape(ext), e["Path"])]
        if not same:
            if name == "now.md":
                continue
            return False, "%s not found, so its size cannot be checked" % name
        if len(same) > 1 or same[0]["Path"] != name:
            return False, "%s appears more than once, so its size is unclear" % name
        size = same[0].get("Size")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            return False, "no size for %s" % name
        if size > ceiling:
            return False, "%s is %d bytes, over its %d-byte ceiling" % (name, size, ceiling)
        notes.append("%s %d/%d" % (name, size, ceiling))
    return True, "hot files within their ceilings (%s; sizes only, section caps not checked)" % ", ".join(notes)


def queue_row_resolved(reason, entries, stage_row, top_duplicate):
    """(resolved?, why) for one open tidy-queue row, from what the client's folder holds now. `entries` is the recursive
    `rclone lsjson -R` of its Claude Project Knowledge Base folder (None when there is none). A row is closed only when the
    live evidence shows the problem is gone; anything else stays open."""
    if reason == "stage-unknown":
        st = (stage_row or {}).get("stage")
        return (True, "the Accounts board now gives stage %s" % st) if st in KNOWN_STAGES else (False, "no stage on the board yet")
    if top_duplicate:
        return False, "two top-level folders still share this name"
    if entries is None:
        if reason == "duplicate-titles":
            return True, "the folder is no longer duplicated and holds no corpus, so there are no duplicate files"
        return False, "no corpus folder to check"
    files = [e for e in entries if not e.get("IsDir")]
    top = {e["Path"] for e in files if "/" not in e["Path"]}
    if reason == "missing-core":
        gone = [c for c in CORE_FILES if c not in top]
        return (not gone, "core files present" if not gone else "missing " + ", ".join(gone))
    # archive/undo/ holds per-run safety copies that repeat names; they are not corpus titles.
    files = [e for e in files if not e["Path"].startswith("archive/undo/")]
    paths = [e["Path"] for e in files]
    suffixed = [n for n in paths if re.search(r" \(\d+\)(\.[A-Za-z0-9]+)?$", n)]
    dupes = [n for n, c in collections_counter(paths).items() if c > 1]
    native = [e["Path"] for e in files if str(e.get("MimeType", "")).startswith("application/vnd.google-apps")]
    if reason in ("mount-name-mismatch", "duplicate-titles"):
        if suffixed or dupes:
            return False, "still holds %s" % (", ".join((suffixed + dupes)[:3]))
        if reason == "duplicate-titles" and native:
            return False, "still holds native Google files: %s" % ", ".join(native[:3])
        return (all(c in top for c in CORE_FILES), "one Drive file per name, core files present") if all(c in top for c in CORE_FILES) else (False, "core files missing")
    if reason == "pending-entry":
        waiting = [n for n in top if (n.startswith("pending-") and n.endswith(".json") and n != "pending-failures.json") or n.startswith("changelog-pending")]
        return (not waiting, "nothing is waiting to be applied" if not waiting else "still waiting: %s" % ", ".join(sorted(waiting)[:3]))
    if reason == "over-budget":
        return hot_files_within_ceiling(files)
    if reason == "old-shape":
        dated = [n for n in top if re.match(r"current-state[ _-]*\d{4}", n)]
        ok = "now.md" in top and not dated and not native
        return (ok, "current shape" if ok else "not yet in the current shape")
    return False, "not a reason the live check covers"


def collections_counter(xs):
    c = {}
    for x in xs:
        c[x] = c.get(x, 0) + 1
    return c


def folder_lookup(folder_names, index_rows, stages):
    """name_key -> Drive folder name, from the folders themselves, the registry index (short name, aliases) and stages.
    A key that two different folders claim ('Serko' and 'Serko Ltd.') is dropped: the caller tries the exact folder name first."""
    import corpus_conflicts as cc
    claims = {}

    def claim(key, folder):
        if key:
            claims.setdefault(key, set()).add(folder)
    for n in folder_names:
        claim(cc.name_key(n), n)
    for r in index_rows:
        f = r.get("folder_name")
        if f in folder_names:
            for k in [r.get("short")] + list(r.get("aliases") or []):
                claim(cc.name_key(k), f)
    for f, row in (stages or {}).items():
        if f in folder_names and row.get("short"):
            claim(cc.name_key(row["short"]), f)
    return {k: next(iter(v)) for k, v in claims.items() if len(v) == 1}


def registry_rows(text):
    """client-list.md -> [{short, aliases, folder_name}] from its '### **Name**' blocks (aliases and drive lines)."""
    rows = []
    for blk in re.split(r"\n### ", text or "")[1:]:
        short = blk.split("\n", 1)[0].strip("* ").strip()
        al = re.search(r"^- aliases:\s*(.+)$", blk, re.M)
        dr = re.search(r"^- drive:\s*(.+?)\s*\(([A-Za-z0-9_-]{20,})\)\s*$", blk, re.M)
        aliases = [x.strip() for x in al.group(1).split(",")] if al and "(none" not in al.group(1) else []
        if dr:
            rows.append({"short": short, "folder_name": dr.group(1).strip(), "aliases": aliases})
        elif aliases:        # drive not resolved in the registry: the entry's own name is the best folder name; the caller checks it exists
            rows.append({"short": short, "folder_name": short, "aliases": aliases})
    return rows


def resolve_folder(client, folder_names, look):
    """The Drive folder a queue row's client name means: an exact folder name, else a registry name or alias, else a name that
    is the start of exactly one known name ('Barfoot' for 'Barfoot & Thompson', at least five letters). Never a guess between two."""
    import corpus_conflicts as cc
    if client in folder_names:
        return client
    k = cc.name_key(client)
    if k in look:
        return look[k]
    if len(k) >= 5:
        hits = {f for key, f in look.items() if key.startswith(k)}
        if len(hits) == 1:
            return hits.pop()
    return None


def cmd_queue_reconcile(a):
    """Close every open tidy-queue row whose problem the live Drive folder no longer shows, resolving the row's client by
    registry alias too (the queue holds 'Barfoot', 'CMS', 'Mushroom CH'). Rows are derived from run records, so a client that
    nothing changes never gets re-swept and its row would stay open for ever; this is the check that closes it."""
    import corpus_conflicts as cc
    qp = os.path.join(runs_dir(), "tidy-queue.json")
    if not os.path.exists(qp):
        out({"ok": True, "closed": [], "note": "no tidy queue yet"})
    q = json.load(open(qp))
    try:
        rows = json.load(open(os.path.join(root(), OPS, "corpus-index.json"))).get("clients", [])
    except Exception:  # noqa: BLE001
        rows = []
    try:      # the registry itself: an alias a person added is usable at once, before the next wrap regenerates the index
        rows = rows + registry_rows(open(os.path.join(root(), OPS, "client-list.md"), encoding="utf-8").read())
    except Exception:  # noqa: BLE001
        pass
    stages, dups = load("stages.json", {}) or {}, load("dup_folders.json", {}) or {}
    top = json.loads(rclone(["lsjson", "clients:", "--dirs-only", "--no-modtime", "--no-mimetype"]).stdout)
    names = {e["Name"] for e in top}
    fid_of = {e["Name"]: e["ID"] for e in top}
    brows = load("board_rows.json", {}) or {}
    if a.board_file:      # a fresh read of the Accounts board: its stage for every linked folder, ambiguous (two items) ones left out
        raw = json.load(open(a.board_file))
        byid, dupes = board_rows_by_folder(raw.get("items", raw) if isinstance(raw, dict) else raw)
        brows = {**brows, **{f: r for f, r in byid.items() if f not in dupes}}
        save("board_rows.json", brows)
    look = folder_lookup(names, rows, stages)
    today, closed, left = _nz_today(), [], []
    for key, it in sorted(q.get("items", {}).items()):
        if it.get("status") != "open" or it.get("reason") not in RECONCILE_REASONS:
            continue
        folder = resolve_folder(it.get("client"), names, look)
        if not folder:
            left.append({"row": key, "why": "client not found among the Drive folders or the registry"})
            continue
        entries = None
        if it["reason"] != "stage-unknown":
            p = rclone(["lsjson", "clients:%s/%s" % (folder, KB), "-R", "--files-only", "--no-modtime"])
            if p.returncode == 0:
                entries = [{"Path": e["Path"], "MimeType": e.get("MimeType", ""), "Size": e.get("Size")} for e in json.loads(p.stdout or "[]") or []]
        ok, why = queue_row_resolved(it["reason"], entries, (brows.get(fid_of.get(folder)) if a.board_file else None) or stages.get(folder) or brows.get(fid_of.get(folder)), folder in dups)
        if ok:
            it["status"], it["resolved_on"], it["resolved_by"] = "resolved", today, "live check: " + why
            closed.append({"row": key, "why": why})
        else:
            left.append({"row": key, "why": why})
    if closed and not a.dry_run:
        tmp = qp + ".tmp"
        json.dump(q, open(tmp, "w"), indent=1, sort_keys=True)
        os.replace(tmp, qp)
        if os.path.exists(os.path.join(work(), "run.json")):      # a chat session has no run record: the queue write above is the result
            event("maintainer-note", "tidy queue: %d row(s) closed by the live check (%s)" % (len(closed), "; ".join(c["row"] for c in closed)[:300]))
    out({"ok": True, "dry_run": bool(a.dry_run), "closed": closed, "left_open": left})


PROMOTE_CORE = ("current-state.md", "now.md", "source-manifest.json", "changelog.md")


def promote_problems(names, live_exists, manifest, cs_text, budget_ok, stage_row):
    """Why a shadow corpus may not go live yet (empty list: it may). The skill's own promote checks plus the board identity
    check: the Accounts board says the client is a Client and has a Client ID (the board decides, POLICY.md)."""
    errs = []
    if names is None:
        errs.append("no shadow folder to promote")
    else:
        errs += ["shadow is missing %s" % n for n in PROMOTE_CORE if n not in names]
        if not isinstance(manifest, dict) or not isinstance(manifest.get("sources"), list):
            errs.append("source-manifest.json does not parse as a manifest")
        if not re.search(r"^\s*Version:\s*\d+", cs_text or "", re.M):
            errs.append("current-state.md has no Version line")
        if budget_ok is False:
            errs.append("current-state.md or now.md is over its budget")
    if live_exists:
        errs.append("a live corpus folder already exists: promotion never overwrites it")
    if not stage_row or stage_row.get("stage") != "client":
        errs.append("the Accounts board does not say this client is a Client (stage %r)" % ((stage_row or {}).get("stage")))
    elif not stage_row.get("client_id"):
        errs.append("the Accounts item has no Client ID")
    return errs


def cmd_promote(a):
    """Switch a client's shadow corpus live. A Drive folder rename (metadata only, atomic, every file id kept), after the
    skill's promote checks and the board identity check. Check failures are reported, not errors: the shadow stays for next time."""
    import tempfile
    import corpus_stage as cs, drive_api
    sh_name = KB + " (shadow)"
    dirs = json.loads(rclone(["lsjson", "clients:%s" % a.client, "--dirs-only", "--no-modtime", "--no-mimetype"]).stdout or "[]")
    by = {d["Name"]: d["ID"] for d in dirs}
    names, manifest, cs_text, budget_ok = None, None, "", None
    if sh_name in by:
        files = json.loads(rclone(["lsjson", "clients:%s/%s" % (a.client, sh_name), "--files-only", "--no-mimetype", "--no-modtime"]).stdout or "[]")
        names = {f["Name"] for f in files}
        tmp = tempfile.mkdtemp(prefix="promote-")
        try:
            for n in ("source-manifest.json", "current-state.md", "now.md"):
                if n in names:
                    rclone(["copyto", "clients:%s/%s/%s" % (a.client, sh_name, n), os.path.join(tmp, n)])
            try:
                manifest = json.load(open(os.path.join(tmp, "source-manifest.json")))
            except Exception:  # noqa: BLE001
                manifest = None
            cs_text = open(os.path.join(tmp, "current-state.md"), encoding="utf-8").read() if "current-state.md" in names else ""
            hot = [os.path.join(tmp, n) for n in ("current-state.md", "now.md") if n in names]
            if hot and skill():
                budget_ok = py("budget_check.py", hot).returncode == 0
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    stage_row = (load("stages.json", {}) or {}).get(a.client)
    errs = promote_problems(names, KB in by, manifest, cs_text, budget_ok, stage_row)
    if errs:
        out({"ok": False, "promoted": False, "problems": errs, "client": a.client,
             "next": "leave the shadow folder in place, record maintenance-retry and name the first problem; it is retried next night"})
    if a.dry_run:
        out({"ok": True, "promoted": False, "dry_run": True, "client": a.client})
    api = drive_api.DriveApi()
    api.rename(by[sh_name], KB)
    after = json.loads(rclone(["lsjson", "clients:%s" % a.client, "--dirs-only", "--no-modtime", "--no-mimetype"]).stdout or "[]")
    names_after = {d["Name"]: d["ID"] for d in after}
    done = names_after.get(KB) == by[sh_name] and sh_name not in names_after
    out({"ok": done, "promoted": done, "client": a.client, "folder_id": by[sh_name],
         "next": "run `R wrap %s` so its brief and the company index are written" % a.client if done else "the rename did not read back: report it"}, 0 if done else 3)


def cmd_shadow(a):
    """Stage a client's shadow corpus folder (nightly build requests write there, never to the live corpus)."""
    s = state()
    if s.get("mode") != "nightly":
        out({"ok": False, "error": "shadow builds are for nightly runs"}, 3)
    cf = os.path.join(work(), "shadow-client.txt")
    open(cf, "w").write(a.client + "\n")
    p = stage(["pull", "--add", "--shadow", "--clients-file", cf])
    try:
        rep_ = {r["target"]: r for r in json.loads(p.stdout)["report"]}
    except Exception:  # noqa: BLE001
        out({"ok": False, "error": "shadow pull failed", "detail": (p.stdout + p.stderr)[-500:]}, 3)
    bad = {k: v for k, v in rep_.items() if v.get("error")}
    out({"ok": not bad, "shadow_dir": os.path.join(root(), CLIENTS, a.client, KB + " (shadow)"), "problems": bad or None}, 0 if not bad else 3)



# ---------------------------------------------------------------- advise
FIX_VIA = ("Run these in a Claude session that has the client-corpus skill and the Drive connector "
           "(Google Drive for desktop mounted is best). Nothing is deleted: the loser of a duplicate goes to the Drive trash.")
ADVICE = {
    "duplicate-titles": ("Two Drive files share a corpus file name, so the client cannot be staged or swept.",
                         ['/tidy "{c}"   (shows the duplicates and the plan; approve once)', '/sweep "{c}"   (confirms the client sweeps clean)']),
    "mount-name-mismatch": ("A corpus file shows under a different name on the mount than on Drive.",
                            ['/tidy "{c}"', '/sweep "{c}"']),
    "pending-entry": ("An old-style changelog-pending note is not folded into the changelog.",
                      ['/tidy "{c}"   (folds it in, then archives it)', '/sweep "{c}"']),
    "missing-core": ("current-state.md or source-manifest.json is not on Drive.",
                     ['/tidy "{c}"   (restores the newest copy from archive/; if none, it offers to rebuild)', '/sweep "{c}"']),
    "old-shape": ("The corpus is in an older shape and needs migrating.",
                  ['/tidy "{c}"   (runs the migration from references/corpus-migration.md)', '/sweep "{c}"']),
    "over-budget": ("current-state.md or now.md is over its size ceiling, so new material cannot be folded in.",
                    ['/tidy "{c}"   (shows what moves where; the nightly run also demotes automatically)', '/sweep "{c}"']),
    "pending-unreadable": ("A pending-*.json file at the top of the KB folder is not a valid pending sync (no {\"pending\":2,\"id\",\"part\",\"parts\",\"delta\":{...}} envelope), "
                           "so no run can read or apply it and nothing says why. The run has touched nothing.",
                           ['/tidy "{c}"   (names the file and the problem; the run does not move it)',
                            'Move the file to archive/pending-originals-YYYY-MM-DD/ in the KB folder (never delete it), then re-cut its content as a proper pending sync',
                            '/sweep "{c}"   (confirms the client is clean)']),
    "stage-unknown": ("The run could not determine this client's stage, so it is not swept. It looks the client up on the Accounts board "
                      "by the folder id in the item's Client Folder G Drive link; no item with that folder id, or no Account Status, means no stage. "
                      "The board is the authority for stage, and a person must supply what it lacks.",
                      ["1. In monday (wiselyglobal, Accounts board) find the client's item. If there is none, create one.",
                       "2. Set Client Folder G Drive to the client's own folder in Consulting | Clients (the one that contains Claude Project Knowledge Base). A link to any other folder leaves the client unmatched.",
                       "3. Set Account Status to Client, Past Client or Buying process (empty or Prospect is not swept).",
                       '4. Run /sweep "{c}" to confirm it now sweeps']),
    "needs-question": ("The run reached a point that needed a person's judgement.", ['/tidy "{c}"', '/sweep "{c}"']),
    "no-corpus": ("The client has a Drive folder but no corpus, and no build request is on file. The nightly files one itself for a Client on the Accounts board "
                  "whose folder holds files, so something is missing: the Accounts item must say Client and have a Client ID, and the folder must hold files.",
                  ["Check the client's Accounts item: Account Status Client, a Client ID, Client Folder G Drive linked to this folder",
                   'If that is right, ask for a build now:  /sweep "{c}"  (offers to create the corpus)']),
    "write-failed": ("A write did not complete; the run restored what it had changed.", ['/tidy "{c}"', '/sweep "{c}"']),
    "undo-copy-failed": ("The undo copy could not be made, so nothing was written for this client.", ['Check Drive space and permissions on the client folder', '/sweep "{c}"']),
    "readback": ("A written file did not read back at the size written; the run put the old file back.", ['/tidy "{c}"', '/sweep "{c}"']),
    "manifest-shrank": ("source-manifest.json lost entries, so nothing was written.", ['/tidy "{c}"   (compare against archive/undo/ and restore)']),
    "maintenance-retry": ("Tonight's maintenance fix did not complete; it is tried again tomorrow.", ['/tidy "{c}"   (to do it now with a person present)']),
    "maintenance-failed": ("The nightly maintenance fix failed twice.", ['/tidy "{c}"', '/sweep "{c}"']),
    "dropped-after-retries": ("The client failed three runs in a row and was dropped from the carry-over.", ['/tidy "{c}"', '/sweep "{c}"']),
    "source-unreachable": ("A source for this client could not be read.", ['Check the connector named in the run record (Settings, Connectors), then /sweep "{c}"']),
}
BENIGN = {"prospect", "session-open", "not-recorded"}


def _owner_for(client):
    try:
        o = json.load(open(os.path.join(runs_dir(), "tidy-owners.json")))
    except Exception:  # noqa: BLE001
        o = {}
    return o.get(client) or o.get("default") or "Chris Upton"


def cmd_advise(a):
    """Plain-text 'how to resolve' block for the error and summary emails, built from the run records
    (reason codes only: no client facts beyond names and file names)."""
    import re
    rd = runs_dir()
    recs = []
    for f in sorted(glob.glob(os.path.join(rd, "run-*.md"))):
        try:
            m = re.search(r"<!-- run-data: (.*) -->", open(f, encoding="utf-8").read(), re.S)
            recs.append(json.loads(m.group(1)))
        except Exception:  # noqa: BLE001
            continue
    if a.run:
        recs = [r for r in recs if r.get("run_id") == a.run]
    else:
        cut = datetime.now(timezone.utc).timestamp() - a.hours * 3600
        recs = [r for r in recs if r.get("started") and parse_iso(r["started"]).timestamp() >= cut]
    recs.sort(key=lambda r: r.get("started") or "")
    notes, infra, latest = {}, [], {}
    for r in recs:
        for e in r.get("events", []):
            if e.get("kind") == "maintainer-note":
                notes.setdefault(e["detail"].split(":")[0].strip(), []).append(e["detail"])
            elif e.get("kind") in ("unreachable", "interrupted-run"):
                infra.append("%s: %s" % (e["kind"], e["detail"]))
        for c in r.get("clients", []):
            latest[c["client"]] = (r["run_id"], c)      # only a client's latest record counts: a later clean sweep resolves it
    items = {}
    # `pending-unreadable` is carried by a maintainer-note (the skill's reason list has no such code). It stands while the
    # latest run that mentions the client still raised it: a later run that no longer finds the file stops raising it.
    last_run_of, raised = {}, {}
    for r in recs:
        for c in r.get("clients", []):
            last_run_of[c["client"]] = r["run_id"]
        for e in r.get("events", []):
            if e.get("kind") == "maintainer-note" and ": pending-unreadable:" in e.get("detail", ""):
                who = e["detail"].split(":")[0].strip()
                last_run_of[who] = r["run_id"]
                raised[who] = r["run_id"]
    for who, run in raised.items():
        if last_run_of.get(who) == run:
            items[(who, "pending-unreadable")] = run
    for client, (run, c) in latest.items():
        if c.get("outcome") == "swept" and not [f for f in c.get("flags", []) if f in ADVICE]:
            continue
        reasons = [c.get("reason")] if c.get("reason") else []
        reasons += [f for f in c.get("flags", []) if f in ADVICE]
        for why in reasons:
            if why and why not in BENIGN:
                items[(client, why)] = run
    import corpus_conflicts as cc
    cards = conflict_cards()
    explained = {c["client"] for c in cards if c["kind"] == "duplicate-folders"}
    items = {k: v for k, v in items.items() if not (k[1] == "duplicate-titles" and k[0] in explained)}
    requested = request_keys()
    items = {k: v for k, v in items.items() if not (k[1] == "no-corpus" and cc.name_key(k[0]) in requested)}   # a build is on its way
    lines = []
    if items or cards:
        lines += ["How to resolve", FIX_VIA, ""]
    if cards:
        lines += ["Conflicts that need a person (each is a real disagreement; the run has not chosen):", ""]
        brief = (getattr(a, "conflicts", None) or ("brief" if a.run else "full")) == "brief"
        lines += (cc.render_brief if brief else cc.render)(cards, _owner_for("default"))
    if items:
        for (client, why), run in sorted(items.items()):
            meaning, cmds = ADVICE.get(why, ("See the run record for the reason.", ['/tidy "{c}"']))
            lines.append("%s  [%s]  owner: %s" % (client, why, _owner_for(client)))
            lines.append("  What it means: " + meaning)
            for n in notes.get(client, [])[:2]:
                lines.append("  Detail: " + n[:180])
            lines.append("  Do this:")
            lines += ["    " + c.format(c=client) for c in cmds]
            lines.append("")
    for line in sorted(set(infra)):
        lines.append("Run-level: " + line)
    if infra:
        lines += ["  Do this: an unreachable source means a connector is signed out or failing: open Settings, Connectors and reconnect it, then the next run recovers by itself.",
                  "  An interrupted run left an in-progress record: nothing is lost (the next run asks Drive from the older time); runs stay blocked for up to three hours.", ""]
    try:
        w = json.load(open(watch_path())).get("clients", {})
    except Exception:  # noqa: BLE001
        w = {}
    cut = datetime.now(timezone.utc).timestamp() - 24 * 3600
    stuck = {c: v for c, v in w.items() if any(parse_iso(x["since"]).timestamp() <= cut for x in v.get("waiting", []))}
    failed = {c: v["failed"] for c, v in w.items() if v.get("failed")}
    if stuck or failed:
        lines.append("Syncs not applied")
        lines.append("  People's saved chats and sweeps wait as pending syncs until a run applies them. These have not been applied:")
        for c, v in sorted(stuck.items()):
            oldest = min(x["since"] for x in v["waiting"])
            lines.append("  %s: %d waiting, oldest filed %s UTC, owner: %s" % (c, len(v["waiting"]), oldest[:16].replace("T", " "), _owner_for(c)))
        for c, ids_ in sorted(failed.items()):
            lines.append("  %s: %d failed to apply (%s), owner: %s" % (c, len(ids_), ", ".join(str(i) for i in ids_[:3]), _owner_for(c)))
        lines.append("  Do this: run /tidy \"CLIENT\" for each, which clears what blocks it (a duplicate file, an old-style note, an open session), then /sweep \"CLIENT\".")
        lines.append("")
    try:
        q = json.load(open(os.path.join(rd, "tidy-queue.json")))
        openq = [v for v in q.get("items", {}).values() if v.get("status") == "open"] if isinstance(q.get("items"), dict) else \
                [v for k, v in q.get("items", []) if v.get("status") == "open"]
    except Exception:  # noqa: BLE001
        openq = []
    if openq:
        old = [v for v in openq if (v.get("days") or 0) > 7]
        lines.append("Tidy queue: %d open, %d older than 7 days (full list: corpus-runs/tidy-queue.md in Wisely Shared Config)." % (len(openq), len(old)))
    out_text = "\n".join(lines).rstrip() or "Nothing to resolve in this window."
    out({"ok": True, "records": len(recs), "text": out_text})


# ---------------------------------------------------------------- manifest-fill
def drive_meta_from_listing(listing):
    """`rclone lsjson -R --files-only` entries -> {file id: {name, modifiedTime, path}} (path is from the client folder).
    rclone lists no trashed files, so a manifest id missing from the map reads as not found."""
    return {e["ID"]: {"name": e.get("Name") or e["Path"].split("/")[-1], "modifiedTime": e.get("ModTime") or "", "path": e["Path"]}
            for e in listing if e.get("ID") and e.get("Path") and not e.get("IsDir")}


def manifest_fill_report(text, listing):
    """(report, new_text|None) for one manifest text and one client-folder listing. Pure: nothing is read or written."""
    import manifest_fill as mf
    m = json.loads(text)
    edits, skipped = mf.plan_edits(m.get("sources", []), drive_meta_from_listing(listing))
    rep = {"drive_rows": sum(1 for r in m.get("sources", []) if isinstance(r, dict) and r.get("type") == "drive"),
           "edits": edits, "skipped": skipped}
    return rep, (mf.apply_edits(text, edits) if edits else None)


def cmd_manifest_fill(a):
    """Fill title, location and modifiedTime on Drive rows of a client's staged source-manifest.json from Drive (Tier 1: a rule
    decides). Dry run prints the edits. --apply writes the edited manifest to a scratch file and stops: the existing undo-copy
    helper (`undo`) is bound to a run record that only `begin` creates, and a per-client job must never start a run, so this
    never writes into the staged KB or Drive. Not part of the nightly prompt."""
    mp = os.path.join(kb_of(a.client), "source-manifest.json")
    if not os.path.isfile(mp):
        out({"ok": False, "error": "no staged source-manifest.json for %s: stage the client first (corpus_stage.py pull --add)" % a.client}, 3)
    text = open(mp, encoding="utf-8").read()
    p = rclone(["lsjson", "clients:%s" % a.client, "-R", "--files-only", "--no-mimetype"])
    if p.returncode != 0:
        out({"ok": False, "error": "lsjson failed: " + p.stderr.strip()[-300:]}, 3)
    import manifest_fill as mf
    try:
        rep, new = manifest_fill_report(text, json.loads(p.stdout or "[]"))
    except (mf.ManifestFillError, ValueError) as e:
        out({"ok": False, "error": "manifest-fill refused: %s" % e}, 3)
    res = {"ok": True, "client": a.client, "dry_run": not a.apply, **rep}
    if a.apply and new is not None and os.path.exists(os.path.join(work(), "run.json")):
        # Inside a run (the nightly): take the undo copies, write the staged manifest, read it back. `R finish` pushes it.
        done, bad = undo_files(a.client)
        if bad or "source-manifest.json" not in done:
            out({"ok": False, "error": "undo copy failed (%s): the staged manifest was not changed" % ", ".join(bad or ["manifest"])}, 3)
        tmp = mp + ".fill-tmp"
        open(tmp, "w", encoding="utf-8").write(new)
        os.replace(tmp, mp)
        if open(mp, encoding="utf-8").read() != new:
            open(mp, "w", encoding="utf-8").write(text)
            out({"ok": False, "error": "read-back differs: the staged manifest was restored"}, 3)
        res["written"] = True
        res["note"] = "Written to the staged manifest with undo copies taken; R finish pushes it."
    elif a.apply and new is not None:
        d = os.path.join(work(), "manifest-fill", re.sub(r"[^A-Za-z0-9._-]+", "_", a.client))
        os.makedirs(d, exist_ok=True)
        np = os.path.join(d, "source-manifest.json")
        open(np, "w", encoding="utf-8").write(new)
        res["new_text_path"] = np
        res["note"] = ("Not written to the KB: no run is in progress, so there is no undo copy. Review the new text against the "
                       "staged manifest; the nightly applies it for real.")
    elif a.apply:
        res["note"] = "nothing to fill"
    out(res)


def cmd_finish(a):
    s = state()
    rc, d = jpy("unattended.py", ["record", "finish", "--runs-dir", runs_dir(), "--run-id", s["run_id"], "--plan", os.path.join(work(), "plan.json")])
    if rc != 0:
        # A second finish after a failed push must still be able to push: the record is already closed locally and
        # the push is idempotent (files already on Drive read as already-current). Any other failure stays an error.
        if "already" not in json.dumps(d).lower() or a.no_push:
            out({"ok": False, "error": "record finish failed", "detail": d}, 3)
        d = {}
    kept = keep_since_after_failed_discover()
    jpy("unattended.py", ["tidy-queue", "--runs-dir", runs_dir()])
    update_pending_watch()
    res = {"ok": True, "reply": d.get("reply")}
    if kept:
        res["since_kept"] = kept        # discover failed this run: the next run still asks Drive from here
    if not a.no_push:
        p = stage(["push"])
        try:
            pj = json.loads(p.stdout)
        except Exception:  # noqa: BLE001
            pj = {"ok": False, "error": (p.stdout + p.stderr)[-500:]}
        bad = [r for r in pj.get("results", []) if r["status"] not in ("pushed", "already-current", "moved-to-archive", "move-already-done")]
        res["push"] = {"ok": pj.get("ok"), "pushed": sum(r["status"] == "pushed" for r in pj.get("results", [])), "problems": bad or pj.get("error")}
        if not pj.get("ok"):
            res["ok"] = False
    out(res, 0 if res["ok"] else 3)


def _nz_today():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Pacific/Auckland")).strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def open_queue_folders(items, names, look):
    """Open tidy-queue rows -> ({Drive folder name: [row keys]}, [row keys no folder could be found for]). A queue row names a client
    by whatever the run called it ('Mushroom CH', 'EchoTech'); the registry's names and aliases map it to the real folder."""
    by_folder, unresolved = {}, []
    for key, it in sorted(items.items()):
        if it.get("status") != "open":
            continue
        folder = resolve_folder(it.get("client"), names, look)
        if folder:
            by_folder.setdefault(folder, []).append(key)
        else:
            unresolved.append(key)
    return by_folder, unresolved


def summarise_tidy(folder, rows, rep):
    """One client's dry-run report -> the line the one-approval plan shows."""
    return {"client": folder, "rows": rows, "planned": rep.get("planned", 0), "flags": [f.get("question") for f in rep.get("flags", [])],
            "ops": [{"op": o.get("op"), "path": o.get("path"), "why": o.get("why")} for o in rep.get("ops", [])[:50]]}


def cmd_tidy_plan(a):
    """The whole tidy backlog as ONE plan (dry run, writes nothing): every client with an open queue row, what `R tidy CLIENT` would
    move, the questions only a person can answer, and the rows no folder could be found for. A person approves it once, then runs
    `R tidy CLIENT --apply` for each client that has operations."""
    import corpus_stage as cs
    import corpus_tidy as ct
    import drive_api
    qp = os.path.join(runs_dir(), "tidy-queue.json")
    if not os.path.exists(qp):
        out({"ok": True, "clients": [], "note": "no tidy queue yet (run corpus_stage.py pull first)"})
    q = json.load(open(qp))
    try:
        rows = json.load(open(os.path.join(root(), OPS, "corpus-index.json"))).get("clients", [])
    except Exception:  # noqa: BLE001
        rows = []
    try:
        rows = rows + registry_rows(open(os.path.join(root(), OPS, "client-list.md"), encoding="utf-8").read())
    except Exception:  # noqa: BLE001
        pass
    top = json.loads(rclone(["lsjson", "clients:", "--dirs-only", "--no-modtime", "--no-mimetype"]).stdout)
    names = {e["Name"] for e in top}
    by_folder, unresolved = open_queue_folders(q.get("items", {}), names, folder_lookup(names, rows, load("stages.json", {}) or {}))
    drive = ct.RcloneDrive(cs.rc, api=drive_api.DriveApi())
    plan, errors = [], []
    for folder, keys in sorted(by_folder.items()):
        try:
            plan.append(summarise_tidy(folder, keys, ct.run(folder, drive, _nz_today(), do_apply=False, cap=a.cap)))
        except Exception as e:  # noqa: BLE001  one unreadable client must not hide the rest of the plan
            if " folders under " in str(e) and str(e).startswith("0 "):      # no corpus folder at all: nothing to tidy, not a failure
                plan.append({"client": folder, "rows": keys, "planned": 0, "flags": [], "ops": [], "note": "no Claude Project Knowledge Base folder"})
            else:
                errors.append({"client": folder, "error": str(e)[:200]})
    out({"ok": not errors, "dry_run": True, "clients": plan, "total_ops": sum(c["planned"] for c in plan),
         "with_questions": [c["client"] for c in plan if c["flags"]], "no_folder_found": unresolved, "errors": errors,
         "then": "after one approval: R tidy CLIENT --apply for each client with ops, then /sweep CLIENT"})


def cmd_tidy(a):
    """Put one client's KB folder right wherever the evidence gives one answer (policy: POLICY.md). Dry run unless --apply.
    Moves only (native Google files out of the KB tree, duplicates, dated history); a real disagreement between two copies
    is not guessed: it is recorded as a question that names the exact conflict."""
    import corpus_stage as cs
    import corpus_tidy as ct
    import drive_api
    drive = ct.RcloneDrive(cs.rc, api=drive_api.DriveApi())
    rep = ct.run(a.client, drive, a.today or _nz_today(), do_apply=a.apply, cap=a.cap)
    short = short_of(a.client)
    # Logging needs a run record. Outside a run (a person supervising) the files still move and the report still prints.
    rep["logged_to_run"] = bool(a.apply and os.path.exists(os.path.join(work(), "run.json")))
    if rep["logged_to_run"]:
        if rep["attempted"]:
            event("maintainer-note", "%s: tidy: moved %d, wrote %d, flagged %d, deferred %d, problems %d" % (
                short, rep.get("moved", 0), rep.get("written", 0), len(rep["flags"]), rep.get("deferred", 0), len(rep.get("problems", []))))
        for fl in rep["flags"][:3]:
            event("maintainer-note", "%s: needs-question: %s" % (short, fl["question"]))
        if rep["flags"]:
            record_client(short, "skipped", "needs-question", "drive")
    bad = bool(rep.get("problems"))
    out({"ok": not bad, **rep}, 3 if bad else 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("begin"); p.add_argument("--mode", choices=["changed", "nightly"], default="changed")
    p.add_argument("--i-am-the-scheduled-run", action="store_true", help="the scheduled hourly or nightly run only (or set CORPUS_SCHEDULED_RUN=1)")
    p.set_defaults(f=cmd_begin)
    sp.add_parser("discover").set_defaults(f=cmd_discover)
    p = sp.add_parser("stages-from-board"); p.add_argument("--file", required=True); p.set_defaults(f=cmd_stages)
    sp.add_parser("maintenance").set_defaults(f=cmd_maintenance)
    sp.add_parser("requests").set_defaults(f=cmd_requests)
    p = sp.add_parser("shadow"); p.add_argument("client"); p.set_defaults(f=cmd_shadow)
    p = sp.add_parser("plan"); p.add_argument("--stages", required=True); p.set_defaults(f=cmd_plan)
    p = sp.add_parser("apply-pending"); p.add_argument("client"); p.set_defaults(f=cmd_apply)
    p = sp.add_parser("undo"); p.add_argument("client"); p.set_defaults(f=cmd_undo)
    p = sp.add_parser("drive-diff"); p.add_argument("client"); p.set_defaults(f=cmd_drive_diff)
    p = sp.add_parser("demote"); p.add_argument("client"); p.add_argument("--file", default="current-state.md", choices=["current-state.md", "now.md"]); p.set_defaults(f=cmd_demote)
    p = sp.add_parser("record-swept"); p.add_argument("client"); p.add_argument("--sources", default="drive")
    p.add_argument("--board", default="not-needed", choices=["ok", "failed", "skipped", "not-needed"]); p.set_defaults(f=cmd_record_swept)
    p = sp.add_parser("wrap"); p.add_argument("client"); p.add_argument("--item-id"); p.set_defaults(f=cmd_wrap)
    p = sp.add_parser("advise"); p.add_argument("--run"); p.add_argument("--conflicts", choices=("brief", "full"), help="conflict cards: one line each (default with --run, for error emails) or in full (default otherwise, for the daily summary)"); p.add_argument("--hours", type=float, default=24); p.set_defaults(f=cmd_advise)
    p = sp.add_parser("build-requests"); p.add_argument("--cap", type=int, default=BUILD_REQUEST_CAP); p.set_defaults(f=cmd_build_requests)
    p = sp.add_parser("merge-folders"); p.add_argument("--file", required=True); p.add_argument("--apply", action="store_true"); p.set_defaults(f=cmd_merge_folders)
    p = sp.add_parser("queue-reconcile"); p.add_argument("--dry-run", action="store_true"); p.add_argument("--board-file", help="a saved get_board_items_page read of the Accounts board: closes stage-unknown rows for clients it gives a stage"); p.set_defaults(f=cmd_queue_reconcile)
    p = sp.add_parser("seed-client-ids"); p.add_argument("--file"); p.add_argument("--cap", type=int, default=BUILD_REQUEST_CAP); p.add_argument("--commit", nargs="*"); p.set_defaults(f=cmd_seed_client_ids)
    p = sp.add_parser("promote"); p.add_argument("client"); p.add_argument("--dry-run", action="store_true"); p.set_defaults(f=cmd_promote)
    p = sp.add_parser("tidy-plan"); p.add_argument("--cap", type=int, default=40); p.set_defaults(f=cmd_tidy_plan)
    p = sp.add_parser("tidy"); p.add_argument("client"); p.add_argument("--apply", action="store_true")
    p.add_argument("--cap", type=int, default=40); p.add_argument("--today"); p.set_defaults(f=cmd_tidy)
    p = sp.add_parser("manifest-fill"); p.add_argument("client"); p.add_argument("--apply", action="store_true"); p.set_defaults(f=cmd_manifest_fill)
    p = sp.add_parser("finish"); p.add_argument("--no-push", action="store_true"); p.set_defaults(f=cmd_finish)
    a = ap.parse_args()
    if getattr(a, "client", None):
        a.client = folder_name(a.client)
    try:
        a.f(a)
    except (RuntimeError, OSError, KeyError, json.JSONDecodeError) as e:
        out({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}, 3)


if __name__ == "__main__":
    main()
