# corpus-cloud

## Submitting code

Always submit code changes to this repo by opening a pull request and merging it with a **squash merge** (never a merge commit or rebase merge). Do this every time, without asking.

## Startup steps are never skipped

The startup steps in this file are how this repo is designed to run. At the start of every session, before any other work, run `bash container-setup.sh` then `. ./cc-env.sh`, even when the task looks unrelated to the corpus (email, monday, docs, specs). Never skip, defer or substitute them, and never put a failure down to "the environment" without first confirming they were run. If a step fails, say so plainly and stop to fix it before continuing. The one exception is an environment that carries `CORPUS_SETUP=skip` (a plain environment variable): `container-setup.sh` prints "skipped" and exits 0 there, and that is the correct result, not a failure. The marked environments are the per-client build environments (a routine named `Build: ENVIRONMENT`, limited to the client's API host: no rclone, no Drive keys by design, only the repo's Python scripts and the Wisely connectors, as its routine prompt says) and `build-runner`. Corpus work (sweeps, tidy, queue-reconcile) happens only in `ai@wisely`, which has the Drive keys and does not carry the variable; an environment nobody marked stays strict and fails loudly if Drive is not set up. The Build dispatcher routine and the (now disabled) scheduled Build runner run in `ai@wisely`, so they run `container-setup.sh` like any other session.

## Mark mail read once handled

In the ai@ mailbox, mark a message as read (remove the `UNREAD` label) once it has been handled: read, acted on or recorded, or deliberately held. Never mark one read before it has been dealt with, and never mark a held message read, so a person can still see it needs attention. Do not delete, archive or move mail as part of this.

## Fixing corpus problems from a chat session

- **Start with `bash container-setup.sh`, then `. ./cc-env.sh`.** It installs rclone and proves the Clients and Operations drives are readable. The Drive connector can read everything but cannot move or trash files other people made, so cleanup of existing files goes through the service account: `python3 corpus_run.py tidy-plan` (the whole backlog as one dry-run plan, writes nothing), then `python3 corpus_run.py tidy CLIENT --apply` after one approval. Do not report a tidy as blocked by the connector without trying this first. `POLICY.md` has the rules (move never delete, identify by Drive id, read back after).
- **Never start an org run from a per-client job.** `corpus_run.py begin`, `discover`, `plan` and `finish` belong to the scheduled hourly and nightly runs; a stray `begin` leaves an in-progress run record, so `begin` now refuses (exit 3) unless `CORPUS_SCHEDULED_RUN=1` is set on its line (the two job prompts do this) or `--i-am-the-scheduled-run` is passed: never set either from a chat session. For one client use `tidy`, `queue-reconcile` and the skill's scripts.
- **Queue rows name clients by whatever the run called them** (`Mushroom CH`, `EchoTech`); `tidy-plan` and `queue-reconcile` map them to the real Drive folder through the registry. Many rows are stale: run `corpus_run.py queue-reconcile --dry-run` before treating a row as work.
- **Run the tests before a PR:** `python3 -m unittest test_corpus_conflicts test_corpus_run test_corpus_tidy test_manifest_fill test_drive_api test_slack_notify test_apply_skill_patches test_support_intake test_support_registry test_support_tickets test_support_commands test_stage_mail test_build_requests test_build_connectors test_build_runner` and `bash test_corpus_stage.sh`.
- **A pending delta that fails "Version must go" may already be applied by hand.** The skill patch in `apply_skill_patches.py` closes it (reports `already_applied`, clears its `pending-failures.json` entry) once `bash container-setup.sh` has applied it; if it still fails, the changelog entry or a manifest row is genuinely missing: investigate, do not force.
