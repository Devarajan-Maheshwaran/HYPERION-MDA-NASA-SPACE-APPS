"""Independent verification of `results/` — recomputed with the standard library only.

Deliberately shares no code with `study_*.py`: it reads the committed per-window audit trail
(`results/hyperion_window_scores.csv`), re-derives every cell of
`results/hyperion_ablation_metrics.csv`, re-derives q_hat from the calibration rows alone, and
checks the two numbers that tie this study to the independently verified frozen M6 analysis
(`experiments/m6/outputs/hr_aggregate.csv`).

Usage:  python experiments/conformal/verify_ablation.py [results_dir]
Exit code 0 = every check passed.
"""

from __future__ import annotations

import csv
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOL = 2e-6
P90_TOL = 1e-4
ALERT_LINE = 115.0
HARD_CEILING = 180.0


class Checker:
    def __init__(self) -> None:
        self.passed, self.failures = 0, []

    def close(self, what: str, got, want, tol: float = TOL) -> None:
        if want in (None, "") or got in (None, ""):
            self._record((got in (None, "")) and (want in (None, "")), f"{what}: {got!r} vs {want!r}")
            return
        self._record(abs(float(got) - float(want)) <= tol, f"{what}: recomputed {got} vs reported {want}")

    def equal(self, what: str, got, want) -> None:
        self._record(got == want, f"{what}: recomputed {got!r} vs reported {want!r}")

    def _record(self, ok: bool, msg: str) -> None:
        if ok:
            self.passed += 1
        else:
            self.failures.append(msg)


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def percentile(values: list[float], q: float) -> float | None:
    """numpy's linear-interpolation percentile, implemented without numpy."""
    if not values:
        return None
    s = sorted(values)
    pos = (len(s) - 1) * q
    lo = math.floor(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def conformal_quantile(scores: list[float], alpha: float) -> float | None:
    n = len(scores)
    if n == 0:
        return None
    rank = math.ceil((n + 1) * (1.0 - alpha))
    s = sorted(scores)
    return s[-1] if rank >= n else s[rank - 1]


def mean(v: list[float]) -> float | None:
    return sum(v) / len(v) if v else None


def load_windows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        raise SystemExit(f"{path} is empty or missing")
    return rows


def check_metrics(c: Checker, rows: list[dict], metrics: list[dict], alpha: float, tau: float,
                  thresholds: list[float], never_hold: float, manifest_ref: dict) -> None:
    """Re-derive every ablation cell from the per-window audit trail."""
    test = [r for r in rows if r["fold"] == "D_test"]

    def keep_for(row: dict, config: str, rule: str) -> bool:
        if config == "R1_unconstrained":
            return True
        if config == "R2_legacy_hardcoded":
            return row["rr_screen_ok"] == "1"
        if not row["width_adaptive_bpm"]:
            return False
        width = float(row["width_adaptive_bpm"])
        sigma = float(row["sigma_adaptive_bpm"])
        yhat = float(row["a1_estimate_bpm"])
        if rule.startswith("straddle"):
            if config == "R3_homoscedastic_conformal":
                width = float(row["width_homoscedastic_bpm"])
                sigma = float(row["sigma_homoscedastic_bpm"])
            half = width / 2.0
            lo, hi = yhat - half, yhat + half
            if yhat >= never_hold:
                return True
            return not any(lo < t <= hi for t in thresholds)
        if config == "R3_homoscedastic_conformal":
            return float(row["width_homoscedastic_bpm"]) <= tau
        return width <= tau

    def slice_of(row: dict, kind: str, name: str) -> bool:
        if kind == "pooled":
            return True
        if kind == "declared_regime":
            return row["regime"] == name
        if kind == "tertile_sensitivity":
            i = int(name.split()[-1]) - 1
            vals = sorted(float(r["interference_band_share"]) for r in test)
            cuts = [percentile(vals, 1 / 3), percentile(vals, 2 / 3)]
            return min(2, sum(1 for cu in cuts if float(row["interference_band_share"]) >= cu)) == i
        return True

    for m in metrics:
        config, rule = m["config"], m["gate_rule"]
        sel = [r for r in test if slice_of(r, m["slice_kind"], m["slice"]) and keep_for(r, config, rule)]
        allsel = [r for r in test if slice_of(r, m["slice_kind"], m["slice"])]
        if not allsel:
            continue
        c.equal(f"{config}|{rule[:18]}|{m['slice']}: n_windows", len(allsel), int(m["n_windows"]))
        c.equal(f"{config}|{rule[:18]}|{m['slice']}: n_accepted", len(sel), int(m["n_accepted"]))
        c.close(f"{config}|{rule[:18]}|{m['slice']}: coverage",
                len(sel) / len(allsel), _num(m["coverage_accepted_fraction"]))
        errs = [abs(float(r["signed_error_bpm"])) for r in sel]
        c.close(f"{config}|{rule[:18]}|{m['slice']}: MAE", mean(errs), _num(m["mae_bpm"]))
        c.close(f"{config}|{rule[:18]}|{m['slice']}: p90", percentile(errs, 0.9),
                _num(m["p90_abs_error_bpm"]), tol=P90_TOL)
        signed = [float(r["signed_error_bpm"]) for r in sel]
        c.close(f"{config}|{rule[:18]}|{m['slice']}: RMSE",
                mean([s * s for s in signed]) ** 0.5 if signed else None, _num(m["rmse_bpm"]))
        c.close(f"{config}|{rule[:18]}|{m['slice']}: bias", mean(signed), _num(m["mean_bias_bpm"]))
        if sel and (config.startswith("R4") or config.startswith("R3")):
            key = "width_homoscedastic_bpm" if config.startswith("R3") else "width_adaptive_bpm"
            c.close(f"{config}|{rule[:18]}|{m['slice']}: mean width",
                    mean([float(r[key]) for r in allsel]), _num(m["mean_interval_width_bpm"]))
            covered = [abs(float(r["signed_error_bpm"])) <= float(r[key]) / 2.0 for r in allsel]
            c.close(f"{config}|{rule[:18]}|{m['slice']}: empirical coverage",
                    sum(covered) / len(covered), _num(m["empirical_coverage_of_nominal_interval"]))
        if errs:
            c.close(f"{config}|{rule[:18]}|{m['slice']}: material error rate",
                    sum(1 for e in errs if e > 15.0) / len(errs), _num(m["material_error_rate"]))
            flip = [1 if (float(r["a1_estimate_bpm"]) >= ALERT_LINE) != (float(r["ref_hr_bpm"]) >= ALERT_LINE)
                    else 0 for r in sel]
            c.close(f"{config}|{rule[:18]}|{m['slice']}: decision flip rate",
                    sum(flip) / len(flip), _num(m["decision_flip_rate"]))
        held = [1 for r in allsel if not keep_for(r, config, rule) and float(r["ref_hr_bpm"]) >= ALERT_LINE]
        c.equal(f"{config}|{rule[:18]}|{m['slice']}: true alarms held", len(held), int(m["true_alarms_held"]))
        per = defaultdict(list)
        for r in sel:
            per[r["participant"]].append(abs(float(r["signed_error_bpm"])))
        if per:
            c.close(f"{config}|{rule[:18]}|{m['slice']}: participant-macro MAE",
                    mean([mean(v) for v in per.values()]), _num(m["mae_participant_macro_bpm"]))
            c.equal(f"{config}|{rule[:18]}|{m['slice']}: n participants", len(per),
                    int(m["mae_n_participants"] or 0))
    # q_hat must come out of the calibration rows alone
    cal = [r for r in rows if r["fold"] == "D_cal"]
    for mode, sigma_col, key in (("adaptive", "sigma_adaptive_bpm", "q_hat_adaptive"),
                                 ("homoscedastic", "sigma_homoscedastic_bpm", "q_hat_homoscedastic")):
        c.equal(f"{mode}: every calibration row carries a sigma", all(r[sigma_col] for r in cal), True)
        scores = [abs(float(r["signed_error_bpm"])) / float(r[sigma_col]) for r in cal]
        c.close(f"{key} re-derived from D_cal scores alone", conformal_quantile(scores, alpha),
                float(manifest_ref["conformity"][key]), tol=1e-5)


def check_frozen_cross_checks(c: Checker, rows: list[dict]) -> None:
    """The two numbers that bind this study to the independently verified M6 outputs.

    1. A1 pooled MAE over all 3332 windows must equal results.json's pooled statistic.
    2. A1 participant-macro MAE over the RR-screen-passing windows must equal the frozen S2
       sensitivity row (23.331116), which is what proves the legacy row of the ablation is the
       repository's own gate and not an invented one.
    """
    agg_path = ROOT / "experiments" / "m6" / "outputs" / "hr_aggregate.csv"
    res_path = ROOT / "experiments" / "m6" / "outputs" / "results.json"
    allw = [r for r in rows]
    per = defaultdict(list)
    for r in allw:
        per[r["participant"]].append(abs(float(r["signed_error_bpm"])))
    macro_all = mean([mean(v) for v in per.values()])
    c.equal("frozen M6 results.json found for the cross-check", res_path.is_file(), True)
    if res_path.is_file():
        pooled = json.loads(res_path.read_text(encoding="utf-8"))["hr"]["primary"]["models"]["A1"]["pooled_windows"]["mae"]
        c.close("A1 pooled MAE over all windows vs frozen results.json",
                mean([abs(float(r["signed_error_bpm"])) for r in allw]), pooled, tol=1e-6)
    c.equal("frozen M6 hr_aggregate.csv found for the cross-check", agg_path.is_file(), True)
    if agg_path.is_file():
        want = {}
        with agg_path.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row["model"] == "A1" and row["scope"] == "all" and row["metric"] == "mae":
                    want[row["analysis"]] = float(row["mean_over_participants"])
        c.close("A1 participant-macro MAE, all windows vs hr_aggregate[primary]", macro_all,
                want.get("primary"), tol=1e-6)
        kept = [r for r in allw if r["rr_screen_ok"] == "1"]
        per2 = defaultdict(list)
        for r in kept:
            per2[r["participant"]].append(abs(float(r["signed_error_bpm"])))
        c.close("A1 participant-macro MAE, RR-screen rows vs hr_aggregate[S2_rr_screened] "
                "(the legacy gate row is the repository's own gate)",
                mean([mean(v) for v in per2.values()]), want.get("S2_rr_screened"), tol=1e-6)
    c.equal("window count", len(allw), 3332)
    c.equal("every window has a fold", all(r["fold"] in ("D_cal", "D_test") for r in allw), True)
    cal_p = {r["participant"] for r in allw if r["fold"] == "D_cal"}
    test_p = {r["participant"] for r in allw if r["fold"] == "D_test"}
    c.equal("no participant in both folds", sorted(cal_p & test_p), [])
    keys = [(r["record"], r["start_sample"]) for r in allw]
    c.equal("no window duplicated across folds", len(set(keys)), len(keys))
    # the adaptive sigma must never have been fitted on test rows: its value must be reproducible
    # from the published coefficients, which are in the manifest. Checked in tests/, here we check
    # the weaker but essential property: sigma is a pure function of the four published features.
    seen = {}
    clash = 0
    for r in allw:
        k = (r["interference_band_share"], r["spectral_shape_confusion"], r["accel_magnitude_uncal"],
             r["ppg_peak_concentration"])
        if k in seen and seen[k] != r["sigma_adaptive_bpm"]:
            clash += 1
        seen[k] = r["sigma_adaptive_bpm"]
    c.equal("sigma_hat is a deterministic function of the published features", clash, 0)


def verify(results_dir: Path) -> Checker:
    c = Checker()
    rows = load_windows(results_dir / "hyperion_window_scores.csv")
    with (results_dir / "hyperion_ablation_metrics.csv").open(newline="", encoding="utf-8") as fh:
        metrics = list(csv.DictReader(fh))
    manifest = json.loads((results_dir / "hyperion_run_manifest.json").read_text(encoding="utf-8"))
    proto = manifest["protocol"]
    alpha = manifest["conformity"]["alpha"]
    tau = float(manifest["gates"]["tau_operating_bpm"])
    thresholds = [float(t) for t in manifest["gates"]["thresholds_bpm"]]
    never_hold = float(manifest["gates"]["never_hold_above_bpm"])
    c.equal("protocol version", proto["version"], "hyp-cp-1")
    check_metrics(c, rows, metrics, alpha, tau, thresholds, never_hold, manifest)
    check_frozen_cross_checks(c, rows)
    c.equal("audit trail has the columns the tables depend on",
            all(col in rows[0] for col in ("sigma_adaptive_bpm", "q_hat_adaptive", "width_adaptive_bpm",
                                           "keep_straddle_adaptive", "alarm_state_adaptive", "regime")), True)
    states = {r["alarm_state_adaptive"] for r in rows if r["fold"] == "D_test"}
    c.equal("alarm states are the three declared ones", sorted(states),
            sorted({"ACTIVE", "NOMINAL", "ABSTAIN (HOLD)"}))
    return c


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "results"
    checker = verify(target)
    print(f"{checker.passed} checks passed, {len(checker.failures)} failed")
    for msg in checker.failures[:40]:
        print("FAIL", msg)
    raise SystemExit(1 if checker.failures else 0)
