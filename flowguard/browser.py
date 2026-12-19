"""Synchronous Playwright adapter for a trusted workflow with one commit boundary.

Steps before the terminal submit must be side-effect free. Only the workflow owner
can know which UI events write to the business system. A successful UI response
still requires verification by the caller's independent read-back adapter.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import TYPE_CHECKING
from urllib.parse import urljoin, urlsplit

from .surgical_heal import ElementTarget, SurgicalHealCandidate, SurgicalSelectorHealer

if TYPE_CHECKING:
    from playwright.sync_api import Locator, Page


# Rank native controls using DOM attributes only. Never collect filled values or
# page contents. The chosen control must also match Playwright's exact locator.
_CANDIDATES = """controls => controls.map(el => {
  const attr = key => el.getAttribute(key) || '';
  const selectors = ['id', 'data-testid', 'name', 'aria-label']
    .filter(key => attr(key))
    .map(key => key === 'id' ? '#' + CSS.escape(el.id) :
      el.localName + '[' + key + '=' + CSS.escape(attr(key)) + ']');
  const label = attr('aria-label') || el.labels?.[0]?.textContent ||
    (el.localName === 'button' ? el.textContent : '');
  const roles = {button:'button', select:'combobox', textarea:'textbox'};
  const types = {text:'textbox', email:'textbox', tel:'textbox', url:'textbox',
                 submit:'button', button:'button', number:'spinbutton', search:'searchbox'};
  return {
    selector: selectors.find(s => document.querySelectorAll(s).length === 1) || '',
    accessible_name: label.trim(),
    aria_role: attr('role') || roles[el.localName] || types[el.type] || '',
    visible: el.getClientRects().length > 0 && getComputedStyle(el).visibility === 'visible',
    enabled: !el.matches(':disabled') && attr('aria-disabled') !== 'true'
  };
})"""


@contextmanager
def browser_page(*, cdp_url: str | None = None, headless: bool = True):
    """Open an isolated browser or a fresh tab in an explicitly supplied CDP session.

    CDP reuses the first context's login. Only the new tab is closed on disconnect.
    The caller must trust the CDP endpoint. Set FLOWGUARD_CHANNEL to chrome or
    msedge to use an installed browser instead of Playwright's Chromium.
    """
    from playwright.sync_api import sync_playwright

    with sync_playwright() as driver:
        if cdp_url:
            browser = driver.chromium.connect_over_cdp(cdp_url)
            if not browser.contexts:
                raise RuntimeError("CDP endpoint has no active browser context")
            page = browser.contexts[0].new_page()
            try:
                yield page
            finally:
                page.close()
        else:
            browser = driver.chromium.launch(
                headless=headless, channel=os.getenv("FLOWGUARD_CHANNEL") or None
            )
            try:
                yield browser.new_page()
            finally:
                browser.close()


class LocatorError(RuntimeError):
    """The current DOM does not provide a unique, stable target."""


class Browser:
    """Run bound steps and return candidate selector edits without mutating input."""

    def __init__(
        self,
        page: Page,
        *,
        base_url: str,
        identity_selector: str = "[data-identity]",
        success_selector: str = "[data-committed]",
        failure_selector: str | None = None,
        max_repairs: int = 2,
        timeout_ms: int = 5000,
    ):
        if max_repairs < 0 or timeout_ms <= 0:
            raise ValueError("Invalid repair budget or timeout")
        self.page = page
        self.base_url = base_url
        self.identity_selector = identity_selector
        self.success_selector = success_selector
        self.failure_selector = failure_selector
        self.max_repairs = max_repairs
        self.timeout = timeout_ms
        self.repairs = 0
        self._button: Locator | None = None
        self._identity: str | None = None

    def _check_origin(self, url: str) -> None:
        target = urlsplit(url)
        if target.scheme not in ("http", "https") or target[:2] != urlsplit(self.base_url)[:2]:
            raise ValueError("Unexpected workflow origin")

    def _locate(self, step: dict) -> Locator:
        """Require one match. A repair also needs one exact semantic match."""
        primary = self.page.locator("css=" + step["selector"])
        label = step.get("label")
        if not label:
            primary.wait_for(state="visible", timeout=self.timeout)
            return primary

        named = (
            self.page.get_by_role("button", name=label, exact=True, include_hidden=True)
            if step["op"] in {"click", "submit"}
            else self.page.get_by_label(label, exact=True)
        )
        if primary.count() > 1 or named.count() > 1:
            raise LocatorError("Ambiguous step target")
        named.wait_for(state="visible", timeout=self.timeout)
        if primary.count() == 1 and primary.and_(named).count() == 1:
            return primary.and_(named)
        if primary.count() > 1:
            raise LocatorError("Ambiguous selector")
        if self.repairs >= self.max_repairs:
            raise LocatorError("Repair budget exhausted")

        target = ElementTarget(
            workflow_id=self.base_url,
            step_id=step["op"],
            old_selector=step["selector"],
            aria_role={"fill": "textbox", "select": "combobox"}.get(step["op"], "button"),
            accessible_name=label,
        )
        elements = self.page.locator("input, select, textarea, button, [role]")
        candidates = [SurgicalHealCandidate(**item) for item in elements.evaluate_all(_CANDIDATES)]
        result = SurgicalSelectorHealer().rank_and_select(target, candidates)
        if result.selected is None:
            raise LocatorError(result.reason)
        css = result.selected.candidate.selector
        replacement = self.page.locator("css=" + css)
        if replacement.count() != 1 or replacement.and_(named).count() != 1:
            raise LocatorError("No stable replacement for this control")
        self.repairs += 1
        step["selector"] = css
        return replacement.and_(named)

    def prepare(self, steps: list[dict]) -> list[dict]:
        """Execute read-only steps and arm one terminal submit for identity checking."""
        self._button = self._identity = None
        self.repairs = 0
        if not steps or steps[-1]["op"] != "submit":
            raise ValueError("Expected a terminal submit")
        if any(s["op"] not in {"goto", "fill", "select", "click"} for s in steps[:-1]):
            raise ValueError("Invalid action before submit")
        result = [dict(step) for step in steps]
        for step in result:
            op = step["op"]
            if op == "goto":
                url = urljoin(self.base_url, step["value"])
                self._check_origin(url)
                self.page.goto(url, wait_until="domcontentloaded", timeout=self.timeout)
                self._check_origin(self.page.url)
                continue
            self._check_origin(self.page.url)
            control = self._locate(step)
            if op == "fill":
                control.fill(step["value"], timeout=self.timeout)
            elif op == "select":
                control.select_option(value=step["value"], timeout=self.timeout)
            elif op == "click":
                control.click(timeout=self.timeout)
            else:
                self._button = control
        return result

    def identity(self) -> str:
        """Read the business identity rendered by the app, independently of inputs."""
        self._check_origin(self.page.url)
        node = self.page.locator(self.identity_selector)
        node.wait_for(state="visible", timeout=self.timeout)
        self._identity = node.inner_text(timeout=self.timeout).strip()
        return self._identity

    def submit(self) -> None:
        """Consume the prepared button once. A timeout or failure needs reconciliation."""
        button, identity = self._button, self._identity
        self._button = self._identity = None
        if button is None or not identity or self.identity() != identity:
            raise RuntimeError("Missing or changed target identity")
        success = self.page.locator(self.success_selector)
        status = success
        if self.failure_selector:
            status = success.or_(self.page.locator(self.failure_selector))
        if status.is_visible():
            raise RuntimeError("Stale submit status on page")
        # A disabled button can spend the timeout waiting for a different record.
        # Recheck the rendered target after Playwright has verified actionability.
        button.click(timeout=self.timeout, trial=True)
        if self.identity() != identity:
            raise RuntimeError("Target identity changed while waiting to submit")
        button.click(timeout=self.timeout)
        status.wait_for(state="visible", timeout=self.timeout)
        if not success.is_visible():
            raise RuntimeError("No successful acknowledgement")
