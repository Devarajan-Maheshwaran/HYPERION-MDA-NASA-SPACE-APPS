<h1 align="center">HYPERION-MDA</h1>
<h3 align="center">A crew health workstation for astronauts who cannot call a doctor</h3>

<p align="center">
  <img src="https://img.shields.io/badge/NASA%20Space%20Apps-2026-0B3D91?logo=nasa&amp;logoColor=white" alt="NASA Space Apps Challenge 2026">
  <img src="https://img.shields.io/badge/stack-FastAPI%20%2B%20React-3776AB?logo=python&amp;logoColor=white" alt="FastAPI and React">
  <img src="https://img.shields.io/badge/runs-offline%20after%20setup-2ea44f" alt="Runs offline after setup">
  <img src="https://img.shields.io/badge/license-MIT-2ea44f" alt="MIT licence">
</p>

**HYPERION-MDA** is our entry for the 2026 NASA Space Apps Challenge, written for the challenge
*"Create Health Monitoring Software for Astronauts on Space Missions."*

It is a self-contained console a crew member can use to review a health concern when the flight surgeon is
tens of light-minutes away: the readings, where each one came from, whether it can be trusted, the exams and
notes, and a structured handoff to Earth — on one machine, with no network.

> **Hackathon prototype, not a medical device.** No clinical validation, no flight readiness, no NASA
> endorsement. Readings, alerts and workflow suggestions are demonstrations, not medical advice.

---

## The problem

The challenge brief names the hazards — radiation, isolation, distance from Earth, altered gravity, a closed
hostile environment — and makes a point that shaped everything we built: *"On long missions, astronauts carry
much of the responsibility for spotting these changes in themselves."*

Distance is the hard constraint. On a Mars transit a signal takes minutes each way and a blackout can cut the
link entirely, so "call the flight surgeon" is not an available action. A crew member has to reach a defensible
decision locally, and explain it afterwards.

That gave us our design brief: if you were the one feeling unwell, twenty minutes from help, what would you
want on the screen? Not a number with a red dot. Something that says what was measured, how much to trust it,
what else could explain it, what to do next, and who will see it.

---

## The core idea: check the reading, not just the person

Most health dashboards fire when a vital crosses a line. That fails in spaceflight for three reasons specific
to the environment rather than to the medicine:

| Spaceflight reality | Why a naive threshold fails | What we built instead |
| :--- | :--- | :--- |
| Crew exercise intensely — around two hours a day on the ergometer | A heart rate of 150 bpm during exercise is normal, but a threshold rule calls it cardiac risk | **Gate 2** models the expected exercise response and blocks the alarm when effort explains the rate |
| Motion corrupts wrist optical sensors | A corrupted window produces garbage that looks like a physiological event | **Gate 1** judges window quality against that person's calibrated envelope before any rate is believed |
| Manual exams age, and the link drops | A stale eye scan can be days old while the wearable streams every second | **Gate 3** holds escalation when evidence is stale and asks for the fastest crew check instead |

So the decision path is a three-stage deterministic gate, and the important part is what it refuses to do. An
uncalibrated sensor returns `UNKNOWN`, never `PASS`. A non-rate finding — an irregular rhythm, a temperature, a
radiation flag — is never suppressed by the exercise filter, because movement does not explain those. A 180 bpm
hard ceiling is never suppressed by anything.

Every verdict is a pure function of the frame, that person's calibration, and a suppression clock. There is no
neural network and no language model anywhere in the decision path, so the truth table is testable and the same
input always produces the same output — a property that matters when you are the one being told to stay calm.

---

## How the gates work

**Gate 1 — is the window trustworthy?** Two window statistics are compared against envelope limits derived from
that person's own resting calibration:

$$\kappa_{\text{lo}} \le \kappa \le \kappa_{\text{hi}} \;\wedge\; s \le s_{\text{hi}}$$

where $\kappa$ is the fourth-moment kurtosis of the window and $s$ its maximum absolute first difference per
second. There is deliberately no default cutoff: without a calibration the bounds are undefined and the gate
returns `UNKNOWN` rather than inventing a threshold.

**Gate 2 — is the elevation explained by effort?** The expected rate is a saturating context model. Activity is
normalised per person into dimensionless rest-scales, $a$, rather than raw acceleration units, so the same rule
transfers between crew members of different fitness:

$$\hat{h}(a) = h_{\text{rest}} + R\left(1 - e^{-a/S}\right) + g\,(c - c_0)^{+}$$

$$r = h_{\text{obs}} - \hat{h}(a)$$

with $R = 80$ bpm the demo reserve, $S = 6$ rest-scales the saturation scale, $g = 4$ bpm mmHg⁻¹ the cabin CO₂
drive and $c_0 = 3$ mmHg its baseline. Because $a$ enters through an exponential, the expectation saturates
instead of growing without bound.

A rate counts as explained by effort when both conditions hold:

$$a \ge a_{\min} \;\wedge\; r < k\,\hat{\sigma}_{\text{rest}}$$

with $a_{\min} = 2$ rest-scales and $k = 2$ personal scales. The test is deliberately one-sided: a rate at or
below what the workload predicts is explained by it, but a rate well above the prediction is not, however hard
the exercise. Suppression is bounded twice — a hold timeout $T_{\max} = 120$ s,

$$t_{\text{held}} < T_{\max}$$

and a latch that keeps suppression off until an explicit reset, so a sustained problem cannot turn itself green
by waiting. A hard ceiling outranks both:

$$h_{\text{obs}} \ge 180 \;\text{bpm} \;\Longrightarrow\; \text{never suppressed}$$

Worked example from a live run: $h_{\text{rest}} = 68.41$ bpm and $a = 128.0$ give $\hat{h} = 148.41$ bpm; the
observed $146.00$ bpm yields $r = -2.40$ bpm, so Gate 2 blocks and the case sits at `S1_EXERTION_COMPENSATED`.

**Gate 3 — is the evidence current?** Freshness is an exponential decay of evidence age in hours,

$$\tau = e^{-\lambda \Delta t}, \qquad \lambda = 0.15\ \text{h}^{-1}$$

Below $\tau < 0.5$ a would-be escalation is held and the crew is asked for the fastest available check instead.
The hard ceiling overrides this hold.

Both gates are easier to judge as pictures. Each is coloured by what the shipped code returns,
not by a re-derivation of the formula:

![Gate 2 decision regions: a bounded lens where an alarm is held as explained by effort](docs/assets/gate2-regions.svg)

*Gate 2 blocks only inside a bounded region. It opens near five rest scales — below that, even a modest
rate is unexplained — and closes near 151 bpm, so the 180 bpm ceiling is never inside it. Every cell is
the return value of `gate2_exercise()`.*

![Gate 3 freshness decay: an exponential falling through the hold line at 4.62 hours](docs/assets/freshness-decay.svg)

*Gate 3: evidence older than about 4.6 hours falls below the hold line, and a would-be escalation becomes a
request for a crew check instead.*

The gates map onto a six-state case lifecycle the crew actually sees: `S0_NOMINAL`, `S1_EXERTION_COMPENSATED`,
`S2_ACTIVE_SENSING_HOLD`, `S3_CREW_COUNTERMEASURE`, `S4_SURGEON_ESCALATED`, `S4_SURGEON_ACKNOWLEDGED`. Which
findings route to an onboard countermeasure rather than straight to the surgeon is a declared demo routing
table, not a clinical protocol.

---

## Provenance: every value says where it came from

The hardest discipline here is not mixing evidence you did not collect with evidence you did. Four lanes exist
and never merge: SIMULATED (fixed formula), INJECTED (scripted findings), RECORDED (terrestrial sensor data) and
LAB DATA (NASA laboratory measurements). A label travels with the value into the outbox summary and the audit
trail, and a simulated value is never rendered as a measurement.

| Source | What it really is | What it is not |
| :--- | :--- | :--- |
| Generated scenarios | Fixed-formula signals and scripted findings | Measurements from a person |
| PhysioNet wrist PPG | Terrestrial exercise recordings, 8 participants, ODC-By 1.0 | Astronaut wearable data |
| NASA OSDR **OSD-575** | Laboratory serum panels, 4 crew, 7 timepoints, imported as a static file | A continuous sensor stream |
| NOAA GOES | Proton flux in pfu, space-weather context | An individual radiation dose |

![Provenance lanes: four lanes of 49 registered channels converging on one registry and never merging](docs/assets/provenance-lanes.svg)

*The four lanes, with counts read live from `signal_registry.CHANNELS`. Each channel carries exactly one
status. Twenty-two are declared unavailable on purpose — a gap in the registry stays a visible gap rather
than being filled.*

A provenance label tells you where a value came from. It does not establish that the estimate is accurate, and
we have kept that distinction visible throughout.

---

## Handoff: a decision that survives the trip home

An alert nobody can act on is not a decision. When a case escalates, the workstation assembles an SBAR packet —
Situation, Background, Assessment, Recommendation — where the recommendation restates only the allow-listed
actions the gate already produced. No treatment text is generated.

The outbox is a store-and-forward queue with four observable states:

$$\texttt{QUEUED\_BLACKOUT} \xrightarrow{\text{link restored}} \texttt{IN\_TRANSIT}
\xrightarrow{\;\Delta t \ge d\;} \texttt{DELIVERED} \xrightarrow{\text{surgeon ack}} \texttt{ACKNOWLEDGED}$$

The release time for a packet is set when the link returns,

$$t_{\text{release}} = t_{\text{queued}} + d_h$$

where $d_h$ is the habitat-dependent delay — station 0.2 s, lunar 1.3 s, transit 12 s, rover 5 s as wall-clock
demo timers, standing in for real light times that are shown alongside but never claimed to be simulated
accurately. A blackout returns packets to the queue instead of dropping them, which is the whole point: the
message survives the link being gone.

Only a `flight-surgeon` role can acknowledge, and acknowledgement returns a SHA-256 receipt. Every workflow event
is appended to a hash chain where each entry commits to its predecessor:

$$H_n = \mathrm{SHA256}\big(\,n \;\Vert\; t_n \;\Vert\; \text{event}_n \;\Vert\; \text{detail}_n
\;\Vert\; H_{n-1}\big), \qquad H_0 = \mathbf{0}$$

A verification endpoint recomputes every link from $H_0$ and reports the first index where the recomputed digest
or the sequence number disagrees. That gives tamper evidence under stated assumptions — it detects edits,
reordering and truncation of the stored chain — but it is not tamper-proof, and there is no blockchain involved.

---

## What you can explore

| Part | What it does |
| :--- | :--- |
| Mission clock | Backend-owned 1 Hz clock, streamed to the browser over server-sent events. `Step +10 s` advances exactly ten mission seconds. |
| Body map | Six organ systems, clickable and keyboard-operable, each showing status plus the demo rule that produced it. Colour is never the only channel — the node carries its label and status as text. |
| Three-gate strip | Per-gate verdicts with the evidence behind each one. |
| Lifecycle banner | The current S0–S4 state with its reason and the last transitions. |
| Crew instruments | A psychomotor vigilance timer (PVT, reaction-time lapses), a guided eye ultrasound caliper (ONSD, for SANS risk), and a keyboard vitals logger. |
| Scenario controls | Five scenarios wired to the lifecycle: Nominal Rest, Exercise Bout Blocks False Alarm, High CO₂ + SANS Eye Risk, Blood Sugar & Sleep Drift, Solar Radiation Spike — plus recorded-data replay. |
| Comms outbox | SBAR drawer, delivery state, blackout toggle, role-gated acknowledgement with receipt. |
| Provenance panel | OSD-575 laboratory drawer, replay lane and GOES flux, each labelled. |
| Audit trail | Hash-chained event log with chain verification. |

The organ panels use package-declared demo thresholds (ONSD ≥ 5.8 mm, resting BP ≥ 140/90 mmHg, temperature
≥ 38 °C, fasting glucose ≥ 126 mg/dL, sleep < 4.5 h, PVT > 350 ms). They are demonstration rules, clearly
labelled as such, not validated organ-risk predictions.

---

## How it fits together

![Workflow diagram: a labelled source passes three gates, is routed through the S0-S4 lifecycle, handed off as an SBAR packet, and recorded in local SQLite state and a hash-chained audit log](docs/assets/hyperion-workflow.svg)

*One reading's path through the prototype. Every stage name, gate verdict and storage claim in this diagram was
checked against the implementation in `api/`.*

![Decision cascade: nine ordered tests, each mapped to the lifecycle stage it decides](docs/assets/hyperion-decision-cascade.svg)

*The nine ordered tests behind that path. The order is the safety property — a non-rate finding and an unknown
signal both outrank the exercise filter. Generated from `api/workflow.py` and `api/gates.py`.*

A FastAPI backend serves the built React + TypeScript frontend and the API from one local process, so the whole
workstation is a single command on a single machine. State lives in SQLite; the audit chain, manual exams,
workflow transitions and outbox packets all persist across restarts, and a case reset preserves the chain.

| Layer | Technology |
| :--- | :--- |
| Interface | React 18 + TypeScript, Tailwind, server-sent events |
| API | FastAPI + Pydantic, one process, stateless request handling |
| Decision path | Plain Python — deterministic, unit-tested, no ML in the loop |
| Persistence | SQLite with WAL, plus an append-only SHA-256 audit chain |
| Evaluation | NumPy / SciPy offline studies, kept separate from the shipped app |

For detail: [architecture](docs/ARCHITECTURE.md) · [API contract](docs/API-CONTRACT.md) · [implementation
status](docs/IMPLEMENTATION-STATUS.md).

---

## Run it

Python 3.10+ and Node.js 22+ with npm.

```bash
git clone https://github.com/Devarajan-Maheshwaran/HYPERION-MDA-NASA-SPACE-APPS.git
cd HYPERION-MDA-NASA-SPACE-APPS
bash run_workstation.sh
```

The bootstrap creates a virtual environment, installs the API dependencies, then runs `npm ci` and builds the
frontend. That first setup needs network access. Open <http://localhost:8000>.

Afterwards, reuse what is on disk with no package downloads:

```bash
bash run_workstation.sh --offline
```

`--offline` reuses the existing environment and built frontend, and refuses to start if either is missing rather
than silently downloading. Use `PORT=9000` for a different port.

### A five-minute tour

1. Open the workstation; note the SIMULATED provenance label on the default case.
2. Watch the clock advance. `Step +10 s` moves it exactly ten mission seconds.
3. Choose **Exercise Bout Blocks False Alarm**. Heart rate climbs toward ~146 bpm while movement is high. Gate 2
   blocks the rate alarm and shows the residual reasoning — the case sits at `S1_EXERTION_COMPENSATED`, not a
   cardiac alert.
4. Choose **High CO₂ + SANS Eye Risk**. The eye scan is stale, so Gate 3 holds escalation and requests the guided
   ONSD exam instead of raising an alarm.
5. Escalate a concern, open the SBAR drawer, then toggle **Rover blackout** and watch the packet sit queued
   rather than vanish.
6. Tick **Act as flight surgeon** in the outbox panel and acknowledge. The API only lets that role close a
   packet; the switch is visible rather than hidden. A SHA-256 receipt comes back.
7. Open the audit trail and verify the chain.

Detailed controls, alternate launch methods and Docker: [workstation runbook](docs/WORKSTATION-RUNBOOK.md).

---

## The workstation, running

Two captures of the same scenario at its two extremes. Both are the live application, with the
verdicts the API actually returned.

![Workstation at S1: a 148 bpm rate during exercise, Gate 2 blocking the alarm](docs/assets/workstation-exercise-blocked.png)

*Exercise raises the rate toward 148 bpm and Gate 2 blocks the alarm — "rate explained by this
person's activity scale" — so the case sits at `S1_EXERTION_COMPENSATED`. The residual trace turns
negative as the model's expectation overtakes the observation.*

![Workstation at S4: 187 bpm, above the hard ceiling, escalated to the flight surgeon](docs/assets/workstation-hard-ceiling.png)

*Same interface, opposite outcome. At 187 bpm the rate is at the hard ceiling, so Gate 2 returns
PASS rather than BLOCK and nothing suppresses it: the case escalates to `S4_SURGEON_ESCALATED`.*

![Workstation gate evidence panel showing per-gate reasoning, a delivered SBAR packet and provenance lanes](docs/assets/workstation-gate-evidence.png)

*Further down the same page: the per-gate reasoning with its inputs, an SBAR packet that reached
`DELIVERED` on its own, and the provenance lanes. The gate strip is where the "no LLM in the
decision path" claim stops being a slogan and becomes a list of numbers.*

## The replay and desktop views

![Offline replay of recorded windows through an experimental alert gate](docs/assets/conformal_trace_demo.gif)

An offline replay generated by a script from recorded data — not a live session and not a capture of the
workstation UI. It steps through windows of one terrestrial exercise recording with a gate evaluating each
window, showing where the gate holds an alert rather than acting on it.

![Desktop view of verified OSD-575 laboratory data](docs/assets/osd575-verified-desktop.png)

The Tkinter desktop application used to inspect the OSD-575 laboratory import: the verified load, the row
table, per-analyte charting and channel panels. Both interfaces are present in the repository. Import and
display rules are described in [the OSD-575 notes](docs/OSDR-OSD575-DATA.md).

---

## Scope and limits

This is a hackathon prototype. What that means in practice:

- The thresholds, decay constants and workflow rules are demo choices, tuned to make behaviour observable during
  a demonstration, not approved clinical protocols.
- The alert checks and the nominal display depend on demo calibration data. A missing or unusable reading is
  shown as unknown rather than as a healthy result.
- The recorded exercise data is terrestrial, from eight participants, and is not astronaut data.
- Recorded wrist-PPG estimates can be unreliable during exercise; the replay demonstrates software behavior,
  not medical accuracy.
- The organ panels are demonstration rule tables, and the SBAR recommendation restates allow-listed actions. No
  treatment advice is generated.
- The outbox and acknowledgement receipt are a local demonstration of message flow. No operational medical
  service is connected.
- The audit chain gives tamper evidence under its stated assumptions, not tamper-proof storage.
- Role selection is a demo switch, not an access-control boundary. The workstation is meant to be run locally.

### What is not built, and what we would build next

Four things named in the concept material are absent from this build. They are listed with the
reason, so the gap reads as a decision rather than an omission:

| Not built | Status in the code | Why it is out |
| :--- | :--- | :--- |
| Neural risk heads, MC-dropout uncertainty, a PyTorch model | `NOT_IMPLEMENTED` in the API payload and shown as such in the UI | A model with no validation data cannot be trusted, and its output cannot be explained to a crew member |
| Real federated learning over Flower, with Opacus differential privacy | FedAvg is a **toy simulation** on generated 2-D points. The DP benchmark is numpy DP-SGD with an RDP accountant, committed as an artifact and read back by digest, never recomputed at request time | Multi-site training needs partners that do not exist; DP is reported only as the accountant's own output |
| WESAD wearable dataset | Registry status is `NO-GO` | Terms, labels and checksums were not verified, so its channels stay unavailable rather than being approximated |
| Automated ultrasound diagnosis | The caliper measures a distance the crew member places; no interpretation is produced | An image classifier here would be an unsupported clinical claim |

One smaller gap remains: the Dockerfile and compose file are provided but were never built here,
because the build environment has no Docker daemon.

What we would build next, in order: a guided scenario tour, wider testing with real input devices,
and then whichever of the items above acquires the data to support it.

### Technical notes

The evaluation studies below are kept for transparency. They measure the recorded lane and an experimental
calibration approach; they are not part of the shipped decision path.

- [Experiment design and decision record](docs/EXPERIMENT-DESIGN.md) — what was measured, what was rejected, and
  how to re-run it.
- [Detailed evaluation of the recorded lane](docs/CONFORMAL-ABSTENTION.md) — per-slice numbers and the
  small-sample limits of the calibration study.
- [`results/`](results/) — committed per-window and per-slice artifacts.

The table below is the measured error of the recorded lane by motion regime, against a no-signal baseline —
evaluation numbers for the follow-up study, not a claim about the workstation's alert logic.

The headline metric is mean absolute error over a slice of windows,

$$\mathrm{MAE} = \frac{1}{n}\sum_{i=1}^{n} \big\lvert y_i - \hat{y}_i \big\rvert$$

and the abstention rule accepts a window only when its prediction interval clears the decision lines:

$$\text{accept} \iff \big[\, \hat{y} - \hat{q}\hat{\sigma},\; \hat{y} + \hat{q}\hat{\sigma} \,\big]
\cap \{\,115,\, 180\,\} = \varnothing$$

where $\hat{q}$ is the finite-sample conformal quantile at level $1-\alpha$ and $\hat{\sigma}$ the scale model.
The study found $\hat{q} = 4.012$ adaptive versus $4.964$ homoscedastic, and the adaptive gate still lost to the
ungated baseline on AURC (22.208 versus 21.560) — so the shipped workstation does not use it.

<!-- BEGIN strata-compact (generated by experiments/conformal/make_tables.py; do not edit) -->
| Slice | Windows | Pipeline MAE (bpm) | No-signal baseline MAE (bpm) |
| :--- | ---: | ---: | ---: |
| All windows (pooled) | 3332.00 | 19.99 | 21.39 |
| Low Motion | 1694.00 | 20.49 | 23.67 |
| Moderate Motion | 842.00 | 16.19 | 18.86 |
| High Exertion / Motion-Cadence Overlap | 796.00 | 22.95 | 19.19 |
<!-- END strata-compact -->

Read that honestly: the pipeline's advantage over doing nothing disappears once motion dominates the window.
That is exactly why the workstation holds and asks for a crew check instead of trusting a single rate.

---

## Repository guide

| Path | Contents |
| :--- | :--- |
| `api/` | Workstation API: gates, lanes, workflow, outbox, persistence, audit |
| `web/` | React + TypeScript interface |
| `src/hyperion_mda/` | Data adapters, signal processing, provenance registry, desktop application |
| `tests/`, `tests_api/` | Software checks and fixtures |
| `experiments/`, `results/` | Evaluation code and derived artifacts |
| `docs/` | [Runbook](docs/WORKSTATION-RUNBOOK.md) · [architecture](docs/ARCHITECTURE.md) · [API contract](docs/API-CONTRACT.md) · [data inventory](docs/DATA-SOURCE-INVENTORY.md) · [safety issues](docs/SAFETY_ISSUES.md) · [implementation status](docs/IMPLEMENTATION-STATUS.md) |

Run the checks with `pytest` and `cd web && npm test`; `python scripts/report_counts.py` recomputes the channel
and test counts quoted in the docs.

---

## Sources and licence

Background reading that shaped the problem framing — none of these imply endorsement:
[NASA Human Research Program hazards](https://www.nasa.gov/hrp/hazards/) ·
[PhysioNet Wrist PPG During Exercise](https://physionet.org/content/wrist/1.0.0/) ·
[NASA OSDR OSD-575](https://osdr.nasa.gov/osdr/data/osd/meta/575) ·
[NOAA SWPC](https://www.swpc.noaa.gov/). More in the [research bibliography](docs/RESEARCH-BIBLIOGRAPHY.md)
and the [data-source inventory](docs/DATA-SOURCE-INVENTORY.md).

Project source is under the [MIT licence](LICENSE). Third-party datasets and dependencies keep their own terms.
The OSD-575 study metadata states no redistribution licence, so its raw CSV is fetched on demand rather than
bundled — only a provenance record (URL, size, SHA-256) is tracked.
