# Known solutions: first draft for review

Status: **draft, nothing approved, nothing in use.** Written 2026-12-10 for the support intake run
(`SUPPORT-INTAKE-SPEC.md`, "Known-solutions library"). A person approves each entry before the run may draft a
client reply from it, and a person sends the reply from help@. Once approved, the entries move to the Drive library
the spec describes; this file is the review copy.

How these were found: the past tickets on the Support Requests board were grouped by topic, and each topic was
checked against monday's own help documentation (read 2026-12-10 through the monday knowledge tool) and, for Make,
against Wisely Shared Resources. The board records no resolutions, so none of these answers comes from a past
ticket's fix. Four answers rest on monday's documentation; one rests on what Wisely told a client in a ticket; one
topic (Make notifications) has no client-safe answer and is route-only.

The reply text in each entry was written for a client reader and then put through the Wisely humaniser (email
profile, lint clean). Entries are generic: no client names, board ids or people. Where an answer depends on the
client's own setup, the reply asks for the detail rather than guessing.

Fields follow the spec: Id, Issue pattern, Applies to, Approved answer, Category, Approved by and date, Review date.
"Approved answer" is a proposal until the approver fills in the last two fields.

---

## KS-01 Completed items still show as overdue in My Work

- **Issue pattern:** a person says finished items still appear as overdue in My Work, or items belonging to someone
  else appear on their list. Seen on two past tickets (Aug and Sep 2025).
- **Applies to:** any client using monday.com My Work.
- **Category:** how-to (not sensitive).
- **Match:** high confidence only when the message names My Work and "overdue", "completed" or "done".
- **Source:** monday help, "My Work", "Deadline Mode" and "Troubleshoot: My Work", read 2026-12-10.
- **Approved answer (proposed):**

  > Hi {first name},
  >
  > My Work decides what counts as finished from the Status column on each board. If the label your team uses for
  > "done" isn't one of the labels set as completed, the item stays on the list and can show as overdue.
  >
  > To check: open the board, click the three dots on the Status column, choose Settings, then Customize Status
  > column, and mark the label that means finished as Done. Then in My Work, open Customize and make sure "Hide done
  > items" is on. If the date column has a time on it, monday also counts an item as overdue from that time, not
  > from the start of the day.
  >
  > Items nobody has updated for over four months drop off My Work altogether, so an old item can disappear and
  > come back when someone edits it.
  >
  > If it still looks wrong after that, send us the name of one board and one item and we'll look at it with you.
  >
  > Kind regards,
  > Wisely Support

- **Approved by, date:** (blank)
- **Review date:** 2027-03-10

## KS-02 An automation keeps switching itself off

- **Issue pattern:** an automation works once, then shows as off; or a person finds automations off after a gap.
  Seen once on a past ticket (Aug 2026).
- **Applies to:** any client with native monday automations.
- **Category:** bug (not sensitive).
- **Match:** high confidence only for "automation" plus "switches off", "turns off", "disabled" or "deactivated".
  A fault inside a Make scenario is a different topic (KS-05).
- **Source:** monday help, "Why is my automation deactivated?", read 2026-12-10.
- **Approved answer (proposed):**

  > Hi {first name},
  >
  > monday turns an automation off on its own in two situations. One is when something triggers it a very large
  > number of times in a minute, for example an API call, a webhook, another automation feeding it, or a bulk
  > action. The other is when the account that owns it was deactivated for two weeks or more and then reactivated.
  >
  > The board's Automation Center shows a red message under the automation saying which one it was. Switching the
  > automation back on from that page works, but if the cause is still there it will switch off again, so it's
  > worth finding what keeps triggering it.
  >
  > Can you tell us which automation it is and what it does, and roughly when it last went off? We'll check what is
  > firing it.
  >
  > Kind regards,
  > Wisely Support

- **Approved by, date:** (blank)
- **Review date:** 2027-03-10

## KS-03 Automations and integrations when a user or vendor account is switched off

- **Issue pattern:** a client plans to remove or disable a user (often a former vendor or an employee who built the
  automations) and asks whether anything will break, or asks to move ownership to an admin account. Seen on two past
  tickets (Dec 2024, Aug 2024).
- **Applies to:** any client on monday.com. Where the client also uses Make, the Make point below applies.
- **Category:** access (not sensitive). If the client says an account was compromised, it is a security incident and
  this entry does not apply.
- **Match:** high confidence for "deactivate", "disable", "remove" or "offboard" with "user", "account",
  "automation" or "integration".
- **Source:** monday help, "Transferring automation and integration ownership" and "Managing your board
  Automations", read 2026-12-10; the Make point is what a Wisely consultant told a client in a past ticket (Dec
  2024) and is the one part that needs the approver's check.
- **Approved answer (proposed):**

  > Hi {first name},
  >
  > Please don't deactivate that user yet. Automations and integrations belong to the person who created them, and
  > when that person is deactivated they stop, unless ownership has been moved first. The move has to happen
  > before the deactivation, not after.
  >
  > An account admin can transfer all of a user's automations to another owner in one step, and can also set a
  > default owner so that anything owned by a deactivated user moves over automatically. Integrations that are
  > transferred come across disconnected, so the new owner has to reconnect each one.
  >
  > If you also use Make, we need to check who owns the connections it uses. monday can't move ownership of
  > webhooks between users, so a Make scenario can stop if the account that created its webhook is switched off.
  >
  > If you tell us which user you're planning to remove and which account should own things afterwards, we'll list
  > what that user owns and agree the order of the changes with you.
  >
  > Kind regards,
  > Wisely Support

- **Approved by, date:** (blank)
- **Review date:** 2027-03-10

## KS-04 A board or dashboard is slow with thousands of items

- **Issue pattern:** a client says a large board or dashboard is very slow or unusable. Seen once on a past ticket
  (Feb 2025, about 5,000 items).
- **Applies to:** any client on monday.com. Custom apps built in monday vibe have their own tips, listed last.
- **Category:** how-to (not sensitive).
- **Match:** high confidence only when the message says "slow" with "board" or "dashboard" and gives or implies
  a large item count. Otherwise route to the owner with this entry attached.
- **Source:** monday help, "Item and subitem limits per board", "The Dashboards" and "monday vibe: FAQs and
  Troubleshooting", read 2026-12-10.
- **Approved answer (proposed):**

  > Hi {first name},
  >
  > A board gets slower as it holds more items, subitems and linked items, and a dashboard gets slower with the
  > total across every board it reads from. monday caps a board at 10,000 items, or 100,000 on Enterprise, and a
  > dashboard at 20,000 items, subitems and linked items across its connected boards, with a limit of 30 widgets.
  >
  > The usual fixes are to split old or finished work onto a separate board, disconnect boards the dashboard
  > doesn't need, and cut the number of widgets. If the slow screen is a custom app, it helps to load only recent
  > items and skip finished ones.
  >
  > Which board or dashboard is it, and roughly how many items does it hold? We'll check what it's pulling in.
  >
  > Kind regards,
  > Wisely Support

- **Approved by, date:** (blank)
- **Review date:** 2027-03-10

## KS-05 Make.com warnings, errors and stopped scenarios (route only)

- **Issue pattern:** a client forwards Make.com notifications or screenshots of warnings, errors, a stopped
  scenario or blocked data, and asks whether anything needs doing. This is the most common topic on the board:
  about ten tickets between Oct 2024 and Feb 2026.
- **Applies to:** clients with Make scenarios built or run by Wisely.
- **Category:** bug (not sensitive), but **no answer is drafted**.
- **Why route only:** a Make notification can mean many things, and the board records no fix for any of them. The
  Shared Resources note on Make is written for Wisely staff and says a scenario can look healthy and not run, so a
  client-ready "it's fine" would be a guess. The run routes these to the owner with the closest earlier ticket
  attached.
- **What the run may send:** only the standard acknowledgement. It must not say whether action is needed.
- **Open for the approver:** a short, true reply to put here, such as what the client should send with a Make alert
  (the scenario name, the time, a screenshot) so the first look is faster, once a person confirms that is useful.
- **Approved by, date:** (blank)
- **Review date:** 2027-03-10

---

## Not written, and why

- **Float timesheet integration, costing-model rate mapping, product mapping:** each is a fault in one client's
  own build. Nothing generic can be sent safely.
- **Email and activity sync after moving to CRM, licence counts:** monday documentation was not checked for these.
  Candidates for a second pass.
- **Anything billing, scope or complaint:** sensitive categories never get a known-solution draft (spec).
