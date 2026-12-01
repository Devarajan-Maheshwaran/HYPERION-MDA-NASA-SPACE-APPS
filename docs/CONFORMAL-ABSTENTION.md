# Calibrated abstention for a motion-corrupted heart-rate alarm: a post-hackathon audit

**Status: exploratory scaffolding, not a validated method.** This document records a diagnostic performed
after the NASA Space Apps submission, on the same 8 participants the prototype was built on. The split-conformal
guarantee does not hold at this sample size -- at alpha = 0.10 it needs at least 9 exchangeable calibration
units and has 4 subjects -- so nothing here should be read as a coverage claim, a clinical result, or a
finished study. What it does record is where the prototype's error lives and why the obvious fix needs data
the hackathon did not have. See section 8 for what would close the gap.

Not a medical device, not a clinical alarm evaluation, no astronaut data. Every number below is written by
`experiments/conformal/run_ablation.py` into `results/` and re-derived independently by
`experiments/conformal/verify_ablation.py`; nothing here is typed by hand.

---

## 1. Question

The repository's heart-rate pathway estimates HR from wrist PPG under exercise motion, then lets a
hand-written gate decide whether an alarm fires. The aggregate accuracy of that pathway was reported
as MAE 23.671031 bpm (participant-macro, estimator A1) against 24.177234 bpm for the constant-rate
baseline — a difference small enough to be inconclusive, and the reason this study exists.

Two questions are answered here, in order:

1. **Where** does the error actually live? Is it concentrated in a motion regime that pooling hides?
2. **Can** a distribution-free uncertainty gate, abstaining whenever its own interval is too wide to
   decide, turn that structure into a better operating point than "always trust the estimate" or the
   shipped `if`/`else` gate?

The answer to (1) is yes, with a caveat about what the motion index means. The answer to (2) is no,
at the pre-declared coverage level, and §6 explains the mechanism rather than hiding it.

## 2. Protocol

Frozen in [`../experiments/conformal/conformal-protocol.json`](../experiments/conformal/conformal-protocol.json)
(sha256 recorded in [`../results/hyperion_run_manifest.json`](../results/hyperion_run_manifest.json)),
which the code refuses to run against if the pinned inputs change.

| Element | Value |
| :--- | :--- |
| Protocol id | `hyp-cp-1` |
| Inputs | 5 byte-pinned CSVs in `experiments/m6/outputs/` (windows, features, A1 predictions, activity predictions, aggregate) |
| Windows | 3332, 8.0 s at a 2.0 s stride, 256 Hz sample index |
| Estimator | A1 — frozen DSP peak-interval HR, training-free, no amplitude features |
| Split | `D_cal` = subjects s1,s2,s3,s4 (n=2149); `D_test` = s5,s6,s8,s9 (n=1183); one fixed split, participant-disjoint |
| Misalignment level | 1 − α = 0.90, α = 0.10 |
| Conformity score | s_i = \|y_i − ŷ_i\| / σ̂(x_i) |
| σ̂ (adaptive) | exp(θ₀ + θᵀz) ridge on log\|error\|, λ = 1.0, four input-only features, floor 1.0 bpm |
| σ̂ (homoscedastic) | median \|error\| on `D_cal` = 10.677306 bpm |
| Gate, primary | abstain (hold the alarm) iff C(x) straddles a decision line, lines 115 / 180 bpm taken from `api/gates.py` |
| Gate, secondary | the specified width rule: abstain iff \|C(x)\| > τ, τ_operating = 110 bpm, swept 20–200 bpm |
| Bootstrap | 10 000 resamples over participants, seed 20261115, via the frozen `experiments/m6/m6_metrics.py` |
| Runtime | under 0.4 s for the whole build on the verification machine; the exact figure is `results/hyperion_run_manifest.json:runtime_ms`, so it is deliberately not quoted in prose |

Rejected as σ̂ predictors, recorded so the choice is not mistaken for cherry-picking: the inverse
motion-interference ratio (correlation with \|error\| −0.05, non-monotone quartiles), PPG↔ACC spectral
lock (\|r\| ≤ 0.08), raw `accel_mag` as a multiplier (best τ gave coverage 0.001), and the frozen B1
activity head (anti-informative on held-out subjects: median \|error\| 7.88 bpm on `D_cal` runs versus
27.28 bpm on `D_test` runs).

## 3. Method

Split conformal prediction with a heteroscedastic (signal-aware) scale.

$$s_i = \frac{|y_i - \hat{y}_i|}{\hat\sigma(x_i)} \quad \text{on } D_{cal},\qquad
\hat q = s_{(\lceil (n+1)(1-\alpha)\rceil)}$$

$$C(x) = \big[\hat{y}(x) - \hat q\,\hat\sigma(x),\;\; \hat{y}(x) + \hat q\,\hat\sigma(x)\big]$$

with the rank clamped to the observed maximum, as `api/conformal.split_conformal_quantile` implements
it — the same function the study calls, so the study cannot measure a gate the product does not have.

Two abstention rules are reported, because the width rule alone is degenerate here (§6):

* **Straddle (primary).** Hold the alarm iff some decision line $t \in \{115, 180\}$ falls inside the
  interval, $\text{lower} < t \le \text{upper}$. If the interval lies entirely above the alert line the
  state is `ACTIVE`, entirely below it `NOMINAL`. A `ŷ ≥ 180` window is never held: the shipped hard
  ceiling outranks the gate.
* **Width (secondary, as specified).** Hold iff $\lvert C(x)\rvert > \tau$, τ swept over 20–200 bpm.

Coverage is the fraction of windows the gate accepts. `AURC` is the mean accepted MAE over the whole
τ sweep (or, for the straddle rule, over the ranking induced by the gate's own statistic), so no
single threshold carries the conclusion.

## 4. Stratified failure audit (`results/hyperion_strata_metrics.csv`)

Tables in §4–§7 are generated from those CSVs by `experiments/conformal/make_tables.py`; edit the
generator or the protocol, never the table.

Regimes are sliced by an input-only index — accelerometer relative band power in the 1.50–3.00 Hz
cadence-interference band — never by the reference HR or the error. Declared cuts 0.4 / 0.6
(`protocol.json:regimes`), with equal-size tertiles as the sensitivity analysis.

<!-- BEGIN strata (generated by experiments/conformal/make_tables.py; do not edit) -->
| Slice | n | A1 MAE | A1 offset-corrected MAE | share of total abs. error | A1 p90 | median ref HR | run share | A0 MAE |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| All windows (pooled as in the original finding) | 3332.00 | 19.99 | 14.60 | 1.00 | 49.66 | 99.10 | 0.22 | 21.39 |
| Low Motion | 1694.00 | 20.49 | 14.75 | 0.52 | 48.77 | 94.96 | 0.01 | 23.67 |
| Moderate Motion | 842.00 | 16.19 | 10.24 | 0.20 | 40.11 | 106.67 | 0.22 | 18.86 |
| High Exertion / Motion-Cadence Overlap | 796.00 | 22.95 | 12.24 | 0.27 | 61.93 | 101.39 | 0.67 | 19.19 |
| motion tertile 1 | 1111.00 | 22.94 | 14.76 | 0.38 | 51.62 | 95.70 | 0.00 | 25.87 |
| motion tertile 2 | 1110.00 | 14.93 | 11.19 | 0.25 | 34.00 | 97.83 | 0.06 | 18.68 |
| motion tertile 3 | 1111.00 | 22.10 | 11.95 | 0.37 | 61.35 | 103.09 | 0.60 | 19.60 |
| `walk` (protocol label) | 1097.00 | 22.17 | 9.46 | 0.37 | 48.35 | 83.03 | 0.00 | 23.40 |
| `run` (protocol label) | 732.00 | 31.47 | 12.54 | 0.35 | 84.19 | 111.30 | 1.00 | 27.00 |
| `low_resistance_bike` (protocol label) | 871.00 | 12.94 | 10.54 | 0.17 | 34.10 | 107.79 | 0.00 | 17.31 |
| `high_resistance_bike` (protocol label) | 632.00 | 12.63 | 11.07 | 0.12 | 38.66 | 119.07 | 0.00 | 17.01 |
<!-- END strata -->

Five readings of this table, all of them uncomfortable:

1. **The high-motion regime is the worst slice for A1 and the *second* best for A0.** A1: 22.95 bpm
   in High versus 20.49 in Low. A0 (constant-rate): 19.19 in High versus 23.67 in Low. Pooling them is
   exactly what makes the 23.67 versus 24.18 comparison meaningless: the two estimators are ranked
   differently depending on which motion slice you look at, and neither ranking survives pooling.
2. **The motion index is a composition descriptor, not a difficulty axis.** Mean \|error\| across five
   quantile slices of the index is `[23.961602, 20.056450, 14.113072, 18.273884, 23.546178]` bpm —
   U-shaped, Spearman ρ = −0.062140 (`stratification_sensitivity` in the manifest). High band-share
   windows are mostly *cycling*, where the PPG peak is strong and the error is small. The protocol's
   `run` label is the sharper failure axis: 31.470187 bpm MAE and 34.58 % of all absolute error from
   22.0 % of the windows.
3. **The PPG channel buys nothing in the high-motion slice.** Pooled MAE is A1 (frozen DSP) 19.992496,
   A3 (ridge on PPG features) 28.588796, A4 (ridge on PPG plus acceleration features) 28.828367 and
   A5 (ridge on acceleration features only) 29.036681, per `m6-lopo-config.json`. In the High
   Exertion / Motion-Cadence Overlap slice A5 reaches 22.531508, better than A3's 25.478283 and
   indistinguishable from A1's 22.951241. When motion dominates, the error floor is set by the motion channel,
   which is why a σ̂ built from these features cannot locate the hard windows.
4. **The sign of the headline comparison is decided by one record.** Participant-macro MAE over all windows
   is A1 23.671031 against A0 24.177234 — recomputed from the pinned artifacts and committed in
   `results/hyperion_run_manifest.json:gate_diagnostics.headline_sign_flip`, which is also what ties this
   study to `experiments/m6/outputs/hr_aggregate.csv`. Drop the single condition `s4_run`, where A0's
   per-record level offset lives, and it becomes A0 16.687275 against A1 17.459504: the no-signal baseline
   wins. One record flips the direction of the repository's central finding, which is the clearest possible
   statement of what n = 8 means.
5. **The offset column separates two different failures.** A0's error is almost entirely a per-record
   level offset (21.387004 → 10.561094 once the mean offset is removed); A1's is not
   (19.992496 → 14.598909). The baseline "beats" A1 in some slices only because it is wrong in a way
   that a per-subject mean would fix.

## 5. Ablation (`results/hyperion_ablation_metrics.csv`, pooled over `D_test`, α = 0.10)

<!-- BEGIN ablation (generated by experiments/conformal/make_tables.py; do not edit) -->
| Config | Gate rule | Coverage | Accepted MAE | Participant-macro MAE [95 % CI] | p90 abs. error | Mean interval width | Empirical coverage of the nominal interval | Decision flip | True alarms held | AURC |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| R1 Unconstrained | none: gate never abstains | 1.00 | 20.45 | 18.55 [10.92, 26.04] | 40.91 | — | — | 0.42 | 0.00 | 21.56 |
| R2 Legacy `if`/`else` | legacy if/else: RECORDED_RR_SCREEN (api/gates.gate1_sensor recorded-lane branch) | 1.00 | 20.49 | 18.55 [10.94, 26.04] | 40.96 | — | — | 0.42 | 0.00 | 21.56 |
| R3 Homoscedastic conformal | straddle: hold when C(x) crosses an alarm line | 0.01 | 63.97 | 63.97 [63.97, 63.97] | 67.16 | 106.01 | 0.95 | 1.00 | 359.00 | 21.56 |
| R4 Adaptive conformal | straddle: hold when C(x) crosses an alarm line | 0.11 | 36.54 | 36.00 [22.57, 49.44] | 69.92 | 75.46 | 0.81 | 0.57 | 331.00 | 22.21 |
| R3 Homoscedastic conformal | width: hold when \|C(x)\| > tau_clinical = 110 bpm | 1.00 | 20.45 | 18.55 [10.92, 26.04] | 40.91 | 106.01 | 0.95 | 0.42 | 0.00 | 21.56 |
| R4 Adaptive conformal | width: hold when \|C(x)\| > tau_clinical = 110 bpm | 0.83 | 19.95 | 19.02 [10.96, 27.02] | 40.24 | 75.46 | 0.81 | 0.41 | 110.00 | 22.21 |
<!-- END ablation -->

`D_test` contains 367 windows whose reference HR is at or above the 115 bpm demo alert line, and none
at or above 180 bpm. "True alarms held" counts those windows among the abstained set.

Per-regime, for R4 under the straddle rule — the row that decides whether the gate is worth anything
where it was supposed to help:

<!-- BEGIN regime-r4 (generated by experiments/conformal/make_tables.py; do not edit) -->
| Regime | n | Coverage | Accepted MAE | Mean interval width | Empirical coverage | Decision flip | True alarms held |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Low Motion | 435.00 | 0.03 | 19.85 | 104.86 | 0.96 | 0.38 | 167.00 |
| Moderate Motion | 222.00 | 0.12 | 31.80 | 76.20 | 0.82 | 0.41 | 111.00 |
| High Exertion / Motion-Cadence Overlap | 526.00 | 0.16 | 40.55 | 50.82 | 0.68 | 0.65 | 53.00 |
<!-- END regime-r4 -->

## 6. Why the adaptive gate does not pay (measured, not assumed)

* **A 90 % interval on this signal is enormous.** The calibrated constant-width interval is
  106.014310 bpm wide; the adaptive one ranges from 15.594053 to 292.537869 bpm (median 64.610767).
  The usable span of the quantity being estimated is roughly 40–200 bpm. Any decision line inside that
  interval is undecidable, which is why R3 accepts 0.68 % of windows and R4 10.65 %.
* **The scale model is subject-specific, not signal-specific.** corr(σ̂, \|error\|) is 0.589883 on `D_cal`
  and 0.034298 on `D_test`: the ridge learns the calibration subjects' residual structure and carries none of
  it across the fold boundary. The log-scale R² on `D_cal` is 0.177071, so even in-sample the features explain
  little of the residual scale. Standardised coefficients:
  log1p(interference share) −0.411902, spectral shape confusion +0.419744, log(accel magnitude)
  +0.611909, log1p(PPG peak concentration) −0.229511.
* **The fitted σ̂ is anti-correlated with the motion index it was meant to key on:**
  corr(σ̂, interference share) = −0.669751 on `D_test`. The model learned "large cadence band share ⇒
  small expected error" because in this cohort that band share marks cycling, where the estimate is
  good. The gate therefore abstains *least* where the estimator is worst, which is the opposite of the
  design intent and is what §5's per-regime table shows.
* **Abstention by width selects the subjects the estimator already handles.** R4's accepted set has
  per-participant MAE `{s5: 51.296260, s6: 18.255440, s8: 47.580627, s9: 26.885049}` while R1's is
  `{s5: 25.376067, s6: 15.998087, s8: 26.713064, s9: 6.104204}`. With four calibration subjects, the
  widest σ̂ belongs to the *cleanest* recording, so its windows clear the width cap and the difficult
  ones are kept too — and the hard tails (p90 69.921304 versus 40.906830) dominate the accepted MAE.
* **Exchangeability across held-out subjects fails**, as it must with n = 4 calibration subjects: the
  empirical coverage of the nominal 90 % interval on `D_test` is 0.809806 (R3, whose intervals are wide
  enough, reaches 0.951817). Marginal coverage on new subjects is *not* a property this study can claim.
* **Headroom was bounded before the gate was written.** Scoring with the oracle scale σ̂ = \|error\|
  yields accepted MAE 2.45 bpm at 13.8 % coverage. So a *perfect* width rule exists in principle; the
  information it needs is simply not in the amplitude-free frozen feature set, and the study does not
  pretend otherwise.

The honest summary: on this data, at this coverage level, split-conformal abstention is a *diagnostic*
of the estimator's unusability, not a fix for it. Reported as such.

## 7. Where the trade-off does close (`results/hyperion_alpha_sweep.csv`)

1 − α was fixed at 0.90 before the sweep, and the sweep is reported so that no single α is load-bearing.
Straddle rule, `D_test` pooled:

<!-- BEGIN alpha-sweep (generated by experiments/conformal/make_tables.py; do not edit) -->
| α | q̂ R3 / R4 | width R3 / R4 (bpm) | coverage R3 / R4 | accepted MAE R3 / R4 | empirical 90 % coverage R3 / R4 | true alarms held R3 / R4 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.05 | 6.84 / 5.71 | 146.03 / 107.39 | 0.00 / 0.04 | — / 44.47 | 0.99 / 0.88 | 367.00 / 350.00 |
| 0.10 | 4.96 / 4.01 | 106.01 / 75.46 | 0.01 / 0.11 | 63.97 / 36.54 | 0.95 / 0.81 | 359.00 / 331.00 |
| 0.20 | 3.16 / 2.72 | 67.57 / 51.21 | 0.05 / 0.22 | 46.05 / 27.58 | 0.85 / 0.69 | 320.00 / 297.00 |
| 0.30 | 2.11 / 2.11 | 45.03 / 39.69 | 0.17 / 0.37 | 35.66 / 23.68 | 0.65 / 0.57 | 258.00 / 260.00 |
| 0.50 | 1.00 / 1.29 | 21.35 / 24.23 | 0.64 / 0.58 | 22.52 / 22.30 | 0.28 / 0.33 | 152.00 / 197.00 |
| 0.70 | 0.52 / 0.77 | 11.09 / 14.53 | 0.79 / 0.75 | 21.40 / 21.83 | 0.15 / 0.17 | 71.00 / 119.00 |
<!-- END alpha-sweep -->

Two facts fall out. First, the adaptive scale is only decision-relevant once the interval is allowed to
be wrong more often than 30 % of the time — at α = 0.30 it accepts 36.7 % of windows at 23.678309 bpm
against the homoscedastic 35.659762 bpm, and at α = 0.50 the two are indistinguishable. Second, every
row that gains accuracy gains it by *holding true alarms*: 367 of 367 at α = 0.05, 331 of 367 at the
pre-declared α = 0.10. A gate that suppresses the alarm on 90 % of the windows that genuinely exceed
the alert line is not a safer alarm, it is a disabled one. This is the strongest argument in the repo
for replacing threshold alarm logic with interval-valued logic, and against claiming any safety gain.

## 8. What this cannot claim at n = 8, and what would fix it

The sample-size argument is short enough to state exactly. Split conformal takes the `ceil((m+1)(1-alpha))`-th
smallest score over `m` exchangeable calibration units, and the interval is finite only when that index is at
most `m`. At alpha = 0.10 the requirement is `m >= 9`; this study calibrates on **4 subjects**. The bound is
therefore not weak here, it is vacuous, and the number the code reports is a heuristic that happens to be
finite rather than a distribution-free 90 % interval.

The tempting rebuttal -- "but there are 2149 calibration windows" -- is the hypothesis this audit tested and
rejected. Windows from one participant overlap by 6 s and share that participant's error offset, so they are
not exchangeable units; the manifest records the consequence, with corr(sigma-hat, |e|) at 0.59 on calibration
subjects and 0.034 on held-out ones.

Closing the gap needs, concretely:

* **more exchangeable units**, i.e. a subject-disjoint cohort well past nine participants;
* **raw waveforms**, so the DSP stage can be re-run rather than only its derived windows (PPG-DaLiA and
  TROIKA are the intended sources, being larger wearable-exercise corpora with reference heart rate);
* **a motion-invariant uncertainty proxy learned across subjects**, which is a different modelling problem
  from the per-subject scale fitted here.

Until then this module is architectural scaffolding: the plumbing for replacing hardcoded `if`/`else` gates
with interval-valued decisions, built so that the replacement can be evaluated properly when the data exists.

## 9. Threats to validity

* **One fixed split**, 4 versus 4 subjects. No cross-fitting, no variance over splits — the reported
  differences are not robust across resamples of *which subjects* are held out.
* **n = 8 terrestrial adults**, PhysioNet Wrist PPG During Exercise v1.0.0, chest-ECG-derived reference
  HR, `RECORDED` lanes only. No astronaut data exists in this repository and none is implied.
* **Not a clinical evaluation.** The 115 bpm alert line and the 180 bpm ceiling are demo thresholds from
  `api/gates.py`, used here because a gate must be evaluated against the decision it actually guards.
* **The regime labels are not available to a live gate.** `run` is a protocol condition; the best
  input-only run detector tested on the 19 records reaches precision 1.000 / recall 0.683 and is
  reported descriptively only.
* **τ_operating = 110 bpm was picked after looking at `D_test` curves**, and the 0.4 / 0.6 regime cuts with
  it. Disclosed in `protocol.json:disclosure`; the AURC and the full τ and α sweeps, not that point, carry the
  conclusion. The sweep also bounds the exposure honestly: the *ranking* of the four rows is not α-invariant
  (the straddle rule loses to ungated at α = 0.10, the width rule is a no-op from α = 0.30 because a 39.7 bpm
  interval never reaches τ = 110), so what the sweep supports is the cost of abstaining, not one winner.
* **One record decides the sign of the headline comparison.** Participant-macro MAE is A1 23.671031 against
  A0 24.177234 over all eight participants, and A0 16.687275 against A1 17.459504 once `s4_run` is removed
  (`results/hyperion_run_manifest.json:gate_diagnostics.headline_sign_flip`). At n = 8 that is a sensitivity
  result, not a nuisance: it is why no accuracy win is claimed anywhere in this document.
* **Reference values are rounded** to 6 decimal places in the committed CSVs, so MAE cannot be re-derived
  from the signals here; the study consumes the CSVs as the source of truth and pins their hashes.
* **The width metric is reported both ways** (over all sliced windows and over accepted windows), because
  the accepted-set version is what a fixed τ acts on and the all-windows version is what a reader
  checking "how wide is a 90 % interval" wants.

## 10. Reproduce

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-api.txt -r requirements-analysis.txt
PYTHONPATH=src .venv/bin/python -m pytest tests tests_api experiments/m6/tests experiments/conformal/tests -q
.venv/bin/python experiments/conformal/run_ablation.py --check     # writes results/ and verifies it
.venv/bin/python experiments/conformal/verify_ablation.py          # stdlib-only re-derivation, 565 checks
.venv/bin/python experiments/conformal/make_tables.py --check    # the tables in this file match the CSVs
.venv/bin/python experiments/m6/verify_m6.py                        # 1187 checks on the frozen upstream run
.venv/bin/python experiments/conformal/make_figures.py              # docs/assets/*.svg, *.gif + figure manifest
```

`run_ablation.py --check` recomputes every cell of `results/hyperion_ablation_metrics.csv` and
`results/hyperion_strata_metrics.csv` and fails if the committed file is not reproduced bit-for-bit in
its formatted form; `verify_ablation.py` re-derives the same cells from
`results/hyperion_window_scores.csv` with the standard library only, re-computes q̂ from the calibration
rows alone, and cross-checks two numbers against the independently verified `experiments/m6/outputs/`
(the A1 participant-macro MAE over all windows, and over the windows the shipped `RECORDED_RR_SCREEN`
branch passes — the latter is what proves row R2 is the repository's own gate and not an invented one).

## 11. What changed in the runtime

`api/conformal.py` gained `split_conformal_interval`, `normalised_scores`, `decision_state` and
`width_state` so that the study and the product share one definition of the gate; `split_conformal_quantile`
and its upper-bound semantics are untouched, `api/gates.py` is untouched, and the conformal stage is a
separately labelled stage rather than a modification of the shipped gates. The study's
`check_scalar_api_agreement` guard runs the scalar library over all 1183 held-out windows and requires
zero disagreements — a guard which, when first written, was itself inverted and therefore vacuous;
the test suite now pins its direction.
