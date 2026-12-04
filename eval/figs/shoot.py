"""Retake the five report figures against a running serve.py on :8008."""
import re, sys, pathlib
from playwright.sync_api import sync_playwright

OUT = pathlib.Path(__file__).parent
BASE = "http://127.0.0.1:8008"

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1280, "height": 860}, device_scale_factor=2)
    pg.goto(BASE + "/app.html"); pg.wait_for_selector("#chips button, #chips span, #q")
    pg.screenshot(path=OUT / "fig1_landing.png")

    pg.fill("#q", "How do I post a job for Penn State engineering students?")
    pg.click("#send"); pg.wait_for_selector(".msg.bot .card", timeout=120000)
    pg.wait_for_timeout(500)
    pg.screenshot(path=OUT / "fig2_cited_answer.png")

    pg.click(".msg.bot .card button:has-text('Show passages')"); pg.wait_for_timeout(400)
    pg.screenshot(path=OUT / "fig3_passages.png")

    pg.goto(BASE + "/app.html"); pg.wait_for_selector("#q")
    pg.fill("#q", "Who won the Penn State football game last weekend?")
    pg.click("#send"); pg.wait_for_selector(".card.refusal", timeout=120000)
    pg.wait_for_timeout(500)
    pg.screenshot(path=OUT / "fig4_refusal.png")

    html = pathlib.Path(OUT.parent.parent / "index.html").read_text(encoding="utf-8")
    html = html.replace("title: '[Assistant name]'", "title: 'Engagement Navigator'")
    html = html.replace("note: 'Prototype: replies are placeholders until a model is connected.'",
        "note: 'Answers cite official Penn State Engineering pages.',\n    onMessage: async (t) => { const r = await fetch('/api/chat', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({message:t})}); return (await r.json()).reply; }")
    pg.goto(BASE + "/index.html"); pg.set_content(html, wait_until="load")
    pg.wait_for_selector("#cb-input")
    pg.fill("#cb-input", "How do I sponsor a capstone project?")
    pg.press("#cb-input", "Enter")
    pg.wait_for_function("!document.querySelector('.cb-typing')", timeout=120000)
    pg.wait_for_timeout(500)
    pg.screenshot(path=OUT / "fig5_widget.png")
    b.close()
print("ok", sorted(x.name for x in OUT.glob("*.png")))
