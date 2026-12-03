<h1 align="center">HYPERION-MDA</h1>
<h3 align="center">A crew health workstation for astronauts who cannot call a doctor</h3>

<p align="center">
  <img src="https://img.shields.io/badge/NASA%20Space%20Apps-2026-0B3D91?logo=nasa&amp;logoColor=white" alt="NASA Space Apps Challenge 2026">
  <img src="https://img.shields.io/badge/stack-FastAPI%20%2B%20React-3776AB?logo=python&amp;logoColor=white" alt="FastAPI and React">
  <img src="https://img.shields.io/badge/runs-offline%20after%20setup-2ea44f" alt="Runs offline after setup">
  <img src="https://img.shields.io/badge/license-MIT-2ea44f" alt="MIT licence">
</p>

Our entry for the **2026 NASA Space Apps Challenge**, written for the challenge *"Create Health Monitoring
Software for Astronauts on Space Missions."*

A self-contained console a crew member can use to review a health concern when the flight surgeon is tens of
light-minutes away: the readings, where each came from, whether it can be trusted, the exams, and a structured
handoff to Earth — one machine, no network.

> **Hackathon prototype, not a medical device.** No clinical validation, no flight readiness, no NASA
> endorsement. Readings, alerts and suggestions are demonstrations, not medical advice.

---

## The problem

On a Mars transit a signal takes minutes each way, and a blackout can cut the link entirely. "Call the flight
surgeon" is not an available action, so a crew member has to reach a defensible decision locally and explain it
afterwards — and on long missions, much of the responsibility for spotting a change falls on the astronaut.

That set the design brief: not a number with a red dot, but something that says what was measured, how much to
trust it, what else could explain it, what to do next, and who will see it.

---

## The idea: check the reading, not just the person

Most health dashboards fire when a vital crosses a line. In spaceflight that fails for three reasons specific
to the environment rather than to the medicine.

| Reality | Why a threshold fails | What we do instead |
| :--- | :--- | :--- |
| Crew exercise hard — around two hours a day | 150 bpm on the ergometer is normal; a threshold calls it cardiac risk | **Gate 2** models the expected exercise response and blocks the alarm when effort explains the rate |
| Motion corrupts wrist optical sensors | A corrupted window looks like a physiological event | **Gate 1** judges window quality against that person's calibrated envelope before any rate is believed |
| Manual exams age; the link drops | A stale eye scan can be days old while the wearable streams | **Gate 3** holds escalation when evidence is stale and asks for the fastest crew check instead |

The decision path is a three-stage deterministic gate, and the important part is what it refuses to do. An
uncalibrated sensor returns `UNKNOWN`, never `PASS`. A non-rate finding — an irregular rhythm, a temperature, a
radiation flag — is never suppressed, because movement does not explain those. A 180 bpm ceiling is never
suppressed by anything.

Every verdict is a pure function of the frame, that person's calibration, and a hold clock. No neural network,
no language model, so the truth table is testable and the same input always gives the same output.

---

## Architecture

![Workflow: a labelled source passes three gates, is routed through the S0-S4 lifecycle, handed off as an SBAR packet, and recorded in SQLite with a hash-chained audit log](docs/assets/hyperion-workflow.svg)

One local process serves a React interface, a JSON API and a server-sent event stream. A *case* is one crew
member's episode: telemetry, exams, calibration, lifecycle stage, outbox packets, audit entries.

| Layer | Modules | Responsibility |
| :--- | :--- | :--- |
| Input | `scenarios.py`, `replay.py`, `wearable.py` | Produce a `Frame`: hr, activity, signal quality, non-rate flags |
| Trust | `gates.py`, `context.py` | Judge the window, the rate, the evidence age |
| Clinical demo | `organs.py`, `actions.py` | Declared demo thresholds on manual exam results |
| Workflow | `workflow.py` | Map gates + organs onto one of six lifecycle stages |
| Delivery | `outbox.py`, `audit.py`, `persistence.py` | Queue, release, acknowledge, record |

The seams run one way. `gates.py` knows nothing of `workflow.py`; `workflow.py` consumes a gate *result*, never
the gate. That is why the truth table is testable with a hand-built input and no running app — and why a sensor
fault can poison one verdict without skipping a stage.

One tick is the system in miniature:

```text
clock (1 Hz) or Step +10 s
  └─ frame_at(scenario, t)          append Frame, broadcast over SSE
  └─ gates.evaluate(frame, cal)     three verdicts, pure function
  └─ organ_readings(...)            stale input becomes UNKNOWN
  └─ workflow.apply(...)            at most one transition, audited
  └─ if S4: enqueue SBAR packet     → outbox.advance() every tick
```

State lives in SQLite with WAL, isolated by `case_id`; the audit chain is app-wide and append-only. The chain is
deliberately not per-case — a per-case chain would make deleting one case look like a fresh valid history.

`api/main.py` builds the app. A pure-ASGI middleware binds `x-case-id` to a context variable for the request, so
the value reaches the threadpool worker that runs sync endpoints, and persists the case afterwards. A
persistence failure is swallowed on purpose: storage must never mask an endpoint's own error.

---

## The three gates

**Gate 1 — is the window trustworthy?** Two window statistics against limits from that person's own resting
calibration:

$$\kappa_{\text{lo}} \le \kappa \le \kappa_{\text{hi}} \;\wedge\; s \le s_{\text{hi}}$$

$\kappa$ is the fourth-moment kurtosis, $s$ the max absolute first difference per second. There is no default
cutoff: without a calibration the bounds are undefined and the gate returns `UNKNOWN` rather than inventing one.

**Gate 2 — is the elevation explained by effort?** A saturating context model over activity normalised per
person into dimensionless rest-scales $a$, so one rule transfers across fitness:

$$\hat{h}(a) = h_{\text{rest}} + R\left(1 - e^{-a/S}\right) + g\,(c - c_0)^{+}, \qquad r = h_{\text{obs}} - \hat{h}(a)$$

with $R = 80$ bpm, $S = 6$ rest-scales, $g = 4$ bpm mmHg⁻¹ and $c_0 = 3$ mmHg. A rate is explained when

$$a \ge 2 \;\wedge\; r < 2\,\hat{\sigma}_{\text{rest}}$$

The test is one-sided: at or below the prediction is explained, well above it is not, however hard the
exercise. Suppression is bounded by a 120 s hold and a latch that keeps it off until an explicit reset, so a
sustained problem cannot turn green by waiting. Above both:

$$h_{\text{obs}} \ge 180\ \text{bpm} \;\Longrightarrow\; \text{never suppressed}$$

![Gate 2 decision regions: a bounded lens where an alarm is held as explained by effort](docs/assets/gate2-regions.svg)

*Every cell is the return value of `gate2_exercise()`. The blocking region is a bounded lens: it opens near five
rest scales and closes near 151 bpm, so the 180 bpm ceiling sits outside it by construction.*

**Gate 3 — is the evidence current?** Freshness decays with evidence age in hours,

$$\tau = e^{-\lambda \Delta t}, \qquad \lambda = 0.15\ \text{h}^{-1}$$

Below $\tau < 0.5$ — about 4.6 hours — a would-be escalation is held and the crew is asked for the fastest
available check instead. The hard ceiling overrides this hold too.

Worked example from a live run: $h_{\text{rest}} = 68.41$, $a = 128.0 \Rightarrow \hat{h} = 148.41$ bpm; observed
$146.00$ gives $r = -2.40$, so Gate 2 blocks and the case sits at `S1_EXERTION_COMPENSATED`.

The gates feed six states the crew sees: `S0_NOMINAL`, `S1_EXERTION_COMPENSATED`, `S2_ACTIVE_SENSING_HOLD`,
`S3_CREW_COUNTERMEASURE`, `S4_SURGEON_ESCALATED`, `S4_SURGEON_ACKNOWLEDGED`. Which findings route onboard
rather than to the surgeon is a declared demo routing table, not a clinical protocol.

![Decision cascade: nine ordered tests, each mapped to the lifecycle stage it decides](docs/assets/hyperion-decision-cascade.svg)

*The order is the safety property — a non-rate finding and an unknown signal both outrank the exercise filter.*

---

## The workstation

The same scenario at its two extremes, captured from the running application.

![Workstation at S1: 148 bpm during exercise, Gate 2 blocking the alarm](docs/assets/workstation-exercise-blocked.png)

*148 bpm while moving: Gate 2 blocks the alarm as exercise-explained, so the case sits at
`S1_EXERTION_COMPENSATED` rather than raising a cardiac alert.*

![Workstation at S4: 187 bpm, above the hard ceiling, escalated to the flight surgeon](docs/assets/workstation-hard-ceiling.png)

*187 bpm: above the ceiling, nothing suppresses it, and the case escalates to `S4_SURGEON_ESCALATED`.*

Panels: mission clock (`Step +10 s` moves exactly ten mission seconds), body map, three-gate strip with the
evidence behind each verdict, lifecycle banner, crew instruments (PVT reaction timer, guided ONSD caliper,
vitals logger), five wired scenarios, SBAR outbox, provenance panel and audit trail.

---

## Run it

Python 3.10+ and Node.js 22+ with npm.

```bash
git clone https://github.com/Devarajan-Maheshwaran/HYPERION-MDA-NASA-SPACE-APPS.git
cd HYPERION-MDA-NASA-SPACE-APPS
bash run_workstation.sh
```

The bootstrap builds a virtualenv and the frontend, which needs network once. Open <http://localhost:8000>.
Afterwards `bash run_workstation.sh --offline` reuses what is on disk and refuses to start if anything is
missing rather than downloading silently. `PORT=9000` changes the port.

**Try this:** pick *Exercise Bout Blocks False Alarm* and step forward until heart rate passes 140. Gate 2
blocks with "rate explained by this person's activity scale" and the case sits at `S1`. Then pick *Above the
hard ceiling*: 187 bpm, no suppression, straight to `S4` with an SBAR packet in the outbox.

---

## Provenance

The hardest discipline is not mixing evidence you did not collect with evidence you did. Four lanes exist and
never merge, and a label travels with the value into the outbox and the audit trail.

| Source | What it is | What it is not |
| :--- | :--- | :--- |
| Generated scenarios | Fixed-formula signals, scripted findings | Measurements from a person |
| PhysioNet wrist PPG | Terrestrial exercise recordings, 8 participants, ODC-By 1.0 | Astronaut wearable data |
| NASA OSDR **OSD-575** | Lab serum panels, 4 crew, 7 timepoints, static file | A continuous sensor stream |
| NOAA GOES | Proton flux in pfu, space-weather context | An individual radiation dose |

![Provenance lanes: four lanes of 49 registered channels converging on one registry](docs/assets/provenance-lanes.svg)

*Counts read from `signal_registry.CHANNELS`. Each channel carries exactly one status; 22 are declared
unavailable on purpose, because a gap in the registry stays visible rather than being filled.*

A provenance label says where a value came from. It does not establish that the estimate is accurate.

---

## Handoff

An alert nobody can act on is not a decision. An escalation assembles an SBAR packet — Situation, Background,
Assessment, Recommendation — whose recommendation restates only allow-listed actions the gate already produced.
No treatment text is generated.

The outbox is store-and-forward: `QUEUED_BLACKOUT → IN_TRANSIT → DELIVERED → ACKNOWLEDGED`, with a blackout
returning packets to the queue instead of dropping them. Only a `flight-surgeon` role can acknowledge, and the
receipt is a SHA-256 hash. Every workflow event appends to a hash chain where each entry commits to its
predecessor, $H_n = \mathrm{SHA256}(n \Vert t_n \Vert \text{event}_n \Vert \text{detail}_n \Vert H_{n-1})$ from
$H_0 = \mathbf{0}$. Verification recomputes every link and reports the first index that disagrees — tamper
evidence, not tamper-proof storage, and no blockchain.

---

## Limits

- Thresholds, decay constants and routing are demo choices tuned to make behaviour observable, not clinical
  protocols. A missing or unusable reading is shown as unknown, never as healthy.
- The recorded data is terrestrial, from eight participants, and is not astronaut data.
- Recorded wrist-PPG estimates can be unreliable during exercise; the replay demonstrates software behavior,
  not medical accuracy.
- The organ panels are demo rule tables; the SBAR recommendation restates allow-listed actions.
- The outbox is a local demonstration. No operational medical service is connected.
- The audit chain gives tamper evidence under stated assumptions, not tamper-proof storage.
- Role selection is a demo switch, not an access-control boundary.

Not built, with the status the code reports: neural risk heads and MC-dropout (`NOT_IMPLEMENTED`), real Flower
federated learning and Opacus DP (toy FedAvg on generated 2-D points; the DP benchmark is a committed artifact
read back by digest), WESAD (`NO-GO` — terms and checksums unverified), automated ultrasound diagnosis (the
caliper measures a distance the crew member places). The Docker files are provided but were never built here.

---

## Evaluation

Kept for transparency; none of it is in the shipped decision path. The recorded lane, by motion regime:

<!-- BEGIN strata-compact (generated by experiments/conformal/make_tables.py; do not edit) -->
| Slice | Windows | Pipeline MAE (bpm) | No-signal baseline MAE (bpm) |
| :--- | ---: | ---: | ---: |
| All windows (pooled) | 3332.00 | 19.99 | 21.39 |
| Low Motion | 1694.00 | 20.49 | 23.67 |
| Moderate Motion | 842.00 | 16.19 | 18.86 |
| High Exertion / Motion-Cadence Overlap | 796.00 | 22.95 | 19.19 |
<!-- END strata-compact -->

Read that honestly: the pipeline's advantage over doing nothing disappears once motion dominates the window.
That is why the workstation holds and asks for a crew check instead of trusting one rate.

The abstention study tested split-conformal gating, with mean absolute error
$\mathrm{MAE} = \frac{1}{n}\sum_i \lvert y_i - \hat{y}_i \rvert$ over a slice, and a window accepted only when
its interval clears the 115 and 180 bpm decision lines. The adaptive gate lost to the ungated baseline on AURC
(22.208 vs 21.560) with $\hat{q} = 4.012$ versus $4.964$ homoscedastic — so the workstation does not use it.
Details: [experiment design](docs/EXPERIMENT-DESIGN.md) · [full written-up results](docs/CONFORMAL-ABSTENTION.md)
· [`results/`](results/).

---

## Repository

| Path | Contents |
| :--- | :--- |
| `api/` | Workstation API: gates, lanes, workflow, outbox, persistence, audit |
| `web/` | React + TypeScript interface |
| `src/hyperion_mda/` | Data adapters, signal processing, provenance registry, desktop app |
| `experiments/`, `results/` | Evaluation code and derived artifacts |
| `docs/` | [Architecture](docs/ARCHITECTURE.md) · [API contract](docs/API-CONTRACT.md) · [runbook](docs/WORKSTATION-RUNBOOK.md) · [data inventory](docs/DATA-SOURCE-INVENTORY.md) · [implementation status](docs/IMPLEMENTATION-STATUS.md) |

`pytest` runs the checks, `cd web && npm test` the frontend, and `python scripts/report_counts.py` recomputes the
channel and test counts quoted in the docs. The figures above are generated from the code by
`scripts/make_gate_figures.py` and `scripts/make_lane_figure.py`, so they cannot drift from the constants.

Background reading, none of which implies endorsement: [NASA HRP hazards](https://www.nasa.gov/hrp/hazards/) ·
[PhysioNet Wrist PPG](https://physionet.org/content/wrist/1.0.0/) ·
[NASA OSDR OSD-575](https://osdr.nasa.gov/osdr/data/osd/meta/575) ·
[NOAA SWPC](https://www.swpc.noaa.gov/).

MIT licensed. Third-party datasets keep their own terms — OSD-575 states no redistribution licence, so its raw
CSV is fetched on demand and only a provenance record (URL, size, SHA-256) is tracked.
