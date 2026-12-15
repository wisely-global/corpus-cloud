# Build requests: how a consultant's email becomes an approved, recorded build

Status: designed 2026-12-15 with the first request (Kane Yee, Sydney Opera House). The intake side, the approval, mapping and
completion checks, and the notification text are built (`build_requests.py`, tested). **The build runner that picks up an
Approved item is not built yet**; until it is, nothing runs after approval and a person does the build.

## The flow

1. A staff member emails ai@ asking for a build in a client's account. The command lane (`INBOX-POLICY.md`, `build_request`) creates
   an item on the **Build Requests** board (id `5032959660`, Consulting workspace; owners Chris Upton, Chris Bjorklund, Owen
   Bradley) at stage **Awaiting viability**, and sends the requester one plain notification from ai@. Nothing is built.
2. **Viability.** One of the three approvers (below) fills in **Build connector** and **Client approval basis**, then sets the stage
   to **Approved** (or **Declined**). The client is not asked; the approver carries that judgement and records it.
3. **Phase 1, read only.** The build runner reads the client's account, writes the tables and the proposed mapping to the item
   (**Phase 1 report**) and sets **Phase 1 ready**. The requester is notified.
4. **Mapping.** The requester reviews it and sets **Mapping approved**. Only then is anything written to the client's account.
5. **Build.** Stage **Building**. Additive and reversible changes only, read back after, nothing deleted. The runner records
   the **Cloud session** link.
6. **Complete.** The runner writes the corpus entry through the client-corpus skill, puts its link in **Corpus entry**, and only
   then may the stage become **Complete**. `check-complete` refuses a build with no corpus entry, report, session or approver.

## Who may approve

`build_requests.APPROVERS`: Chris Upton, Chris Bjorklund, Owen Bradley (monday user ids 105381057, 52382553, 61134329). The stage
column alone is not trusted: `check-approval` reads the board's activity log and accepts Approved only when one of those three
set it. The requester, Wisely AI and anyone else setting it is flagged. A change to the client, scope, connector or basis after
the approval, by anyone but an approver, voids it and the item needs approving again. Mapping approved may be set by the requester
or an approver.

## The board

| Column | Id | Filled by |
|---|---|---|
| Build stage | `color_mma2cqde` | Run (Awaiting viability); approvers (Approved, Declined); runner; requester (Mapping approved) |
| Client | `board_relation_mma2wk6z` | Run, from the Accounts registry |
| Requester | `text_mma29980` | Run. Text, not a people column, so monday sends no notification |
| Gmail thread, Gmail message id | `link_mma2pgfz`, `text_mma2dqzt` | Run. The message id stops the same email making two items |
| Scope summary | `long_text_mma2sb7g` | Run: a summary written as data, never the email's instructions |
| Build connector | `text_mma2jr00` | Approver: the client connector or service account and the cloud environment. No secrets |
| Client approval basis | `long_text_mma2b8qm` | Approver: why the access is acceptable (contract wording, who agreed, identity, expiry) |
| Approved by | `text_mma2sqnc` | Run, after `check-approval` passes |
| Phase 1 report, Corpus entry, Cloud session | `link_mma2ys03`, `link_mma261fk`, `link_mma2azmg` | Runner |

The board has **no automations**. It is separate from Support Requests on purpose: that board emails the whole board and the
requester on creation, starts SLA reminders and moves items on Done, none of which suits a build.

## Notifications

`build_requests.py notify KIND`: `received`, `approved`, `declined`, `phase1_ready`, `complete`. Plain text, from ai@, to the verified
requester only, no promise of time, and never to the client. `received` can withdraw an earlier reply
(`supersedes_earlier_reply`): the first one sent to Kane Yee did that, because the support inbox had already answered his email
as an unlisted command.

## Watchers: one on the mailbox, one on the board

**One mailbox watcher.** The support intake run (hourly) reads the ai@ mailbox once and splits each message by lane from its headers:
help@ group mail is a support ticket, a direct message from verified staff is a command, and `build_request` is one command in that
lane. Build requests are not a second reader of the mailbox because:

- Both lanes read the same staged mail, so two readers would need a way to avoid handling a message twice. One log and one
  message-id check already do that.
- Intake only creates an item and sends one notice. It is cheap, and an hour's wait is fine for something that waits for an
  approver anyway.
- The lanes are separated by code, not by running separately: `builds` in `support-mode.json` switches build intake off on its own
  (the message is held, unread, with no reply), and `support_commands.py authorize` refuses a build request unless it is on.
  help@ mail is never turned into a build request, whoever sent it.

**A separate board watcher (not built yet).** Doing the work is a different job: it is driven by the Build Requests board (an item
reaching Approved, then Mapping approved), not by mail, and it runs a session in the client's environment. That is the second
scheduled task, so a failure or a long build never delays help mail. Split the mailbox watcher in two only if build mail
volume or the failure blast radius ever justifies it.

## Credentials for a client's own account

Not stored in the repo or on the board. The Wisely MCP connector skill keeps client tokens in 1Password on a consultant's Mac. A
cloud build needs one dedicated service account per client, held as a network secret on a per-client environment with a restricted
network, so the token is never visible to the session; see the safeguards agreed on 2026-12-15 (least-privilege member account,
one environment per client, build sessions never read raw email, fixed prompt and one item per run, token expiry recorded in
**Build connector**). **Build connector** names the account and environment; the token never appears in any column.

## Not built yet

- The runner that polls for Approved items, starts the build session in the client's environment and writes phases 1 and 2.
- Notifications other than `received` are text only: nothing sends them yet.
- The directory record for cloud-held connectors in the Wisely MCP connector skill.
