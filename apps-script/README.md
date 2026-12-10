# Mail stager (Google Apps Script)

Runs **as ai@wiselyglobal.tech**, every 5 minutes. For each new unread inbox message it writes a trimmed copy to Drive so the
support intake run can read the real headers of messages that have attachments or inline screenshots (the Gmail
connector refuses those). Why and how it fits: `SUPPORT-INTAKE-SPEC.md`, "Staging".

What it writes (Operations drive, `Wisely Shared Config/support-intake/`):

| Path | Content |
|---|---|
| `staged/<gmail id>.eml` | Every header and text part verbatim. Attachment and inline-image bodies removed, each replaced by a stub with an `X-Stripped-Size` header |
| `staged/<gmail id>.json` | Gmail message and thread id, received time, attachment names, types and sizes. Written last |
| `heartbeat.json` | Time of the last run, counts, and error ids (never message content). The intake run raises an alert when it is older than 30 minutes or lists errors |

The run moves handled items to `staged-done/`; the script looks in both folders, so nothing is staged twice.

What it never does: send, label, mark read, archive, move or delete mail. It has `gmail.readonly`. Attachment bytes are not
copied anywhere.

## Install (one time, as ai@)

1. Sign in as ai@wiselyglobal.tech. At script.google.com create a project named `Support mail stager`.
2. Replace `Code.gs` with the contents of `stage_mail.gs`. In Project Settings tick "Show appsscript.json manifest file" and
   replace it with `appsscript.json` from this folder.
3. Project Settings, Script properties, add:

   | Property | Value |
   |---|---|
   | `STAGED_FOLDER_ID` | `18jlAhS2jkkrAMbltIbcHA4qf7kH8Y-tG` |
   | `DONE_FOLDER_ID` | `1RrgFRVDdTJtz3wzHnp7ZBS_pQw0_C2G_` |
   | `INTAKE_FOLDER_ID` | `1EEQd28TJJkzsLXe2UqIuhwnHOCve5cuK` |

4. Select the `setup` function and Run. Approve the scopes (Gmail read-only, Drive, triggers). It installs the 5-minute trigger
   and runs once.
5. Check `heartbeat.json` appears in `support-intake/` with `errors: []`, and that unread mail shows up in `staged/`.

Only people who can edit this script can read the whole ai@ mailbox. Keep the project owned by ai@ and shared with as few
admins as needed; the source of truth is this folder in the repo (copy changes in by hand or with `clasp`).

## Change and test

`trimRaw` is a pure function tested under Node: `python3 test_stage_mail.py` (it also checks that `support_intake.py` reads a
trimmed copy the same way as the original). The Drive and Gmail parts are not unit-tested; the heartbeat is their check.
