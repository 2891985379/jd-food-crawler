import os
import time
from typing import Any, Dict, Optional

from playwright.sync_api import Browser, BrowserContext, Page, Playwright, sync_playwright

from .http import MOBILE_UA
from .parsers import parse_jsonp


def find_browser_executable() -> Optional[str]:
    candidates = [
        os.environ.get("CHROME_PATH", ""),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ]
    for candidate in candidates:
        if candidate and os.path.exists(candidate):
            return candidate
    return None


class MobileItemClient:
    def __init__(self, headless: bool = True):
        self.headless = headless
        self._playwright: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._context: Optional[BrowserContext] = None
        self._page: Optional[Page] = None

    def __enter__(self) -> "MobileItemClient":
        self._playwright = sync_playwright().start()
        executable_path = find_browser_executable()
        launch_args = {
            "headless": self.headless,
            "args": ["--disable-blink-features=AutomationControlled"],
        }
        if executable_path:
            launch_args["executable_path"] = executable_path
        self._browser = self._playwright.chromium.launch(**launch_args)
        self._context = self._browser.new_context(
            locale="zh-CN",
            user_agent=MOBILE_UA,
            viewport={"width": 412, "height": 915},
            is_mobile=True,
            has_touch=True,
        )
        self._page = self._context.new_page()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        if self._browser:
            self._browser.close()
        if self._playwright:
            self._playwright.stop()

    def _reset_page(self) -> None:
        if self._page:
            try:
                self._page.close()
            except Exception:
                pass
        if self._context:
            self._page = self._context.new_page()

    def get_item(self, sku_id: str, retries: int = 2) -> Dict[str, Any]:
        if not self._page:
            raise RuntimeError("MobileItemClient is not started")

        url = "https://item.m.jd.com/product/{}.html".format(sku_id)
        last_error: Optional[Exception] = None
        for attempt in range(retries + 1):
            try:
                response = self._page.goto(url, wait_until="domcontentloaded", timeout=35000)
                if response is not None and response.status >= 500:
                    raise RuntimeError("HTTP {}".format(response.status))
                self._page.wait_for_function(
                    "() => window._itemOnly && window._itemOnly.item",
                    timeout=18000,
                )
                if "login" in self._page.url or "passport" in self._page.url:
                    raise RuntimeError("JD redirected to login")
                item = self._page.evaluate("() => window._itemOnly.item")
                if not isinstance(item, dict) or not item.get("skuName"):
                    raise RuntimeError("item payload is empty")
                product = self._page.evaluate(
                    "() => window._itemInfo && window._itemInfo.product"
                )
                if (
                    isinstance(product, dict)
                    and str(product.get("skuId")) == str(sku_id)
                    and product.get("upc")
                ):
                    item["upc"] = str(product.get("upc")).strip()
                return item
            except Exception as error:
                last_error = error
                if attempt < retries:
                    time.sleep(2.0 + attempt * 2.0)
                    self._reset_page()
        raise RuntimeError("failed to load JD item {}: {}".format(sku_id, last_error))

    def get_specification(self, timeout: int = 9000) -> Dict[str, Any]:
        if not self._page:
            return {}
        tabs = self._page.locator(".J_ping.item")
        if tabs.count() < 2:
            return {}
        try:
            with self._page.expect_response(
                lambda response: "getspecification" in response.url,
                timeout=timeout,
            ) as response_info:
                tabs.nth(1).click(force=True)
            response = response_info.value
            payload = parse_jsonp(response.text())
            data = payload.get("data") or {}
            if data.get("propGroups"):
                return data
        except Exception:
            pass

        try:
            self._page.wait_for_timeout(1200)
            text = self._page.locator("#detParam").inner_text(timeout=1500)
            if not text.strip():
                return {}
            groups = []
            current_group = None
            for raw_line in text.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                if "\t" in line:
                    key, value = [part.strip() for part in line.split("\t", 1)]
                    if current_group is None:
                        current_group = {"groupName": "", "atts": []}
                        groups.append(current_group)
                    current_group["atts"].append(
                        {"attName": key, "attVals": [{"attValName": value}]}
                    )
                elif not line.startswith("商品编号"):
                    current_group = {"groupName": line, "atts": []}
                    groups.append(current_group)
            return {"propGroups": groups} if groups else {}
        except Exception:
            return {}
