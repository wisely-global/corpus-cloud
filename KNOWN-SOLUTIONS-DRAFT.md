# Known solutions: draft for review

Status: **draft, nothing approved, nothing in use.** First written 2026-12-10 for the support intake run
(`SUPPORT-INTAKE-SPEC.md`, "Known-solutions library"). A person approves each entry before the run may draft a
client reply from it, and a person sends the reply from help@. Once approved, the entries move to the Drive library
the spec describes; this file is the review copy, and a review page was published for the user.

How these were found: the past tickets on the Support Requests board were grouped by topic, then each topic was
checked against monday's help documentation (through monday's own knowledge tool) and, for Make, against Wisely
Shared Resources. A web search added three more topics (email sync, formula and mirror columns, owners and imports)
and some Make triage notes. **The monday help pages themselves refused the page reader (403), so nothing here was
read from a page directly.** The board records no resolutions, so no answer comes from a past ticket's fix.

The reply text was written for a client reader and put through the Wisely humaniser (email profile, lint run).
Entries are generic: no client names, board ids or people. Where an answer depends on the client's own setup, the
reply asks for the detail rather than guessing. Fields follow the spec; "Approved by" and the date stay blank until
a named approver fills them in.

Reviewer: Chris Upton (named 2026-12-10). He approved all nine entries on 2026-12-10, as written. Review again by 2027-03-10.

---

## KS-01 Completed items still show as overdue in My Work

- **Issue pattern:** A person says finished items still appear as overdue in My Work, or items belonging to someone else show on their list. Two past tickets (Aug and Sep 2025).
- **Applies to:** Any client using monday.com My Work.
- **Category:** how-to (not sensitive)
- **Match confidence:** High when the message names My Work and overdue, completed or done.
- **Basis:** monday help documentation, as returned by monday's own knowledge tool, 2026-12-10 (the help pages themselves refused the page reader, 403, so they were not opened directly).
- **Sources:** [My Work](https://support.monday.com/hc/en-us/articles/360019300579-My-Work); [Deadline Mode](https://support.monday.com/hc/en-us/articles/360002646059-Deadline-Mode); [Troubleshoot: My Work](https://support.monday.com/hc/en-us/articles/4413988748818-Troubleshoot-My-Work)
- **Reply (proposed):**

  > Hi {first name},
  >
  > My Work decides what counts as finished from the Status column on each board. If the label your team uses for "done" isn't one of the labels set as completed, the item stays on the list and can show as overdue.
  >
  > To check: open the board, click the three dots on the Status column, choose Settings, then Customize Status column, and mark the label that means finished as Done. Then in My Work, open Customize and make sure "Hide done items" is on. If the date column has a time on it, monday also counts an item as overdue from that time, not from the start of the day.
  >
  > Items nobody has updated for over four months drop off My Work altogether, so an old item can disappear and come back when someone edits it.
  >
  > If it still looks wrong after that, send us the name of one board and one item and we'll look at it with you.
  >
  > Kind regards,
  > Wisely Support

- **Approved by, date:** Chris Upton, 2026-12-10
- **Review date:** 2027-03-10

## KS-02 An automation keeps switching itself off

- **Issue pattern:** An automation works once and then shows as off, or a person finds automations off after a gap. One past ticket (Aug 2026).
- **Applies to:** Any client with native monday automations.
- **Category:** bug (not sensitive)
- **Match confidence:** High for automation plus switches off, turns off, disabled or deactivated. A fault inside a Make scenario is KS-05.
- **Basis:** monday help documentation, as returned by monday's own knowledge tool, 2026-12-10 (the help pages themselves refused the page reader, 403, so they were not opened directly).
- **Sources:** [Why is my automation deactivated?](https://support.monday.com/hc/en-us/articles/360010415679-Why-is-my-automation-deactivated)
- **Reply (proposed):**

  > Hi {first name},
  >
  > monday turns an automation off on its own in two situations. One is when something triggers it a very large number of times in a minute, for example an API call, a webhook, another automation feeding it, or a bulk action. The other is when the account that owns it was deactivated for two weeks or more and then reactivated.
  >
  > The board's Automation Center shows a red message under the automation saying which one it was. Switching the automation back on from that page works, but if the cause is still there it will switch off again, so it's worth finding what keeps triggering it.
  >
  > Can you tell us which automation it is and what it does, and roughly when it last went off? We'll check what is firing it.
  >
  > Kind regards,
  > Wisely Support

- **Approved by, date:** Chris Upton, 2026-12-10
- **Review date:** 2027-03-10

## KS-03 Automations and integrations when a user or vendor account is switched off

- **Issue pattern:** A client plans to remove or disable a user (often a former vendor, or the employee who built the automations) and asks whether anything will break, or asks to move ownership to an admin account. Two past tickets (Aug and Dec 2024).
- **Applies to:** Any client on monday.com. The Make point applies where the client also uses Make.
- **Category:** access (not sensitive)
- **Match confidence:** High for deactivate, disable, remove or offboard with user, account, automation or integration.
- **Basis:** monday help documentation, as returned by monday's own knowledge tool, 2026-12-10 (the help pages themselves refused the page reader, 403, so they were not opened directly). The Make point is what a Wisely consultant told a client in a past ticket (Dec 2024).
- **Sources:** [Transferring automation and integration ownership](https://support.monday.com/hc/en-us/articles/25116337794322-Transferring-automation-and-integration-ownership); [Managing your board Automations](https://support.monday.com/hc/en-us/articles/15485449493394-Managing-your-board-Automations)
- **Reply (proposed):**

  > Hi {first name},
  >
  > Please don't deactivate that user yet. Automations and integrations belong to the person who created them, and when that person is deactivated they stop, unless ownership has been moved first. The move has to happen before the deactivation, not after.
  >
  > An account admin can transfer all of a user's automations to another owner in one step, and can also set a default owner so that anything owned by a deactivated user moves over automatically. Integrations that are transferred come across disconnected, so the new owner has to reconnect each one.
  >
  > If you also use Make, we need to check who owns the connections it uses. monday can't move ownership of webhooks between users, so a Make scenario can stop if the account that created its webhook is switched off.
  >
  > If you tell us which user you're planning to remove and which account should own things afterwards, we'll list what that user owns and agree the order of the changes with you.
  >
  > Kind regards,
  > Wisely Support

- **Note for the approver:** Check first: the Make point. It comes from a Wisely consultant's reply, not from documentation.
- **Note for the approver:** If the client says an account was compromised, this is a security incident and the entry does not apply.
- **Approved by, date:** Chris Upton, 2026-12-10
- **Review date:** 2027-03-10

## KS-04 A board or dashboard is slow with thousands of items

- **Issue pattern:** A client says a large board or dashboard is very slow or unusable. One past ticket (Feb 2025, about 5,000 items).
- **Applies to:** Any client on monday.com.
- **Category:** how-to (not sensitive)
- **Match confidence:** High only for slow plus board or dashboard plus a large item count. Otherwise route to the owner with this entry attached.
- **Basis:** monday help documentation, as returned by monday's own knowledge tool, 2026-12-10 (the help pages themselves refused the page reader, 403, so they were not opened directly).
- **Sources:** [Item and subitem limits per board](https://support.monday.com/hc/en-us/articles/4404058746642-Item-and-subitem-limits-per-board); [The Dashboards](https://support.monday.com/hc/en-us/articles/360002187819-The-Dashboards); [monday vibe: FAQs and Troubleshooting](https://support.monday.com/hc/en-us/articles/32833743243282-monday-vibe-FAQs-and-Troubleshooting)
- **Reply (proposed):**

  > Hi {first name},
  >
  > A board gets slower as it holds more items, subitems and linked items, and a dashboard gets slower with the total across every board it reads from. monday caps a board at 10,000 items, or 100,000 on Enterprise, and a dashboard at 20,000 items, subitems and linked items across its connected boards, with a limit of 30 widgets.
  >
  > The usual fixes are to split old or finished work onto a separate board, disconnect boards the dashboard doesn't need, and cut the number of widgets. If the slow screen is a custom app, it helps to load only recent items and skip finished ones.
  >
  > Which board or dashboard is it, and roughly how many items does it hold? We'll check what it's pulling in.
  >
  > Kind regards,
  > Wisely Support

- **Note for the approver:** The 10,000 and 100,000 board limits are plan limits monday states in its documentation; check them against the client's plan before sending.
- **Approved by, date:** Chris Upton, 2026-12-10
- **Review date:** 2027-03-10

## KS-05 Make.com warnings, errors and stopped scenarios (details request only)

- **Issue pattern:** A client forwards Make.com notifications or screenshots of warnings, errors, a stopped scenario or blocked data and asks whether anything needs doing. About ten past tickets (Oct 2024 to Feb 2026), the most common topic on the board.
- **Applies to:** Clients with Make scenarios built or run by Wisely.
- **Category:** bug (not sensitive)
- **Match confidence:** High for a forwarded Make notification or screenshot. The reply asks for details and makes no claim about the cause.
- **Basis:** Wisely Shared Resources, tool-make.md (internal; it says a scenario can look healthy and not run, and that run history outranks an export). The cause list below is from a web search of Make and monday community threads and is unverified: those pages were not opened.
- **Sources:** [Make: fix general errors](https://help.make.com/fix-general-errors); [Make community: scenario silently stopped running](https://community.make.com/t/detecting-a-scenario-that-silently-stopped-running/114484)
- **Reply (proposed):**

  > Hi {first name},
  >
  > Thanks for forwarding the Make alert. So we can look at it quickly, could you send us the name of the scenario, the time the alert arrived, and the full text or a screenshot of the error or warning? If more than one alert came in, send each one.
  >
  > We'll check what the scenario did around that time and come back to you.
  >
  > Kind regards,
  > Wisely Support

- **Note for the approver:** Not a fix: the reply never says whether action is needed. The board records no fix for any past Make ticket.
- **Note for the approver:** For the owner, likely causes to check (internal, unverified, from community threads): a deleted or renamed monday column still referenced in a module; a webhook that is not attached to an active scenario; a scenario that failed to initialise; monday or Make service incidents; a scenario switched to on-demand so it never polls (Wisely Shared Resources).
- **Note for the approver:** What to collect (from a Make community moderator's checklist, unverified): the full scenario, the error message, the module fields and filters, each module's output, and an exported blueprint.
- **Approved by, date:** Chris Upton, 2026-12-10
- **Review date:** 2027-03-10

## KS-06 Email or calendar sync from Outlook or Gmail stops

- **Issue pattern:** Emails or calendar events from Outlook or Gmail no longer appear in monday, or an integration shows as deactivated. One past ticket (Sep 2024: emails stopped logging after a move to CRM).
- **Applies to:** Clients using monday Emails and Activities, or the Gmail and Outlook integrations.
- **Category:** bug (not sensitive)
- **Match confidence:** Medium. Needs the client to say which mailbox and whether it ever worked.
- **Basis:** monday help documentation, as returned by monday's own knowledge tool, 2026-12-10 (the help pages themselves refused the page reader, 403, so they were not opened directly).
- **Sources:** [Why is my integration deactivated?](https://support.monday.com/hc/en-us/articles/360020742000-Why-is-my-integration-deactivated); [Gmail integration troubleshooting](https://support.monday.com/hc/en-us/articles/360013327160-Gmail-integration-troubleshooting); [Outlook Calendar Integration](https://support.monday.com/hc/en-us/articles/4404712396562-Outlook-Calendar-Integration)
- **Reply (proposed):**

  > Hi {first name},
  >
  > When email stops syncing, the cause is usually the connection between monday and the mailbox, not the board. The most common one is a mailbox linked to more than one monday user, which switches the integration off. The fix is to remove monday's access in the mailbox's own security settings (in Google, under your connections to third-party apps and services; in Microsoft, under apps and services you've given access to), refresh monday, and connect again.
  >
  > For Gmail, also check for auto-forwarding or filters that move incoming mail into folders, and turn them off to test.
  >
  > Outlook calendar sync needs a Microsoft 365 Business Premium licence and an online Exchange mailbox. Personal and on-premise mailboxes don't sync.
  >
  > Which mailbox is it, Gmail or Outlook, and did it ever sync? If you tell us that and which monday user connected it, we'll check which of these applies.
  >
  > Kind regards,
  > Wisely Support

- **Note for the approver:** The past ticket also asked whether CRM tracks email differently from Work Management. This entry does not answer that and the documentation read does not either.
- **Note for the approver:** A web search also reported that Outlook emails moved by hand can create several items; that came from a search summary only and is not in the entry.
- **Approved by, date:** Chris Upton, 2026-12-10
- **Review date:** 2027-03-10

## KS-07 A formula or mirror column is blank, NaN or wrong

- **Issue pattern:** A formula column shows NaN or stays blank, a mirror total looks wrong, or a dashboard total does not match the board. Related past tickets: roll-up and rate-mapping faults on client templates (Mar to May 2025). Those were client builds, not this generic cause.
- **Applies to:** Any client using formula, mirror or connect-boards columns.
- **Category:** how-to (not sensitive)
- **Match confidence:** Medium. Most formula faults on past tickets were in one client's own build, so the reply asks for one board and item.
- **Basis:** monday help documentation, as returned by monday's own knowledge tool, 2026-12-10 (the help pages themselves refused the page reader, 403, so they were not opened directly).
- **Sources:** [The Formula Column](https://support.monday.com/hc/en-us/articles/360001235445-The-Formula-Column); [Formula Use Cases](https://support.monday.com/hc/en-us/articles/360015316019-Formula-Use-Cases); [The Mirror Column](https://support.monday.com/hc/en-us/articles/360001733859-The-Mirror-Column)
- **Reply (proposed):**

  > Hi {first name},
  >
  > A formula column that shows NaN or stays blank is nearly always reading a cell that is empty, or holds text where it expects a number. Check the columns it refers to first. Formulas work with Number, Text, Date, Status, People and Time Tracking columns; Auto number, Tags and Files aren't supported.
  >
  > A formula works across one item, not down a column. To total a mirrored numbers column, use SUM({Mirror}) in a formula column, and only when the column being mirrored is a Numbers column.
  >
  > Not every dashboard widget includes formula results, so a total can look wrong on a dashboard while the board is right.
  >
  > If this used to work, or it sits inside a template or roll-up, send us the name of one board and one item and we'll look at it with you.
  >
  > Kind regards,
  > Wisely Support

- **Note for the approver:** A web search also reported limits on mirror depth and on formulas that use mirror values inside workflows; that came from a search summary only and is not in the entry.
- **Approved by, date:** Chris Upton, 2026-12-10
- **Review date:** 2027-03-10

## KS-08 Adding board or dashboard owners

- **Issue pattern:** A client user cannot change a board or dashboard because Wisely, a former vendor or a departed user owns it, and asks to be made an owner. One past ticket (Jun 2025: two client users asked to own boards and dashboards owned by Wisely).
- **Applies to:** Any client on monday.com.
- **Category:** access (not sensitive)
- **Match confidence:** Medium. This is an access change, so the reply explains and asks; the owner decides the change.
- **Basis:** monday help documentation, as returned by monday's own knowledge tool, 2026-12-10 (the help pages themselves refused the page reader, 403, so they were not opened directly).
- **Sources:** [Board owners on monday.com](https://support.monday.com/hc/en-us/articles/115005320545-Board-owners-on-monday-com); [Dashboard permissions](https://support.monday.com/hc/en-us/articles/360015914079-Dashboard-permissions)
- **Reply (proposed):**

  > Hi {first name},
  >
  > Only a board's original owner and your account admins can add other owners. On a board, click Invite in the top right and click the grey crown next to the person's name until it turns blue. A dashboard works the same way: in its subscriber list, click the grey crown next to a name.
  >
  > If Wisely owns the board and you don't have an account admin who can do this, tell us which boards and dashboards and which people should be owners, and who at your company approves it. We'll make the changes or tell you who has to.
  >
  > Kind regards,
  > Wisely Support

- **Note for the approver:** Granting ownership changes who controls a board. The owner should confirm the requester has authority before acting; the reply does not grant anything.
- **Approved by, date:** Chris Upton, 2026-12-10
- **Review date:** 2027-03-10

## KS-09 Importing accounts or contacts from Excel or CSV

- **Issue pattern:** A client asks how to bring a spreadsheet of accounts, contacts or items into a board. One past ticket (Sep 2024: guidance on importing accounts and contacts, raised by staff for a client).
- **Applies to:** Any client on monday.com or monday CRM.
- **Category:** how-to (not sensitive)
- **Match confidence:** High for import plus Excel, CSV, accounts, contacts or items.
- **Basis:** monday help documentation, as returned by monday's own knowledge tool, 2026-12-10 (the help pages themselves refused the page reader, 403, so they were not opened directly).
- **Sources:** [Import files from Excel](https://support.monday.com/hc/en-us/articles/360000219209-Import-files-from-Excel); [Import from Excel to monday CRM](https://support.monday.com/hc/en-us/articles/14244473062290-Import-from-Excel-to-monday-CRM)
- **Reply (proposed):**

  > Hi {first name},
  >
  > Open the board you want the data to land on first. Then click the arrow next to the New item button (it may be called New contact or New project on your board) and choose Import items, or Import contacts on a CRM board.
  >
  > Drag in your CSV or Excel file or click Browse. You'll see a preview, though it's too short to scroll through every row. For each column in your file, pick the board column it should go to, or choose "Don't import column" for anything you don't want. Check the mapping carefully before you finish, because it decides where every field ends up.
  >
  > If you tell us which board you're importing to, we can go through the column mapping with you.
  >
  > Kind regards,
  > Wisely Support

- **Note for the approver:** The monday notes do not say what happens to a wrong import or how to undo one, so the reply says nothing about it.
- **Approved by, date:** Chris Upton, 2026-12-10
- **Review date:** 2027-03-10

---

## Not written, and why

- **Float timesheet integration, costing-model rate mapping, product mapping:** each is a fault in one client's own
  build. Nothing generic can be sent safely.
- **Licence counts, forms and order-form requests:** no documentation was checked. Candidates for a second pass.
- **Anything billing, scope or complaint:** sensitive categories never get a known-solution draft (spec).
