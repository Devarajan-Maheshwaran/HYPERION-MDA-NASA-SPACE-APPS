"""Load the frozen M6 per-window artifacts and pin them by SHA-256.

Everything in this directory is a deterministic function of five committed CSVs in
`experiments/m6/outputs/` — the real per-window output of the audited PhysioNet pipeline.
The raw recordings are not in the repository and cannot be fetched here, so nothing pretends
otherwise: this module refuses to run if a pinned hash has changed, rather than silently
reinterpreting a different file.

Standard library + numpy only. No I/O beyond reading those files.
"""

from __future__ import annotations

import csv
import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

STUDY_DIR = Path(__file__).resolve().parent
ROOT = STUDY_DIR.parents[1]
M6_DIR = ROOT / "experiments" / "m6"
ARTIFACTS = M6_DIR / "outputs"
RESULTS_DIR = ROOT / "results"
for _p in (str(ROOT / "src"), str(ROOT), str(M6_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

PROTOCOL_PATH = STUDY_DIR / "conformal-protocol.json"
INTERFERENCE_BAND_HZ = (1.50, 3.00)      # = 90-180 bpm: the motion band that is also the cardiac band
PPG_BINS = [f"ppg_rel_{0.50 + 0.25 * i:.2f}-{0.75 + 0.25 * i:.2f}Hz" for i in range(14)]
ACC_BINS = [f"acc_rel_{0.25 + 0.25 * i:.2f}-{0.50 + 0.25 * i:.2f}Hz" for i in range(19)]
ACC_ALIGNED_TO_PPG = ACC_BINS[1:15]      # 0.50-3.75 Hz starts, same grid as the PPG profile
ACC_INTERFERENCE = ACC_BINS[5:11]        # 1.50, 1.75, 2.00, 2.25, 2.50, 2.75 Hz starts -> [1.5, 3.0) Hz


def load_protocol() -> dict:
    import json
    return json.loads(PROTOCOL_PATH.read_text(encoding="utf-8"))


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def check_pins(protocol: dict) -> dict[str, str]:
    """Verify every pinned artifact byte-for-byte. Raises with the offending file named."""
    out = {}
    for name, expected in protocol["source_of_truth"]["pinned_sha256"].items():
        path = ARTIFACTS / name
        if not path.is_file():
            raise FileNotFoundError(f"{path} is missing; this study needs the committed M6 outputs.")
        actual = sha256_of(path)
        if actual != expected:
            raise ValueError(f"{name} sha256 {actual[:16]}... != pinned {expected[:16]}...; "
                             f"the frozen M6 artifacts changed, so this protocol no longer describes them.")
        out[name] = actual
    return out


def _rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _f(value: str, default: float = np.nan) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out


@dataclass
class WindowTable:
    """One row per real 8 s evaluation window, joined across the five artifacts."""
    participant: np.ndarray          # (n,) str
    record: np.ndarray               # (n,) str
    activity: np.ndarray             # (n,) str, per-record protocol label
    start: np.ndarray                # (n,) int64, sample index
    ref: np.ndarray                  # (n,) reference HR from hand-marked ECG beats
    a1: np.ndarray                   # (n,) frozen peak-interval estimate
    preds: dict                      # model id -> estimate array (A0..A5)
    rr_screen_ok: np.ndarray         # (n,) bool, annotation-derived quality flag
    accel_mag: np.ndarray            # (n,) uncalibrated header units
    interference: np.ndarray         # (n,) accelerometer relative power share in [1.5, 3.0) Hz
    shape_confusion: np.ndarray      # (n,) Pearson r between PPG and ACC spectral profiles
    concentration: np.ndarray        # (n,) PPG dominant-bin share of the 0.5-4.0 Hz band
    ppg_profile: np.ndarray          # (n, 14) relative band powers, for the figures
    acc_profile: np.ndarray          # (n, 19)
    b1_activity: np.ndarray          # (n,) frozen LOPO activity prediction (walk/run/cycle)
    key: list                        # (record, start) tuples, for cross-checking

    def __len__(self) -> int:
        return int(self.ref.size)


def load_windows(protocol: dict | None = None) -> WindowTable:
    """Join windows.csv + features.csv + hr_predictions_primary.csv + activity predictions.

    The join is on (record, start_sample) and is asserted to be a perfect bijection: a row
    missing from any artifact would silently change n and therefore every mean below.
    """
    protocol = protocol or load_protocol()
    win = _rows(ARTIFACTS / "windows.csv")
    feats = {(r["record"], r["start_sample"]): r for r in _rows(ARTIFACTS / "features.csv")}
    pred = {(r["record"], r["start_sample"]): r for r in _rows(ARTIFACTS / "hr_predictions_primary.csv")}
    act = {(r["record"], r["start_sample"]): r for r in _rows(ARTIFACTS / "activity_predictions_primary_3class.csv")}
    if len(win) != len(pred) or len(win) != len(feats) or len(win) != len(act):
        raise ValueError(f"artifact row counts disagree: windows={len(win)} predictions={len(pred)} "
                         f"features={len(feats)} activity={len(act)}")
    cols: dict[str, list] = {k: [] for k in
                             ("participant", "record", "activity", "start", "ref", "a1", "rr", "mag",
                              "interference", "confusion", "concentration", "b1")}
    ppg_prof, acc_prof = [], []
    models = {m: [] for m in ("A0", "A1", "A2", "A3", "A4", "A5")}
    keys = []
    for w in win:
        k = (w["record"], w["start_sample"])
        f = feats.get(k)
        a = act.get(k)
        p = pred.get(k)
        if f is None or a is None or p is None:
            raise ValueError(f"window {k} is not present in every artifact; refusing to pad or drop.")
        if p["participant"] != w["participant"] or p["ref_hr_bpm"] != w["ref_hr_bpm"]:
            raise ValueError(f"window {k} disagrees between windows.csv and hr_predictions_primary.csv")
        keys.append(k)
        cols["participant"].append(w["participant"])
        cols["record"].append(w["record"])
        cols["activity"].append(w["activity"])
        cols["start"].append(int(w["start_sample"]))
        cols["ref"].append(_f(w["ref_hr_bpm"]))
        cols["a1"].append(_f(p["A1"]))
        for m in models:
            models[m].append(_f(p[m]))
        cols["rr"].append(w["rr_screen_ok"] == "1")
        cols["mag"].append(_f(w["accel_mag_median_uncalibrated"], 0.0))
        pp = np.array([_f(f[b], 0.0) for b in PPG_BINS], dtype=float)
        ac = np.array([_f(f[b], 0.0) for b in ACC_BINS], dtype=float)
        ppg_prof.append(pp)
        acc_prof.append(ac)
        acc_al = np.array([_f(f[b], 0.0) for b in ACC_ALIGNED_TO_PPG], dtype=float)
        cols["interference"].append(float(sum(_f(f[b], 0.0) for b in ACC_INTERFERENCE)))
        sd_p, sd_a = float(pp.std()), float(acc_al.std())
        if sd_p > 0 and sd_a > 0:
            cols["confusion"].append(float(np.mean((pp - pp.mean()) * (acc_al - acc_al.mean())) / (sd_p * sd_a)))
        else:
            cols["confusion"].append(0.0)   # same degenerate rule m6_features applies to correlations
        cols["concentration"].append(float(pp.max() / pp.sum()) if pp.sum() > 0 else 1.0 / 14)
        cols["b1"].append(a["B1"])
    T = WindowTable(
        participant=np.array(cols["participant"]), record=np.array(cols["record"]),
        activity=np.array(cols["activity"]), start=np.array(cols["start"], dtype=np.int64),
        ref=np.array(cols["ref"], dtype=float), a1=np.array(cols["a1"], dtype=float),
        preds={m: np.array(v, dtype=float) for m, v in models.items()},
        rr_screen_ok=np.array(cols["rr"], dtype=bool), accel_mag=np.array(cols["mag"], dtype=float),
        interference=np.array(cols["interference"], dtype=float),
        shape_confusion=np.array(cols["confusion"], dtype=float),
        concentration=np.array(cols["concentration"], dtype=float),
        ppg_profile=np.vstack(ppg_prof), acc_profile=np.vstack(acc_prof),
        b1_activity=np.array(cols["b1"]), key=keys)
    expected = protocol["folds"]["expected_counts"]
    if len(T) != expected["n_total"]:
        raise ValueError(f"window count {len(T)} != protocol {expected['n_total']}")
    return T


FEATURE_NAMES = ["log1p(interference_band_share)", "spectral_shape_confusion",
                 "log(accel_magnitude_median)", "log1p(ppg_peak_concentration)"]


def feature_matrix(T: WindowTable) -> tuple[np.ndarray, list[str]]:
    """The four declared, input-only artifact descriptors, in protocol order.

    The order is asserted against the protocol so a reordered or renamed `sigma_model` block
    fails loudly here instead of silently swapping two coefficients.
    """
    declared = [f["name"] for f in load_protocol()["sigma_model"]["features_input_only"]]
    if declared != FEATURE_NAMES:
        raise ValueError(f"protocol sigma features {declared} do not match code order {FEATURE_NAMES}")
    X = np.column_stack([np.log1p(T.interference), T.shape_confusion,
                         np.log(np.maximum(T.accel_mag, 1e-3)), np.log1p(T.concentration)])
    return X, list(FEATURE_NAMES)


def fold_masks(T: WindowTable, protocol: dict) -> tuple[np.ndarray, np.ndarray]:
    """Subject-disjoint (D_cal, D_test) masks, selected by sorted participant id."""
    cal_ids = list(protocol["folds"]["calibration_subjects"])
    test_ids = list(protocol["folds"]["test_subjects"])
    if set(cal_ids) & set(test_ids):
        raise ValueError("a participant appears in both folds")
    if sorted(set(cal_ids) | set(test_ids)) != sorted(set(T.participant)):
        raise ValueError("the protocol folds do not cover exactly the participants in the data")
    cal = np.isin(T.participant, cal_ids)
    test = np.isin(T.participant, test_ids)
    if (cal & test).any():
        raise AssertionError("fold overlap")
    cal_keys = {T.key[i] for i in np.flatnonzero(cal)}
    test_keys = {T.key[i] for i in np.flatnonzero(test)}
    if cal_keys & test_keys:
        raise AssertionError("window overlap between folds")
    if not (cal | test).all():
        raise AssertionError("a window belongs to neither fold")
    return cal, test


def errors(T: WindowTable) -> np.ndarray:
    """Signed estimate minus reference for the study estimator (A1)."""
    e = T.a1 - T.ref
    if not np.isfinite(e).all():
        bad = int((~np.isfinite(e)).sum())
        raise ValueError(f"{bad} windows lack an A1 estimate; the protocol scores all 3332")
    return e
