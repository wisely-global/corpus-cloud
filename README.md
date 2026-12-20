# corpus-cloud

Tools that let the Wisely `client-corpus` unattended sweeps run in a cloud container with no Google Drive for desktop mount.
Drive is staged to local disk with rclone in the same folder layout the skill expects, the skill's own scripts run against it, and only
what changed goes back.

| File | Purpose |
|---|---|
| `corpus_stage.py` | `setup`, `pull`, `status`, `push`. Pull copies the folders a run needs and snapshots them. Push sends back only changed or new files, refuses any file that changed on Drive since the pull, never deletes (the one removal is sending an already-applied pending sync's original to the Drive trash after its archive copy is verified), and reads every file back by size. |
| `corpus_run.py` | The mechanics of a run, as subcommands that print JSON: `begin [--mode changed\|nightly]`, `discover`, `stages-from-board`, `plan`, `apply-pending`, `undo`, `record-swept`, `wrap`, `tidy`, `tidy-plan` (the whole backlog as one dry-run plan for a single approval), `finish`; nightly adds `merge-folders` (merges same-name top-level folders into the board-linked one), `maintenance`, `build-requests` (files a build request for each board Client with files and no corpus, `--cap` per night, default 10; at least 3 files and a change in the last 12 months), `seed-client-ids` (plans, then records, a missing Client ID), `manifest-fill CLIENT [--apply]` (see `manifest_fill.py`), `queue-reconcile` (closes tidy-queue rows the live folder no longer shows; an `over-budget` row closes when `current-state.md` is within 11,000 B and `now.md` within 9,000 B by Drive size alone), `requests`, `shadow` and `promote`. |
| `cc-env.sh` | Source it first in every shell command of a run. Finds the repo wherever it is checked out (`/work/corpus-cloud`, `/home/user/corpus-cloud`, `~/corpus-cloud`) and sets `CC`, `PATH`, `STAGE_ROOT` and `GMAIL_SWEEP`. |
| `manifest_fill.py` | Fills the Drive-row fields a rule decides (`title`, `location`, `modifiedTime`) in a client's `source-manifest.json` from Drive metadata, as a text edit of only the affected row lines (every other byte unchanged; the result is re-parsed and compared before it is returned). Never overwrites a field, never invents `ingested`, and leaves `location` unresolved for a file at the client folder root. `R manifest-fill CLIENT` reads the staged manifest and an `rclone lsjson -R --files-only` of the client folder and prints the edits (dry run); `--apply` inside a run (the nightly) takes the undo copies, writes the staged manifest and reads it back; `R finish` pushes it. With no run it writes only a scratch file under `$CORPUS_WORK/manifest-fill/`, because a per-client job must not start a run. Step 7b of the nightly prompt calls it. |
| `corpus_tidy.py` | `R tidy CLIENT [--apply]`: puts a client's KB folder right wherever the evidence gives one answer. Moves only, by Drive file id through the Drive API (`drive_api.py`; not rclone, whose move of a native Google file trashes it), never trashes. Native Google files leave the KB tree, duplicates are kept or merged when they do not conflict, dated history goes to `archive/`; a real conflict is reported with the exact question. Dry run by default. |
| `drive_api.py` | The few Drive API calls `R tidy` needs (parent change, folder lookup and creation, undo of a trashing), as the service account. |
| `corpus_conflicts.py` | Conflict cards (duplicate Accounts items, duplicate top-level folders, unknown Account Status): detection, rendering, `first_seen`. Written to `corpus-runs/conflicts.json` by `stages-from-board`, printed by `advise`. |
| `POLICY.md` | What the unattended runs decide themselves and what they hand to a person, and how a hand-off must be worded. |
| `slack_notify.py` | Posts one alert to the corpus Slack channel as the Slack app (bot), not as a person. The bot token is a Network secret on host `slack.com`; the script sends no token. `--check` runs `auth.test` and posts nothing. |
| `container-setup.sh` | Idempotent. Installs rclone (pinned, checksum-verified) if missing and proves both shared drives are readable. Put it in the environment's setup script. |
| `job-prompt.md` | The hourly scheduled-task prompt (`/sweep changed`). |
| `job-prompt-nightly.md` | The nightly scheduled-task prompt (`/sweep nightly`). |
| `job-prompt-gmail-sweep.md` | A per-person scheduled task (own account, own machine, `30 0 * * *`): reads that person's labelled Gmail and files pending syncs, which the cloud hourly run applies. This is how client email reaches the corpus. |
| `job-prompt-summary.md` | The daily summary email task (reads the run records, sends one email to the three maintainers, writes nothing). |
| `permissions.example.json` | Pre-approval list for unattended sessions (allow the run's commands and connector tools, deny anything that deletes or drafts mail). Review before use. |
| `test_corpus_run.py` | Unit tests for the helpers in `corpus_run.py`. |
| `test_drive_api.py` | Unit tests for `drive_api.py` (a fake HTTP layer stands in for Google). |
| `test_corpus_conflicts.py` | Unit tests for the conflict cards, using the Serko and Mossop cases. |
| `test_apply_skill_patches.py` | Tests the `demote.py` and already-applied patches against a temp copy of the installed skill (skipped when the skill is absent). |
| `test_manifest_fill.py` | Unit tests for `manifest_fill.py`. |
| `test_corpus_tidy.py` | Unit tests for `corpus_tidy.py` (a fake Drive stands in for rclone). |
| `test_corpus_stage.sh` | Offline test (two local folders stand in for the shared drives). Run it after any change to `corpus_stage.py`. |
| `patches/` | Fixes to the installed client-corpus skill (applied by `apply_skill_patches.py`) that belong in the skill library source (`Chris Skills/Skill Sources/`): `sync-last-sweep`, and a `demote.py` fix (the nightly demotion read the year of a date-style `Version: 2026-08-21 v5` line as the version number and wrote `2027`; it now bumps the real vN, rewrites the line to the `Version: N · DATE` form `sync.py` accepts, and refuses a Version line it cannot read; tests in `test_apply_skill_patches.py`). Each patch is skipped once the installed skill carries the fix itself, so a newer skill release never fails container setup. A third patch teaches `sync.py apply-pending` to close a pending delta that was already applied by hand (Sydney Opera House `2026-11-17-aayushb-1630`, Service Foods `2026-11-17-owenb-1354`: the delta's `current_state` equalled the live version, so "Version must go 4 -> 5" failed every run for weeks). It is matched only when the changelog has an entry for the delta (names its id, or has the exact heading and summary line apply writes), every manifest row it adds is live (gmail by fingerprint, others by type and id or title), a `current_state` in it has the live Version, the session log it names exists and each register append is live; a delta with `open_items` is never matched, and a delta whose parts are all in `archive/pending-applied/` unchanged is simply closed. It then writes nothing to the corpus: it archives the delta files (never overwriting), closes the marker as an applied delta's is, drops its entry from `pending-failures.json` (deleting the file when empty), prints `already applied: ID (matched changelog entry and N manifest rows)` to stderr and lists it under `already_applied` in the JSON. Anything short of all of that behaves as before. `R apply-pending` runs a dry run for clients whose pending syncs are all recorded failures, so a stale record is reconsidered. The daily-digest fix (a failure or dropped flag for a client a later run swept) is upstream as of skill 13.12.0 and no longer patched. |

## Where it runs

A scheduled task (routine) in a cloud environment that has this repo as a source. The prompts find the checkout themselves, so the folder name does not matter.

The environment needs:
- **Secrets / environment variables** (set in the environment, never in the repo): `GDRIVE_SA_JSON_B64` (the Hermes service-account key JSON, base64-encoded onto one line so the variable box cannot mangle it; plain `GDRIVE_SA_JSON` also works), `CLIENTS_DRIVE_ID` (`0AGyf2DLZP-r8Uk9PVA`) and `OPS_DRIVE_ID` (`0AFBBEThGl8jnUk9PVA`). `container-setup.sh` turns them into the `rclone` config and installs `rclone` (pinned to v1.76.0, checksum-verified) if it is missing.
- **Internet access** to `downloads.rclone.org` and `googleapis.com` (and GitHub for the checkout).
- **Network secret** for the Slack app: host `slack.com`, type Token, header `Authorization`, prefix `Bearer`, token = the app's Bot User OAuth Token (`xoxb-...`). The app needs the `chat:write` scope and must be a member of the alert channel (`/invite @appname`). The environment's network must allow `slack.com`.
- **Connectors** attached to the task: Google Drive, monday.com, Slack, and Gmail with a send tool (without a send tool the prompts post the alert to the Slack channel instead of emailing).
- A permission mode that does not prompt; see `permissions.example.json`.

Python 3 and curl are used; the client-corpus skill must be synced into the environment.

## Rules the tools keep

- Corpus files are written only through the skill's scripts, with an undo copy taken and verified first.
- Nothing is deleted. `R tidy` only moves files, into the same client folder (`Archived from KB DATE/`, `archive/`), so every action can be undone by moving the file back. Old undo folders go to the Drive trash through the connector.
- The Drive connector can change only files it created itself (Drive reports `canMoveItemWithinDrive` and `canTrash` as false on everything else, even where the account is a writer). Moves of other people's files therefore go through `R tidy` and the service account, which holds Content Manager.
- The Drive listing in `discover` is an approved replacement (owner, 24 Nov 2026) for the connector search in `unattended.md` step 2. Since 21 Dec 2026 it is one flat Drive API query (`drive_api.py` `list_drive`, about 65 requests and a minute) with the paths rebuilt from parent ids, not `rclone lsjson -R --fast-list`: rclone drops to one request per folder as soon as a batch of 50 folders comes back empty, which on this drive (over a quarter of the folders are empty) made the same listing take anywhere from 37 seconds to over 7 minutes and caused the "discover timed out twice" runs. Shortcuts to files are listed as their target (the target's id and modified time under the shortcut's name), as rclone listed them; a dangling shortcut is listed as itself and named in the reply's `shortcut_notes`; a shortcut to a folder is not followed. rclone is still the route when the environment has the remotes but no service-account key variable.
  The connector route stays as the fallback.
- Clients whose corpus folder has same-named files on Drive are never staged; the run records `duplicate-titles` and the nightly run (or `/tidy`) fixes them.
- A root `pending-*.json` that is not a readable delta (no `{"pending":2,"id","part","parts","delta":{...}}` envelope, e.g. a hand-written note) is invisible to `apply-pending`, which only lists it as unreadable. `R plan` and `R apply-pending` now report it as `pending_unreadable` and record a maintainer-note `CLIENT: pending-unreadable: FILE`; `R advise` turns that into a `[pending-unreadable]` item with the owner and the fix (`/tidy "CLIENT"`, or move the file to `archive/pending-originals-YYYY-MM-DD/` in the KB folder and re-cut it as a proper pending sync). The run never moves or deletes it. The code is carried by the note because the skill's run-record reason list has no `pending-unreadable` and a queue row needs one there (the skill's `tidy.md` is not in this repo).
- An open-session marker does not hold a client back when a complete pending sync (all parts present, `closed_at` set) names that marker: the session has ended, and applying the pending sync is what closes the marker. `plan` checks this itself (`ended_session_markers`) because the skill's `open-marker` check runs before `apply-pending` and would otherwise skip the client for 24 hours. A marker no pending sync names, an in-changelog marker and one with no readable time still skip.

## Settings

`status-map.json` (optional, in Wisely Shared Config): `{"Dormant": "past-client"}` tells the runs how to read an Account Status label they do not know (`client`, `past-client` or `prospect`). It is how a person answers an unknown-status card. Built in: Customer (a won deal awaiting onboarding) is read as a prospect.


`GMAIL_SWEEP` (`on`/`off`, default `off`): the service account's mailbox holds no `Clients/*` labels, so Gmail is not swept by these runs. Client email reaches the corpus through people's own `/sweep` sessions, which file pending syncs that the hourly run applies.

## Tests

```
bash test_corpus_stage.sh
python3 test_corpus_run.py
python3 test_corpus_tidy.py
python3 test_manifest_fill.py
python3 test_corpus_conflicts.py
python3 test_drive_api.py
python3 test_slack_notify.py
```

## Scheduled tasks (all times NZ local)

| Task | Prompt | Cron (`CRON_TZ=Pacific/Auckland`) |
|---|---|---|
| Hourly sweep | `job-prompt.md` | `7 7-23 * * 1-5` (Mon–Fri, 07:07 to 23:07; deliberately off at weekends) |
| Nightly maintenance | `job-prompt-nightly.md` | `30 1 * * 2-6` (Tue–Sat 01:30, the night after each weekday's runs) |
| Gmail sweep (per person) | `job-prompt-gmail-sweep.md` | A per-person scheduled task (own account, own machine, `30 0 * * *`): reads that person's labelled Gmail and files pending syncs, which the cloud hourly run applies. This is how client email reaches the corpus. |
| Daily summary email | `job-prompt-summary.md` | `0 7 * * *` |

**The stored prompt of the hourly and nightly tasks is a short stub, not a copy of the job prompt.** A routine runs the prompt text stored on the routine, not a file in this repo, so a full copy drifts (it did: the stored copies lacked `CORPUS_SCHEDULED_RUN=1` and `begin` was refused). Paste `scheduled-stub-hourly.md` into the hourly routine, `scheduled-stub-nightly.md` into the nightly one and `scheduled-stub-summary.md` into the daily summary routine; each tells the run to read `job-prompt.md`, `job-prompt-nightly.md` or `job-prompt-summary.md` from the checkout and follow it exactly. (The summary routine's stored copy had drifted too: it lacked the weekend rule, so a Sunday email claimed the Mac was asleep.) After that, change a job prompt by PR here and nothing needs re-pasting. Only the stubs themselves (and the schedule) live in the routine. `test_corpus_run.py` checks the stubs still name the right files.

The hourly and nightly tasks are weekday-only by design, so a summary covering only a weekend legitimately has no runs (an hourly slot in the last 30 minutes of the summary's window does not count: its run is still in progress and has no record yet); `job-prompt-summary.md` reports that as expected rather than as a failure. The tasks share one run state in `corpus-runs`: a run refuses to start while another began less than three hours ago. `R begin` also refuses (exit 3) unless the scheduled-run signal is present: `CORPUS_SCHEDULED_RUN=1` on its line (set by `job-prompt.md` and `job-prompt-nightly.md`, deliberately not in `cc-env.sh`, which every session sources) or `--i-am-the-scheduled-run`, so a per-client chat job cannot leave an in-progress run record behind. If `discover` fails for a whole run (the Drive listing stalls twice), the record still closes as complete, but `finish` puts the run state's `last_completed_run_start` back to that run's `since` (reply field `since_kept`), so the next run's window starts where the failed one's did and nothing changed in between is missed. An in-progress record older than three hours (an interrupted run) does not block a new `begin`: the skill's `record start` closes it as interrupted. That three-hour rule is the skill's and is unchanged.
