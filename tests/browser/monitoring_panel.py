"""Check a built dashboard with fixture telemetry. Run with uv run --script and a workspace URL."""
# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright>=1.51,<2"]
# ///
import argparse
import base64
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def check(origin):
    printers = [
        dict(id=key, name=name, host=None, source="anycubic-lan", connection="receiving",
             poll=10, retention=1, lan_ready=1)
        for key, name in [("printer-a", "Printer A"), ("printer-b", "Printer B")]
    ]
    overview_requests = 0

    def fixture(route):
        nonlocal overview_requests
        path = urlsplit(route.request.url).path
        assert route.request.method == "GET", path
        if path == "/api/account/status":
            data = dict(signed_in=True, ready=True, hosted=True, username="fixture")
        elif path == "/api/printers":
            data = printers
        elif path.endswith("/overview"):
            device = next(p for p in printers if p["id"] == path.split("/")[3])
            overview_requests += 1
            data = dict(printer=device, metrics={}, events=[], reports=[])
        elif path.endswith("/history") or path == "/api/watch/alerts":
            data = []
        elif path.startswith("/api/watch/rules/"):
            data = dict(enabled=True, minutes=5, printing=False, checked=0, note="")
        elif path.startswith("/api/watch/checks/"):
            if path.endswith("/image"):
                route.fulfill(content_type="image/png",body=base64.b64decode(
                    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j6XkAAAAASUVORK5CYII="))
                return
            older = "before=" in route.request.url
            data = {"items":[dict(id=1 if older else 2, captured=1700000000, category="clear",
                    observation="The first layer is attached.", follow_up=0, has_image=1,
                    estimated_usd=0.0000675, input_tokens=100, output_tokens=20, billing_status="complete")],
                    "before":None if older else 2}
        elif path.startswith("/api/media/"):
            data = dict(online=True, files=[])
        else:
            raise AssertionError("Unexpected fixture request: " + path)
        route.fulfill(json=data)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge" if sys.platform == "win32" else None)
        page = browser.new_page(service_workers="block")
        page.route("**/api/**", fixture)
        page.route_web_socket("**/ws/**", lambda ws: None)
        page.clock.install()
        page.goto(origin)
        media = page.get_by_role("button", name="Camera & files", exact=True)
        panel = page.get_by_role("heading", name="Automatic print monitoring", exact=True)
        camera = page.get_by_role("heading", name="Live camera", exact=True)
        file_input = page.locator('input[type="file"]')
        media.click()
        expect(panel).to_have_count(1)
        expect(camera).to_have_count(1)
        file_input.set_input_files(dict(name="fixture.gcode", mimeType="text/plain", buffer=b"; fixture"))
        history = page.get_by_role("region",name="Camera check history")
        expect(history.get_by_text("The first layer is attached.")).to_have_count(1)
        expect(history.get_by_text("Est. $0.0000675",exact=False)).to_be_visible()
        history.get_by_role("button",name="Enlarge camera image",exact=False).click()
        before = overview_requests
        for _ in range(5):
            with page.expect_response(lambda r: r.url.split("?")[0].endswith("/overview")):
                page.clock.fast_forward(15500)
            expect(panel).to_have_count(1)
            expect(camera).to_have_count(1)
            expect(history).to_have_count(1)
            expect(history.locator(".checkRow")).to_have_count(1)
            expect(history.get_by_role("button",name="Reduce camera image",exact=False)).to_have_count(1)
        history.get_by_role("button",name="Older checks").click()
        expect(history.get_by_role("button",name="Newer checks")).to_be_visible()
        history.get_by_role("button",name="Newer checks").click()
        expect(history.get_by_role("button",name="Older checks")).to_be_visible()
        assert overview_requests >= before + 5
        assert file_input.evaluate("(input) => input.files[0]?.name") == "fixture.gcode"
        for device in ("printer-b", "printer-a"):
            page.locator(".switcher select").select_option(device)
            expect(panel).to_have_count(0)
            media.click()
            expect(panel).to_have_count(1)
            expect(camera).to_have_count(1)
            assert file_input.evaluate("(input) => input.files.length") == 0
        page.get_by_role("button", name="Workbench", exact=True).click()
        expect(panel).to_have_count(0)
        expect(camera).to_have_count(0)
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin", help="URL of the built PrintPulse dashboard")
    check(parser.parse_args().origin)
    print("Passed polling, printer switching, file selection and navigation checks.")
