# Architecture

How the shipped workstation is put together, why it is split the way it is, and where the
seams are. Every claim here is checkable against `api/`, `web/src/` and `src/hyperion_mda/`.

For the earlier desktop-era design and the MVP target it was aiming at, see
[ARCHITECTURE-HISTORY.md](ARCHITECTURE-HISTORY.md). That document is retained because the frozen
M6 protocol and the traceability map cite it; it describes a plan, not this build.

---

## 1. What the system is

One local process serves a React interface, a JSON API and a server-sent event stream. A case is
a single crew member's health episode: its telemetry, manual exams, calibration, lifecycle stage,
outbox packets and audit entries.

```text
                     ┌──────────────────────────────────────────┐
  one mission tick   │  scenario engine  →  Frame              │   hr, activity, SQI,
  (1 Hz, or Step) ──▶│  api/scenarios.py    api/models.py       │   non-rate flags, CO2
                     └───────────────────┬──────────────────────┘
                                         ▼
                     ┌──────────────────────────────────────────┐
                     │  three deterministic gates              │   GateVerdict × 3
                     │  api/gates.py        (no ML, no LLM)    │   → frame.state
                     └───────────────────┬──────────────────────┘
                          ┌──────────────┴──────────────┐
                          ▼                             ▼
        ┌────────────────────────────┐   ┌────────────────────────────┐
        │  organ rule table (DEMO)   │   │  lifecycle FSM             │
        │  api/organs.py             │──▶│  api/workflow.py           │
        │  stale input → UNKNOWN     │   │  S0 … S4 (6 stages)        │
        └────────────────────────────┘   └─────────────┬──────────────┘
                                                       ▼
                     ┌──────────────────────────────────────────┐
                     │  handoff                                 │
                     │  SBAR packet → outbox → surgeon ack      │
                     │  api/outbox.py        api/actions.py     │
                     └───────────────────┬──────────────────────┘
                                         ▼
                     ┌──────────────────────────────────────────┐
                     │  persistence                             │
                     │  SQLite (per case) + SHA-256 audit chain │
                     │  api/persistence.py   api/audit.py       │
                     └──────────────────────────────────────────┘
```

Nothing in that column calls a model, a network service or another case's data. Given the same
frame, the same calibration and the same hold clock, every box produces the same output.

---

## 2. The five layers and their seams

| Layer | Modules | Responsibility | Does not |
| :--- | :--- | :--- | :--- |
| **Input** | `scenarios.py`, `replay.py`, `workstation.py`, `wearable.py` | Produce a `Frame` from a scripted scenario, a recorded replay, or a manual exam | Decide anything |
| **Trust** | `gates.py`, `context.py`, `robust.py` | Judge the window, the rate and the evidence age | See the case lifecycle |
| **Clinical demo** | `organs.py`, `actions.py` | Apply declared demo thresholds to manual exam results | Produce a risk score |
| **Workflow** | `workflow.py` | Map gates plus organs onto one of six stages | Write to disk |
| **Delivery** | `outbox.py`, `audit.py`, `persistence.py` | Queue, release, acknowledge and record | Change a verdict |

The seams are one-directional. `gates.py` imports `models.py` and `context.py`; it does not know
`workflow.py` exists. `workflow.py` imports the gate *result*, never the gate. `outbox.py` is
handed a packet and a clock. That is what makes the gate truth table testable in isolation —
`tests_api/` can drive `gates.evaluate()` with a hand-built `GateInput` and no app at all.

### Why the gate is separate from the lifecycle

They answer different questions and fail differently. The gate answers *can this reading be
believed*, and one uncalibrated sensor should poison exactly one verdict. The lifecycle answers
*what should happen next*, and it must keep working when the gate returns nothing — a missing
frame is `S2`, not a crash. Merging them would mean a sensor fault could silently skip a stage.

---

## 3. Request path

`api/main.py` builds the app; `api/workstation.py` registers the workstation routes on it.

1. **`CaseContextMiddleware`** (pure ASGI) reads `x-case-id`, validates it, and binds the case to
   a context variable for the life of the request. Pure ASGI rather than
   `BaseHTTPMiddleware` so the variable propagates into the threadpool worker that runs sync
   endpoints.
2. The endpoint runs against that case's `Store`.
3. On any mutating method the middleware persists the case in a `finally` block. A persistence
   failure is swallowed deliberately: storage must never mask the endpoint's own error.

34 routes are registered. They group as: case and session (`/api/case`, `/api/session`),
calibration, exams (`/api/manual`, `/api/pvt`), scenarios and streaming (`/api/scenarios`,
`/api/stream/*`), the outbox (`/api/surgeon/*`), the audit trail (`/api/audit`, `/api/audit/verify`)
and read-only lane inspection (`/api/lanes`, `/api/registry`, `/api/lab/osd575`).

---

## 4. The tick

One tick is the whole system in miniature, and the order is load-bearing:

```text
clock (1 Hz) or Step +10 s
   └─ frame_at(scenario, t)            → append Frame, broadcast over SSE
        └─ maybe_alert(frame)          → rate alarm, if the gate allows it
   └─ refresh_workflow()
        ├─ organ_readings(checks, context, mission_now)   → stale input becomes UNKNOWN
        ├─ workflow.apply(stage, frame, organs, active_exam)   → at most one transition
        ├─ if stage == S4: enqueue_escalation()            → SBAR packet into the outbox
        └─ outbox.advance(now, blackout)                   → QUEUED → IN_TRANSIT → DELIVERED
   └─ broadcast_state()                → one state payload to every open tab
```

Transitions are recorded only when they happen, and each one writes an audit entry. The outbox is
advanced every tick regardless of whether a stage changed, because time passing is itself the
event that releases a queued packet.

---

## 5. State and persistence

- **In-process**: one `Store` per case holding frames (last 600), calibration, manual checks,
  hold clock and workflow record.
- **SQLite**: telemetry history, manual exams, calibrations, workflow stage, outbox packets and
  alerts, isolated by `case_id`. `db_path=None` keeps a private in-memory database so the test
  suite stays isolated per app instance.
- **Audit chain**: app-wide, append-only, and each block records the case id inside its hashed
  detail. It is written by `audit.append()` and verified by recomputation in `audit.verify()`.

The chain is deliberately not per-case. A per-case chain would let a deletion of one case's
records look like a fresh, valid history.

### Where the current design is weak

Worth stating plainly, since these are the parts a reviewer should push on:

- **Synchronous SQLite on the event loop.** The measured cost is roughly 10 ms per tick on the
  development machine. That is acceptable at 1 Hz and would not be at 10 Hz.
- **Duplicate `t_s` is rejected by an integrity constraint, not by an explicit invariant test.**
  The behaviour is correct; the intent is implicit in the schema rather than stated in code.
- **The workstation state lives in one process with one lock.** Multi-user use would need the
  store to move behind the database rather than sit in front of it.

---

## 6. Two frontends, one contract

| Surface | Technology | Purpose |
| :--- | :--- | :--- |
| `web/src/` | React 18 + TypeScript, built with Vite | The workstation: body map, gate strip, lifecycle banner, instruments, outbox, audit |
| `src/hyperion_mda/app.py` | Tkinter, standard library only | Desktop inspection of data lanes and the OSD-575 import |

They do not share code. They share the API contract and the signal registry: `signal_registry.py`
is the single place a channel status is assigned, and both surfaces read it rather than deciding
for themselves.

The desktop app has no third-party dependency. The web build needs Node at build time only — the
served artifact is static, and the runtime remains a single Python process.

---

## 7. Lanes and the boundary that matters

Four provenance lanes, described in [DATA-SOURCE-INVENTORY.md](DATA-SOURCE-INVENTORY.md). The
architectural rule is that `api/lanes.py` composes them read-only and reports `available: false`
with a reason when a lane's data is absent. Nothing is fabricated to fill a gap, and no lane's
values are passed into another.

That is why a missing OSD-575 download produces a labelled empty panel rather than an error, and
why the audit chain never mixes a simulated frame with a laboratory value in one block.

---

## 8. Evaluation is outside the system

`experiments/` is not imported by `api/` and cannot affect a verdict. The conformal study and the
M6 LOPO study read committed artifacts and write reports. This separation is the reason the
README can say the shipped decision path has no ML in it while still publishing evaluation
numbers: the numbers describe a rejected approach, not the running code.

---

## 9. What is deliberately absent

Each of these was considered and left out. The reason is given so the omission reads as a
decision rather than an oversight.

| Absent | Why |
| :--- | :--- |
| Neural risk heads, any LLM in the decision path | Untestable against a truth table; unusable as evidence in an explanation |
| Clinical thresholds presented as validated | No validation data exists; demo thresholds are labelled as such everywhere |
| Blockchain or distributed ledger | A local hash chain gives the same tamper evidence without a false claim |
| Multi-user auth and roles | The workstation is a local demo; the role switch is visible rather than simulated as security |
| Real DTN / agency links | No mission network; comms delays are labelled demo timers |
| Physiological modelling of the six organs | The organ panels are declared rule tables, not a physiology model |

Full list with status: [IMPLEMENTATION-STATUS.md](IMPLEMENTATION-STATUS.md).
