# RowTrellis customer quickstart

RowTrellis helps a team validate recurring supplier data, review differences before
acceptance, and retain versioned approved data. This guide assumes the operator
has installed the service and completed its production release checks. If you
are exploring the product, use an isolated synthetic demo workspace first.

## 1. Operator: provision a customer

Agree on the customer workspace name, a unique workspace slug, the first
administrator's username and display name, and a private channel to deliver their
activation code. The customer should not send a password or production files in
chat.

For the development deployment:

```sh
docker compose exec -T api dataguard invite-customer \
  --workspace-slug north-pilot --workspace-name "North Pilot" \
  --username north-admin --display-name "Pilot Administrator" --expires-hours 48
```

For production, use the same command via
`docker compose --env-file .env.production -f compose.production.yaml exec -T api`.
The output includes workspace and invitation identifiers, username, expiration
and the *private one-time activation code*. Deliver the code and correct HTTPS
service URL to the verified intended administrator through an approved private
channel. Do not put the code in a URL, ticket, public chat, command-line argument,
or recording. Only its SHA-256 digest is retained, and the code cannot be
retrieved from the invitation list. The operator is responsible for recipient
identity verification; the product does not send email or verify email ownership.

The command is atomic and refuses an existing workspace slug or account username.
If delivery fails or the code expires before the initial administrator accepts,
the trusted operator can replace the initial invitation for that **empty**
workspace:

```sh
docker compose exec -T api dataguard reissue-customer-invite \
  --workspace-id ACTUAL_WORKSPACE_UUID \
  --username north-admin --display-name "Pilot Administrator" --expires-hours 48
```

The previous pending initial code is revoked. A workspace with any members
cannot be re-enrolled through this command; use the existing trusted account
recovery/admin procedure. To revoke an initial invitation without reissuing a credential, run:

```sh
docker compose exec -T api dataguard revoke-customer-invite \
  --workspace-id ACTUAL_WORKSPACE_UUID --invitation-id ACTUAL_INVITATION_UUID
```

An occupied workspace's administrators can revoke pending member invitations
from the dashboard.

## 2. Customer: activate and sign in

1. Open the operator-provided service URL with a trusted HTTPS certificate.
2. Click **Activate invitation**. Paste your private code and choose a unique
   15–128 character password. Confirm the password.
3. After the success message, sign in with the issued username and chosen
   password. No default password or automatic login exists.
4. Use the workspace selector to confirm you are in the intended workspace.

If the code expires, was revoked, has already been accepted, or the requested
username is unavailable, activation fails without creating an account or
granting access. Ask your administrator for help. Never send the code or
password to support. For forgotten passwords, use the existing trusted
installation operator password reset procedure; no email reset is available.
Sessions and codes are not stored in browser local/session storage.

## 3. Administrator: create the first dataset

From Overview, open **Getting started**. Create a supplier and dataset (the exact
supplier name is reused if it already exists inside this workspace). Choose:

- **Custom:** create an empty dataset; publish your own immutable contract from
  its Contracts tab. Define the canonical field types, record primary key, and
  real business rules with the customer's data owner.
- **Inventory starter:** explicitly publish the sample inventory contract during
  creation. This template assumes text SKU, decimal unit price, integer stock
  and a date, plus sample nonnegative/length conditions and a high-stock warning.
  It is not a universal inventory policy; review and change the rules before
  using customer files. The app will not upload synthetic data automatically.

Duplicate dataset slugs for the same supplier are refused, not overwritten.
Supplier creation, dataset creation and optional contract publication commit
together or roll back together. No new customer business data is accepted
until the normal approval workflow succeeds.

## 4. Administrator: invite the team

Open **Members → Invite a new teammate**, fill the new installation-wide
username and display name, choose role and expiry, and click **Create
invitation**. Copy the shown code to the verified recipient privately, then hide
it. The code is returned once and never shown in invitation history. If you
lose the code, revoke that pending invitation and create another.

| Role | Primary responsibility |
| --- | --- |
| Administrator | Manage catalog, contracts, membership and reviews |
| Contributor | Upload files, validate and compare |
| Reviewer | Investigate evidence, approve or reject |
| Viewer | Read permitted workspace information |

For an existing account use the UUID-based membership grant section, rather
than issuing an invitation. The role is fixed at issuance; revoke and recreate
to change a pending invitation. Accepted invitations cannot be revoked to
remove membership: use the Members removal control instead. A removed or
demoted admin cannot leave new-user enrollment privileges behind; disabling
an issuer invalidates outstanding codes. Permission enforcement is on the server,
not just by navigation visibility. Use separate contributor and reviewer
accounts for your pilot even though administrators may also approve.

## 5. Contributor: first full feed

For training, create a distinct demo dataset with the inventory starter. In
Getting started download the synthetic CSV, mapping and contract. From the
dataset's Submissions tab:

1. Select Upload file; choose the CSV/XLSX and **Full replacement** for the
   initial snapshot. Inspect headers and select a sheet for XLSX if needed.
2. Import the downloaded mapping JSON or map columns manually. Check required
   fields, canonical types and primary identifiers (keep zero-padded identifiers
   as text).
3. Select **Upload & stage**. The worker processes the job and retains original
   bytes. Wait for completion.
4. Open the submission; run validation against the intended contract. Investigate
   conversion and business findings. Correct blocked files; do not try to
   bypass validation. Upload a corrected full file if required.
5. Run comparison to create the initial projection. The reviewer should inspect
   projected changes and outcome.

No job creates an accepted snapshot without an authorized explicit decision.

## 6. Reviewer: accept the first baseline

Open the dataset's Review queue and inspect the submission evidence. Approve
only if the file, contract and comparison are correct. If warnings require
acknowledgment, explicitly acknowledge and provide the required note. Reject
blocked data or request a corrected submission instead. The server validates
authorization and baseline freshness before committing the snapshot.

Getting started shows six milestones from server records for the selected
dataset. Before the first accepted snapshot it follows the latest submission
and its validation/comparison; after a modern accepted head exists it uses
that lineage, so later pending files do not erase onboarding completion.
Validation and comparison milestones mean evidence was produced, not that
the evidence passed. A blocked file cannot establish accepted history.

When complete, review Snapshot history to confirm version 1, expected record
count and correct audit attribution. Use subsequent full or delta feeds as
appropriate to test historical detection. The customer decides which data
is trustworthy; RowTrellis provides evidence and enforcement, not an
independent guarantee of data correctness.

## 7. Troubleshooting

| Symptom | Action |
| --- | --- |
| Code unavailable | Confirm recipient and workspace; request a new code. |
| No workspace | Ask the operator/admin to verify membership. |
| No contract | Administrator publishes the correct schema. |
| File blocked | Review validation findings; submit corrected source. |
| Comparison/approval conflict | Refresh evidence against current accepted head. |
| Jobs remain queued | Operator checks worker/scheduler health and Prometheus alerts. |
| Missing original | Operator investigates storage; never reconstruct missing bytes. |
| Account lost | Trusted operator resets credentials and existing sessions. |
| Recovered deployment | Sign in again; request new pending invitation codes. |

Never share raw production data, activation codes, session tokens or secrets
in an issue. Submit sanitized job IDs, request IDs, approximate time and steps
via the agreed private support channel. Ask the operator to check logs and
backup integrity if necessary.
