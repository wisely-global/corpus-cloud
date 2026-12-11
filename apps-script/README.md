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
3. The three folder ids are built in as defaults (`DEFAULTS` at the top of the file); no script properties are needed. A property
   named `STAGED_FOLDER_ID`, `DONE_FOLDER_ID` or `INTAKE_FOLDER_ID` overrides one if a folder is ever moved.
4. Select the `setup` function and Run. Approve the scopes (Gmail read-only, Drive, triggers). It installs the 5-minute trigger
   and runs once.
5. Check `heartbeat.json` appears in `support-intake/` with `errors: []`, and that unread mail shows up in `staged/`.

Only people who can edit this script can read the whole ai@ mailbox. Keep the project owned by ai@ and shared with as few
admins as needed; the source of truth is this folder in the repo (copy changes in by hand or with `clasp`).

## Change and test

`trimRaw` is a pure function tested under Node: `python3 test_stage_mail.py` (it also checks that `support_intake.py` reads a
trimmed copy the same way as the original). The Drive and Gmail parts are not unit-tested; the heartbeat is their check.

## Outbox: acknowledgements sent from help@

From 2026-12-11 the same script also sends the acknowledgements the run queues for clients. The run writes
`ack-<ticket id>.json` to `Wisely Shared Config/support-intake/outbox`; each time the script runs it sends what
`validateOutbox` accepts, from `help@wiselyglobal.tech`, then moves the file and a `.result.json` to `outbox-sent`.
Nothing is sent until `help@` is a verified send-as alias on this account (`GmailApp.getAliases()` must list it); until
then the files wait and the heartbeat's `outbox.blocked` says why.

To update the deployed script:
1. Replace `Code.gs` with `stage_mail.gs` and `appsscript.json` with the file in this folder (it adds the
   `gmail.send` scope). The outbox folder ids are built in.
2. Run `stageMail` once and approve the new Gmail send permission. The existing 5-minute trigger keeps running; no new
   trigger is needed.
3. Check `heartbeat.json`: it now has an `outbox` object with `sent`, `refused`, `waiting` and `blocked`.

Limits in code: one plain recipient, never our own addresses, subject under 200 characters with no line break, body
under 4000, entries older than 7 days refused, at most 20 sends per run, and a file already in `outbox-sent` is never sent
again.
