import harness


def test_six_hour_budget_boundaries():
  pc = harness.PhaseController(21600)
  assert pc.phase_at(0).name == "P0_probe"
  assert pc.phase_at(299).name == "P0_probe"  # P0 capped at 5 minutes
  assert pc.phase_at(301).name == "P1_plan"
  assert pc.phase_at(0.12 * 21600 + 1).name == "P2_draft"
  assert pc.phase_at(0.45 * 21600 + 1).name == "P3_optimize"
  assert pc.phase_at(0.65 * 21600 + 1).name == "P4_verify"
  assert pc.phase_at(0.88 * 21600 + 1).name == "P5_finalize"
  assert pc.phase_at(99999).name == "P5_finalize"


def test_short_budget_skips_plan():
  pc = harness.PhaseController(600)  # 12% = 72 s < 300 s cap
  assert pc.phase_at(10).name == "P0_probe"
  assert pc.phase_at(80).name == "P2_draft"


def test_untimed_is_draft():
  assert harness.PhaseController(None).phase_at(1e9).name == "P2_draft"


def test_advance_reports_once():
  pc = harness.PhaseController(21600)
  assert pc.advance(0).name == "P0_probe"
  assert pc.advance(10) is None
  assert pc.advance(400).name == "P1_plan"


def test_budget_levels():
  assert harness.budget_level("l0").critic_calls == 0
  assert harness.budget_level("bogus").name == "L1"
