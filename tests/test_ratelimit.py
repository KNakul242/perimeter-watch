"""Live-question protection on the public demo (D23)."""

from perimeter_watch.ratelimit import RateLimiter


def test_per_key_window():
    rl = RateLimiter(per_key=2, window_s=600, daily=100)
    assert rl.allow("a", now=0)[0] and rl.allow("a", now=1)[0]
    ok, reason = rl.allow("a", now=2)
    assert not ok and "minutes" in reason
    assert rl.allow("b", now=2)[0]  # another viewer is unaffected
    assert rl.allow("a", now=601)[0]  # window slides


def test_global_daily_cap():
    rl = RateLimiter(per_key=100, window_s=600, daily=3)
    for i in range(3):
        assert rl.allow(f"k{i}", now=i)[0]
    ok, reason = rl.allow("k9", now=10)
    assert not ok and "today" in reason
    assert rl.allow("k9", now=86_401)[0]  # new day
