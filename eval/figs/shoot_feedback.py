"""Screenshots for the 2026-12-04 stakeholder-feedback changes, against a running serve.py on :8008.

fig6_career_fair.png   an employer-relations tester's question; employer pages first, one link per page,
                       seconds split into retrieval vs model, "Start over" in the header
fig7_start_over.png    the landing screen after clicking "Start over" (no way back was the complaint)
"""
import pathlib
from playwright.sync_api import sync_playwright

OUT = pathlib.Path(__file__).parent
BASE = "http://127.0.0.1:8008"

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1280, "height": 860}, device_scale_factor=2)
    pg.goto(BASE + "/app.html"); pg.wait_for_selector("#q")
    assert pg.is_hidden("#home"), "Start over must be hidden on the landing screen"
    pg.fill("#q", "how do I attend a career fair")
    pg.click("#send"); pg.wait_for_selector(".msg.bot .card", timeout=180000)
    pg.wait_for_timeout(500)
    assert pg.is_visible("#home"), "Start over must show once a question is asked"
    pg.screenshot(path=OUT / "fig6_career_fair.png")
    urls = pg.eval_on_selector_all(".src .u", "els => els.map(e => e.textContent)")
    assert len(urls) == len(set(urls)), f"duplicate source links: {urls}"
    print("sources:", urls)
    print("meta:", pg.inner_text(".msg.bot .meta"))
    pg.click("#home"); pg.wait_for_selector("#chips button")
    assert pg.is_hidden("#home") and pg.locator(".msg").count() == 0
    pg.screenshot(path=OUT / "fig7_start_over.png")
    b.close()
print("ok")
