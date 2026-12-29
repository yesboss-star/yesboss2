"""Looking up a company's social pages must never hold up the rest of the app (it froze the whole server for 40+ seconds).

Offline: the real web search is replaced by a slow blocking function."""
import asyncio
import time

import app.core.social_detector as sd


def _slow_scan(monkeypatch, seconds=0.6):
    calls = []

    async def fake_scan(domain, company_name=""):
        calls.append(domain)
        time.sleep(seconds)                  # a blocking page read, like the real one
        return {"linkedin": {"url": "https://linkedin.com/company/x"}}

    async def resolves(domain, timeout=3.0):
        return True

    monkeypatch.setattr(sd, "_detect_social_presence", fake_scan)
    monkeypatch.setattr(sd, "_domain_resolves", resolves)
    sd._SCAN_CACHE.clear()
    sd._SCAN_RUNNING.clear()
    return calls


def test_a_slow_scan_does_not_freeze_other_requests(monkeypatch):
    _slow_scan(monkeypatch)

    async def go():
        worst, stop = 0.0, False

        async def ticker():
            nonlocal worst
            last = time.time()
            while not stop:
                await asyncio.sleep(0.02)
                now = time.time()
                worst = max(worst, now - last - 0.02)
                last = now

        tick = asyncio.create_task(ticker())
        result = await sd.detect_social_presence("x.test", "X")
        stop = True
        await tick
        return result, worst

    result, worst = asyncio.run(go())
    assert result["linkedin"]["url"].endswith("/company/x")
    assert worst < 0.25, f"the server loop was stuck for {worst:.2f}s while the scan ran"


def test_the_same_company_is_scanned_once_and_remembered(monkeypatch):
    calls = _slow_scan(monkeypatch, seconds=0.2)

    async def go():
        first, second = await asyncio.gather(sd.detect_social_presence("x.test", "X"), sd.detect_social_presence("x.test", "X"))
        third = await sd.detect_social_presence("x.test", "X")
        return first, second, third

    first, second, third = asyncio.run(go())
    assert first == second == third
    assert calls == ["x.test"], "the same company was scanned more than once"


def test_a_scan_that_runs_too_long_returns_nothing_and_its_late_answer_is_kept(monkeypatch):
    calls = _slow_scan(monkeypatch, seconds=0.5)
    monkeypatch.setattr(sd, "SCAN_TIME_LIMIT_SECONDS", 0.1)

    async def go():
        early = await sd.detect_social_presence("slow.test", "Slow")
        await asyncio.sleep(0.8)             # the worker finishes in the background
        late = await sd.detect_social_presence("slow.test", "Slow")
        return early, late

    early, late = asyncio.run(go())
    assert not any(v.get("url") for v in early.values() if isinstance(v, dict))
    assert late["linkedin"]["url"].endswith("/company/x") and calls == ["slow.test"]
