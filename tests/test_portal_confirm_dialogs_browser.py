"""Browser tests for the legacy portal's confirmation boundary: only Confirm may send a request.

Runs the rendered dashboard in an installed Chrome or Edge. Every request is answered inside the browser context,
so nothing reaches a network or a live service.
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit

import pytest

from test_portal_confirm_dialogs import legacy_page  # noqa: F401  (the shared rendered-page fixture)

try:
    import playwright.sync_api as sync_api
except ImportError:
    if os.environ.get("ORAMA_REQUIRE_BROWSER_TESTS") == "1":
        pytest.fail("browser tests are required here, but Playwright is not installed")
    pytest.skip("Playwright is not installed", allow_module_level=True)

pytestmark = pytest.mark.unit

CHANNELS = ("chrome", "msedge", "chrome-beta")
ORIGIN = "http://portal.test"
OPERATIONS = {
    "stop": "/api/stop",
    "restart-pt": "/api/restart/pt",
    "restart-orama": "/api/restart/orama",
    "restart-portal": "/api/restart/portal",
    "rediscover": "/api/rediscover",
}
SETTLE_MS = 250


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as playwright:
        for channel in CHANNELS:
            try:
                launched = playwright.chromium.launch(channel=channel, headless=True)
            except sync_api.Error:
                continue
            yield launched
            launched.close()
            return
        if os.environ.get("ORAMA_REQUIRE_BROWSER_TESTS") == "1":
            pytest.fail("browser tests are required here, but no installed Chrome or Edge could start")
        pytest.skip("no installed Chrome or Edge")


@pytest.fixture()
def dashboard(browser, legacy_page: str):  # noqa: F811
    """(page, posts): the loaded dashboard and the path of every state-changing request it sends."""
    posts: list[str] = []
    context = browser.new_context()

    def answer(route) -> None:
        request = route.request
        path = urlsplit(request.url).path
        if request.method != "GET":
            posts.append(path)
        if request.url == ORIGIN + "/":
            route.fulfill(status=200, content_type="text/html", body=legacy_page)
        else:
            route.fulfill(status=200, content_type="application/json", body='{"ok": false, "message": "test"}')

    context.route("**/*", answer)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(ORIGIN + "/")
    page.wait_for_timeout(SETTLE_MS)
    yield page, posts
    context.close()
    assert errors == []


def _open(page, operation: str):
    trigger = page.locator(f'[data-confirm][data-confirm-op="{operation}"]').first
    trigger.click()
    page.wait_for_selector("#confirm-dialog[open]")
    return trigger


def _closed(page, trigger) -> None:
    page.wait_for_timeout(SETTLE_MS)
    assert page.locator("#confirm-dialog[open]").count() == 0
    assert trigger.evaluate("element => element === document.activeElement"), "focus returns to the trigger"


@pytest.mark.parametrize("operation", sorted(OPERATIONS))
def test_opening_and_dismissing_send_nothing(dashboard, operation: str) -> None:
    page, posts = dashboard
    assert posts == [], "loading the page sends nothing"

    trigger = _open(page, operation)
    page.wait_for_timeout(SETTLE_MS)
    assert posts == []
    assert page.evaluate("document.activeElement.id") == "confirm-dialog-cancel"

    page.click("#confirm-dialog-cancel")
    _closed(page, trigger)
    assert posts == []

    trigger = _open(page, operation)
    page.keyboard.press("Escape")
    _closed(page, trigger)
    assert posts == []


@pytest.mark.parametrize("operation", sorted(OPERATIONS))
def test_confirm_sends_exactly_one_request(dashboard, operation: str) -> None:
    page, posts = dashboard
    trigger = _open(page, operation)

    page.click("#confirm-dialog-ok")

    _closed(page, trigger)
    assert posts == [OPERATIONS[operation]]
