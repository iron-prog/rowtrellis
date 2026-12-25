# RowTrellis brand and compatibility

<img src="images/branding/rowtrellis-logo.svg" alt="RowTrellis — Validate. Compare. Approve." width="420" />

**RowTrellis — Validate. Compare. Approve.**

The mark combines structured data rows with an integrated verification check.
The single self-contained SVG is the source for the dashboard, product page and
browser favicon. It is loaded locally; no third-party font, analytics, or image
request is needed. Text provides the accessible product name beside the mark.

| Role | Color |
| --- | --- |
| Midnight navy (sidebar and icon background) | `#102A36` |
| Deep teal (primary action) | `#0F766E` |
| Mint (icon on navy) | `#45C7AD` |
| Light rail | `#F0F9F8` |

Use the mark from [brand assets](../frontend/public/brand/rowtrellis-mark.svg)
at its original aspect ratio and retain the navy background for legibility.
For presentations and documentation, use the [horizontal SVG](images/branding/rowtrellis-logo.svg)
or [2× PNG export](images/branding/rowtrellis-logo.png). If the mark is revised,
regenerate the lockup and PNG from the revised artwork.
Do not use the identity as a certification or guarantee of data accuracy.
The product name and design still require commercial availability checks;
no trademark or domain registration is claimed.

## Upgrading a DataGuard installation

This is a product-identity change within the 0.10.1 pilot release candidate,
not a new database or an API revision. The frontend and OpenAPI title, public
product page, CLI description, CI display name and documentation now say RowTrellis.

The following identifiers intentionally remain unchanged:

| Compatibility surface | Identifier |
| --- | --- |
| Python distribution and import package | `dataguard-foundation`, `dataguard` |
| Operator CLI | `dataguard` |
| Configuration prefix | `DATAGUARD_*` |
| Local image, DB names and roles | Existing `dataguard*` identifiers |
| Production Compose project / monitoring target | `dataguard-production` / `dataguard` |
| Prometheus metric and alert identifiers | Existing `dataguard_*` / `DataGuard*` |
| Snapshot export headers | `X-DataGuard-*` |
| REST routes and schema | `/v1/…`, Alembic revision `20261224_0008` |

Existing accounts, sessions, invitations, source files, snapshots, jobs, and
version history use the same persistence model. No new migration is introduced.

The provided Compose files pin their project names to `dataguard` and
`dataguard-production`, so a repository directory rename alone does not change
those default names. If you used an explicit custom project name, retain it
with `docker compose -p EXISTING_PROJECT …` (or set `COMPOSE_PROJECT_NAME`).
Verify that the project resolves the expected volumes with `docker compose ls` and
`docker volume ls` before starting containers. Do not use `down -v` or
create a new database to apply the rebrand. Continue using the same environment
file and established backup/restore procedure.

On an existing local installation in a directory named `dataguard`:

```sh
docker compose up -d --build
docker compose ps
curl -f http://127.0.0.1:8000/health/ready
```

Reload the dashboard at `http://127.0.0.1:8080`. The version remains 0.10.1
and the existing user credentials still apply.

## Rebrand acceptance checklist

- Development OpenAPI at `/docs` displays RowTrellis, and health endpoints
  continue reporting the existing release version.
- Login, invitation activation, authenticated sidebar, public product page
  and mobile navigation use the new product name and loaded local mark.
- Browser favicon is the same SVG served with the image MIME type.
- Existing login and roles, approvals, snapshot exports and durable job flows
  continue to work. The full browser and API scripts use synthetic data only.

With the local Compose stack running:

```sh
curl -f http://127.0.0.1:8080/brand/rowtrellis-mark.svg
.dashboard-qa/bin/python scripts/demo-dashboard.py --screenshots /tmp/rowtrellis-ui
.dashboard-qa/bin/python scripts/demo-onboarding.py --screenshots /tmp/rowtrellis-onboarding
```

The verification commands require the browser QA environment described in
[the dashboard guide](dashboard.md). Use a disposable workspace for screenshots;
do not publish customer data or private activation codes. Review CI requirements
if branch protection references the old workflow display name.
