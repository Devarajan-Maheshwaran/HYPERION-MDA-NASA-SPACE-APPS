"""The study: stratified motion-regime failure audit + conformal abstention ablation.

`build()` computes everything from the pinned M6 artifacts and returns it; `write_results()`
serialises it. They are separate so that `make_figures.py` and `verify_ablation.py` consume the
same object rather than re-deriving numbers, and so a reader can pull any cell out in a REPL.

RECORDED-NON-ASTRONAUT methods measurement on 8 terrestrial adults. No clinical claim.
"""

from __future__ import annotations

import csv
import hashlib
import json
import time
from pathlib import Path

import numpy as np

from study_data import (RESULTS_DIR, check_pins, feature_matrix, fold_masks, errors,
                        load_protocol, load_windows)
from study_gate import calibrate, decide, legacy_keep
from study_metrics import aurc, boot, risk_coverage_curve, row_metrics, r6, sweep_taus
import study_regimes as regimes

MODEL_LABELS = {
    "A0": "Training-mean predictor (no signal)",
    "A1": "M5 peak-interval PPG estimate (frozen)",
    "A2": "PPG spectral peak (untrained)",
    "A3": "Ridge, PPG features",
    "A4": "Ridge, PPG + accelerometer features",
    "A5": "Ridge, accelerometer features only (motion-shortcut ablation)",
}

CONFIGS = {
    "R1_unconstrained": "Unconstrained estimator (no gate)",
    "R2_legacy_hardcoded": "Legacy hardcoded if/else gate (original repository baseline)",
    "R3_homoscedastic_conformal": "Homoscedastic (constant-width) split conformal gate",
    "R4_adaptive_conformal": "Adaptive signal-aware split conformal gate (upgraded)",
}
TAU_SWEEP_BPM = [float(t) for t in range(40, 201, 10)]
METRIC_COLUMNS = ["config", "config_label", "gate_rule", "estimator", "alpha", "slice_kind", "slice",
                  "n_windows", "n_accepted", "n_abstained", "coverage_accepted_fraction",
                  "mae_bpm", "rmse_bpm", "median_abs_error_bpm", "p90_abs_error_bpm",
                  "mean_bias_bpm", "mean_interval_width_bpm", "mean_interval_width_accepted_bpm",
                  "empirical_coverage_of_nominal_interval", "material_error_rate",
                  "decision_flip_rate", "true_alarms_held", "true_alarms_held_rate",
                  "mae_participant_macro_bpm", "mae_ci_low_bpm", "mae_ci_high_bpm",
                  "mae_n_participants"]
SWEEP_COLUMNS = ["config", "gate_rule", "estimator", "alpha", "q_hat", "n_windows", "n_accepted",
                 "coverage_accepted_fraction", "mae_bpm", "p90_abs_error_bpm",
                 "mean_interval_width_bpm", "empirical_coverage_of_nominal_interval",
                 "material_error_rate", "decision_flip_rate", "true_alarms_held",
                 "mae_participant_macro_bpm", "mae_ci_low_bpm", "mae_ci_high_bpm"]
AUDIT_COLUMNS = ["model", "model_label", "slice_kind", "slice", "n_windows", "share_of_windows",
                 "mae_bpm", "rmse_bpm", "median_abs_error_bpm", "p90_abs_error_bpm", "mean_bias_bpm",
                 "mae_offset_corrected_bpm", "share_of_total_abs_error", "median_reference_hr_bpm",
                 "median_accel_magnitude_uncal", "median_interference_band_share",
                 "run_share", "walk_share", "cycle_share"]


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, dict):
        return json.dumps(v, sort_keys=True)
    if isinstance(v, float):
        return f"{v:.6f}"
    return str(v)


def _write_csv(path: Path, header: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        for row in rows:
            w.writerow([_fmt(row.get(col)) for col in header])


# --------------------------------------------------------------------- table 1: stratified audit
def stratified_failure_audit(T, protocol: dict) -> list[dict]:
    """The committed evaluation windows sliced by motion regime, for every frozen model.

    No refitting: each cell is the same quantity M6 reports pooled, restricted to a regime. The
    offset-corrected column is descriptive only (it uses the reference), and is labelled so.
    """
    labels = regimes.regime_labels(T.interference, protocol["regimes"]["declared_cuts"])
    tert = regimes.tertile_labels(T.interference, 3)
    rows = []
    for model, label in MODEL_LABELS.items():
        pred = T.preds[model]
        ok = np.isfinite(pred) & np.isfinite(T.ref)
        signed_all = pred - T.ref
        total_abs = float(np.nansum(np.abs(signed_all[ok])))
        slices = [("pooled", "All windows (pooled as in the original finding)", ok)]
        slices += [("declared_regime", name, ok & (labels == name)) for name in regimes.REGIME_ORDER]
        slices += [("tertile_sensitivity", f"motion tertile {i + 1}", ok & (tert == i)) for i in range(3)]
        slices += [("protocol_activity", a, ok & (T.activity == a))
                   for a in ("walk", "run", "low_resistance_bike", "high_resistance_bike")]
        for kind, name, m in slices:
            if not m.any():
                continue
            signed = signed_all[m]
            abs_err = np.abs(signed)
            people = sorted(set(T.participant[m]))
            offset = np.zeros(int(m.sum()))
            for p in people:
                pm = T.participant[m] == p
                offset[pm] = float(np.median(signed[pm]))
            rows.append({
                "model": model, "model_label": label, "slice_kind": kind, "slice": name,
                "n_windows": int(m.sum()), "share_of_windows": r6(m.sum() / ok.sum()),
                "mae_bpm": r6(abs_err.mean()), "rmse_bpm": r6(np.sqrt(np.mean(signed ** 2))),
                "median_abs_error_bpm": r6(np.median(abs_err)),
                "p90_abs_error_bpm": r6(np.percentile(abs_err, 90)),
                "mean_bias_bpm": r6(signed.mean()),
                "mae_offset_corrected_bpm": r6(np.abs(signed - offset).mean()),
                "share_of_total_abs_error": r6(abs_err.sum() / total_abs) if total_abs > 0 else None,
                "median_reference_hr_bpm": r6(np.median(T.ref[m])),
                "median_accel_magnitude_uncal": r6(np.median(T.accel_mag[m])),
                "median_interference_band_share": r6(np.median(T.interference[m])),
                "run_share": r6((T.activity[m] == "run").mean()),
                "walk_share": r6((T.activity[m] == "walk").mean()),
                "cycle_share": r6(np.isin(T.activity[m], ["low_resistance_bike", "high_resistance_bike"]).mean()),
            })
    return rows


# --------------------------------------------------------------------- table 2: gate ablation
def gate_ablation(T, protocol: dict) -> dict:
    """4 configurations x {overall, declared regimes, tertiles}, both abstention rules."""
    X, feature_names = feature_matrix(T)
    err = errors(T)
    cal, test = fold_masks(T, protocol)
    alpha = float(protocol["conformity"]["alpha"])
    floor = float(protocol["conformity"]["sigma_floor_bpm"])

    fits, ivs = {}, {}
    for mode in ("adaptive", "homoscedastic"):
        fits[mode] = calibrate(X, err, cal, alpha=alpha, mode=mode, floor_bpm=floor,
                               feature_names=feature_names)
        ivs[mode] = decide(X[test], T.a1[test], fits[mode], protocol)
    keep_legacy, legacy_info = legacy_keep(T, protocol)

    ones = np.ones(int(test.sum()), dtype=bool)
    variants = [
        ("R1_unconstrained", "none: gate never abstains", ones, None, None),
        ("R2_legacy_hardcoded", "legacy if/else: " + legacy_info["criterion"], keep_legacy[test], None, None),
        ("R3_homoscedastic_conformal", "straddle: hold when C(x) crosses an alarm line",
         ivs["homoscedastic"]["keep_straddle"], ivs["homoscedastic"]["width_bpm"],
         ivs["homoscedastic"]["half_width_bpm"]),
        ("R4_adaptive_conformal", "straddle: hold when C(x) crosses an alarm line",
         ivs["adaptive"]["keep_straddle"], ivs["adaptive"]["width_bpm"], ivs["adaptive"]["half_width_bpm"]),
        ("R3_homoscedastic_conformal", f"width: hold when |C(x)| > tau_clinical = "
         f"{protocol['gates']['tau_operating_bpm']:g} bpm",
         ivs["homoscedastic"]["keep_width_tau"], ivs["homoscedastic"]["width_bpm"],
         ivs["homoscedastic"]["half_width_bpm"]),
        ("R4_adaptive_conformal", f"width: hold when |C(x)| > tau_clinical = "
         f"{protocol['gates']['tau_operating_bpm']:g} bpm",
         ivs["adaptive"]["keep_width_tau"], ivs["adaptive"]["width_bpm"], ivs["adaptive"]["half_width_bpm"]),
    ]
    labels_test = regimes.regime_labels(T.interference[test], protocol["regimes"]["declared_cuts"])
    tert_test = regimes.tertile_labels(T.interference[test], 3)
    slices = [("pooled", "All windows", ones)]
    slices += [("declared_regime", name, labels_test == name) for name in regimes.REGIME_ORDER]
    slices += [("tertile_sensitivity", f"motion tertile {i + 1}", tert_test == i) for i in range(3)]

    bc = protocol["bootstrap"]
    boot_idx = lambda n: boot(n, bc["resamples"], bc["seed"])     # noqa: E731  (frozen M6 seeding)
    rows = []
    for config, rule, keep, width, half in variants:
        for kind, name, m in slices:
            row = row_metrics(err[test][m], keep[m], T.participant[test][m],
                              None if width is None else width[m],
                              None if half is None else half[m],
                              T.a1[test][m], T.ref[test][m], boot_idx=boot_idx,
                              alpha=float(protocol["conformity"]["alpha"]))
            row.update({"config": config, "config_label": CONFIGS[config], "gate_rule": rule,
                        "estimator": protocol["estimator"]["id"], "slice_kind": kind, "slice": name})
            rows.append(row)

    abs_err_test = np.abs(err[test])
    curves = {"R1_unconstrained": {"aurc_mae_bpm": r6(aurc(abs_err_test, np.zeros_like(abs_err_test))),
                                    "priority": "none (arbitrary order)"},
              "R2_legacy_hardcoded": {"aurc_mae_bpm": r6(aurc(abs_err_test, (~keep_legacy[test]).astype(float))),
                                      "priority": "1 = the single bit the legacy gate can rank on"}}
    for mode, tag in (("homoscedastic", "R3_homoscedastic_conformal"), ("adaptive", "R4_adaptive_conformal")):
        w = ivs[mode]["width_bpm"]
        order = np.argsort(w, kind="stable")
        curves[tag] = {"aurc_mae_bpm": r6(aurc(abs_err_test, w)), "priority": "interval width, ascending",
                       "curve": risk_coverage_curve(abs_err_test[order]),
                       "tau_sweep": sweep_taus(abs_err_test, w, TAU_SWEEP_BPM),
                       "constant_width_bpm": r6(float(np.unique(w)[0])) if np.unique(w).size == 1 else None}
    for tag in ("R1_unconstrained", "R2_legacy_hardcoded"):
        curves[tag]["curve"] = risk_coverage_curve(abs_err_test if tag == "R1_unconstrained"
                                                   else abs_err_test[keep_legacy[test]])
        curves[tag]["tau_sweep"] = None

    return {"rows": rows, "curves": curves, "fits": fits, "intervals": ivs, "legacy": legacy_info,
            "feature_names": feature_names, "X": X, "err": err, "cal": cal, "test": test,
            "folds": {"calibration_subjects": sorted(set(T.participant[cal])),
                      "test_subjects": sorted(set(T.participant[test])),
                      "n_calibration": int(cal.sum()), "n_test": int(test.sum())}}


WINDOW_COLUMNS = [
    "participant", "record", "activity", "start_sample", "fold", "ref_hr_bpm", "a1_estimate_bpm",
    "signed_error_bpm", "abs_error_bpm", "rr_screen_ok", "interference_band_share",
    "spectral_shape_confusion", "accel_magnitude_uncal", "ppg_peak_concentration", "regime",
    "sigma_adaptive_bpm", "score_adaptive", "q_hat_adaptive",
    "width_adaptive_bpm", "keep_straddle_adaptive", "keep_width_adaptive", "alarm_state_adaptive",
    "sigma_homoscedastic_bpm", "score_homoscedastic", "width_homoscedastic_bpm",
    "keep_straddle_homoscedastic", "alarm_state_homoscedastic"]


def window_score_rows(T, gate: dict, protocol: dict) -> list[dict]:
    """Per-window audit trail: every input quantity, sigma, score, interval and decision.

    Written for BOTH folds on purpose. Calibration rows carry their sigma and normalised score
    but no test decision, which is what lets `verify_ablation.py` re-derive q_hat and every
    accepted statistic from this file alone, with the standard library and no numpy.
    """
    fits, ivs = gate["fits"], gate["intervals"]
    err, test = gate["err"], gate["test"]
    X = gate["X"]
    sigma_ad = fits["adaptive"].sigma(X)
    sigma_ho = fits["homoscedastic"].sigma(X)
    labels = regimes.regime_labels(T.interference, protocol["regimes"]["declared_cuts"])
    rows = []
    j = -1
    for i in range(len(T)):
        is_test = bool(test[i])
        if is_test:
            j += 1
        e = float(err[i])
        rows.append({
            "participant": T.participant[i], "record": T.record[i], "activity": T.activity[i],
            "start_sample": int(T.start[i]), "fold": "D_test" if is_test else "D_cal",
            "ref_hr_bpm": r6(T.ref[i]), "a1_estimate_bpm": r6(T.a1[i]),
            "signed_error_bpm": r6(e), "abs_error_bpm": r6(abs(e)),
            "rr_screen_ok": int(T.rr_screen_ok[i]),
            "interference_band_share": r6(T.interference[i]),
            "spectral_shape_confusion": r6(T.shape_confusion[i]),
            "accel_magnitude_uncal": r6(T.accel_mag[i]), "ppg_peak_concentration": r6(T.concentration[i]),
            "regime": str(labels[i]),
            "sigma_adaptive_bpm": r6(float(sigma_ad[i])), "score_adaptive": r6(abs(e) / float(sigma_ad[i])),
            "q_hat_adaptive": r6(fits["adaptive"].q_hat),
            "width_adaptive_bpm": r6(float(ivs["adaptive"]["width_bpm"][j])) if is_test else "",
            "keep_straddle_adaptive": int(bool(ivs["adaptive"]["keep_straddle"][j])) if is_test else "",
            "keep_width_adaptive": int(bool(ivs["adaptive"]["keep_width_tau"][j])) if is_test else "",
            "alarm_state_adaptive": str(ivs["adaptive"]["state_straddle"][j]) if is_test else "",
            "sigma_homoscedastic_bpm": r6(float(sigma_ho[i])),
            "score_homoscedastic": r6(abs(e) / float(sigma_ho[i])),
            "width_homoscedastic_bpm": r6(float(ivs["homoscedastic"]["width_bpm"][j])) if is_test else "",
            "keep_straddle_homoscedastic": int(bool(ivs["homoscedastic"]["keep_straddle"][j])) if is_test else "",
            "alarm_state_homoscedastic": str(ivs["homoscedastic"]["state_straddle"][j]) if is_test else "",
        })
    return rows


def alpha_sweep(T, protocol: dict) -> list[dict]:
    """Coverage / accepted MAE / empirical coverage at every declared alpha, D_test overall.

    This is the honest response to the headline negative result: the fixed 1-alpha = 0.90 in the
    protocol produces intervals whose half-width (~54 bpm) is comparable to the whole distance
    between resting and maximal heart rate, so an HR-threshold alarm is simply not decidable for
    most windows. Sweeping alpha turns "the gate abstains on 89 % of windows" into a measured
    statement about where the decision becomes supportable, and it is the only way to see whether
    signal-aware sigma buys anything at the operating point it needs.
    """
    X, names = feature_matrix(T)
    err = errors(T)
    cal, test = fold_masks(T, protocol)
    floor = float(protocol["conformity"]["sigma_floor_bpm"])
    bc = protocol["bootstrap"]
    boot_idx = lambda n: boot(n, bc["resamples"], bc["seed"])          # noqa: E731
    rows = []
    for alpha in protocol["gates"]["alpha_sweep"]:
        for mode in ("homoscedastic", "adaptive"):
            fit = calibrate(X, err, cal, alpha=float(alpha), mode=mode, floor_bpm=floor,
                            feature_names=names)
            iv = decide(X[test], T.a1[test], fit, protocol)
            for rule, keep in (("straddle", iv["keep_straddle"]), ("width_tau", iv["keep_width_tau"])):
                row = row_metrics(err[test], keep, T.participant[test], iv["width_bpm"],
                                  iv["half_width_bpm"], T.a1[test], T.ref[test], boot_idx=boot_idx,
                                  alpha=float(alpha))
                row.update({"config": f"R3_{mode}" if mode == "homoscedastic" else f"R4_{mode}",
                            "gate_rule": rule, "estimator": protocol["estimator"]["id"], "q_hat": r6(fit.q_hat)})
                rows.append(row)
    return rows


def build() -> dict:
    """Load, pin-check, stratify, calibrate, ablate. Deterministic given the artifacts."""
    t0 = time.perf_counter()
    protocol = load_protocol()
    pins = check_pins(protocol)
    T = load_windows(protocol)
    err = errors(T)
    audit = stratified_failure_audit(T, protocol)
    gate = gate_ablation(T, protocol)
    sweep = alpha_sweep(T, protocol)
    # Does the declared motion index order the absolute error at all? Reported rather than assumed.
    monotonicity = regimes.monotonicity_report(T.interference, np.abs(err), 5)
    runtime_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return {"protocol": protocol, "pins": pins, "T": T, "audit": audit, "gate": gate,
            "alpha_sweep": sweep, "monotonicity": monotonicity, "runtime_ms": runtime_ms}



def write_results(built: dict, out_dir: Path = RESULTS_DIR) -> dict:
    """Write the four result artifacts and return their hashes."""
    rows = built["gate"]["rows"]
    _write_csv(out_dir / "hyperion_ablation_metrics.csv", METRIC_COLUMNS, rows)
    _write_csv(out_dir / "hyperion_strata_metrics.csv", AUDIT_COLUMNS, built["audit"])
    _write_csv(out_dir / "hyperion_window_scores.csv", WINDOW_COLUMNS,
               window_score_rows(built["T"], built["gate"], built["protocol"]))
    _write_csv(out_dir / "hyperion_alpha_sweep.csv", SWEEP_COLUMNS, built["alpha_sweep"])
    curve_rows = []
    for tag, block in built["gate"]["curves"].items():
        for i, pt in enumerate(block["curve"]):
            curve_rows.append({"config": tag, "config_label": CONFIGS[tag], "point": i,
                               **pt, "aurc_mae_bpm": block["aurc_mae_bpm"]})
        for sw in (block["tau_sweep"] or []):
            curve_rows.append({"config": tag, "config_label": CONFIGS[tag], "point": None, "k": None,
                               "coverage": sw["coverage"], "risk_mae_bpm": sw["accepted_mae_bpm"],
                               "aurc_mae_bpm": block["aurc_mae_bpm"], "tau_clinical_bpm": sw["tau_clinical_bpm"],
                               "n_accepted": sw["n_accepted"], "accepted_p90_bpm": sw["accepted_p90_bpm"]})
    _write_csv(out_dir / "hyperion_risk_coverage.csv",
               ["config", "config_label", "point", "k", "coverage", "risk_mae_bpm",
                "aurc_mae_bpm", "tau_clinical_bpm", "n_accepted", "accepted_p90_bpm"], curve_rows)
    hashes = {}
    for name in ("hyperion_ablation_metrics.csv", "hyperion_strata_metrics.csv",
                 "hyperion_window_scores.csv", "hyperion_risk_coverage.csv",
                 "hyperion_alpha_sweep.csv"):
        path = out_dir / name
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes
