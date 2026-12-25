#!/usr/bin/env python3
"""Run the real RowTrellis dashboard in Chromium against a local API.

Install the optional QA dependency in an isolated environment:
  python -m pip install playwright==1.62.0
  python -m playwright install chromium
This demo creates distinct synthetic accounts/workspaces and leaves test history.
Never run against real customer data or a production installation.
"""

import argparse
import csv
import json
import secrets
import subprocess
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def make_workbook(path):
    """Two-sheet XLSX fixture using inline text cells, without spreadsheet dependencies."""
    with (EXAMPLES / "inventory-next-delta.csv").open(newline="") as source:
        rows = list(csv.reader(source))
    sheet_rows = []
    for number, cells in enumerate(rows, 1):
        body = "".join(
            f'<c r="{chr(65 + col)}{number}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'
            for col, value in enumerate(cells)
        )
        sheet_rows.append(f'<row r="{number}">{body}</row>')
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006/relationships"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            """
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>""",
        )
        z.writestr(
            "_rels/.rels",
            f'<Relationships xmlns="{pkg}"><Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        )
        z.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{ns}" xmlns:r="{rel}"><sheets><sheet name="Inventory" sheetId="1" r:id="rId1"/><sheet name="Other" sheetId="2" r:id="rId2"/></sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="{pkg}"><Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="{rel}/worksheet" Target="worksheets/sheet2.xml"/></Relationships>',
        )
        z.writestr(
            "xl/worksheets/sheet1.xml",
            f'<worksheet xmlns="{ns}"><sheetData>{"".join(sheet_rows)}</sheetData></worksheet>',
        )
        z.writestr(
            "xl/worksheets/sheet2.xml",
            f'<worksheet xmlns="{ns}"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>Other</t></is></c></row></sheetData></worksheet>',
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--native",
        action="store_true",
        help="Use native uv CLI and Vite dev/preview server",
    )
    parser.add_argument("--url", help="Loopback dashboard URL")
    parser.add_argument("--browser-executable")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    url = args.url or (
        "http://127.0.0.1:5173" if args.native else "http://127.0.0.1:8080"
    )
    parsed = urlsplit(url)
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or parsed.username
        or parsed.password
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        parser.error("Use a loopback dashboard URL, without credentials or path")
    prefix = (
        ["uv", "run", "--locked", "dataguard"]
        if args.native
        else ["docker", "compose", "exec", "-T", "api", "dataguard"]
    )
    cwd = ROOT / "backend" if args.native else ROOT

    def cli(*cmd, password=None):
        result = subprocess.run(
            [*prefix, *cmd],
            cwd=cwd,
            text=True,
            input=(password + "\n") if password else "",
            capture_output=True,
            check=True,
        )
        return json.loads(result.stdout)

    suffix = secrets.token_hex(4)
    users = {}
    for role in ("admin", "contributor", "reviewer", "viewer", "other"):
        username = f"ui-{role}-{suffix}"
        password = secrets.token_urlsafe(24)
        account = cli(
            "create-user",
            "--username",
            username,
            "--display-name",
            "Demo " + role.title(),
            "--password-stdin",
            password=password,
        )
        users[role] = (username, password, account["account_id"])
    name = "Dashboard QA " + suffix
    workspace = cli(
        "bootstrap-workspace",
        "--workspace-slug",
        "ui-a-" + suffix,
        "--workspace-name",
        name,
        "--admin-user-id",
        users["admin"][2],
    )["workspace_id"]
    other = cli(
        "bootstrap-workspace",
        "--workspace-slug",
        "ui-b-" + suffix,
        "--workspace-name",
        "Other QA " + suffix,
        "--admin-user-id",
        users["other"][2],
    )["workspace_id"]
    cli(
        "set-member",
        "--workspace-id",
        other,
        "--user-id",
        users["admin"][2],
        "--role",
        "viewer",
    )
    cli(
        "init-dataset",
        "--workspace-slug",
        "ui-b-" + suffix,
        "--workspace-name",
        "Other QA " + suffix,
        "--supplier-name",
        "Foreign Supplier",
        "--dataset-slug",
        "foreign",
        "--dataset-name",
        "Foreign dataset",
    )

    with tempfile.TemporaryDirectory() as temp, sync_playwright() as playwright:
        workbook = Path(temp) / "next-delta.xlsx"
        make_workbook(workbook)
        warning_file = Path(temp) / "warning.csv"
        warning_file.write_text(
            "SKU,Unit price,Stock,Updated,Note\n000101,14.50,101,2026-12-24,warning\n"
        )
        browser = playwright.chromium.launch(
            headless=True, executable_path=args.browser_executable
        )
        context = browser.new_context(
            viewport={"width": 1440, "height": 1000}, accept_downloads=True
        )
        page = context.new_page()
        page.set_default_timeout(15_000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)

        def check_brand():
            expect(page).to_have_title("RowTrellis · Workspace")
            mark = page.locator(".brand-mark:visible").first
            expect(mark).to_be_visible()
            mark.evaluate(
                "(img) => img.decode()"
            )
            assert mark.evaluate("(img) => img.complete && img.naturalWidth > 0")
            assert mark.get_attribute("src") == "/brand/rowtrellis-mark.svg"
            assert mark.get_attribute("alt") == ""
            assert "RowTrellis" in page.locator("body").inner_text()
            assert "DataGuard" not in page.locator("body").inner_text()
            icon = page.locator('link[rel="icon"]').get_attribute("href")
            assert icon == "/brand/rowtrellis-mark.svg"
            response = page.request.get(url.rstrip("/") + icon)
            assert response.ok and "image/svg+xml" in response.headers["content-type"]
            assert "<svg" in response.text()

        check_brand()
        page.goto(url.rstrip("/") + "/product")
        expect(page.get_by_role("link", name="RowTrellis", exact=True)).to_be_visible()
        check_brand()
        page.set_viewport_size({"width": 390, "height": 844})
        check_brand()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.goto(url)
        check_brand()

        def screenshot(name_):
            if args.screenshots:
                args.screenshots.mkdir(parents=True, exist_ok=True)
                expect(page.locator(".loading:visible")).to_have_count(
                    0, timeout=30000
                )

                page.evaluate("window.scrollTo(0, 0)")
                page.wait_for_function("window.scrollY === 0")

                if name_ == "comparison.png":
                    section = page.locator("section.panel").filter(
                        has=page.get_by_role(
                            "heading",
                            name="Comparison result",
                            exact=True,
                        )
                    )
                    expect(section).to_have_count(1)
                    section.screenshot(
                        path=args.screenshots / name_,
                        animations="disabled",
                    )
                else:
                    page.screenshot(
                        path=args.screenshots / name_,
                        full_page=name_ not in {"dashboard.png", "mobile.png"},
                        animations="disabled",
                    )

        def click(name_, exact=True):
            page.get_by_role("button", name=name_, exact=exact).click()

        def nav(name_):
            page.get_by_role("navigation", name="Main navigation").get_by_role(
                "button", name=name_, exact=True
            ).click()

        def tab(name_):
            page.get_by_role("navigation", name="Dataset sections").get_by_role(
                "button", name=name_, exact=True
            ).click()

        def heading(name_):
            expect(page.get_by_role("heading", name=name_, exact=True)).to_be_visible(
                timeout=30_000
            )

        def login(role):
            heading("Sign in")
            username, password, _ = users[role]
            page.get_by_label("Username", exact=True).fill(username)
            page.get_by_label("Password", exact=True).fill(password)
            click("Sign in")
            heading("Workspace overview")

        def logout():
            click("Sign out")
            heading("Sign in")

        def open_dataset():
            nav("Datasets")
            page.get_by_role("table", name="Datasets").get_by_role(
                "button", name="Inventory QA", exact=True
            ).click()
            heading("Inventory QA")

        def upload(file, delta=False, multi_sheet=False):
            open_dataset()
            click("+ Upload file")
            page.get_by_label("Supplier file").set_input_files(file)
            page.get_by_label("Feed mode").select_option("delta" if delta else "full")
            click("Inspect file")
            if multi_sheet:
                page.get_by_label("Worksheet").select_option("Inventory")
                click("Inspect file")
            expect(page.get_by_role("heading", name="Column mapping")).to_be_visible(
                timeout=30_000
            )
            page.get_by_label("Import mapping JSON").set_input_files(
                EXAMPLES / "inventory-mapping.json"
            )
            expect(page.get_by_label("Target Unit price")).to_have_value("price")
            expect(page.get_by_label("Type Unit price")).to_have_value("decimal")
            if file.name == "inventory-baseline.csv":
                screenshot("mapping.png")
            click("Upload & stage")
            heading(file.name)
            click("Run validation")
            heading("Validation result")

        def compare():
            click("Run comparison")
            heading("Comparison result")

        def review(file_name):
            open_dataset()
            tab("Submissions")
            page.get_by_role("table", name="Dataset submissions").get_by_role(
                "button", name=file_name, exact=True
            ).click()
            heading(file_name)
            heading("Validation result")

        def approve(version, warning=False):
            click("Approve & publish snapshot")
            if warning:
                click("Confirm approval")
                expect(
                    page.get_by_role("alert").get_by_text(
                        "Provide the required note and acknowledge all warnings."
                    )
                ).to_be_visible()
                page.get_by_label("Decision note (required)").fill(
                    "Reviewed synthetic high stock warning"
                )
                page.get_by_label(
                    "I have reviewed and acknowledge the warnings."
                ).check()
            click("Confirm approval")
            expect(
                page.get_by_text(f"Published snapshot v{version}.", exact=False)
            ).to_be_visible(timeout=30_000)

        screenshot("login.png")
        login("admin")
        page.get_by_label("Workspace", exact=True).select_option(workspace)
        heading("Workspace overview")
        check_brand()
        nav("Members")
        for role in ("contributor", "reviewer", "viewer"):
            page.get_by_label("Account UUID").fill(users[role][2])
            page.get_by_label("Workspace role").select_option(role)
            click("Save membership")
            expect(page.get_by_label("Account UUID")).to_have_value("")
            expect(page.get_by_text(users[role][0], exact=True)).to_be_visible()
        nav("Suppliers")
        click("+ New supplier")
        page.get_by_label("Supplier name").fill("QA Supplier")
        click("Create supplier")
        expect(page.get_by_text("Supplier created.", exact=True)).to_be_visible()
        nav("Datasets")
        click("+ New dataset")
        # There is also a directory filter, so select the supplier within the creation form.
        form = page.locator("form").filter(has=page.get_by_label("Dataset name"))
        form.get_by_role("combobox").select_option(label="QA Supplier")
        form.get_by_label("Dataset name").fill("Inventory QA")
        form.get_by_role("button", name="Create dataset", exact=True).click()
        heading("Inventory QA")
        tab("Contracts")
        click("+ Publish contract")
        page.get_by_label("Import contract JSON").set_input_files(
            EXAMPLES / "inventory-contract.json"
        )
        # Textarea value rather than inner text, to wait for asynchronous import.
        expect(page.get_by_label("Contract document (JSON)")).to_have_value(
            (EXAMPLES / "inventory-contract.json").read_text()
        )
        click("Review publication")
        click("Publish contract")
        expect(
            page.get_by_text(
                "Contract published or matched an existing version.", exact=False
            )
        ).to_be_visible()
        page.get_by_label("Workspace", exact=True).select_option(other)
        heading("Workspace overview")
        expect(
            page.get_by_role("navigation", name="Main navigation").get_by_role(
                "button", name="Members", exact=True
            )
        ).to_have_count(0)
        nav("Datasets")
        expect(
            page.get_by_role("button", name="Foreign dataset", exact=True)
        ).to_be_visible()
        expect(
            page.get_by_role("button", name="Inventory QA", exact=True)
        ).to_have_count(0)
        page.get_by_label("Workspace", exact=True).select_option(workspace)
        heading("Workspace overview")
        logout()

        login("contributor")
        upload(EXAMPLES / "inventory-baseline.csv")
        compare()
        expect(
            page.get_by_role("button", name="Approve & publish snapshot", exact=True)
        ).to_have_count(0)
        logout()
        login("reviewer")
        review("inventory-baseline.csv")
        heading("Comparison result")
        approve(1)
        logout()

        login("contributor")
        upload(workbook, delta=True, multi_sheet=True)
        compare()
        carried = page.locator(".bar-row").filter(has_text="Carried")
        expect(carried).to_contain_text("2")
        page.get_by_label("Show before / after values").check()
        expect(
            page.get_by_role("table", name="Historical record changes")
        ).to_be_visible()
        screenshot("comparison.png")
        logout()
        login("reviewer")
        review(workbook.name)
        heading("Comparison result")
        approve(2)
        logout()

        login("contributor")
        upload(warning_file, delta=True)
        compare()
        logout()
        login("reviewer")
        review(warning_file.name)
        heading("Comparison result")
        approve(3, warning=True)
        logout()

        login("contributor")
        upload(EXAMPLES / "supplier-inventory.csv")
        expect(
            page.get_by_role("button", name="Run comparison", exact=True)
        ).to_have_count(0)
        logout()
        login("reviewer")
        review("supplier-inventory.csv")
        screenshot("validation.png")
        click("Reject submission")
        page.get_by_label("Decision note (required)").fill("Blocking data errors")
        click("Confirm rejection")
        expect(page.get_by_text("Submission rejected.", exact=False)).to_be_visible()
        open_dataset()
        tab("Snapshots")
        expect(
            page.get_by_role("table", name="Snapshot history").locator("tbody tr")
        ).to_have_count(3)
        page.get_by_role("table", name="Snapshot history").get_by_role(
            "button", name="View snapshot"
        ).first.click()
        page.get_by_label("Show accepted row values").check()
        expect(page.get_by_role("table", name="Accepted records")).to_be_visible()
        screenshot("snapshots.png")
        with page.expect_download() as event:
            click("Download exact JSON")
        downloaded = json.loads(event.value.path().read_bytes())
        assert downloaded["version"] == 3
        assert downloaded["row_count"] == len(downloaded["records"])
        with page.expect_download() as event:
            click("Download CSV")
        with event.value.path().open(newline="") as source:
            assert len(list(csv.reader(source))) == downloaded["row_count"] + 1
        nav("Audit log")
        expect(page.get_by_role("table", name="Audit events")).to_be_visible()
        logout()

        login("viewer")
        expect(page.get_by_role("table", name="Recent submissions").locator("tbody tr")).to_have_count(4)
        expect(page.get_by_text("Original files", exact=True)).to_be_visible()
        screenshot("dashboard.png")
        open_dataset()
        expect(
            page.get_by_role("button", name="+ Upload file", exact=True)
        ).to_have_count(0)
        tab("Contracts")
        expect(
            page.get_by_role("button", name="+ Publish contract", exact=True)
        ).to_have_count(0)
        expect(
            page.get_by_role("navigation", name="Main navigation").get_by_role(
                "button", name="Members", exact=True
            )
        ).to_have_count(0)
        nav("Jobs")
        heading("Processing jobs")
        expect(page.get_by_role("table", name="Processing jobs")).to_be_visible()
        expect(page.get_by_role("table", name="Processing jobs").get_by_text("Succeeded", exact=True).first).to_be_visible()
        screenshot("jobs.png")
        click("Schedules")
        expect(page.get_by_role("button", name="Save schedule")).to_have_count(0)
        logout()
        login("admin")
        page.get_by_label("Workspace", exact=True).select_option(workspace)
        nav("Jobs")
        click("Schedules")
        page.get_by_label("Schedule dataset").select_option(label="Inventory QA")
        page.get_by_label("Interval (minutes)").fill("60")
        page.get_by_label("Enable recurring schedule").uncheck()
        click("Save schedule")
        expect(page.get_by_text("Dataset schedule saved.", exact=True)).to_be_visible()
        expect(page.get_by_role("table", name="Processing schedules").get_by_text("Paused", exact=True)).to_be_visible()
        screenshot("schedules.png")
        nav("Overview")
        page.set_viewport_size({"width": 390, "height": 844})
        heading("Workspace overview")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
            "Mobile page overflow"
        )
        expect(page.get_by_text(
            "Original files", exact=True
        )).to_be_visible()
        screenshot("mobile.png")
        click("Toggle navigation")
        expect(page.get_by_role("navigation", name="Main navigation")).to_be_visible()
        check_brand()
        logout()
        check_brand()
        assert page.evaluate(
            "localStorage.length === 0 && sessionStorage.length === 0"
        ), "Credentials persisted in browser storage"
        assert not errors, errors
        browser.close()
    print(
        json.dumps(
            {
                "status": "pass",
                "workspace_id": workspace,
                "snapshot_version": 3,
                "checked": [
                    "admin member provisioning",
                    "workspace switch isolation",
                    "contract publish",
                    "CSV mapping",
                    "multi-sheet XLSX delta",
                    "contributor approval denial",
                    "reviewer approval",
                    "warning acknowledgement",
                    "blocked rejection",
                    "snapshot rows and downloads",
                    "audit",
                    "viewer read-only",
                    "durable background job history",
                    "viewer schedule denial and admin configuration",
                    "logo, favicon, public page and mobile branding",
                    "mobile layout",
                    "logout",
                    "no browser storage",
                    "no page errors",
                ],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
