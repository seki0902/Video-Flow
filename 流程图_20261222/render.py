import os
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = Path(__file__).resolve().parent
HTML = BASE / "视频号自动生成流程图.html"
PNG = BASE / "视频号自动生成流程图.png"

# Some DSH sandboxes cannot create Playwright's temp dir under the user profile.
TMP = BASE / "_tmp"
TMP.mkdir(exist_ok=True)
os.environ["TEMP"] = str(TMP)
os.environ["TMP"] = str(TMP)
tempfile.tempdir = str(TMP)

CHROME = os.environ.get(
    "CHROME_PATH",
    r"C:\Users\13701\AppData\Local\ms-playwright\chromium-1260\chrome-win64\chrome.exe",
)

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROME, headless=True)
    page = browser.new_page(viewport={"width": 2400, "height": 1600}, device_scale_factor=1)
    page.goto(HTML.as_uri(), wait_until="load")
    page.wait_for_timeout(200)
    page.evaluate("document.fonts.ready")
    page.wait_for_timeout(300)
    page.screenshot(path=str(PNG), full_page=False)
    browser.close()

print(PNG)
