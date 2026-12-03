"""Shaper and link probe over loopback. These check the mechanism only. The runbook 3.4
acceptance (±5 % goodput, ±2 ms RTT) is measured on the Sparks and is not claimed here."""
import json
import time

import pytest

from tests.conftest import load_tool

shaper = load_tool("shaper")
linkprobe = load_tool("linkprobe")


def test_profiles_exist_with_expected_shape():
    P = shaper.PROFILES
    assert set(P) == {"local", "10g", "1g", "home100m40ms", "home20u100d60ms"}
    assert P["local"].up_bps is None and P["local"].rtt_ms == 0
    assert P["home100m40ms"].up_bps == P["home100m40ms"].down_bps == 100 * shaper.MBIT
    assert P["home100m40ms"].rtt_ms == 40
    h = P["home20u100d60ms"]
    assert h.up_bps == 20 * shaper.MBIT and h.down_bps == 100 * shaper.MBIT and h.rtt_ms == 60


def test_token_bucket_with_fake_clock():
    now = [0.0]
    slept = []

    def sleep(d):
        slept.append(d)
        now[0] += d

    tb = shaper.TokenBucket(rate=1000.0, burst=100.0, clock=lambda: now[0], sleep=sleep)
    assert tb.consume(100) == 0.0          # burst passes at once
    w = tb.consume(500)                    # 500 bytes at 1000 B/s
    assert w == pytest.approx(0.5)
    now[0] += 1.0                          # idle refills only up to the burst
    assert tb.consume(100) == 0.0
    assert tb.consume(100) == pytest.approx(0.1)


def test_unshaped_bucket_never_waits():
    assert shaper.TokenBucket(None).consume(10**9) == 0.0


@pytest.fixture
def server():
    srv = linkprobe.Server("127.0.0.1", 0)
    addr = srv.start()
    yield addr
    srv.stop()


def test_linkprobe_loopback_unshaped(server, tmp_path):
    res = linkprobe.probe(server, "127.0.0.1", sizes_mb=(1, 2), reps=3, size_unit=100_000)
    assert res["rtt_ms"]["n"] == 3 and res["rtt_ms"]["median"] > 0
    assert set(res["goodput"]) == {"1MB", "2MB"}
    g = res["goodput"]["2MB"]
    assert g["bytes"] == 200_000 and g["up_mbps"]["n"] == 3 and g["down_mbps"]["median"] > 0
    out = tmp_path / "links_measured.json"
    linkprobe.merge_into(out, "spark1", "spark2", res, {"reps": 3})
    linkprobe.merge_into(out, "spark1", "spark3", res, {"reps": 3})
    data = json.loads(out.read_text())
    assert data["schema"] == linkprobe.SCHEMA and set(data["pairs"]) == {"spark1|spark2", "spark1|spark3"}
    with pytest.raises(ValueError):
        linkprobe.merge_into(out, "10.0.0.1", "spark2", res, {})   # addresses never go in the file


def test_shaper_rate_and_delay_on_loopback(server):
    """Through a 16 Mbit/s up / 40 Mbit/s down shaper with 40 ms added RTT, the probe sees roughly
    those values. Loose bounds: loopback inside a busy CI container, not the Spark acceptance."""
    prof = shaper.custom(up_mbps=16, down_mbps=40, rtt_ms=40)
    sh = shaper.Shaper(prof, "127.0.0.1", 0, server)
    addr = sh.start()
    try:
        res = linkprobe.probe(addr, "127.0.0.1", sizes_mb=(1,), reps=3, size_unit=400_000)
    finally:
        sh.stop()
    rtt = res["rtt_ms"]["median"]
    assert 38 <= rtt <= 80, rtt
    up = res["goodput"]["1MB"]["up_mbps"]["median"]
    down = res["goodput"]["1MB"]["down_mbps"]["median"]
    # 400 kB at 16 Mbit/s is 0.2 s + one 40 ms RTT for the ack: goodput below the rate, same order
    assert 8 <= up <= 16.5, up
    assert 15 <= down <= 41, down
    assert down > up                                # asymmetry is kept


def test_refuses_wildcard_bind():
    with pytest.raises(Exception):
        linkprobe.Server("0.0.0.0", 47100)
    with pytest.raises(Exception):
        shaper.Shaper(shaper.PROFILES["local"], "0.0.0.0", 47100, ("127.0.0.1", 1))
