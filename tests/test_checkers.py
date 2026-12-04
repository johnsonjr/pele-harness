import json
import math

import harness


def run(name, **a):
  return json.loads(harness.run_checker(name, a))


def test_voltage_drop():
  r = run("voltage_drop_1ph", current_a=10, length_m=50, r_ohm_per_km=7.41, voltage_v=230)
  assert math.isclose(r["drop_v"], 2 * 10 * 0.05 * 7.41)
  r = run("voltage_drop_3ph", current_a=100, length_m=100, r_ohm_per_km=0.2, x_ohm_per_km=0.08,
          power_factor=0.8, voltage_v=400)
  assert math.isclose(r["drop_v"], math.sqrt(3) * 100 * 0.1 * (0.2 * 0.8 + 0.08 * 0.6))


def test_affinity_beam_pw_sum():
  r = run("pump_affinity", speed_old=1450, speed_new=2900, flow=10, head=20, power=5)
  assert (r["flow"], r["head"], r["power"]) == (20, 80, 40)
  r = run("beam_ss_udl", w=10, span=6, e=200e9, i=1e-4)
  assert r["m_max"] == 45 and r["v_max"] == 30
  assert math.isclose(r["deflection_max"], 5 * 10 * 6**4 / (384 * 200e9 * 1e-4))
  r = run("present_worth", rate=0.1, cash_flows=[-100, 110])
  assert math.isclose(r["present_worth"], 0.0, abs_tol=1e-12)
  r = run("sum", values=[1, 2, 3], limit=5, comparator="<=")
  assert r["sum"] == 6 and r["ok"] is False


def test_units():
  assert math.isclose(run("unit_convert", value=1, **{"from": "in", "to": "mm"})["value"], 25.4)
  assert math.isclose(run("unit_convert", value=212, **{"from": "F", "to": "C"})["value"], 100)
  assert harness.run_checker("unit_convert", {"value": 1, "from": "m", "to": "kw"}).startswith("error")


def test_errors():
  assert harness.run_checker("nope", {}).startswith("error")
  assert harness.run_checker("compare", {"value": 1}).startswith("error")
  assert harness.run_checker("pump_affinity", {"speed_old": 0, "speed_new": 1}).startswith("error")
