#!/usr/bin/env python3
"""Disposable customer onboarding browser acceptance test. Synthetic data only."""

import argparse
import json
import secrets
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--native", action="store_true", help="Use the existing backend/.venv and Vite")
    p.add_argument("--url", help="Loopback dashboard URL")
    p.add_argument("--browser-executable")
    p.add_argument("--screenshots", type=Path)
    args = p.parse_args()
    url = args.url or ("http://127.0.0.1:5173" if args.native else "http://127.0.0.1:8080")
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.path not in ("", "/") or parsed.query or parsed.fragment or parsed.username or parsed.password:
        p.error("Use a loopback dashboard URL")
    prefix = [str(ROOT / "backend/.venv/bin/dataguard")] if args.native else [
        "docker", "compose", "exec", "-T", "api", "dataguard"
    ]
    suffix = secrets.token_hex(5)

    def customer(slug, name, user):
        result = subprocess.run(
            [*prefix, "invite-customer", "--workspace-slug", slug, "--workspace-name", name,
             "--username", user, "--display-name", name + " Admin"],
            cwd=ROOT, capture_output=True, text=True, check=True
        )
        return json.loads(result.stdout)

    admin_name = "onboard-admin-" + suffix
    workspace_name = "Pilot QA " + suffix
    customer_info = customer("pilot-" + suffix, workspace_name, admin_name)
    other_name = "other-admin-" + suffix
    other_info = customer("other-pilot-" + suffix, "Independent Pilot " + suffix, other_name)
    passwords = {role: secrets.token_urlsafe(24) for role in ("admin", "contributor", "reviewer", "other")}
    usernames = {"admin":admin_name, "contributor":"pilot-writer-"+suffix,
                 "reviewer":"pilot-reviewer-"+suffix,"other":other_name}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=args.browser_executable)
        context = browser.new_context(viewport={"width":1440,"height":1000}, accept_downloads=True)
        page = context.new_page()
        page.set_default_timeout(30_000)
        errors=[]
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url.rstrip('/')+'/product')
        expect(page.get_by_role('heading',name='Know what changed before you accept the data.')).to_be_visible()
        expect(page.get_by_text('Synthetic example',exact=False)).to_be_visible()
        page.get_by_role('link',name='Sign in',exact=True).click()

        def click(name):
            page.get_by_role("button",name=name,exact=True).click()

        def heading(name):
            expect(page.get_by_role("heading",name=name,exact=True)).to_be_visible()

        def nav(name):
            page.get_by_role("navigation",name="Main navigation").get_by_role("button",name=name,exact=True).click()

        def screenshot(name):
            # Never capture activation codes or password forms.
            if args.screenshots:
                args.screenshots.mkdir(parents=True,exist_ok=True)
                page.screenshot(path=args.screenshots/name,full_page=True)

        def activate(code, password, valid=True):
            click("Activate invitation")
            heading("Activate your account")
            page.get_by_label("Invitation code",exact=True).fill(code)
            page.get_by_label("Choose password").fill(password)
            page.get_by_label("Confirm password").fill(password)
            click("Activate account")
            if valid:
                heading("Sign in")
                expect(page.get_by_text("Account activated. Sign in with your chosen password.")).to_be_visible()
            else:
                expect(page.get_by_role("alert").get_by_text("Invitation unavailable",exact=False)).to_be_visible()
                click("Back to sign in")

        def login(role):
            heading("Sign in")
            page.get_by_label("Username",exact=True).fill(usernames[role])
            page.get_by_label("Password",exact=True).fill(passwords[role])
            click("Sign in")
            heading("Workspace overview")

        def logout():
            click("Sign out")
            heading("Sign in")

        def invite(role, username):
            page.get_by_label("Invite username").fill(username)
            page.get_by_label("Invite display name").fill("QA "+role.title())
            page.get_by_label("Invite role").select_option(role)
            click("Create invitation")
            field=page.get_by_label("Activation code")
            expect(field).to_be_visible()
            code=field.input_value()
            assert len(code)==43
            click("Done — hide code")
            expect(field).to_have_count(0)
            return code

        activate(customer_info["activation_code"],passwords["admin"])
        login("admin")
        expect(page.get_by_label("Workspace",exact=True)).to_have_value(customer_info["workspace_id"])
        click("Open getting started")
        heading("Getting started")
        expect(page.get_by_text("0 of 6 milestones complete",exact=True)).to_be_visible()
        page.get_by_label("Supplier name",exact=True).fill("Pilot Supplier")
        page.get_by_label("Dataset name",exact=True).fill("Pilot Inventory")
        page.get_by_label("Starting contract").select_option("inventory")
        click("Create dataset and continue")
        expect(page.get_by_text("2 of 6 milestones complete",exact=True)).to_be_visible()
        screenshot("getting-started.png")
        with page.expect_download() as download:
            page.get_by_role("link",name="Download example CSV").click()
        assert download.value.path().read_bytes()==(EXAMPLES/"inventory-baseline.csv").read_bytes()
        nav("Members")
        codes={role:invite(role,usernames[role]) for role in ("contributor","reviewer")}
        revoked=invite("viewer","pilot-revoked-"+suffix)
        row=page.get_by_role("table",name="Invitations").get_by_role("row").filter(has_text="pilot-revoked-"+suffix)
        row.get_by_role("button",name="Revoke",exact=True).click()
        click("Revoke invitation")
        expect(row.get_by_text("Revoked",exact=True)).to_be_visible()
        screenshot("invitation-history.png")
        logout()
        activate(customer_info["activation_code"],passwords["admin"],valid=False)
        activate(revoked,passwords["admin"],valid=False)
        activate(codes["contributor"],passwords["contributor"])
        login("contributor")
        expect(page.get_by_role("navigation",name="Main navigation").get_by_role("button",name="Members",exact=True)).to_have_count(0)
        nav("Getting started")
        expect(page.get_by_text("2 of 6 milestones complete",exact=True)).to_be_visible()
        click("Continue")
        heading("Pilot Inventory")
        click("+ Upload file")
        page.get_by_label("Supplier file").set_input_files(EXAMPLES/"inventory-baseline.csv")
        click("Inspect file")
        expect(page.get_by_role("heading",name="Column mapping")).to_be_visible()
        page.get_by_label("Import mapping JSON").set_input_files(EXAMPLES/"inventory-mapping.json")
        expect(page.get_by_label("Target Unit price")).to_have_value("price")
        click("Upload & stage")
        heading("inventory-baseline.csv")
        click("Run validation")
        heading("Validation result")
        click("Run comparison")
        heading("Comparison result")
        expect(page.get_by_role("button",name="Approve & publish snapshot",exact=True)).to_have_count(0)
        nav("Getting started")
        expect(page.get_by_text("5 of 6 milestones complete",exact=True)).to_be_visible()
        logout()
        activate(codes["reviewer"],passwords["reviewer"])
        login("reviewer")
        nav("Getting started")
        click("Continue")
        heading("Pilot Inventory")
        page.get_by_role("button",name="Review evidence →").click()
        heading("Comparison result")
        click("Approve & publish snapshot")
        click("Confirm approval")
        expect(page.get_by_text("Published snapshot v1.",exact=False)).to_be_visible()
        nav("Getting started")
        expect(page.get_by_text("6 of 6 milestones complete",exact=True)).to_be_visible()
        screenshot("onboarding-complete.png")
        page.set_viewport_size({"width":390,"height":844})
        assert page.evaluate("document.documentElement.scrollWidth<=window.innerWidth+1")
        screenshot("mobile-onboarding.png")
        page.set_viewport_size({"width":1440,"height":1000})
        logout()
        activate(other_info["activation_code"],passwords["other"])
        login("other")
        expect(page.get_by_label("Workspace",exact=True)).to_have_value(other_info["workspace_id"])
        expect(page.get_by_label("Workspace",exact=True).locator("option")).to_have_count(1)
        nav("Getting started")
        expect(page.get_by_text("0 of 6 milestones complete",exact=True)).to_be_visible()
        assert page.evaluate("localStorage.length === 0 && sessionStorage.length === 0")
        assert not errors, "Browser page errors occurred"
        logout()
        browser.close()
    print(json.dumps({"status":"pass","workspace_id":customer_info["workspace_id"],"snapshot_version":1,
                      "checked":["operator workspace enrollment","customer chooses password","one-time activation",
                                 "revocation","admin invitation issuing","starter dataset and contract","synthetic download",
                                 "contributor validation and comparison","contributor approval denial","reviewer acceptance",
                                 "server-derived progress","independent tenant","mobile layout","no browser storage",
                                 "no page errors"]},indent=2))


if __name__=="__main__":
    main()
