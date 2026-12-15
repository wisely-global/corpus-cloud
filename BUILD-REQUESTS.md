# Build requests: how a consultant's email becomes an approved, recorded build

Status: designed 2026-12-15 with the first request (Kane Yee, Sydney Opera House). The intake side, the approval, mapping and
completion checks, and the notification text are built (`build_requests.py`, tested). **The build runner that picks up an
Approved item is not built yet**; until it is, nothing runs after approval and a person does the build.

## The flow

1. A staff member emails ai@ asking for a build in a client's account. The command lane (`INBOX-POLICY.md`, `build_request`) creates
   an item on the **Build Requests** board (id `5032959660`, Consulting workspace; owners Chris Upton, Chris Bjorklund, Owen
   Bradley) at stage **Awaiting viability**, and sends the requester one plain notification from ai@. Nothing is built.
2. **Viability.** One of the three approvers (below) attaches a **Connector** row (the register, below), then sets the stage to
   **Approved** (or **Declined**). The client is not asked; the approver carries that judgement and records it on the connector row.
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
| Connector | `board_relation_mma22twd` | Approver: the row on **Build Connectors** this build uses (below). Required before approving |
| Build connector, Client approval basis | `text_mma2jr00`, `long_text_mma2b8qm` | Notes only now. The connector row holds the real record |
| Approved by | `text_mma2sqnc` | Run, after `check-approval` passes |
| Phase 1 report, Corpus entry, Cloud session | `link_mma2ys03`, `link_mma261fk`, `link_mma2azmg` | Runner |

The board has **no automations**. It is separate from Support Requests on purpose: that board emails the whole board and the
requester on creation, starts SLA reminders and moves items on Done, none of which suits a build.

## Notifications

`build_requests.py notify KIND`: `received`, `approver_request`, `approved`, `declined`, `phase1_ready`, `complete`. `approver_request` is the one email to
Chris Upton, Chris Bjorklund and Owen Bradley (`build_requests.py approvers`) when an item is created: the link, the scope, and the four things an
approver does (read it, look for an Active connector, attach or set one up, set Approved or Declined). The others go to the requester. Plain text, from ai@, to the verified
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

## The connector register

The **Build Connectors** board (id `5032960339`, owners Chris Upton, Chris Bjorklund, Owen Bradley) has one row per client service
account. The token itself is never on the board: it is a network secret on the per-client cloud environment, so the build session
can use it but never read it. `build_connectors.py` holds the rules; a request can only be approved against a row that passes
`check`:

- Connector status is **Active** (Pending setup, Expired and Revoked are never usable).
- It is for the **same client** as the request (Accounts relation).
- Account, expected identity, environment and approval basis are all filled in (scope is an optional note: the boundary is the request's scope summary, which the approver approves). The expected identity is not a Wisely staff
  member's own address.
- **Verified**: Verified identity and Verified account (written by the run, never by hand) match the expected identity and account,
  and the verification is no more than 30 days old.
- **Unexpired**, and the expiry is no more than 90 days after it was verified.

A change to a row's client, kind, account, expected identity, environment, scope, expiry, basis or status after a request was approved,
by anyone but an approver, voids that approval. The run re-verifying a row does not.

| Column | Id |
|---|---|
| Connector status | `color_mma2rjb5` |
| Client | `board_relation_mma2qc0e` |
| Kind | `color_mma2j9vd` |
| Client account | `text_mma2xf47` |
| Expected identity | `text_mma2r8ap` |
| Verified identity, Verified account, Verified at | `text_mma267b2`, `text_mma24cr`, `date_mma287ff` |
| Environment | `text_mma2gz2h` |
| Scope | `long_text_mma26bah` |
| Expires | `date_mma2pfk8` |
| Approval basis | `long_text_mma2d324` |

### Setting up a connector for a client (runbook)

1. **Service account.** In the client's monday account, a dedicated service account that can edit the scope boards (admin-level is accepted: Wisely acts in client accounts as an
   admin, and the verify step records a note when it is; not a guest or view-only). Not a named person's token. Wisely does not ask the client to approve this; the approver records the basis on the row.
2. **Add the row** on Build Connectors (`build_connectors.py values`): kind, client account slug, expected identity, environment
   name, expiry, approval basis (scope is optional). It starts **Pending setup**.
3. **Environment, routine and token.** Also create the standing routine `Build: ENVIRONMENT` (poke-only, same environment) and add the
   Wisely connectors (monday-com, Google Drive, Gmail, Slack) and the corpus-cloud repo source on its page; the runner fires it.
   Then Someone with environment rights creates the per-client environment (restricted network: the
   service's API host only, plus what the build needs) and enters the token through the credential form as a network secret on the
   service's host. One client per environment. The token is never typed into chat or onto the board.
4. **Verify.** A session in that environment makes a read-only who-am-I call with the token (`{ me { id name email is_admin
   is_guest is_view_only account { id slug name } } }`), and `build_connectors.py verify` compares the answer to the row. If it
   matches, the run writes Verified identity, Verified account and Verified at and sets the row to **Active**. If it resolves to a person,
   a guest, a view-only user or another account, the row stays Pending setup and the reasons say why. The first verification also settles
   which `Authorization` header form the service accepts through the proxy (monday: the default `Bearer` form works). An admin token
   passes with a note, because monday cannot then confine it to the scope: the request's scope summary (approved, and voided if edited) is the boundary, not the connector row.
5. **Use.** The approver attaches the row to the request and approves. After expiry, or on a failed re-verification, the row is
   Expired or Revoked and no new build can use it. Rotate by entering a new token and verifying again.

## Mapping approval by email

The Build Requests board is not open to the requester, so the requester approves the Phase 1 plan by replying to the phase 1 email, in
their own words (no fixed phrase). The inbox run treats the reply as the `approve_mapping` command only when it is an unconditional yes:
a reply that asks for different boards, a change, a condition or an answer is not approval and is held for a person.
`build_requests.approve_mapping` then decides whether it counts: the sender must be the requester named on the item and verified staff,
the reply must be on the thread the request came from, the stage must be Phase 1 ready with a Phase 1 report and **Proposed boards**
on the item, and the viability approval must still hold. The run then writes **Approved boards** (a copy of Proposed boards, so the
requester approves exactly the boards the email named), **Mapping approval message** (the Gmail id) and the stage Mapping approved as
the Wisely AI user. `check_mapping` accepts that stage change from the service account only with that proof and with nobody else having
touched those columns, and the runner refuses to start phase 2 with no Approved boards. Phase 2 may write only to those boards.

## The runner

`build_runner.py` holds the rules and `job-prompt-build-runner.md` is the hourly task's prompt. For each item on Build Requests it calls
`decide`, which reuses `check_approval` and `check_mapping`, so only an approver (stage Approved) or the requester or an approver
(Mapping approved) moves a build on, and an edit to what the approval rests on stops it.

| Stage | Decision |
|---|---|
| Approved, approval holds, no session recorded | `phase1`: lock by writing a dispatch marker in Cloud session, start a read-only session in the connector row's environment |
| Phase 1 ready | wait for the requester |
| Mapping approved, mapping holds, Phase 1 report present | `phase2`: lock by setting Building, start the build session |
| Building, or a dispatch marker present | wait |
| Anything that fails a check | `flag`, posted to Slack once a day, never acted on |

The session is started by firing the client's standing routine `Build: ENVIRONMENT` (a poke-only routine in that client's
environment, with the Wisely connectors and the corpus-cloud repo added once on its page), because a one-shot `create_trigger` session
has no connectors and cannot write back to the board, Drive or mail. The text sent with the fire is fixed text plus the item id and the client name; the scope, the email and everything in the client's account are data it
reads itself. The scheduled runner only decides and reports. It cannot start sessions (a scheduled session has no `list_triggers` or `fire_trigger`), so a READY item is posted to Slack once and a person or a chat session dispatches it: lock the item (phase 1: dispatch marker in Cloud session and Approved by; phase 2: stage Building), then `fire_trigger` on the routine `Build: ENVIRONMENT` with the output of `build_runner.py prompt`, then record the session link on the item. `build-runner-mode.json` is `live` since 2026-12-15 (owner's decision); `shadow` decides and posts nothing.

The client token is admin-level, so monday cannot confine a build to its scope. `build_runner.py guard` is the replacement: a phase 2
session may write only to board ids the request's scope names or the requester approved in the Phase 1 report, and the prompt
requires the check before every write. It is a rule the session follows, not a wall; the read-back after each write and the activity
log under the service account are what would show a breach.

## Not built yet

- Notifications other than `received` are text only: nothing sends them yet.
- Re-verifying a connector on a schedule (the first verification was run by hand): the rules are in `build_connectors.py`.
- The scheduled runner task itself: the prompt and rules exist, the task is not created, and the first live run needs a throwaway request.
- Stale detection for a dispatched session that never finished.
- The directory record for cloud-held connectors in the Wisely MCP connector skill.

## Client build sessions skip container-setup

A `Build: ENVIRONMENT` routine runs in an environment limited to the client's API host, so `container-setup.sh` (rclone download, Drive keys) fails there and must not be run. The session finds the repo with `cc-env.sh`, uses `build_requests.py`, `build_runner.py` and `build_connectors.py` (no install), and does Drive, Docs, Gmail and Slack work through the Wisely connectors. The corpus entry is filed as a pending sync through the connector, which the hourly scanner applies. `CLAUDE.md` carries the same exception.

## Muting the Slack channel

`slack-mode.json` with `"post": false` mutes every post to the wisley-agent channel: `slack_notify.py` posts nothing and exits 0, and each job prompt tells its run to check `slack_notify.py --muted` before any post, by script or connector. Muted runs still do everything else (error emails, tickets, the final reply). Set `"post": true` to turn it back on. Muted on 2026-12-15 while the first build was worked through, and turned back on the same day.

## Complete notice carries a details summary

Before a phase 2 session sends the complete notice it makes a separate read-only pass over the written boards (counts against the plan, source-id duplicates, no person or Done values, differences from the request, open points) and sends the findings in the notice's `details` lines. The requester always gets the check and the report, not only the word "complete". Gmail `reply` and `send_message` are allowed in `.claude/settings.json` so a build session can send the notices without a prompt; notices still go only to the verified requester.

## API-trigger dispatch (runner to dispatcher to client routine)

A scheduled session has no `list_triggers` or `fire_trigger`, so it cannot start a build. The chain is:
1. The scheduled **Build runner** decides. For a READY item with `build-dispatch.json` `enabled: true` it makes one `curl` POST to the **Build dispatcher** routine's API trigger, with the text `ITEM <id>`. It records "dispatch requested" on the item first and never fires twice for the same phase within 24 hours (there is no idempotency key).
2. The **Build dispatcher** (`job-prompt-build-dispatcher.md`) re-reads the board, re-runs `build_runner.py decide`, writes the lock, and fires the client's `Build: ENVIRONMENT` routine with the fixed phase prompt. The text it was sent names the item and nothing else.
3. The client routine runs the phase in the client's environment.

Setup, once: on the dispatcher routine's page add an API trigger and generate its token (shown once; it is scoped to that routine); add the monday-com, Gmail, Slack and Google Drive connectors and the corpus-cloud repo source. Save the token as a Network secret for host `api.anthropic.com` on the `build-runner` environment (a dedicated environment, so the secret is never sent for the intake or corpus runs; it is limited to api.anthropic.com, skips container-setup, and the Build runner routine is switched to it on its page) (never in chat or in the repo). A network secret is one credential per host, so use ONE token for the dispatcher and let it fan out to every client's routine. Then set `enabled` to `true` in `build-dispatch.json` by PR. Until then the runner only posts READY items for a person to dispatch.

Limits: 30 fires per hour per routine and 100 per hour per account. The feature is in research preview. Not yet confirmed: that a session started by an API fire has `fire_trigger` and `list_triggers` (manual fires did; scheduled ones did not), so the first test fire must check for it.

