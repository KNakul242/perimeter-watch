"""Live-question protection on the public demo (D23)."""

from perimeter_watch.ratelimit import RateLimiter


def test_per_key_window():
    rl = RateLimiter(per_key=2, window_s=600, daily=100)
    assert rl.allow("a", now=0)[0] and rl.allow("a", now=1)[0]
    ok, reason = rl.allow("a", now=2)
    assert not ok and "minutes" in reason
    assert rl.allow("b", now=2)[0]  # another viewer is unaffected
    assert rl.allow("a", now=601)[0]  # window slides


def test_daily_budget_is_tracked_not_blocking():
    # D70: the daily budget decides whether Cerebras is tried; it never blocks a question.
    rl = RateLimiter(per_key=100, window_s=600, daily=10)
    assert rl.remaining(now=0) == 10
    rl.charge(8, now=0)
    assert rl.remaining(now=1) == 2 and rl.allow("a", now=1)[0]
    rl.charge(5, now=2)
    assert rl.remaining(now=3) == 0 and rl.allow("b", now=3)[0]
    assert rl.remaining(now=86_401) == 10  # new day
