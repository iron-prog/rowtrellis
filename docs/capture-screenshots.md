# Capture real product screenshots

Use the local development Compose stack on your own machine. The capture
script creates a **new random Compose project**, three independently selected
loopback ports, a generated database password, fresh volumes, and distinct
backend/web image tags. It ignores the existing .env and inherited
DATAGUARD/COMPOSE settings. It runs the same two browser acceptance journeys
with synthetic fixtures, then destroys only the disposable project's
containers, network and volumes. The unique build image tags may remain in
Docker's local cache. It does not use your normal development or production data.

## Requirements

- Docker Desktop/Engine with Compose v2, running locally.
- Python 3.12+ and Playwright Chromium.
- The rebranded source and locked dependencies, with network access for a
  Docker build if its dependencies have not been cached.

From the repository root, reuse the existing QA environment if available:

```sh
# Only create the environment if it does not exist.
test -d .dashboard-qa || python3 -m venv .dashboard-qa
.dashboard-qa/bin/python -m pip install playwright
.dashboard-qa/bin/python -m playwright install chromium
.dashboard-qa/bin/python scripts/capture-docs.py
python3 scripts/verify-docs.py --release
```

The capture may take several minutes. The existing dashboard test exercises
full and delta feeds, blocked rejection, warning acknowledgement, acceptance,
export, audit, role isolation, scheduling and mobile layout. The onboarding
test exercises one-time invitation activation, scoped team access, the starter
contract, and explicit approval of the first snapshot. Only an allowlist of
screens with no password or activation code forms is copied to
`docs/images/screenshots/`. A manifest records the dimensions, byte length and
SHA-256 of each PNG. The README and gallery are populated only after both
journeys, PNG checks and teardown succeed. The screenshot verifier checks file
integrity and completeness, not the truth of every visible pixel.

If a build or test fails, the script exits nonzero and attempts cleanup of just
the randomly named project. If interrupted or cleanup fails, inspect
`docker compose ls` and the printed capture project name; never remove your
ordinary development or production project. The command does not print raw
browser failure output because it might contain temporary credentials.
Rerun after resolving the local dependency, Docker or browser issue.
If interrupted while installing the files, rerun capture and verification.

## Review before committing

- Open each generated PNG and confirm it shows only synthetic data and
  readable, rebranded UI, without overlays, unintended credentials or real
  customer names.
- Ensure the screenshot gallery has all ten images and the README has its
  overview and comparison images.
- Review the manifest and run `python3 scripts/verify-docs.py --release`.
- Regenerate ER sources with the ORM generator's `--check` flag; inspect
  the architecture, workflow and production diagrams.
- Inspect `git status --short`, run `git diff --check` and secret scanning
  before committing. Never add local .env files, backups or production secrets.

The normal documentation check permits the initial explicit pending status;
the release check rejects it. The screenshot workflow is not evidence of
customer deployment, external security audit or production load capacity.
