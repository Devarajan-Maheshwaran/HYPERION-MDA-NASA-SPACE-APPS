# Experiment design and decision record

This is the record of **what was asked, what was chosen, what was rejected, and how to re-run it** for a
post-hackathon engineering audit. It is deliberately not a results table: the numbers live in `results/`, and
every one of them is re-derived from committed bytes by `experiments/conformal/verify_ablation.py` on demand.

**What this is not.** It is not a finished study. The cohort is 8 participants, there is one split, and the raw
waveforms are not available, so the conformal stage is scaffolding whose guarantee is vacuous at this sample
size (see §3.0) rather than a validated method. The audit is useful because it says precisely where the
prototype's error lives and precisely why the obvious fix needs data the hackathon did not have.

Read this if you want to know *why* the audit is shaped the way it is, or to defend a choice in it. For the
full per-slice detail see [`CONFORMAL-ABSTENTION.md`](CONFORMAL-ABSTENTION.md); for the frozen upstream protocol
see [`M6-LOPO-PROTOCOL.md`](M6-LOPO-PROTOCOL.md).

**Every factual claim in this document is sourced in brackets to the committed file it came from.** Values are
rounded to 3 significant figures where prose reads better; the artifact is the authority.

---

## 0. What this repository is, and in what order it was built

| Stage | What it is | When |
| :--- | :--- | :--- |
| **1. Workstation prototype** | The NASA Space Apps Challenge entry: an offline-first crew health workstation — API, React UI, alarm gates, audit chain, replay of pinned recordings. | Challenge submission |
| **2. M6 LOPO study** | A frozen leave-one-participant-out evaluation of heart-rate estimators on recorded exercise data. Produced the byte-pinned artifacts stage 3 consumes. | After submission |
| **3. Conformal abstention study** | The research question this document describes: can a calibrated uncertainty gate decide *when not to assert* a heart-rate alarm? Answer: not on this data. | After submission |

The ordering matters for how the work should be read. Stage 1 is an engineering prototype shipped under a
deadline and is the deliverable. Stages 2–3 are a diagnostic performed afterwards on the same data — they
carry no new algorithm and make no population-level claim.

What the audit establishes is narrow and, I think, worth writing down: the pooled error comparison was an
average of two populations with opposite orderings, and a calibrated abstention gate at this cohort size
cannot tell a good window from a bad one. The second point follows from the sample size rather than from a
discovery, which is why stage 3 is presented as scaffolding for a larger cohort and not as a result; see §3.0
and §4.

---

## 1. Stage M6 — the baseline this study consumes

**Question.** How accurately can heart rate be recovered from wrist PPG during exercise, evaluated honestly
across people?

**Protocol choice.** Leave-one-participant-out over sorted participant IDs, with no random splitting at any
level. Window = 8 s at a 2 s stride; windows never cross a record. Reference is the chest-ECG-derived rate
supplied with the dataset. `[experiments/m6/m6-lopo-config.json: folds, windows, reference]`

**Why this and not a random split.** A random window split puts windows from the same person in both
train and test. Adjacent windows overlap by 6 s, and each participant has a personal HR offset, so a random
split measures memorisation of the person, not generalisation across people. Participant-level splitting is
the only arrangement in which the reported error answers a question a new crew member would pose.

**Estimators compared.** A0 (training mean — the no-signal baseline), A1 (frozen M5 peak-interval DSP), A2
(spectral peak), A3 (ridge on PPG features), A4 (ridge on PPG + accelerometer features), A5 (ridge on
accelerometer features only — "how predictable is HR from motion alone").
`[experiments/m6/m6-lopo-config.json: hr_models]`

A1 is the one that matters here, and it is a **fixed DSP rule with no fitted parameters**
`[conformal-protocol.json: estimator.why_this_estimator]`. That property is why stage 3 can use it: a
training-free estimator cannot leak fitted state across a subject split, so a split-conformal guarantee
holds by construction rather than by hope.

**Data.** PhysioNet Wrist PPG During Exercise v1.0.0 (ODC-By 1.0), 8 participants, 19 records, chest-ECG
reference. **Recorded terrestrial adults doing laboratory exercise — not astronaut data.**
`[experiments/m6/m6-lopo-config.json: dataset, scope]`

**Reproduce.**

```bash
python experiments/m6/run_m6.py        # needs the raw PhysioNet cache; NOT reachable offline
python experiments/m6/verify_m6.py     # 1187 checks, stdlib only, needs nothing external
```

**Outputs.** `experiments/m6/outputs/` — five files pinned by SHA-256 in
`conformal-protocol.json: source_of_truth.pinned_sha256`, and `report.md` rendered from `results.json`.

**Honest limitation of this stage.** The raw `.hea/.dat/.atr` recordings are not in git (the dataset
licence permits redistribution of derived work, not necessarily of the raw archive, and the archive is not
reachable from the verification environment). The DSP stage therefore **cannot be re-run here**; the derived
per-window outputs can be, and are, re-verified. `[conformal-protocol.json: source_of_truth.why_artifacts_not_raw]`

---

## 2. Stage 3, question 1 — why is the pooled 23.67 bpm number uninformative?

**Question.** The repository reported participant-macro MAE ≈ 23.67 bpm for A1 against 24.18 bpm for the
no-signal baseline A0. Is that a weak win, a weak loss, or a statistic that hides its own structure?
`[conformal-protocol.json: study_questions.Q1]`

**Protocol choice.** Slice the *same* 3332 evaluation windows by an **input-only** motion index —
`interference_band_share`, the sum of accelerometer relative band powers in 1.50–3.00 Hz — at declared cuts
of 0.4 and 0.6, with equal-tertile slices as a sensitivity check.
`[conformal-protocol.json: regimes]`

**Why 1.50–3.00 Hz.** Because 1.5–3.0 Hz *is* 90–180 bpm. A stride or step peak in that band is spectrally
indistinguishable from the cardiac component the estimator is trying to read, so the index measures the
specific physical failure mode rather than a proxy for "hardness". The cut positions sit between the
protocol conditions' own medians (walk 0.31, low-resistance cycle 0.34, high-resistance cycle 0.37, run 0.69
on the full cohort) — that is, where any boundary would have to fall.
`[conformal-protocol.json: regimes.cut_rationale]`

**Why slices at all, and not a regression.** A monotone index would let a single correlation coefficient
stand in for the analysis. The index turned out to be **U-shaped** in error, so a slope would have been
actively misleading. Equal tertiles are reported alongside the declared cuts so the result cannot be an
artefact of where the lines were drawn. `[results/hyperion_run_manifest.json: stratification_sensitivity]`

**Rejected alternative, recorded before running.** The frozen B1 activity head (a model that predicts
exercise mode) was the obvious candidate for a "regime" input. It was rejected because it is
**anti-informative on held-out subjects**: median |error| on calibration runs was lowest (7.88 bpm) exactly
where test-set run error was highest (27.28 bpm). Reporting that as a measured negative rather than dropping
it is the point — it is evidence about why activity labels are the wrong axis.
`[conformal-protocol.json: sigma_model.rejected_candidates_recorded_before_running]`

**Reproduce.**

```bash
python experiments/conformal/run_ablation.py
python experiments/conformal/verify_ablation.py     # 565 checks, standard library only, no NumPy
```

**Outputs.** `results/hyperion_strata_metrics.csv`, `results/hyperion_window_scores.csv`,
`results/hyperion_run_manifest.json`.

---

## 3. Stage 3, questions 2–3 — does conformal abstention work here, and does an adaptive width help?

**Questions.** Can a split-conformal gate, calibrated on a subject-disjoint fold, decline windows that
cannot support an alarm decision — and at what cost in coverage (Q2)? Does a signal-aware width buy anything
over a constant one (Q3)? `[conformal-protocol.json: study_questions.Q2, Q3]`

### 3.0 Why the guarantee is vacuous at this sample size

Split conformal calibration takes the `ceil((m+1)(1-α))`-th smallest conformity score, where `m` is the number
of exchangeable calibration units, and returns a finite interval only when that index is at most `m`. The
requirement is therefore `ceil((m+1)(1-α)) <= m`, which at α = 0.10 means:

| α | Minimum `m` for a finite interval | This study |
| ---: | ---: | :--- |
| 0.05 | 19 | 4 subjects |
| **0.10** | **9** | **4 subjects** |
| 0.20 | 4 | 4 subjects (marginal) |

At the pre-declared α = 0.10 the calibration set holds 4 subjects, so the index falls outside the sample and
the honest interval is `[0, ∞)`. What the code returns is the largest observed score, which is not a
distribution-free 90 % bound — it is a heuristic that happens to be finite.

The 2149 calibration *windows* do give `m = 2149` numerically. That substitution is what the study tests and
what the measurement rejects: consecutive windows from one participant overlap by 6 s and share that
participant's error offset, so they are not exchangeable units. The evidence is in the manifest — corr(σ̂, |e|)
is 0.59 on the calibration subjects and 0.034 on held-out ones — and it is why the negative result belongs to
the sample size, not to the method.

Closing the gap requires a subject-disjoint cohort well past nine, which for this task means raw waveforms from
a larger wearable-exercise corpus (PPG-DaLiA, TROIKA) rather than further analysis of these eight participants.

### 3.1 The split

One fixed, subject-disjoint split: calibration = {s1, s2, s3, s4} (2149 windows), test = {s5, s6, s8, s9}
(1183 windows). Rule: sorted participant IDs, first four to calibration, **fixed before the split was
computed** — no stratified or outcome-aware assignment.
`[conformal-protocol.json: folds; results/hyperion_run_manifest.json: samples]`

**Why one split and not cross-fitting.** Cross-fitting over many splits would *average away* the instability
that is the finding. With 4 test subjects, the interesting quantity is how much the answer moves when one
person moves — and that is measured directly (see §4). A single declared split plus an explicit sensitivity
analysis is more honest than a mean over splits that hides the spread.

**Leakage controls, asserted in tests.** Windows never cross a record; each participant lives entirely in one
fold; the sigmâ model is fitted only on calibration rows; a test perturbs `D_test` and proves no fitted
quantity moves. `[conformal-protocol.json: folds.leakage_checks_asserted_in;
experiments/conformal/tests/test_conformal_study.py]`

### 3.2 The conformity score

Nonconformity `s_i = |y_i − ŷ_i| / σ̂(x_i)`, finite-sample quantile at 1 − α = 0.90, interval
`C(x) = ŷ ± q̂·σ̂(x)`. (The exact quantile is `ceil((n+1)(1−α))/n`-indexed, not a naive percentile — the
difference is one row at this n, and it is asserted.)
`[conformal-protocol.json: conformity; experiments/conformal/study_gate.py]`

**Why normalised and not absolute residuals.** With unnormalised scores a single wide-error participant
dictates a constant interval for everyone. Normalising is the mechanism by which a *heteroscedastic* problem
can be handled by a *homoscedastic* guarantee — which is exactly what Q3 tests.

### 3.3 The abstention rule — and the one choice that was made after seeing test curves

**Primary rule (declared):** abstain (hold the alarm) when the interval `C(x)` straddles an alarm threshold
(115 or 180 bpm), because that is precisely the case in which the data cannot decide the alarm.
**Secondary rule (reported, not primary):** abstain when the total interval width `|C(x)| > τ`, with
τ_operating = 110 bpm. `[conformal-protocol.json: gates]`

**Disclosed selection.** τ = 110 was picked after an exploratory pass that looked at test curves. That is a
real researcher-degrees-of-freedom exposure and it is recorded as such. The mitigation is structural, not
rhetorical: the full τ sweep from 40 to 200 bpm and the area under the risk–coverage curve are the primary
quantitative results, and neither depends on 110. `[conformal-protocol.json: disclosure[1]]`

### 3.4 The width model, and what was thrown away

`σ̂(x) = max(exp(θ₀ + θ·x), σ_floor)`, closed-form ridge (λ = 1.0) on `log|e|` over **calibration rows only**,
four **input-only** features: `log1p(interference_band_share)`, `spectral_shape_confusion`,
`log(accel_magnitude_median)`, `log1p(ppg_peak_concentration)`. The floor (1.0 bpm) is a guard rail against
`exp()` underflow producing a zero-width interval, not a tuning knob.
`[conformal-protocol.json: sigma_model.form, features_input_only]`

**Rejected before running, with the number that killed each:** spectral lock distance (|r| ≤ 0.08 with
error), individual band powers (none reached |r| = 0.08), and the B1 activity head (anti-informative, §2).
`[conformal-protocol.json: sigma_model.rejected_candidates_recorded_before_running]`

**Stated headroom before the result was known.** An oracle scale σ̂ = |error| would give 2.45 bpm at 13.8 %
coverage. That bound was recorded *up front* so the eventual failure could not be mistaken for
implementation error: the information ceiling was known to exist, and the shipped features did not reach it.
`[conformal-protocol.json: sigma_model.expected_headroom]`

### 3.5 What is not claimed

No astronaut or clinical validation; no HR-algorithm improvement (the gate changes what is *asserted*, not
what is *estimated*); no coverage guarantee for the workstation demo path, which still runs on simulated
residuals; no claim that a 90 % interval supports a threshold alarm. `[conformal-protocol.json: not_claimed]`

**Reproduce.**

```bash
python experiments/conformal/run_ablation.py            # writes results/
python experiments/conformal/run_ablation.py --check    # re-derives and diffs, writes nothing
python experiments/conformal/verify_ablation.py         # independent stdlib re-derivation, 565 checks
python experiments/conformal/make_tables.py --check     # docs match the CSVs
python experiments/conformal/make_figures.py            # redraw docs/assets/
```

**Outputs.** `results/hyperion_ablation_metrics.csv` (4 configurations × 2 rules × 8 slices),
`hyperion_alpha_sweep.csv`, `hyperion_risk_coverage.csv`, `hyperion_window_scores.csv` (per-window audit
trail), `hyperion_run_manifest.json` (git head, source and output hashes, headline numbers).

---

## 4. The three decisions a reviewer should challenge

Listed here because they are the weakest points, not the strongest.

1. **n = 8 and one fixed split.** The sign of the headline comparison is decided by one record: over all 8
   participants A1 ≈ 23.67 vs A0 ≈ 24.18, and excluding `s4_run` it reverses to A0 16.69 vs A1 17.46.
   Reported as a committed sensitivity result, not a footnote.
   `[results/hyperion_run_manifest.json: gate_diagnostics.headline_sign_flip]`

2. **The scale model does not transfer across subjects.** corr(σ̂, |error|) = 0.590 on calibration but 0.034
   on test. That is the mechanism behind the negative result, not a bug to patch: the feature set measures
   the motion conditions, and the error is dominated by who the person is.
   `[results/hyperion_run_manifest.json: gate_diagnostics]`

3. **τ = 110 was chosen post hoc.** Disclosed in full in §3.3; mitigated by publishing the whole sweep.

---

## 5. Author contributions and AI assistance

Stated plainly, because a methods record that hides this is worthless.

**Author (Devarajan Maheshwaran).** The NASA Space Apps Challenge concept and the workstation prototype
(stage 1): the problem framing, the clinical-workflow design, the alarm-gate logic, the lane separation
(SIMULATED / INJECTED / RECORDED), and the offline-first architecture. The direction of the follow-up
research: the question of whether the pooled MAE comparison was meaningful, the choice to pursue a
calibrated abstention gate rather than another estimator, the decision to report the negative result rather
than tune the protocol until it looked better, and the review and sign-off of every artifact in this
repository.

**AI assistance (Claude and an Arena.ai agent, under the author's direction).** The implementation of the
stage 2 and stage 3 evaluation harness: the study modules in `experiments/conformal/`, the verifiers, the
test suite, the figure and table generators, and the first draft of the prose in this document, the README
and `docs/CONFORMAL-ABSTENTION.md`. All AI-produced work was directed, reviewed and accepted by the author,
who is responsible for its correctness.

**What this means for reading the results.** The numbers are checkable by anyone regardless of who wrote the
code: `run_ablation.py --check` re-derives every committed cell, `verify_ablation.py` re-derives them a
second time without NumPy, and the test suite asserts the properties (no leakage, permutation invariance,
monotone q̂ in α) that the method is supposed to have. Authorship matters for attributing ideas and
responsibility; reproducibility does not depend on trusting either party.

---

*Protocol version `hyp-cp-1`. Protocol SHA-256 is recorded in `results/hyperion_run_manifest.json`
(`protocol.sha256`); source hashes for every study module are in the same manifest under `source_sha256`.*
