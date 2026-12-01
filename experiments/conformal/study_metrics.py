"""Metrics, risk-coverage curves and the four-row ablation table, on real windows only.

Aggregation and bootstrap are the frozen M6 functions (imported, not re-implemented), so the
"participant-macro MAE" in this study means exactly what it means in experiments/m6.
"""

from __future__ import annotations

import numpy as np

from m6_metrics import aggregate, bootstrap_indices, hr_stats

R6 = 6
MATERIAL_ERROR_BPM = 15.0          # declared: an HR error a flight surgeon would act on
ALERT_LINE_BPM = 115.0             # api/gates.REST_TACHYCARDIA_BPM, asserted equal by test


def r6(v):
    if v is None:
        return None
    v = float(v)
    return None if not np.isfinite(v) else round(v, R6)


def row_metrics(err: np.ndarray, keep: np.ndarray, groups: np.ndarray, width: np.ndarray | None,
                half_width: np.ndarray | None, yhat: np.ndarray, ref: np.ndarray,
                boot_idx: np.ndarray | None = None, alpha: float | None = None) -> dict:
    """One table row: everything measured on the accepted subset of a (possibly sliced) fold."""
    abs_err = np.abs(err)
    out = {"n_windows": int(keep.size), "n_accepted": int(keep.sum()),
           "alpha": r6(alpha) if alpha is not None else None,
           "coverage_accepted_fraction": r6(keep.mean() if keep.size else None),
           "n_abstained": int((~keep).sum()),
           "mean_interval_width_bpm": None, "mean_interval_width_accepted_bpm": None,
           "empirical_coverage_of_nominal_interval": None, "material_error_rate": None,
           "decision_flip_rate": None}
    acc = abs_err[keep]
    st = hr_stats(err[keep]) if acc.size else {}          # the frozen M6 metric function
    out["mae_bpm"] = r6(st.get("mae"))
    out["rmse_bpm"] = r6(st.get("rmse"))
    out["mean_bias_bpm"] = r6(st.get("bias"))
    out["median_abs_error_bpm"] = r6(st.get("median_abs_error"))
    out["p90_abs_error_bpm"] = r6(np.percentile(acc, 90)) if acc.size else None
    if width is not None:
        out["mean_interval_width_bpm"] = r6(width.mean()) if width.size else None
        out["mean_interval_width_accepted_bpm"] = r6(width[keep].mean()) if acc.size else None
        covered = abs_err <= half_width
        out["empirical_coverage_of_nominal_interval"] = r6(covered.mean()) if covered.size else None
    if acc.size:
        out["material_error_rate"] = r6(float((acc > MATERIAL_ERROR_BPM).mean()))
        flip = ((yhat[keep] >= ALERT_LINE_BPM) != (ref[keep] >= ALERT_LINE_BPM))
        out["decision_flip_rate"] = r6(float(flip.mean()))
    held = (~keep) & (ref >= ALERT_LINE_BPM)
    out["true_alarms_held"] = int(held.sum())
    out["true_alarms_held_rate"] = r6(float(held.mean())) if held.size else None
    # participant-macro MAE with the frozen M6 bootstrap, restricted to this slice
    per = []
    for p in sorted(set(groups.tolist())):
        sel = keep & (groups == p)
        if sel.any():
            per.append((p, float(abs_err[sel].mean())))
    if per:
        agg = aggregate([v for _, v in per], boot_idx(len(per))) if boot_idx else \
            {"mean": float(np.mean([v for _, v in per])), "ci_low": None, "ci_high": None,
             "n_participants": len(per)}
        out["mae_participant_macro_bpm"] = r6(agg["mean"])
        out["mae_ci_low_bpm"] = r6(agg["ci_low"])
        out["mae_ci_high_bpm"] = r6(agg["ci_high"])
        out["mae_n_participants"] = agg["n_participants"]
        out["per_participant_mae_bpm"] = {p: r6(v) for p, v in per}
    return out


def boot(n_units: int, resamples: int, seed: int) -> np.ndarray:
    return bootstrap_indices(n_units, resamples, seed)


def risk_coverage_curve(err_abs_sorted_by_width: np.ndarray) -> list[dict]:
    """Selective-prediction curve: accept the first k windows in abstention priority order.

    The priority order is the same statistic the gate abstains on (interval width, or the legacy
    gate's single bit). The curve is therefore a property of the rule, not of a tuned threshold,
    which is why it is the number to quote: no operating-point choice is load-bearing.
    """
    e = np.asarray(err_abs_sorted_by_width, dtype=float)
    n = e.size
    if n == 0:
        return []
    prefix = np.cumsum(e) / np.arange(1, n + 1)
    step = max(1, n // 100)
    ks = list(range(1, n, step)) + [n]
    return [{"k": int(k), "coverage": r6(k / n), "risk_mae_bpm": r6(prefix[k - 1])} for k in ks]


def aurc(err_abs: np.ndarray, priority: np.ndarray) -> float:
    """Area under the risk-coverage curve: mean accepted MAE as coverage sweeps 1/n .. 1.

    `priority` is the abstention score; windows are kept from the lowest priority upward.
    """
    order = np.argsort(priority, kind="stable")
    e = err_abs[order]
    n = e.size
    if n == 0:
        return float("nan")
    return float(np.mean(np.cumsum(e) / np.arange(1, n + 1)))


def sweep_taus(err_abs: np.ndarray, width: np.ndarray, taus: list[float]) -> list[dict]:
    """The fixed-width rule at every declared tau, so the operating point can be audited."""
    out = []
    for tau in taus:
        keep = width <= tau
        acc = err_abs[keep]
        out.append({"tau_clinical_bpm": r6(tau), "coverage": r6(float(keep.mean())),
                    "n_accepted": int(keep.sum()),
                    "accepted_mae_bpm": r6(float(acc.mean())) if acc.size else None,
                    "accepted_p90_bpm": r6(float(np.percentile(acc, 90))) if acc.size else None})
    return out
