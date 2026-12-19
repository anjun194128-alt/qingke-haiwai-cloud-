# -*- coding: utf-8 -*-
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
from fetch_truth_20261108b import UA
from playwright.sync_api import sync_playwright

URLS = {
    "huxiu": "https://www.huxiu.com/ainews/16025.html",
    "news18": "https://auto.news18a.com/news/storys_310788.html",
    "sohu": "https://www.sohu.com/a/1096572632_114760",
}

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    pg = b.new_page(user_agent=UA)
    for name, url in URLS.items():
        try:
            pg.goto(url, wait_until="domcontentloaded", timeout=45000)
            pg.wait_for_timeout(3000)
            txt = pg.evaluate("() => document.body.innerText")
        except Exception as e:
            txt = "ERR " + str(e)[:100]
        hits = [l.strip() for l in txt.splitlines() if ("平方英里" in l or "143" in l or "272" in l or "254" in l)]
        print(f"==== {name} ({len(txt)} chars) 命中 {len(hits)} ====")
        for h in hits[:8]:
            print("  |", h[:160])
    b.close()
print("done")
