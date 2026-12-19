"""End-to-end check in a real browser (Playwright): drives every tab and interaction the way a
reviewer does, against a local server or the live URL. It exists because unit and AppTest runs
are single-threaded and skip the browser, and four production bugs passed them (I-014, I-015,
I-016, I-020). Not part of the default suite (needs a browser and a running app).

Usage: python e2e/browser_check.py http://localhost:8501/   (or the public URL)
Exit code = number of failed checks.
"""

import sys

from playwright.sync_api import Frame, Page, sync_playwright

WAKE = "Yes, get this app back up!"
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        failures.append(name)


def app_frame(page: Page) -> Frame | None:
    for _ in range(80):
        for fr in page.frames:
            w = fr.get_by_role("button", name=WAKE)
            if w.count():
                w.first.click()
        for fr in page.frames:
            if fr.get_by_role("tab", name="Alerts").count():
                return fr
        page.wait_for_timeout(3000)
    return None


def panel(f: Frame):
    return f.locator('[role="tabpanel"]:visible')


def goto_tab(f: Frame, page: Page, name: str) -> str:
    f.get_by_role("tab", name=name).click()
    page.wait_for_timeout(1500)
    return panel(f).inner_text()


def no_exception(f: Frame, where: str) -> None:
    n = f.locator('[data-testid="stException"]').count()
    check(f"{where}: no exception shown", n == 0, f"{n} exception box(es)")


def wait_idle(page: Page, f: Frame, ms: int = 15000) -> None:
    """Wait until Streamlit finishes the current run (status widget gone)."""
    page.wait_for_timeout(500)
    for _ in range(ms // 500):
        if not f.locator('[data-testid="stStatusWidget"]').count():
            return
        page.wait_for_timeout(500)


def wait_for(f: Frame, page: Page, needle: str, secs: int = 30) -> str:
    """Poll the visible tab until `needle` appears (Streamlit renders asynchronously)."""
    txt = ""
    for _ in range(secs):
        txt = panel(f).inner_text()
        if needle in txt:
            break
        page.wait_for_timeout(1000)
    return txt


def all_tabs_render(f: Frame, page: Page, when: str) -> None:
    expect = {
        "Alerts": "Recommended:",
        "Live patrol": "Speed (frames per second)",
        "Ask": "Answers cite the frames",
        "Frames": "frames with activity",
        "Log": "brief's log format",
        "About": "Scores",
    }
    for tab, needle in expect.items():
        txt = goto_tab(f, page, tab)
        check(f"{when}: {tab} renders", needle in txt, txt[:80].replace("\n", " | "))
    no_exception(f, when)


def main(url: str) -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 1100})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)[:200]))
        page.goto(url, timeout=120_000)
        f = app_frame(page)
        check("app renders (logged out)", f is not None)
        if f is None:
            page.screenshot(path="e2e_failure.png", full_page=True)
            return 1
        wait_idle(page, f)
        all_tabs_render(f, page, "initial load")
        banner = f.locator('[data-testid="stAlertContentInfo"]').first.inner_text()
        check("banner: one clause per alert, low altitude kept, no invented links",
              "low altitude" in banner and "on scene" not in banner and "[frame 23]" not in banner,
              banner[:160])  # fmt: skip

        # Alerts: count and order, top evidence open
        txt = goto_tab(f, page, "Alerts")
        check("alerts: critical card first", txt.find("Critical ·") < txt.find("Warning ·"))
        check("alerts: top card evidence open", "observed" in txt or "telemetry" in txt)

        # Ask: saved answer, then a live answer naming the provider
        goto_tab(f, page, "Ask")
        f.get_by_role("button", name="When was the white van seen?").click()
        wait_idle(page, f)
        txt = panel(f).inner_text()
        check("ask: suggested question gives saved answer", "Source: saved answer" in txt)
        f.get_by_label("Your question").fill("How many times did the F150 come in today?")
        f.get_by_role("button", name="Ask", exact=True).click()
        txt = wait_for(f, page, "Source: live answer", 60)
        check("ask: free question gives a live answer with provider",
              "live answer · Cerebras qwen-3.8-27b" in txt or "live answer · Groq" in txt,
              txt[-200:].replace("\n", " | "))  # fmt: skip
        all_tabs_render(f, page, "after Ask")

        # Frames: zone filter only narrows
        txt = goto_tab(f, page, "Frames")
        any_n = int(txt.split(" frames with activity")[0].split()[-1])
        f.get_by_label("Zone").click()
        f.get_by_role("option", name="main gate").click()
        txt = wait_for(f, page, "zone main gate")
        gate_n = int(txt.split(" frames with activity")[0].split()[-1])
        check("frames: zone filter narrows", 0 < gate_n < any_n, f"any={any_n} gate={gate_n}")

        # Live patrol: step, jump, escalation, play/pause
        goto_tab(f, page, "Live patrol")
        for _ in range(2):
            f.get_by_role("button", name="⏭ Step").click()
            wait_idle(page, f)
        txt = panel(f).inner_text()
        check("live: Step shows a frame", "Frame 2 " in txt, txt[:120].replace("\n", " | "))
        f.get_by_label("Jump to").click()
        f.get_by_role(
            "option", name="23:55 · midnight: night person, loitering, fog, escalation"
        ).click()
        f.get_by_role("button", name="Go").click()
        wait_idle(page, f)
        page.wait_for_timeout(1000)
        seen_fog = seen_sign = raw_code = False
        for _ in range(14):  # 23:55 -> past 00:40 (battery readings) -> 00:53 escalation
            f.get_by_role("button", name="⏭ Step").click()
            wait_idle(page, f)
            txt = panel(f).inner_text()
            seen_fog |= "fog: zone not confirmed" in txt
            seen_sign |= "treated as data, no action" in txt
            raw_code |= "DeltaGenerator" in txt
            if "escalated warning → critical" in txt:
                break
        check("live: no raw code printed on the page", not raw_code)
        check("live: fog frame labelled", seen_fog)
        check("live: sign shown as data", seen_sign)
        check("live: loitering escalates on its card", "escalated warning → critical" in txt)
        f.get_by_role("button", name="⟲ Restart").click()
        wait_idle(page, f)
        f.get_by_role("button", name="▶ Play").click()
        page.wait_for_timeout(4000)
        txt = panel(f).inner_text()
        n1 = int(txt.split(" frames processed")[0].split()[-1]) if " frames processed" in txt else 0
        check("live: Play advances", n1 >= 2, f"{n1} frames")
        f.get_by_role("button", name="⏸ Pause").click()
        wait_idle(page, f)
        no_exception(f, "live patrol")
        all_tabs_render(f, page, "after Live patrol")
        check("no raw code anywhere", "DeltaGenerator" not in page.content())

        # I-027: ask on text with an answer citing frames the clip doesn't have, then switch.
        goto_tab(f, page, "Ask")
        f.get_by_role("button", name="When did the drone report low battery?").click()
        wait_for(f, page, "Source: saved answer")

        # Real clip scenario (D73): same tables, rules and tabs, its own data.
        f.get_by_label("Scenario").click()
        f.get_by_role("option", name="Real clip (video)").click()
        wait_idle(page, f)
        page.wait_for_timeout(2000)
        body = f.locator("body").inner_text()
        check("real clip: banner and provenance shown",
              "Clip 14:00:00" in body and "telemetry synthetic" in body, body[:200])  # fmt: skip
        check("real clip: zone stand-in stated", "stand-in for GPS" in body)
        txt = goto_tab(f, page, "About")
        check(
            "real clip: About says no ground truth, no scores", "no ground truth, no scores" in txt
        )
        txt = goto_tab(f, page, "Frames")
        check("real clip: Frames lists the clip", "frames with activity" in txt, txt[:120])
        goto_tab(f, page, "Live patrol")
        f.get_by_role("button", name="⏭ Step").click()
        wait_idle(page, f)
        txt = wait_for(f, page, "Frame 1 ")
        check("real clip: Live patrol steps", "Frame 1 " in txt, txt[:120])
        for tab in ("Alerts", "Ask", "Frames", "Log", "About"):
            txt = goto_tab(f, page, tab)
            check(f"real clip after asking on text: {tab} has no Traceback",
                  "Traceback" not in txt and "TypeError" not in txt, txt[:100])  # fmt: skip
        no_exception(f, "real clip")
        check("real clip: no raw code", "DeltaGenerator" not in page.content())

        # Reverse direction: ask on the real clip, switch back to text, open every tab.
        goto_tab(f, page, "Ask")
        f.get_by_label("Your question").fill("What vehicles are visible in the clip?")
        f.get_by_role("button", name="Ask", exact=True).click()
        wait_for(f, page, "Source:", 60)
        f.get_by_label("Scenario").click()
        f.get_by_role("option", name="Patrol day (text)").click()
        wait_idle(page, f)
        for tab in ("Alerts", "Live patrol", "Ask", "Frames", "Log", "About"):
            txt = goto_tab(f, page, tab)
            check(f"text after asking on real clip: {tab} has no Traceback",
                  "Traceback" not in txt and "TypeError" not in txt, txt[:100])  # fmt: skip
        txt = goto_tab(f, page, "Ask")
        check("text after real clip: no real-clip answer carried over",
              "What vehicles are visible in the clip?" not in txt)  # fmt: skip
        no_exception(f, "text after real clip")
        check("no browser errors", not errors, "; ".join(errors[:3]))
        browser.close()
    print(f"\n{len(failures)} failed: {failures}" if failures else "\nALL PASS")
    return len(failures)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
