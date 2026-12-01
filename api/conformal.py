"""Split-conformal quantile and interval arithmetic. Stdlib only, no I/O, no numpy.

This module is the single definition of the conformal maths in this repository. Two
consumers share it, deliberately:

* the workstation demo path (`api/workstation.py` -> `upper_bound`), which uses SIMULATED
  resting residuals and therefore carries NO coverage guarantee, and says so in every
  label it emits; and
* the offline study in `experiments/conformal/`, which uses the same `split_conformal_quantile`
  on RECORDED non-astronaut calibration windows (`experiments/m6/outputs/`). That study is the
  only place in the repository where a finite-sample coverage number is measured against a
  held-out subject split; see `docs/CONFORMAL-ABSTENTION.md`.

There is no neural predictor and no MC-dropout sigma_epistemic anywhere; that field stays
NOT_AVAILABLE. The adaptive helpers below take sigma as an input from the caller -- this
module never invents one.
"""
from __future__ import annotations

import math
from typing import Sequence

# A predicted-heart-rate interval is only meaningful with a positive half-width; sigma and
# q_hat both come from calibration, so this is a numerical guard, not a clinical floor.
MIN_SIGMA_BPM = 1e-9


def split_conformal_quantile(scores: Sequence[float], alpha: float) -> float | None:
    """Return the ceil((n+1)(1-alpha))/n empirical quantile of nonconformity scores.

    Returns None when there are no finite scores or alpha is outside (0, 1).
    """
    if not (0.0 < alpha < 1.0):
        return None
    finite = sorted(float(s) for s in scores if s is not None and math.isfinite(float(s)))
    n = len(finite)
    if n == 0:
        return None
    rank = math.ceil((n + 1) * (1.0 - alpha))
    if rank >= n:
        return finite[-1]  # cannot guarantee coverage beyond the sample; report the max
    return finite[rank - 1]


def split_conformal_interval(prediction: float | None, q_hat: float | None,
                             sigma: float | None) -> dict | None:
    """C(x) = [y_hat - q_hat * sigma(x), y_hat + q_hat * sigma(x)]. None if any part is missing.

    `sigma` is the caller's predicted scale for THIS input (homoscedastic callers pass a
    constant); `q_hat` must come from `split_conformal_quantile` on disjoint calibration rows.
    """
    parts = (prediction, q_hat, sigma)
    if any(p is None or not math.isfinite(float(p)) for p in parts):  # type: ignore[arg-type]
        return None
    half = float(q_hat) * max(float(sigma), MIN_SIGMA_BPM)  # type: ignore[arg-type]
    centre = float(prediction)  # type: ignore[arg-type]
    return {"lower": centre - half, "upper": centre + half, "half_width_bpm": half,
            "width_bpm": 2.0 * half}


def normalised_scores(errors: Sequence[float], sigmas: Sequence[float]) -> list[float]:
    """s_i = |y_i - y_hat_i| / sigma_hat(x_i). Rows with a non-finite part are dropped.

    Length mismatch is an error rather than a silent zip truncation: a score list that is
    quietly shorter than its calibration fold would move q_hat without anyone noticing.
    """
    if len(errors) != len(sigmas):
        raise ValueError(f"expected equal lengths, got {len(errors)} errors and {len(sigmas)} sigmas")
    out = []
    for e, s in zip(errors, sigmas):
        if e is None or s is None:
            continue
        e, s = float(e), float(s)
        if not (math.isfinite(e) and math.isfinite(s)) or s <= 0:
            continue
        out.append(abs(e) / s)
    return out


def decision_state(prediction: float | None, q_hat: float | None, sigma: float | None,
                   thresholds: Sequence[float] = (), never_hold_above: float | None = None) -> dict:
    """Turn an interval into an alarm decision: hold the alarm when C(x) straddles a threshold.

    The criterion is decision-relevance, not raw width: a wide interval that leaves the
    triage verdict unchanged costs nothing, while a narrow one that sits across the line is
    exactly the case an alarm gate must not assert. `thresholds` are the caller's clinical
    decision lines; the offline study passes the workstation's own Gate 2/3 constants so the
    two can never drift apart. `never_hold_above` is a hard safety bound: at or above it the
    alarm fires regardless of the interval (an uncertainty gate may widen caution, never
    suppress a ceiling).
    """
    interval = split_conformal_interval(prediction, q_hat, sigma)
    if interval is None:
        return {"state": "UNKNOWN", "abstain": True, "reason": "interval unavailable",
                "interval": None, "straddled": []}
    lo, hi = interval["lower"], interval["upper"]
    lines = [float(t) for t in thresholds]
    straddled = [t for t in lines if lo < t <= hi]
    at_ceiling = never_hold_above is not None and float(prediction) >= float(never_hold_above)
    if at_ceiling:
        state, reason = "ACTIVE", "at or above the never-hold bound; the conformal gate may not suppress it"
    elif straddled:
        state, reason = "ABSTAIN (HOLD)", "interval crosses a decision line; alarm held for re-measure"
    elif lines and lo >= min(lines):
        state, reason = "ACTIVE", "the whole interval is at or above the alert line"
    else:
        state, reason = "NOMINAL", "the whole interval is below every decision line"
    return {"state": state, "abstain": state == "ABSTAIN (HOLD)", "reason": reason,
            "interval": interval, "straddled": straddled}


def width_state(prediction: float | None, q_hat: float | None, sigma: float | None,
                tau_clinical_bpm: float) -> dict:
    """The fixed-width rule: abstain whenever |C(x)| > tau_clinical_bpm.

    Kept separate from `decision_state` because the two answer different questions, and the
    offline study reports both. tau is an absolute cap, so at a nominal 1 - alpha that must
    contain 90 % of errors the intervals are wider than any plausible cap by construction and
    this rule abstains everywhere; that degeneracy is a measured result, not a bug.
    """
    interval = split_conformal_interval(prediction, q_hat, sigma)
    if interval is None:
        return {"state": "UNKNOWN", "abstain": True, "reason": "interval unavailable", "width_bpm": None}
    abstain = interval["width_bpm"] > float(tau_clinical_bpm)
    return {"state": "ABSTAIN (HOLD)" if abstain else "ACTIVE", "abstain": abstain,
            "reason": f"|C(x)| {'>' if abstain else '<='} tau_clinical = {float(tau_clinical_bpm):g} bpm",
            "width_bpm": interval["width_bpm"]}


def upper_bound(prediction: float | None, scores: Sequence[float], alpha: float) -> dict:
    q = split_conformal_quantile(scores, alpha)
    return {
        "prediction": prediction,
        "q_hat": q,
        "upper": None if prediction is None or q is None else prediction + q,
        "alpha": alpha,
        "n_calibration": len([s for s in scores if s is not None and math.isfinite(float(s))]),
        "label": "demo split-conformal quantile on SIMULATED calibration residuals; no coverage guarantee",
        "sigma_epistemic": None,
        "sigma_note": "MC-dropout / HyperionCoreNet not implemented; no epistemic sigma exists.",
    }
