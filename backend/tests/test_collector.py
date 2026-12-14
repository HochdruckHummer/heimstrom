"""Tests der Energieberechnung im Collector (ohne Datenbank).

    docker compose run --rm -v ./backend/tests:/app/tests collector python -m tests.test_collector
"""
from datetime import datetime, timedelta, timezone

from heimstrom.collector import compute

T0 = datetime(2030, 6, 1, 10, 0, tzinfo=timezone.utc)


def sample(t, pv=1000.0, grid=-200.0, bat=-300.0, soc=50.0, **counters):
    base = {"ts": t, "pv_w": pv, "grid_w": grid, "battery_w": bat, "soc_pct": soc,
            "pv_total_wh": None, "grid_import_total_wh": None, "grid_export_total_wh": None,
            "bat_charge_total_wh": None, "bat_discharge_total_wh": None}
    return base | counters


def counters(pv, imp, exp, ch, dis):
    return dict(pv_total_wh=pv, grid_import_total_wh=imp, grid_export_total_wh=exp,
                bat_charge_total_wh=ch, bat_discharge_total_wh=dis)


def test_normal_power_integration():
    # 15 min lang alle 10 s: 1000 W PV -> 250 Wh, 200 W Einspeisung -> 50 Wh, 300 W Ladung -> 75 Wh
    s = [sample(T0 + timedelta(seconds=10 * i)) for i in range(91)]
    buckets, gaps = compute(s, T0)
    b = buckets[T0]
    assert not gaps
    assert abs(b["pv_wh"] - 250) < 0.01, b
    assert abs(b["grid_export_wh"] - 50) < 0.01
    assert abs(b["bat_charge_wh"] - 75) < 0.01
    assert abs(b["house_wh"] - (250 - 50 - 75)) < 0.01


def test_gap_filled_from_counters():
    before = sample(T0, **counters(1_000_000, 500_000, 200_000, 100_000, 90_000))
    after = sample(T0 + timedelta(days=5),
                   **counters(1_150_000, 540_000, 260_000, 130_000, 118_000))
    buckets, gaps = compute([before, after], T0)
    assert not buckets
    g = gaps[0]
    assert g["duration_s"] == 5 * 86400
    assert (g["pv_wh"], g["grid_import_wh"], g["grid_export_wh"]) == (150_000, 40_000, 60_000)
    assert (g["bat_charge_wh"], g["bat_discharge_wh"]) == (30_000, 28_000)
    # Haushalt = PV + Bezug - Einspeisung + Entladung - Ladung
    assert g["house_wh"] == 150_000 + 40_000 - 60_000 + 28_000 - 30_000
    assert "nachgetragen" in g["note"] and "teilweise" not in g["note"]


def test_gap_partial_counters():
    before = sample(T0, pv_total_wh=1000.0)
    after = sample(T0 + timedelta(hours=3), pv_total_wh=4000.0)
    _, gaps = compute([before, after], T0)
    assert gaps[0]["pv_wh"] == 3000
    assert "teilweise" in gaps[0]["note"] and "Netzbezug" in gaps[0]["note"]


def test_gap_without_counters_is_noted():
    _, gaps = compute([sample(T0), sample(T0 + timedelta(hours=1))], T0)
    assert gaps[0]["pv_wh"] == 0 and "Daten fehlen" in gaps[0]["note"]


def test_counter_reset_is_ignored():
    before = sample(T0, **counters(5000, 0, 0, 0, 0))
    after = sample(T0 + timedelta(hours=1), **counters(100, 10, 0, 0, 0))   # PV-Zähler zurückgesetzt
    _, gaps = compute([before, after], T0)
    assert gaps[0]["pv_wh"] == 0 and gaps[0]["grid_import_wh"] == 10
    assert "teilweise" in gaps[0]["note"] and "es fehlen PV" in gaps[0]["note"]


def test_implausible_counter_jump_is_ignored():
    before = sample(T0, pv_total_wh=0.0)
    after = sample(T0 + timedelta(hours=1), pv_total_wh=10_000_000.0)  # 10 MWh in 1 h
    _, gaps = compute([before, after], T0)
    assert gaps[0]["pv_wh"] == 0


def test_short_gap_below_threshold_uses_power_capped():
    # 90 s Abstand: noch keine Lücke, Leistung zählt höchstens 60 s
    buckets, gaps = compute([sample(T0), sample(T0 + timedelta(seconds=90))], T0)
    assert not gaps and abs(buckets[T0]["pv_wh"] - 1000 * 60 / 3600) < 0.01


def test_pairs_before_window_are_skipped():
    s = [sample(T0 - timedelta(seconds=10)), sample(T0), sample(T0 + timedelta(seconds=10))]
    buckets, _ = compute(s, T0)
    assert list(buckets) == [T0] and abs(buckets[T0]["pv_wh"] - 1000 * 10 / 3600) < 0.01


if __name__ == "__main__":
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_")]
    for name, fn in tests:
        fn()
        print("ok  ", name)
    print(f"{len(tests)} Tests bestanden")
