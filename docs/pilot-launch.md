# RowTrellis pilot launch playbook

RowTrellis 0.10.1 is a self-hosted pilot release candidate, not a claim of
enterprise certification, commercial traction or public availability. Product
positioning: help teams that receive recurring spreadsheet feeds catch invalid
data and unexpected changes before those files become an approved baseline.

## First customer profile

Start with one small distributor, inventory operator, marketplace catalog team,
or operations team that receives tabular feeds from suppliers. Qualify the
workflow rather than industry size:

- Receives periodic CSV/XLSX files in a predictable format.
- Has a stable item or record identifier and an accountable data owner.
- Manually checks changes, missing records, duplicates or invalid values.
- Can start from synthetic or sanitized examples and identify a reviewer.
- Can host RowTrellis privately or agree to an isolated managed pilot after
  security and deployment requirements have been evaluated.

Do not start with regulated personal/health/payment data or a business requiring
guaranteed uptime, enterprise SSO, multiple regions, or a formal compliance
certification. Do not claim support for integrations or automation that are not
implemented.

The public informational route `/product` on the installed service explains
the workflow with clearly labeled synthetic data and links to sign-in. Share a
real HTTPS URL only after completing the release gates. It collects no leads,
uses no tracking integration, and grants no access.

## Customer discovery and demo

Ask what a previous import error cost (time, not necessarily money), which
columns/keys identify records, who approves, whether feeds are full or delta,
how often they arrive, current validation rules and the desired exception
workflow. Request a synthetic/sanitized representative sample first. Do not
collect production credentials via a form or public chat.

Show a synthetic inventory full feed, stage and validate, compare against the
accepted history, and explicitly accept or reject. Show job progress, audit and
accepted snapshot. Then upload a delta or deliberately blocked source and
explain the outcome. Demo only capabilities that are working in the installed
version; do not imply automatic approval, bank/ERP integration or guaranteed
error prevention.

## Go/no-go checklist (owner completes before first real pilot)

- [ ] Actual production Docker smoke and browser enrollment/approval smoke pass.
- [ ] Review locked dependencies, base images, advisory findings and apply
      relevant patches. Confirm image provenance and pin release image digests.
- [ ] Host patched, correct DNS and trusted CA certificate, firewall restricts
      DB/monitoring/administration, only intended HTTPS endpoint reachable.
- [ ] Private secrets, no default credentials; workspace and role isolation
      checked from distinct test accounts with actual deployment.
- [ ] Backup stored securely, encrypted/authenticated offsite, restore drilled
      on a separate project; documented recovery time and recovery point.
- [ ] Prometheus scrape and alert rules evaluated; external delivery configured,
      tested and acknowledged by operator. Monitor storage and DB capacity.
- [ ] Independent security review, appropriate load testing and mitigation for
      customer's sensitivity and usage. Do not assert certification.
- [ ] Customer and operator agree data ownership, permitted data, deletion/
      retention process, support channels and availability expectations. Product
      does not automate retention/deletion or regulatory compliance.
- [ ] Customer validates their contract using synthetic/sanitized examples;
      named contributor and reviewer rehearse approval and rejection.
- [ ] A rollback/maintenance plan and written operating scope agreed, with
      real customer consent before moving or importing their files.

A no-go item stays unresolved until evidence is recorded. Do not expose a
development stack, use a self-signed public certificate, or treat passing tests
as a security guarantee.

## Pilot milestones (proposed, agree with customer)

| Milestone | Acceptance evidence |
| --- | --- |
| Access | Initial admin activates; only expected workspace shown. |
| Data contract | Data owner approves field mapping and business rules. |
| Baseline | Full sample validated, compared and explicitly accepted by reviewer. |
| Recurring feed | Second full/delta sample produces expected differences. |
| Bad data | Deliberate known violation is blocked and accepted head is unchanged. |
| Review | Reviewer confirms audit and snapshot record count, knows rejection path. |
| Recovery | Operator demonstrates backup/restore in isolated synthetic environment. |
| Feedback | Customer confirms whether the process saves manual review time and lists remaining gaps. |

Record these alongside real observed manual time, time using RowTrellis, number
of genuine findings, and change agreement with the customer's expected
results. These are measurements to collect, not benchmark or revenue claims.
Agree on a pilot period, for example two weeks, and limit scope to one or a few
feeds. Do not make commitments to feature dates or SLA without review.

## Private handoff and support

Use the [customer quickstart](customer-onboarding.md). The operator creates
the workspace and first invitation only after the customer confirms the pilot
and a secure contact channel. The customer sets the password and invites
teammates. Start with one feed and expand only after evidence demonstrates value.
Use the [production runbook](production.md). Establish an agreed contact and
incident escalation process; no external alert delivery or support ticket
service is configured by default. Track incidents using sanitized request or job
IDs, time, impact, recovery status and a verified corrective action. If there
is a suspected access incident, restrict access, preserve relevant evidence,
revoke affected accounts/sessions and invitations, and follow the agreed
response process; do not share secrets publicly.

## Commercial experiment

This release deliberately does not implement billing, payment handling,
subscriptions, quotas sold by plan, a public sign-up funnel, marketing claims
or automated onboarding emails. Ask pilot users if a paid evaluation of the
one-feed workflow would be valuable, agree the scope and price in writing, and
invoice manually only after a genuine agreement and appropriate local business
requirements are handled. Avoid promising revenue or accepting payments before
the pilot can be supported. Real public launch, customer acquisition and
commercial contracts need the operator's own review and authorization.

A short factual introduction for a potential pilot:

> RowTrellis is a self-hosted tool for validating recurring supplier CSV and XLSX
> files before storing a reviewed version. It checks mapped fields and business
> rules, compares each feed with previous accepted data, and gives reviewers an
> explicit approval history. I am looking for one team that currently checks
> inventory or catalog spreadsheets manually to test a small synthetic pilot.

## Release and upgrade

Document the version, patch checks and migration before deploying. Phase 10
adds schema revision 0008, with one invitation table and no destructive
backfill. Preserve a verified Phase 9 backup before upgrading any real
installation. Restore old-version backups with that version's code into fresh
isolated volumes, then migrate the recovered database. A Phase 10 restore
revokes pending codes and sessions to prevent resurrecting old credentials.
The downgrade refuses to lose invitation history — use a tested restore rather
than deleting that table.

Complete the synthetic launch verification:

```sh
./scripts/verify.sh
./scripts/smoke-production.sh
.dashboard-qa/bin/python scripts/demo-dashboard.py
.dashboard-qa/bin/python scripts/demo-onboarding.py
```

Review test results, runbook readiness, and actual pilot acceptance before
widening access. The browser smoke creates synthetic workspaces in the selected
local deployment; use a disposable environment, not customer production.
