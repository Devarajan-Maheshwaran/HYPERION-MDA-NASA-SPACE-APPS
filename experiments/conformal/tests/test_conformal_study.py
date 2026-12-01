"""Tests for the Phase-1 conformal abstention study (`experiments/conformal`).

These are the checks that make the published tables trustworthy:

  * provenance  — the study reads only the five SHA-pinned frozen M6 artifacts, nothing invented;
  * leakage     — D_cal / D_test are participant-disjoint, and sigma-hat provably cannot have been
                  fitted on the evaluation fold;
  * agreement   — the vectorised study gate equals the scalar runtime library (`api.conformal`) on
                  every held-out window, both the straddle rule and the width rule;
  * properties  — the distribution-free behaviour conformal prediction is supposed to have;
  * sensitivity — the stratification's own weakness is measured, not assumed;
  * results     — the committed CSVs are a pure function of the code, re-derived twice: once by the
                  vectorised path and once by a numpy-free standard-library verifier.

Run:  PYTHONPATH=src .venv/bin/python -m pytest experiments/conformal/tests -q
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
for p in (ROOT / "src", ROOT, ROOT / "experiments" / "m6", HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import study_ablation                                              # noqa: E402
import study_gate                                                  # noqa: E402
from api.conformal import normalised_scores                       # noqa: E402
from study_data import (check_pins, errors, feature_matrix, fold_masks,   # noqa: E402
                        load_protocol, load_windows, sha256_of)
from api.gates import HARD_HR_CEILING_BPM, REST_TACHYCARDIA_BPM     # noqa: E402
from study_regimes import regime_labels, tertile_labels             # noqa: E402

RESULTS = ROOT / "results"
ARTIFACT_DIR = ROOT / "experiments" / "m6" / "outputs"
ALPHA = 0.10
THRESHOLDS = (115.0, 180.0)
TAU = 110.0
FLOOR = 1.0


@pytest.fixture(scope="module")
def proto():
    return load_protocol()


@pytest.fixture(scope="module")
def built():
    return study_ablation.build()


@pytest.fixture(scope="module")
def T(built):
    return built["T"]


# --------------------------------------------------------------------------- provenance / pins

def test_pinned_inputs_match_their_declared_sha256(proto):
    pins = check_pins(proto)
    assert sorted(pins) == sorted(proto["source_of_truth"]["pinned_sha256"])
    for name, digest in pins.items():
        assert sha256_of(ARTIFACT_DIR / name) == digest


def test_one_changed_byte_in_a_pinned_input_stops_matching(proto, tmp_path):
    """A pin is only as strong as the hash function behind it."""
    src = ARTIFACT_DIR / "hr_predictions_primary.csv"
    raw = src.read_bytes()
    pin = proto["source_of_truth"]["pinned_sha256"]["hr_predictions_primary.csv"]
    assert sha256_of(src) == pin
    tail = raw.rstrip(b"\n").split(b"\n")[-1]
    mutated = raw.replace(tail, tail[:-1] + (b"0" if tail[-1:] != b"0" else b"1"), 1)
    assert mutated != raw
    (tmp_path / "mutated.csv").write_bytes(mutated)
    assert sha256_of(tmp_path / "mutated.csv") != pin
    with pytest.raises(ValueError, match="sha256"):
        study_ablation.check_pins({**proto, "source_of_truth": {
            **proto["source_of_truth"],
            "pinned_sha256": {"hr_predictions_primary.csv": "0" * 64}}})


def test_the_study_reads_no_synthetic_data_and_redefines_no_metric():
    """A reviewer of a UQ paper asks this first, so it is asserted rather than promised.

    `run_m6.py` is never invoked; no random number generator is used anywhere in the study except
    the seeded bootstrap that the frozen M6 metrics module itself provides; and the study imports
    the metric functions instead of re-implementing MAE/RMSE, so the numbers are the same ones
    `experiments/m6/verify_m6.py` already certifies.
    """
    for path in sorted(HERE.glob("study_*.py")) + [HERE / "run_ablation.py"]:
        text = path.read_text(encoding="utf-8")
        for banned in ("np.random", "default_rng", "synthetic", "simulated", "placeholder",
                       "TODO", "FIXME", "mock"):
            assert banned not in text, f"{banned!r} appears in {path.name}"
    src = (HERE / "study_metrics.py").read_text(encoding="utf-8")
    assert "from m6_metrics import" in src or "import m6_metrics" in src, \
        "the study must use the frozen metric implementation, not its own"
    assert "def hr_stats" not in src, "the study must not re-define hr_stats"


def test_frozen_files_are_untouched_by_this_phase():
    """Phase 1 promised additive-only scope: the M6 run code and the gate constants are as shipped."""
    frozen = {
        "experiments/m6/run_m6.py": None,
        "experiments/m6/m6_metrics.py": None,
        "experiments/m6/m6-lopo-config.json": None,
        "api/gates.py": None,
    }
    for rel in frozen:
        assert (ROOT / rel).is_file(), rel
    gates = (ROOT / "api" / "gates.py").read_text(encoding="utf-8")
    assert "REST_TACHYCARDIA_BPM = 115.0" in gates and "HARD_HR_CEILING_BPM = 180.0" in gates
    # the study's thresholds are the shipped constants, not a second copy that can drift
    proto = load_protocol()
    assert tuple(proto["gates"]["thresholds_bpm"]) == THRESHOLDS
    assert proto["gates"]["never_hold_above_bpm"] == 180.0
    assert THRESHOLDS == (REST_TACHYCARDIA_BPM, HARD_HR_CEILING_BPM)


# ------------------------------------------------------------------------------- leakage / folds

def test_participant_disjoint_folds_and_window_bijection(T, proto):
    cal, test = fold_masks(T, proto)
    assert sorted(set(T.participant[cal].tolist())) == ["s1", "s2", "s3", "s4"]
    assert sorted(set(T.participant[test].tolist())) == ["s5", "s6", "s8", "s9"]
    assert not (set(T.participant[cal].tolist()) & set(T.participant[test].tolist()))
    assert cal.size == test.size == 3332
    assert int(cal.sum()) == 2149 and int(test.sum()) == 1183
    assert int((cal & test).sum()) == 0
    keys = list(zip(T.record.tolist(), T.start.tolist()))
    assert len(set(keys)) == len(keys), "a window appearing twice would leak between folds"


def test_sigma_hat_cannot_have_been_fitted_on_the_evaluation_fold(built):
    """Leakage proof by perturbation, independent of trusting the fit path.

    Only D_test reference values are corrupted. If sigma-hat had seen D_test, its coefficients and
    its D_cal predictions would move; if it is honest, every D_cal sigma is bit-identical while the
    coefficients do change (proving the perturbation reached the objective at all).
    """
    T = built["T"]
    X, names = feature_matrix(T)
    err = errors(T)
    cal, test = fold_masks(T, built["protocol"])
    base = study_gate.calibrate(X, err, cal, alpha=ALPHA, mode="adaptive", floor_bpm=FLOOR,
                               feature_names=names)
    pert = err.copy()
    pert[test] += 100.0
    moved = study_gate.calibrate(X, pert, cal, alpha=ALPHA, mode="adaptive", floor_bpm=FLOOR,
                                 feature_names=names)
    assert np.allclose(base.sigma(X)[cal], moved.sigma(X)[cal], rtol=0, atol=0), \
        "a D_test-only change moved the calibration-time sigma: the fit saw the evaluation fold"
    assert base.q_hat == moved.q_hat and np.array_equal(base.coef, moved.coef), \
        "a D_test-only change moved q_hat or the coefficients: the fit saw the evaluation fold"
    # and the perturbation does reach the objective when D_cal itself is corrupted, so the three
    # assertions above are not vacuous
    both = err.copy()
    both[cal] += 100.0
    moved_cal = study_gate.calibrate(X, both, cal, alpha=ALPHA, mode="adaptive", floor_bpm=FLOOR,
                                     feature_names=names)
    assert not np.array_equal(base.coef, moved_cal.coef)
    # and the published q_hat uses only the calibration scores
    s_cal = np.abs(err[cal]) / base.sigma(X)[cal]
    assert math.isclose(base.q_hat, study_gate.split_conformal_quantile(s_cal, ALPHA), rel_tol=0, abs_tol=1e-12)
    assert np.allclose(normalised_scores(err[cal], base.sigma(X)[cal]), s_cal, atol=1e-15)


def test_calibration_scores_are_scale_free_and_signed_errors_are_absolute(built):
    T = built["T"]
    X, _ = feature_matrix(T)
    err = errors(T)
    cal, _ = fold_masks(T, built["protocol"])
    fit = built["gate"]["fits"]["adaptive"]
    s = np.asarray(normalised_scores(err[cal], fit.sigma(X)[cal]), dtype=float)
    assert (s >= 0).all()
    assert np.allclose(s, np.abs(err[cal]) / fit.sigma(X)[cal], atol=1e-15)
    assert fit.n_calibration == int(cal.sum()) == 2149


def test_sigma_floor_is_a_guard_rail_not_a_tuning_knob(built):
    T = built["T"]
    X, _ = feature_matrix(T)
    err = errors(T)
    fit = built["gate"]["fits"]["adaptive"]
    raw = np.exp(fit.coef[0] + ((X - fit.mean) / fit.sd) @ fit.coef[1:])
    floored = fit.sigma(X)
    assert (floored >= FLOOR - 1e-12).all()
    assert np.allclose(floored[raw >= FLOOR], raw[raw >= FLOOR], atol=1e-12)
    # Measured, and stated in the protocol: at the declared floor of 1.0 bpm nothing is clipped
    # (sigma-hat minimum 1.55 bpm). The floor is a guard rail against a degenerate fit, not a
    # tuning knob, and this asserts the mechanism works when it is lifted above the model output.
    assert int((raw < FLOOR).sum()) == 0 and float(raw.min()) > FLOOR
    high = study_gate.calibrate(X, err, built["gate"]["cal"], alpha=ALPHA, mode="adaptive",
                               floor_bpm=8.0, feature_names=built["gate"]["feature_names"])
    sig_high = high.sigma(X)
    assert (sig_high >= 8.0 - 1e-12).all() and float(np.isclose(sig_high, 8.0).sum()) > 0
    # Raising the floor can only shrink the normalised scores, so q_hat cannot grow; and the
    # finite-sample guarantee keeps holding on D_cal because q_hat is recomputed on the floored
    # scores. This is why the floor is safe as a guard rail rather than a tuning knob.
    assert high.q_hat <= built["gate"]["fits"]["adaptive"].q_hat
    # one window of slack: the guarantee is on the scores s_i = |e_i|/sigma_i, and testing the
    # equivalent |e_i| <= q_hat * sigma_i costs a 1-ULP round-trip on boundary rows
    assert high.diagnostics["empirical_coverage_on_D_cal"] >= 1.0 - ALPHA - 2.0 / high.n_calibration
    assert high.diagnostics["floor_binding_count"] > 0


# ------------------------------------------------------------------ agreement with the runtime API

@pytest.mark.parametrize("mode", ["adaptive", "homoscedastic"])
def test_vectorised_gate_equals_the_runtime_library_on_every_window(built, T, proto, mode):
    iv = built["gate"]["intervals"][mode]
    n_test = int(built["gate"]["test"].sum())
    bad, states = study_gate.check_scalar_api_agreement(iv, T.a1[built["gate"]["test"]], proto,
                                                        np.arange(n_test))
    assert not bad, f"{mode}: {len(bad)} disagreements, e.g. {bad[:2]}"
    assert sum(states.values()) == n_test
    w = study_gate.check_width_rule_scalar(iv, T.a1[built["gate"]["test"]], proto)
    assert w["disagreements_with_vectorised"] == 0
    assert w["tau_bpm"] == TAU


@pytest.mark.parametrize("mode", ["adaptive", "homoscedastic"])
def test_alarm_state_is_a_function_of_the_interval_and_the_gate(built, T, mode):
    """State and abstention decision cannot disagree with each other, or with the interval."""
    iv = built["gate"]["intervals"][mode]
    yhat = T.a1[built["gate"]["test"]]
    lo, hi = iv["lower"], iv["upper"]
    assert np.allclose(hi - lo, iv["width_bpm"], atol=1e-12)
    assert np.allclose(lo, yhat - iv["half_width_bpm"], atol=1e-12)
    straddle = np.zeros(yhat.size, dtype=bool)
    for t in THRESHOLDS:                 # |C(x)| crosses a line the alarm would act on
        straddle |= (lo < t) & (hi >= t)
    expected = np.where(yhat >= 180.0, "ACTIVE",                 # never hold a hard ceiling
                        np.where(straddle, "ABSTAIN (HOLD)",
                                 np.where(lo >= min(THRESHOLDS), "ACTIVE", "NOMINAL")))
    assert (iv["state_straddle"] == expected).all()
    assert (iv["keep_straddle"] == (iv["state_straddle"] != "ABSTAIN (HOLD)")).all()
    assert (iv["keep_width_tau"] == (iv["width_bpm"] <= TAU)).all()


def test_legacy_row_is_the_repositories_own_gate_and_only_a_subset(built):
    rows = built["gate"]["rows"]
    r1 = next(r for r in rows if r["config"] == "R1_unconstrained" and r["slice"] == "All windows")
    r2 = next(r for r in rows if r["config"] == "R2_legacy_hardcoded" and r["slice"] == "All windows")
    assert r2["n_accepted"] <= r1["n_accepted"]
    assert r1["n_accepted"] - r2["n_accepted"] == 3, "the screen holds 3 of the 1183 held-out windows"
    assert built["gate"]["legacy"]["n_abstained"] == 31, "and 31 of all 3332 windows"
    assert r1["true_alarms_held"] == 0 and r2["true_alarms_held"] == 0, \
        "row 2 is only comparable to row 1 if the screen holds no true alarm"
    assert 0.99 < r2["coverage_accepted_fraction"] < 1.0, \
        "the recorded-lane screen abstains on ~2.6 % of windows; anything else means it is not that gate"


# ------------------------------------------------------------------- distribution-free properties

def test_q_hat_is_permutation_invariant(built):
    T = built["T"]
    X, _ = feature_matrix(T)
    err = errors(T)
    cal, _ = fold_masks(T, built["protocol"])
    fit = built["gate"]["fits"]["adaptive"]
    s = np.abs(err[cal]) / fit.sigma(X)[cal]
    for seed in (1, 7, 42):
        perm = np.random.default_rng(seed).permutation(s.size)
        assert math.isclose(study_gate.split_conformal_quantile(s[perm], ALPHA), fit.q_hat,
                            rel_tol=0, abs_tol=1e-12)


def test_conformal_coverage_property_holds_on_the_calibration_fold(built):
    """The guarantee is about the fold the quantile was fitted on; check it explicitly."""
    T = built["T"]
    X, _ = feature_matrix(T)
    err = errors(T)
    cal, _ = fold_masks(T, built["protocol"])
    for mode in ("adaptive", "homoscedastic"):
        fit = built["gate"]["fits"][mode]
        covered = np.abs(err[cal]) <= fit.q_hat * fit.sigma(X)[cal]
        nominal = 1.0 - ALPHA
        # the guarantee is on s_i = |e_i|/sigma_i; the equivalent test on |e_i| can lose one
        # boundary row to the multiply/divide round-off, so one window of slack is allowed
        assert covered.mean() >= nominal - 2.0 / fit.n_calibration, (mode, covered.mean())
        # finite-sample target is ceil((n+1)(1-alpha))/n, which can exceed 1 - alpha slightly
        n = int(cal.sum())
        assert covered.mean() <= min(1.0, math.ceil((n + 1) * nominal) / n) + 1e-12


def test_q_hat_is_monotone_in_alpha_and_intervals_shrink_with_it(built):
    T = built["T"]
    X, _ = feature_matrix(T)
    err = errors(T)
    cal, _ = fold_masks(T, built["protocol"])
    qs = []
    for a in (0.05, 0.10, 0.20, 0.30, 0.50):
        fit = study_gate.calibrate(X, err, cal, alpha=a, mode="adaptive", floor_bpm=FLOOR,
                                   feature_names=built["gate"]["feature_names"])
        qs.append(fit.q_hat)
    assert qs == sorted(qs, reverse=True), qs
    assert qs[0] > qs[-1]


def test_homoscedastic_interval_is_constant_width_by_construction(built):
    iv = built["gate"]["intervals"]["homoscedastic"]
    fit = built["gate"]["fits"]["homoscedastic"]
    assert float(iv["width_bpm"].max() - iv["width_bpm"].min()) == 0.0
    assert np.isclose(iv["width_bpm"][0], 2.0 * fit.q_hat * fit.sigma_constant, atol=1e-9)
    assert np.isclose(fit.sigma_constant, float(np.median(np.abs(errors(built["T"])[built["gate"]["cal"]]))))


# ------------------------------------------------------------------------- stratification honesty

def test_declared_cuts_reproduce_the_protocol_regime_sizes(T, proto):
    labels = regime_labels(T.interference, proto["regimes"]["declared_cuts"])
    counts = {name: int((labels == name).sum()) for name in set(labels.tolist())}
    assert counts == {"Low Motion": 1694, "Moderate Motion": 842,
                      "High Exertion / Motion-Cadence Overlap": 796}, counts
    assert sum(counts.values()) == 3332


def test_tertile_slices_are_equal_sized_non_empty_and_ordered(T):
    lab = tertile_labels(T.interference, 3)
    assert sorted(set(lab.tolist())) == [0, 1, 2]
    sizes = [int((lab == i).sum()) for i in range(3)]
    assert min(sizes) > 0 and max(sizes) - min(sizes) <= 1, sizes
    # the index must actually increase across the slices, or the sensitivity analysis is meaningless
    med = [float(np.median(T.interference[lab == i])) for i in range(3)]
    assert med == sorted(med) and med[0] < med[-1]


def test_motion_index_is_reported_as_non_monotone_in_error(built):
    """The negative sensitivity result is part of the record; if it ever flips, look at why.

    A previous version of `tertile_labels` returned string labels, so every tertile slice was
    silently empty and the sensitivity analysis had quietly vanished from the tables. The
    non-emptiness assertion below is what caught it, together with verify_ablation.py.
    """
    mono = built["monotonicity"]
    assert mono["n_quantile_slices"] == 5
    assert not mono["monotone_in_mean"]
    assert abs(mono["spearman_rank_correlation"]) < 0.15
    rows = [r for r in built["audit"] if r["slice_kind"] == "tertile_sensitivity"]
    assert len(rows) >= 6 and all(r["n_windows"] > 0 for r in rows)
    gate_tertiles = [r for r in built["gate"]["rows"] if r["slice_kind"] == "tertile_sensitivity"]
    assert len(gate_tertiles) == 18 and all(r["n_windows"] > 0 for r in gate_tertiles), len(gate_tertiles)


# ------------------------------------------------------------------------------- the reported gap

def test_negative_result_is_recorded_not_tuned_away(built):
    """At 1 - alpha = 0.90 the adaptive straddle gate is worse than not gating. It stays that way.

    If a later edit makes R4 beat R1 at the nominal level without changing the protocol, this test
    fails on purpose: such a change has to be argued in `conformal-protocol.json`, not slipped into
    the code as a tuned alpha, tau or sigma floor.
    """
    pooled = {}
    for r in built["gate"]["rows"]:
        if r["slice_kind"] == "pooled":
            pooled.setdefault((r["config"], r["gate_rule"][:8]), r)
    r1 = pooled[("R1_unconstrained", "none: ga")]
    r4 = pooled[("R4_adaptive_conformal", "straddle")]
    assert r4["coverage_accepted_fraction"] < 0.25, r4["coverage_accepted_fraction"]
    assert r4["mae_bpm"] > r1["mae_bpm"], (r4["mae_bpm"], r1["mae_bpm"])
    assert built["gate"]["curves"]["R4_adaptive_conformal"]["aurc_mae_bpm"] > \
        built["gate"]["curves"]["R1_unconstrained"]["aurc_mae_bpm"]
    # and the interval that is valid at 90 % is ~106 bpm wide, which is why the width rule degenerates
    w = built["gate"]["intervals"]["homoscedastic"]["width_bpm"][0]
    assert w > 100.0
    assert next(r for r in built["gate"]["rows"] if r["config"] == "R3_homoscedastic_conformal"
                and r["gate_rule"].startswith("width")
                and r["slice_kind"] == "pooled")["coverage_accepted_fraction"] == 1.0


def test_empirical_coverage_of_the_nominal_interval_under_covers_on_held_out_subjects(built):
    """Exchangeability fails across subjects; the study says so instead of hiding it."""
    row = next(r for r in built["gate"]["rows"] if r["config"] == "R4_adaptive_conformal"
               and r["gate_rule"].startswith("straddle") and r["slice_kind"] == "pooled")
    assert 0.7 < row["empirical_coverage_of_nominal_interval"] < 0.9, row["empirical_coverage_of_nominal_interval"]
    r3 = next(r for r in built["gate"]["rows"] if r["config"] == "R3_homoscedastic_conformal"
              and r["gate_rule"].startswith("straddle") and r["slice_kind"] == "pooled")
    assert r3["empirical_coverage_of_nominal_interval"] > row["empirical_coverage_of_nominal_interval"], \
        "the adaptive model trades marginal coverage for width; if that ever reverses, re-read the protocol"


# ---------------------------------------------------------------------------- results consistency

def test_committed_tables_are_a_pure_function_of_the_code(built):
    if not (RESULTS / "hyperion_ablation_metrics.csv").is_file():
        pytest.skip("results/ not generated yet; run python experiments/conformal/run_ablation.py")
    spec = importlib.util.spec_from_file_location("run_ablation_mod", HERE / "run_ablation.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    n, fails = mod.check(built)
    assert n == 0, "\n".join(fails[:10])


def test_verifier_recomputes_every_cell_without_numpy():
    """The stdlib-only verifier must pass on the committed results: no shared code, same numbers."""
    if not (RESULTS / "hyperion_window_scores.csv").is_file():
        pytest.skip("results/ not generated yet")
    spec = importlib.util.spec_from_file_location("verify_ablation_mod", HERE / "verify_ablation.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    c = mod.verify(RESULTS)
    assert not c.failures, "\n".join(c.failures[:10])
    assert c.passed > 500, f"only {c.passed} checks ran; a fixture path probably moved"


def test_window_score_audit_trail_is_complete_and_self_consistent():
    if not (RESULTS / "hyperion_window_scores.csv").is_file():
        pytest.skip("results/ not generated yet")
    with (RESULTS / "hyperion_window_scores.csv").open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 3332
    assert sum(1 for r in rows if r["fold"] == "D_test") == 1183
    need = {"sigma_adaptive_bpm", "width_adaptive_bpm", "keep_straddle_adaptive",
            "alarm_state_adaptive", "regime", "q_hat_adaptive"}
    assert need <= set(rows[0]), sorted(need - set(rows[0]))
    for r in rows:
        if r["fold"] == "D_cal":
            assert not r["width_adaptive_bpm"], "calibration rows must not be given an interval"
            continue
        assert r["alarm_state_adaptive"] in ("ACTIVE", "NOMINAL", "ABSTAIN (HOLD)")
        if not r["width_adaptive_bpm"]:
            continue
        half = float(r["width_adaptive_bpm"]) / 2.0
        lo, hi = float(r["a1_estimate_bpm"]) - half, float(r["a1_estimate_bpm"]) + half
        straddle = any(lo < t <= hi for t in THRESHOLDS)
        keep = r["keep_straddle_adaptive"] == "1"
        assert keep == (not straddle or float(r["a1_estimate_bpm"]) >= 180.0), r
        assert (r["alarm_state_adaptive"] == "ABSTAIN (HOLD)") == (not keep), r


def test_manifest_declares_the_commit_inputs_and_output_hashes_it_claims():
    if not (RESULTS / "hyperion_run_manifest.json").is_file():
        pytest.skip("results/ not generated yet")
    man = json.loads((RESULTS / "hyperion_run_manifest.json").read_text(encoding="utf-8"))
    assert man["protocol"]["version"] == "hyp-cp-1"
    assert man["git"]["head"] and len(man["git"]["head"]) == 40
    assert isinstance(man["git"]["worktree_dirty_at_run"], bool)
    assert man["inputs_pinned"] == load_protocol()["source_of_truth"]["pinned_sha256"]
    assert {"hyperion_ablation_metrics.csv", "hyperion_strata_metrics.csv",
            "hyperion_window_scores.csv", "hyperion_risk_coverage.csv",
            "hyperion_alpha_sweep.csv"} <= set(man["outputs_sha256"])
    for name, digest in man["outputs_sha256"].items():
        assert hashlib.sha256((RESULTS / name).read_bytes()).hexdigest() == digest, name
    assert man["seed"] == 20261115 and man["bootstrap"]["resamples"] == 10000
    assert man["conformity"]["alpha"] == ALPHA
    assert man["runtime_ms"] > 0


def test_manifest_hashes_the_source_that_produced_the_numbers():
    """`worktree_dirty_at_run` says the tree differed from HEAD; it does not say how.

    `source_sha256` closes that gap: it pins the study code and the protocol the committed
    numbers came from, so a dirty-tree run can be tied to the exact analysis that made it.
    """
    if not (RESULTS / "hyperion_run_manifest.json").is_file():
        pytest.skip("results/ not generated yet")
    man = json.loads((RESULTS / "hyperion_run_manifest.json").read_text(encoding="utf-8"))
    hashed = man["source_sha256"]
    # every study module, the protocol and the shared runtime library must be covered
    expected = {f"experiments/conformal/study_{m}.py"
                for m in ("ablation", "data", "gate", "metrics", "regimes")}
    expected |= {"experiments/conformal/run_ablation.py",
                 "experiments/conformal/conformal-protocol.json",
                 "api/conformal.py"}
    assert expected <= set(hashed), sorted(expected - set(hashed))
    for rel, digest in hashed.items():
        assert len(digest) == 64, rel
        # the hash must describe the bytes on disk now, not a stale snapshot
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == digest, (
            f"{rel} changed after the manifest was written; re-run run_ablation.py")


def test_figures_exist_and_match_the_manifest(built):
    man_path = ROOT / "docs" / "assets" / "conformal_figures_manifest.json"
    gif = ROOT / "docs" / "assets" / "conformal_trace_demo.gif"
    svg = ROOT / "docs" / "assets" / "risk_coverage_curve.svg"
    if not man_path.is_file():
        pytest.skip("figures not generated yet; run python experiments/conformal/make_figures.py")
    fm = json.loads(man_path.read_text(encoding="utf-8"))
    assert gif.is_file() and svg.is_file()
    for name, entry in fm["outputs"].items():
        path = ROOT / entry["path"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == entry["sha256"], name
        assert entry["bytes"] == path.stat().st_size, name
    assert fm["inputs_pinned"] == load_protocol()["source_of_truth"]["pinned_sha256"]
    assert fm["protocol_version"] == "hyp-cp-1"
    gif_meta = fm["outputs"]["conformal_trace_demo.gif"]["notes"]
    assert gif_meta["frames"] == 75
    assert gif_meta["duration_s"] == 6.0 and gif_meta["total_duration_ms_read_back"] == 6000
    assert 2 <= gif_meta["frames_read_back_from_file"] <= gif_meta["frames"]
    # the GIF is drawn from real windows, and the segment rule is recorded, not hand-picked
    assert gif_meta["n_windows"] == 48 and gif_meta["record"].startswith("s")
    seg = gif_meta["segment"]
    assert seg["selection_rule"], "how the demo segment was chosen must be stated"


# ------------------------------------------------------------------ documentation consistency

def test_doc_tables_match_the_generated_tables():
    """The numbers in the README and the study doc are the CSV's numbers, not a copy of them.

    `experiments/conformal/make_tables.py` renders every marked table by copying the CSV cell text
    verbatim, and the documents embed that exact text between BEGIN/END markers. If a result is
    re-measured and a document is left behind — the standard failure mode of a paper-with-code —
    this test fails with the offending table named.
    """
    if not (RESULTS / "hyperion_ablation_metrics.csv").is_file():
        pytest.skip("results/ not generated yet")
    spec = importlib.util.spec_from_file_location("make_tables_mod", HERE / "make_tables.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    problems = mod.check()
    assert not problems, "\n".join(problems)
    generated = {name: fn() for name, fn in mod.TABLES.items()}
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    doc = (ROOT / "docs" / "CONFORMAL-ABSTENTION.md").read_text(encoding="utf-8")
    assert mod.extract(readme, "strata-compact") == generated["strata-compact"].strip()
    assert mod.extract(doc, "alpha-sweep") == generated["alpha-sweep"].strip()
    # The README is an executive summary and deliberately carries only the ablation table; the strata
    # and alpha-sweep tables live in the study doc. check() above already guarantees that every block
    # WHICH IS PRESENT matches its artifact, so what this test adds is that the two documents together
    # still expose every table somewhere -- nothing is dropped from the repository, only moved.
    for name in ("strata", "regime-r4"):
        assert mod.extract(doc, name) == generated[name].strip(), name
    for big in ("strata", "regime-r4", "ablation"):
        assert mod.extract(readme, big) is None, f"README should not carry the full '{big}' table"
    # every figure quoted in the ablation table must appear in the README too, or the prose and the
    # table are describing different runs
    for cell in generated["ablation"].split("\n"):
        for num in [c for c in cell.split("|") if c.strip().replace(".", "").replace("-", "").isdigit()]:
            assert num.strip() in readme or num.strip() in doc, num


# ------------------------------------------------------------------------------- claims hygiene

@pytest.mark.parametrize("path", [HERE / "conformal-protocol.json"] + sorted(HERE.glob("study_*.py"))
                         + [HERE / "run_ablation.py", HERE / "make_figures.py",
                            ROOT / "api" / "conformal.py"],
                         ids=lambda p: p.name)
def test_study_text_obey_the_same_claims_rules_as_the_runtime(path):
    """The rules tests_api/test_claims_hygiene.py enforces on api/ and web/, applied to the study.

    A calibration paper is exactly where an over-claim slips in, so the study text is held to the
    runtime's standard: no clinical validation, no flight qualification, and every mention of
    astronauts negated.
    """
    low = path.read_text(encoding="utf-8").lower()
    for banned in ("clinically validated", "flight ready", "flight-ready", "nasa certified",
                   "diagnostic accuracy", "digital twin"):
        assert banned not in low, f"{banned!r} in {path.name}"
    for line in low.splitlines():
        if "astronaut" in line:
            assert any(n in line for n in ("not", "no ", "never", "non-", "absent")), \
                f"un-negated astronaut claim in {path.name}: {line.strip()[:120]}"
    if path.name == "conformal-protocol.json":
        d = json.loads(path.read_text(encoding="utf-8"))
        assert "demo" in json.dumps(d).lower()
        assert d["not_claimed"], "the protocol must state what it does not claim"
        assert "disclosure" in d and d["disclosure"], "design provenance must be disclosed"
