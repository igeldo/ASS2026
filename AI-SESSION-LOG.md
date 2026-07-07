# Solar Orientation Assistant — AI Session Log

A single running record of the Claude Code (terminal) sessions for this project — one numbered
entry per session. It captures, in summary, the prompts given and the decisions/outcomes reached
each session, in chronological order. It is a curated summary, not a verbatim transcript.

---

## How to add a session

- **This is the single log — append here; don't create new files.** It lives at
  `this file`.
- After a terminal session, add the next `## Session N — <short topic>` at the **end** of this
  file (continue the numbering; no date needed).
- Under it, list the exchanges chronologically as `### 1.`, `### 2.`, … each with:
  - **Prompt:** a faithful *summary* of what the user asked (intent — not a verbatim paste).
  - **Decided / Outcome:** what was concluded or produced, with the reasoning where it matters.
- **Curate:** include requirements, decisions and their rationale, trade-offs, and sources;
  **omit** repository/git mechanics, credentials/tokens, raw tool output, system messages, and
  process chatter that isn't a project decision. English, summarized, chronological.

---

## Session 1 — Requirements engineering

Outcome: `CLAUDE.md` + `REQUIREMENTS.md` written and committed to the project repository.

### 1. Project pitch & initial requirements
**Prompt:** Set the project up for the project and (alongside choosing a project branch name)
gave the core pitch: an intelligent solar-panel orientation assistant on a **Raspberry Pi 4 (4 GB)**;
compute the **sun's angle** from configured time + geographic location; use a **camera with an ML
model** to evaluate sky information such as clouds; use a **BME680 (Adafruit 3660)** sensor for
**storm/danger warning**; output an **angle recommendation** and a **risk assessment**; expose
**REST endpoints**.
**Decided:** the project's purpose, hardware, the three data sources (sun geometry, camera + ML,
environment sensor), the two outputs (angle recommendation + risk assessment), and REST as a
required interface. (Project named `solar-orientation-assistant`.)

### 2. Framing — requirements first, not tooling-by-imitation
**Prompt:** Treat this as requirements engineering, not immediate building. The reference example's
tooling choices aren't binding here — e.g. the Python version needn't match it, and the target
hardware (a Raspberry Pi) may call for different choices anyway. REST is non-negotiable; hexagonal
architecture is liked but not mandatory. The author must own and understand the code — Java
background, so **fewer lines / lower complexity / more understandable is better, even at the cost of
doing less**. Cover the topics the curriculum introduced (tests, typing, logging, patterns/MVC,
error handling, REST). English preferred. The AI must be **real ML, not a chatbot or pasted code**,
and must run on the Pi with performance in mind. Asked for a lean project `CLAUDE.md` in the style of
the the reference textbook.
**Decided:** an inventory of the curriculum topics to demonstrate; a lean `CLAUDE.md` capturing
the ownership/simplicity philosophy and the the reference textbook format (the 🔑 Term / ☕ From Java /
🐍 Pythonic / ⚠️ Pitfall callout style); the first draft of `REQUIREMENTS.md`. Three scope
questions resolved: **advisory only** (no actuation); **pretrained + adapted ML**; **REST/JSON
only** (no dashboard).

### 3. Demo mode & off-Pi development
**Prompt:** Limited time for field testing — hard to capture specific weather. Envisioned synthetic
data as a proof of concept (a set of images analysed by the ML alongside simulated BME680 data) —
which sounds like an integration test or a DEMO mode — and wanted the system to run on a laptop
before the Pi.
**Decided:** a **demo / simulation mode** on curated inputs (no hardware, no specific weather) that
doubles as an **integration test**; off-Pi-first development; the documented limitation that
validation leans on synthetic/curated data rather than live field trials.

### 4. Operating model — tethering, camera aim, periodic sampling
**Prompt:** The Pi is tethered to the computer by a single cable carrying power + data; the camera
is roughly pointed at the sun (which shapes the recommendation); and the system should be *logical*
— taking a picture every second is unreasonable (the ML is the most expensive part), so data should
be gathered periodically rather than per REST request.
**Decided:** USB-C gadget-mode tether; fixed sun-facing camera (the ML judges obscuration in the
sun's direction); the **decoupled architecture** — a background sampler gathers data on timers into
an in-memory latest-state, and the REST API only reads that cached state. Cadence: **BME680 ~5 s,
camera + ML ~1 min**.

### 5. Persistence
**Prompt:** Should there be data persistence, or is that scope for little benefit? Followed up on
where logs and the rolling window live, whether the ML output also needs a rolling window, and
whether RAM-only is acceptable.
**Decided:** **RAM-only** state (rolling `deque`s: a pressure-trend window + a sky-smoothing
window); **no database** — frequent SD-card writes wear the flash and risk corruption, and the data
is tiny; logs via stdlib `logging` to the console / systemd journal; accepted limitation that the
windows reset on restart. Added an ML-classification **smoothing window** so one noisy frame can't
flap the recommendation.

### 6. Failure handling
**Prompt:** Address failure handling; the "stale" idea seemed right.
**Decided:** **graceful degradation** with three per-source states (`ok` / `stale` / `unavailable`);
the API never fabricates data; **fail-fast at startup** vs degrade-at-runtime; a custom exception
hierarchy (`SensorError`/`CameraError`/`ModelError` under `AcquisitionError`) — tying to the
error-handling module.

### 7. HTTP semantics for degraded data
**Prompt:** What is actual best practice — and does internal vs external matter?
**Decided:** a status code describes the *request outcome*, not data freshness, so stale data is
still `200` with a `status` field; for an internal, single-consumer aggregate API a consistent
envelope beats per-resource error codes (external exposure would favour precise codes like 503).
`/health` stays status-code-driven. Recorded as the rationale in the doc.

### 8. Making the risk levels concrete
**Prompt:** The risk levels were too vague — not concretely defined.
**Decided:** risk defined **solely by the BME680 pressure tendency**, using the **standard synoptic
3-hour pressure-tendency categories** (LOW/ELEVATED/HIGH/SEVERE) — grounded in meteorological
convention (UK Met Office marine terminology; DWD *Luftdrucktendenz*) rather than invented figures.
Humidity and absolute pressure demoted to reported context (humidity is weak; absolute pressure is
altitude-dependent). Insufficient data / blind sensor → `UNKNOWN`.

### 9. Does a clear sky mean it's safe? — and assessment vs decision
**Prompt:** Is a clear sky a strong safety signal — could the system keep generating when not 100%
safe? Mused that the operator might configure how to evaluate the output (e.g. retract at HIGH),
separating "what's the risk" from "what to do."
**Decided:** a clear sky is **not** a safety signal (storms outrun the overhead sky; the fixed
camera sees only a slice) — the camera is **asymmetric** (may raise risk, never lower it). And the
key separation: **risk assessment** (pure measurement) vs **decision / recommendation** (policy on
top), with the SAFE threshold configurable.

### 10. The recommendation as a risk-vs-reward trade-off (central insight)
**Prompt:** The advisor shouldn't just retract at the first sign of danger; it should weigh getting
more energy out of situations that aren't 100% safe — e.g. "risky but clear, proceed if energy is a
priority" vs "extremely risky, even clear it's not worth it" vs "risky and cloudy anyway, no point."
**Decided:** the recommendation is a **risk-vs-reward trade-off** — expected yield (the reward,
where clear/cloudy legitimately belongs) weighed against risk (the downside) — expressed as a
small, transparent **decision matrix** (risk × yield → mode) with modes **TRACK / CAUTION / SAFE /
REST**. `SEVERE` always retracts (the floor); `UNKNOWN` never confidently deploys.

### 11. `yield_priority` configuration
**Prompt:** A "yield priority" should be configurable (it flips the discretionary CAUTION cell
between proceed and retract); and later — better to **pass it on the recommendation call itself**
than hard-code it in config.
**Decided:** `yield_priority` (energy-first vs safety-first) resolves the CAUTION cell; it is a
**per-request query parameter** on `/api/recommendation`, defaulting from config — a caller's
risk-appetite preference applied at query time.

### 12. Configuration mechanism
**Prompt:** How should configuration be handled?
**Decided:** a **TOML** file parsed with stdlib **`tomllib`** (no new dependency) into a **frozen
dataclass**, with **fail-fast validation** at startup. Risk bands and freshness thresholds stay as
code constants.

### 13. Test data sufficiency & demo richness
**Prompt:** Will there be enough synthetic data to test all cases — especially given the 3-hour
window — and do we use real datasets? Isn't the demo a bit bare-bones (e.g. just reporting the last
3 hours of pressure)? Suggested manually triggering an evaluation by injecting a dataset/pattern,
and using pre-curated *plus* randomly-generated data to prove generalisation.
**Decided:** test the band classifier directly on tendency values (no large dataset needed), the
windowing on small synthetic ramps, and warm-up via injected timestamps (an **injectable clock**);
images from CCSN, pressure from **scripted scenarios** (better than real for hitting each case). The
demo became a **scenario tour** via a **demo-only control endpoint** that injects curated *or*
generated scenarios as state (time compression rejected — it wouldn't align with the camera).
Testing adds **randomized invariant tests** (safety floor, matrix totality, monotonicity, tilt
clamping). Scenario fixtures are shared between demo and integration tests.

### 14. Pi vs laptop, and project size
**Prompt:** How is this written for the Pi — can it be simulated on the laptop first? And: will the
project stay small enough to review and own?
**Decided:** one codebase; everything runs on the laptop in demo mode; only the two real adapters
(BME680, camera) are Pi-specific; deploy the same code to the Pi and flip to live mode. Estimated
~800–1,300 lines across small single-purpose modules — kept ownable by building in **thin vertical
slices**, reviewed one at a time.

### Session 1 outputs — build order & sources
Planned build order (thin vertical slices):
1. Config loader + FastAPI skeleton (`/health`, `/status`)
2. Sun (`astral` wrapper) + `/sun`
3. Environment (sensor port + simulated adapter) + `/environment`
4. Risk (tendency + bands + rolling window) + `/risk` + unit tests
5. Sky (camera port + simulated adapter) + `/sky`
6. Recommendation (yield + matrix + `yield_priority`) + `/recommendation` + tests
7. Sampler (background loop + freshness/stale)
8. *(stretch)* Demo scenarios + control endpoint + integration test
9. *(build phase)* ML training + real TFLite + Pi adapters

Grounding sources:
- **Risk bands** — UK Met Office marine pressure-tendency terminology; DWD *Luftdrucktendenz* (3-hour reference).
- **Dataset** — CCSN (Cirrus Cumulus Stratus Nimbus).
- **Model** — MobileNetV2.

---

## Session 2 — Building it: demo core, ML model, docs & demo tooling

Outcome: the full system built and running in **demo mode** (REST API + real trained sky model;
tests green, clean mypy); the real MobileNetV2 → CCSN + clear-sky → TFLite model trained and wired
in; then textbook, an in-depth architecture doc, Raspberry-Pi deployment scaffolding, and demo
tooling added. Marked work-in-progress.

### 1. Kick-off & build strategy
**Prompt:** Build the system from the agreed `REQUIREMENTS.md` / `CLAUDE.md`.
**Decided:** Three framing choices before coding: (a) **ML pipeline-first** — build against a
`SkyClassifier` interface with a *simulated* classifier (used by demo + tests) and defer the real
model as a separate step, since the pipeline doesn't depend on it; (b) build the **whole core
end-to-end, then review**, rather than slice-by-slice; (c) **defer the textbook** until the code is
green. Pinned Python 3.13 (the system 3.9 predates `tomllib`).

### 2. Is there an off-the-shelf model? (avoiding training)
**Prompt:** How sure are we there's no ready-made model for clear/cloudy — surely many people have
done this?
**Decided:** Researched it. Off-the-shelf weather classifiers exist but don't clear the bar: the
capable ones are heavy **ViT / SigLIP transformers (~86–93M params, no TFLite)** — unfit for a Pi
CPU; the one CCSN-trained `.tflite` on GitHub is **unlicensed**; broad weather datasets carry
unclear licenses. Peer-reviewed clear/cloudy work itself **transfer-trains** MobileNetV2 / VGG /
ResNet. Conclusion: a small **transfer-trained head on a frozen (pretrained) MobileNetV2** is the
Pi-friendly, cleanly-licensed, genuinely-owned path — and dropping the storm class removed a
*reason* to train, not the *need* to. Sources: HuggingFace weather models (SigLIP2, ViT-base); the
ScienceDirect cloudy/clear deep-learning paper.

### 3. End-to-end demo build
**Decided / Outcome:** Built the whole demo-mode system — config (TOML → frozen dataclass,
fail-fast), sun (`astral` wrapper), risk (3-h pressure `deque` + synoptic bands), recommendation
(expected yield + decision matrix + dual/single-axis tilt + rationale), the hardware **ports** with
simulated + (stub) real adapters, the sky classifier + smoother + simulated + (stub) TFLite, the
background **sampler** + cached `LatestState` with freshness, the FastAPI layer, and the demo
scenario mechanism. Unit + randomized-invariant + TestClient integration tests green, mypy clean.
Design choices worth recording: **domain = plain frozen dataclasses; Pydantic only at the API
boundary** (keeps the core framework-free); a single **composition root** (`factory.py`) chooses
real vs simulated; one background sampler thread; Pi-only libraries imported *inside* the real
adapters so the laptop never needs them.

### 4. The CAUTION representation
**Prompt:** What exactly was the CAUTION decision?
**Decided:** Two options — (A) report `mode = "caution"` honestly and express the energy/safety
resolution in the *rationale* text (all four modes stay visible in the API), or (B) collapse
CAUTION to the effective `TRACK` / `SAFE`. Chose **A**: most faithful to §10's "flag the risk in the
rationale," and keeps CAUTION a first-class, honest state. (B remains an easy change if a machine
consumer ever needs one crisp action.)

### 5. Roadmap → the real ML model next
**Prompt:** What's next?
**Decided:** Roadmap = real ML model, Pi deployment, textbook, polish — and chose the **ML model**
first: it's the last hard requirement and validates the whole sky path, and doing it before the
textbook avoids rewriting chapters.

### 6. CCSN has no clear-sky class
**Prompt (issue raised before training):** CCSN turned out to be a cloud-*type* dataset (11 genera,
2,543 images, CC0) with **no clear-sky class** — so clear-vs-cloudy can't be trained from CCSN
alone, and a clouds-only model would misclassify a genuine clear sky (out-of-distribution).
**Decided:** Option **A** — keep true clear/cloudy by adding a *separate* clear-sky image set —
over **B** (switch to a CCSN-native cloud-type model). A preserves the agreed design and actually
handles a clear sky. Source: CCSN on Harvard Dataverse (CC0).

### 7. Stormy class, and keeping cloud-type as context
**Prompt:** Does this also let us do stormy / not-stormy? And: are we discarding cloud information
we might want to return anyway?
**Decided:** CCSN *does* include cumulonimbus/nimbostratus, but §9 caps the camera to
**corroboration-only** (may raise risk, never lower it) — extra wiring for a weaker signal. Chose
**A1** (binary clear/cloudy; the BME680 keeps sole ownership of storm risk), but as **"A1+context"**:
train a **12-class** model (clear + 11 genera), **collapse to clear/cloudy for the decision**, and
return the predicted genus as **read-only context** in `/api/sky` (never acted on). This leaves a
clean upgrade path to a corroborating stormy signal later **without retraining**.

### 8. Clear-sky data sourcing
**Prompt:** Source the clear-sky class; prefer Wikimedia CC0.
**Decided:** Strict CC0 sky photos proved scarce and Commons *categories* were nearly empty, so
switched to the Commons **search API** and broadened to **CC0 + public domain** (public domain is
attribution-free — the same practical status as CC0). Collected **250 clear-sky images** (169 PD +
81 CC0) with **per-image provenance recorded** for auditability; NC/ND excluded. Source: Wikimedia
Commons.

### 9. Training & wiring the model
**Decided / Outcome:** Transfer-trained a small head on a **frozen MobileNetV2**; exported a
dynamic-range-quantized `model.tflite` (~2.5 MB) + `labels.txt`. **Held-out ~96.8% clear-vs-cloudy**
(the decision metric); ~44.6% 12-class genus (context only, as expected for single-frame genus).
Wired A1+context into the runtime (`collapse()`, `cloud_type` on the sky reading). Training lives in
a **separate `training/` environment** (full TensorFlow), kept out of the runtime dependencies (the
Pi needs only `tflite-runtime`). Sanity-checked on real images: clear skies → clear; cumulonimbus →
cloudy + genus Cb; cirrus → cloudy + genus Ci.

### 10. Textbook, polish, Pi-deployment prep
**Prompt:** Do the textbook and polish first, then get everything code-complete for the Pi (short of
on-hardware testing).
**Decided / Outcome:** **Polish** — made the model path configurable (`[model] path`), added two
demo scenarios, and made `TFLiteClassifier` accept **either `tflite-runtime` (Pi) or
`ai-edge-litert` (desktop)** — more portable, and it enables running the real model off-Pi.
**Textbook** — `TEXTBOOK.md`, a self-study walkthrough for a Java dev new to Python (concepts
explained, code read in detail, the four callout boxes, glossary). **Pi deployment** — a `systemd`
unit + `deploy/README.md` (code-complete, not yet hardware-tested). **Testing** — added a test that
runs the actual `model.tflite` through the runtime classifier off-Pi (skips if no LiteRT runtime).

### 11. Work-in-progress status
**Prompt:** Mark the work as work-in-progress — professionally — including at the top of the README.
**Decided:** Added a WIP status banner to the README (demo mode complete & verified; live Pi mode
code-complete but not hardware-validated; remaining work named) and a matching WIP note on the
checkpoint.

### 12. Architecture documentation — depth and the missing patterns
**Prompt:** The architecture isn't really documented; the first draft was too generic —
"Acquisition" was wrongly listed as an MVC layer, and the **hexagonal (ports & adapters)** pattern
that is clearly present wasn't explained. Also: the browser `/docs` is unimpressive and it's unclear
how scenarios work.
**Decided / Outcome:** Rewrote `ARCHITECTURE.md` in depth around **three complementary lenses** —
**hexagonal** (application core; driven/driving ports; adapters; dependency inversion; `factory.py`
as composition root), **MVC** (Controller = the driving adapter; View = the Pydantic envelope), and
the **scheduled-sampler / cached-state** timing pattern — plus an accurate **concurrency model**
(correcting an overstatement: the lock guards the *writer*; readers rely on GIL-atomic reads), the
decision pipeline, the fail-fast-vs-degrade error strategy, a curriculum map, and a file map. Three
supporting deliverables followed (below).

### 13. Demo tooling — and a bug it caught
**Decided / Outcome:** Exposed the curated scenarios in the API (`GET /api/demo/scenarios`; `POST`
accepts a scenario **name** or an inline pattern) so `/docs` is self-explanatory. Added
`demo/tour.py`, an in-process guided tour (pinned to midday) that prints risk → yield → mode →
rationale for every scenario — which **surfaced a real bug**: the TRACK rationale hard-coded "low
storm risk" and mislabeled the reward, so an ELEVATED-risk case read as "low"; fixed to reflect the
actual risk level and yield.

### 14. Presentation page — a local file, not a hosted artifact
**Prompt:** Isn't a simple local `.html` I can open better than a hosted page?
**Decided:** Yes — built `docs/overview.html` as a **self-contained, offline** page (architecture
diagram, decision matrix, scenario walkthrough, model stats) that opens with a double-click and can
be committed, rather than an externally-hosted page.

### 15. Diagrams must render in IntelliJ
**Prompt:** The Mermaid diagrams don't render in IntelliJ (reported twice).
**Decided:** First tightened the Mermaid to conservative syntax (removed pipes inside labels,
`<br/>`, Unicode symbols, quoted-parenthesis edge labels); when it still didn't render, concluded
IntelliJ's Mermaid support isn't reliably available and switched all three diagrams to **plain ASCII
in code fences** — guaranteed to render in any Markdown viewer. The graphical version stays
available in `docs/overview.html`.


---

## Session 3 — Condensing for presentability, real-ML demo, dataset rebuild & robustness, presentation prep

Outcome: the codebase restructured for reviewability (a `domain/` core; the sky package folded
into `adapters/`; config moved to Pydantic); demo mode turned into a live, real-model experience
with a polling watcher; the clear-sky training set found to be ~98% non-sky and rebuilt from
scratch, the model retrained; a "sun = cloud" shortcut discovered, measured, and fixed with
class-neutral augmentation; a USB-webcam adapter and an explicit camera-consent gate added; and
the textbook/architecture docs completed with two German presentation guides. Everything stays
green (tests + mypy) throughout.

### 1. Is "sun position is not a port" sound reasoning?
**Prompt:** Challenged a line in `ARCHITECTURE.md` claiming `SunCalculator` (which wraps `astral`)
is a plain domain service, "not a port," because it "needs no external resource" — the objection
being that it *does* import a third-party library, and that convincing-but-imprecise AI rationale
is itself a caveat worth teaching.
**Decided:** The *decision* is right but the *stated reason* was sloppy. Sharpened the distinction:
`astral` is a **computational dependency** (like `math.sin`), not an **external runtime resource**
(a device, the clock) — it does no I/O and cannot fail at runtime, so the "invert what varies or
can fail" criterion correctly says no port. What actually contains the coupling is the code (only
`sun.py` imports `astral`; it returns the domain's own `SunPosition`), not the argument. Rewrote the
doc's note honestly, added the **revisit trigger** (a hardware *sun sensor* would vary/fail and
would then demand a port), and kept it as a teaching beat on interrogating plausible AI rationale.

### 2. The overhaul brief — condense, make presentable, keep the learning goals
**Prompt:** With ~25 min to present (and 15 for a code tour), asked to make the codebase
easier to understand/review/present: suspected hidden bloat, a demo mode that's complex and only
emits output once (wanted something *live*, e.g. pinging the recommendation endpoint every ~60 s
with scenario switching), skepticism that the `Clock` is over-engineered, unease at the folder
layout (a `solar/` with `adapters`/`api`/`sky` plus many loose files), a question on logging, and
the constraint that academic learning goals must still be visible. Asked whether a `/loop` was the
right tool.
**Decided:** `/loop` is for recurring interval tasks — wrong here; this is a one-time phased
overhaul, done inline. Kept the **`Clock`** (52 lines, and the single best dependency-injection
teaching beat — it makes the 3-hour window testable in milliseconds). Surveyed everything before
cutting.

### 3. Two upfront choices — demo ML and config validation
**Prompt (options put to the user):** (a) Should demo mode run the *real* TFLite model on real
photos, or keep the brightness heuristic? (b) Rewrite the 229-line hand-rolled TOML validator with
Pydantic?
**Decided:** (a) **Real model in demo** — verified TFLite runs on any modern laptop via desktop
wheels; the brightness heuristic stays as a fast unit-test stand-in and a *loud* fallback if no
runtime is present. (b) **Pydantic config** — one validation mechanism across the whole project
(the API already used it), the largest file more than halved, "annotations are the schema"
everywhere.

### 4. Restructure — the package layout mirrors the architecture
**Decided / Outcome:** Introduced `solar/domain/` (pure logic: `models`, `sun`, `risk`, `sky`,
`recommendation` — no I/O, no threads); **folded the `sky/` package into `adapters/`** so all three
ports live in one `adapters/base.py` and the real/simulated/tflite implementations sit beside it;
kept the loose top-level files as the honest "lifecycle & wiring" layer (`__main__`, `config`,
`clock`, `errors`, `state`, `sampler`, `factory`, `demo`). The rule: *not pure logic, not a
hardware boundary, not web → it's wiring, and it lives at the top level.* Folded `logging_setup.py`
into `__main__.py`. Package went 26 → 24 modules.

### 5. Config rewritten with Pydantic
**Decided / Outcome:** Frozen Pydantic section models with declarative constraints
(`Field(ge=-90, le=90)`), `extra="forbid"` so a typo'd key is an error, and `model_validator`s for
cross-field rules (tilt ordering, demo-section presence). Preserved fail-fast `ConfigError`
messages. `config.py` dropped from 229 to ~150 lines.

### 6. Demo mode made live and real
**Decided / Outcome:** Demo now runs the **real trained model on real sky photos** (a genuine clear
sky and a genuine CCSN cumulonimbus, replacing solid-colour placeholders), via a composition-root
helper that prefers TFLite and falls back loudly to the heuristic. Added **`demo/watch.py`** — a
stdlib-only poller that prints a timestamped snapshot each interval and, with `--cycle`, rotates the
curated scenarios so risk/mode visibly change live. Kept `demo/tour.py` (in-process, clock pinned to
midday) for a deterministic walkthrough. Startup seeds a calm scenario so the first response is
already meaningful.

### 7. Alignment correction — line count is not the objective
**Prompt:** Cautioned that reducing lines of code shouldn't become the top priority; the full,
multi-part goal (understandable, ownable, good quality, works on the Pi, learning goals visible)
must hold — and to make aligned improvements where found.
**Decided:** Reframed the work around readability/ownership over raw size, and produced an **honest
line accounting** to answer "why didn't it shrink much": of ~1,990 runtime lines only ~1,020 are
code — the rest are the mandated teaching docstrings and blanks. A thousand logical lines for the
whole system is already lean; explicitly *declined* a ~30-line Pydantic `from_attributes` trick
because it traded exam-explainable clarity for implicit magic.

### 8. The clear-sky dataset was ~98% not-sky — rebuilt
**Prompt:** Spotted that "clear-sky" images clear_0031–0043 (and likely more) show light bulbs and
a painted crane, not sky — and later that the surviving ones were just blue rectangles.
**Decided / Outcome:** A full visual audit (contact sheets of all 250) found **only ~2% were
actual sky** — the rest paintings, screenshots, coats of arms, letters. Root cause: the fetch used
a Wikimedia **text search** ("clear blue sky"), which matches descriptions, not content — and the
model still reported 97% because it had learned the easier wrong task ("CCSN-style photo vs.
anything"). Rebuilt `fetch_clear_sky.py` to walk **curated Commons categories**, extract a
**centre sky-crop**, and keep it only if it passes a pixel screen (blue clearly exceeding red +
low texture), then audited by eye → **149 verified cloudless crops**. The contaminated originals
were quarantined locally for the write-up. Lesson recorded in the textbook: *a good metric can hide
a broken dataset — look at the data.*

### 9. Second condensation pass
**Decided / Outcome:** Cut genuine dead weight rather than chasing size: removed an unused
`RISK_ORDER` constant and its tautological test, de-duplicated the scenario-name map, dropped an
unused smoother property, and replaced six `# type: ignore`s in the routes with typed accessors.

### 10. Licensing
**Decided / Outcome:** Added a project `LICENSE` (MIT) and verified the training datasets'
licenses (CCSN is CC0).

### 11. Adversarial code review of the overhaul
**Decided / Outcome:** Ran a multi-agent review of the restructuring diff; it surfaced **10
verified defects**, all fixed. The important ones: an unsynchronised `SkySmoother.clear()` that
could kill the background sampler thread (fixed by making `source_lock` a public re-entrant lock
held across a whole sample, with demo scenario application running under it — so a scenario change
is atomic against in-flight samples); **Pydantic lax-mode coercing a TOML boolean into a number**
(`latitude = true` → 1.0 — fixed with `strict=True` on all numeric fields, restoring the old
validator's fail-fast); an unwrapped TFLite interpreter/`labels.txt` that bypassed the documented
`ModelError` fallback (now validated and wrapped); a demo-image check that could brick a live start
(gated to demo mode); and a `watch.py` crash when started before the server.

### 12. Aspect ratio — centre-square crop before inference
**Prompt:** Asked whether square training images vs. a rectangular webcam frame would disrupt
things, and whether analysing the whole frame (vs. only the sun's region) is acceptable.
**Decided:** A real train/deploy mismatch: `classify()` squashed rectangular frames to 224×224,
distorting cloud texture the (square-trained) model learned. Fixed by taking the **largest centre
square** first — no distortion, and it naturally concentrates on the sun-aimed centre. Kept
**whole-(centre-)frame** over sun-region analysis: the camera is already aimed at the sun's arc,
locating the sun's pixel would need camera calibration, and clear/cloudy is a whole-sky property
for the yield qualifier. No retrain needed (training inputs were always square). Sun-region yield
refinement noted as future work.

### 13. Why train at all, and do we check against the data?
**Prompt:** Noted the demo `clear.jpg` is a clear sky *without* the sun, worried the yellow/white
sun is essentially absent from the clear set; asked why this model was chosen, whether training was
even necessary, and whether the classifier is ever checked against the (training) data.
**Decided / Outcome:** Measured the answers instead of asserting them. **Baseline:** the brightness
heuristic scores **42.6%** on the same held-out split (worse than a coin flip — CCSN clouds are
bright), vs the trained head's ~99% — so training is necessary, and the model choice is the *minimal*
learning step (a ~15k-param softmax head on a frozen MobileNetV2). **Verification:** accuracy is
reported on a **stratified 80/20 hold-out the model never sees** (stronger than training-set
accuracy); `evaluate.py` re-checks the exported artifact; pytest runs the real model on the demo
images. Confirmed the user's suspicion is real → led to the sun investigation next.

### 14. Synthetic-data "poisoning" concern and the design debate
**Prompt:** Worried that pasting suns only onto clear images teaches the reverse shortcut
("sun → clear"), ignoring cloudy-with-sun cases; reasoned that if sun-with-cloud and sun-without-cloud
occur about equally the model should instead learn "is a cloud actually visible"; floated filtering
the sun out to "neutral blue" (optionally using the filtered-yellow amount as a sunshine heuristic),
and asked what the model is really *for*.
**Decided:** Measured the bias first — compositing a synthetic sun onto clear images flipped **~92%**
of predictions to cloudy (genera Cc/Cs); the model had filed sun glare under thin-cloud. The user's
class-balance instinct is exactly the fix: augment **both** classes so "sun present" carries no class
information — then the only remaining signal is cloud texture. **Rejected the pixel-filter approach**:
sun glare and bright cloud overlap in pixel space (that overlap is *why* the model confuses them), so
any filter that removes glare also erases thin cloud, moving the hard problem from the network into
brittle runtime thresholds. Declined the sunshine side-channel (irradiance already comes from
`astral`; brightness has the same haze confound). Settled the model's **contract in one sentence**:
*the camera judges cloudiness; the sun is handled by geometry* — so the bias is a robustness bug
within a clear contract, not a missing feature.

### 15. Ran the augmentation and verified it
**Decided / Outcome:** Added **class-neutral synthetic-sun augmentation** to `train.py` (a
randomised sun composited onto ~30% of training images of *both* classes, labels unchanged) and a
reusable `sun_probe.py` harness that tests with deliberately *harsher* sun parameters than training
used. Retrained; three gates all pass: held-out clear-vs-cloudy **99.1% → 98.9%** (unchanged),
clear+sun flip rate **89% → 3.8%**, and — the counter-check the user's concern demanded — the
sun-containing *cloudy* subset stays **100%** (the reverse shortcut did **not** form). Demo images
are held out of training so the demo shows generalisation. Wrote the German ML presentation guide
(`docs/PRAESENTATION_ML.md`).

### 16. USB webcam adapter
**Prompt:** The project's camera is a Logitech C270 (USB) — and `picamera2` drives only CSI camera
modules.
**Decided / Outcome:** Added `RealUsbCamera` (OpenCV/V4L2) beside the renamed `RealCsiCamera`,
behind the same `Camera` port — a live illustration of why the port design exists. Handled two
webcam traps: OpenCV's **BGR→RGB** conversion (else a blue sky reads orange to the model) and
pinning the capture buffer to 1 (else a 60-second interval serves a minute-old frame). Selected via
a new `[camera] source` (`usb`/`csi`); `opencv-python-headless` added to the `pi` extra.

### 17. Explicit opt-in to activate the camera
**Prompt:** Asked that enabling the camera be a separate, deliberate choice rather than a side
effect of selecting live mode, since the USB adapter works on any machine, not just a Pi. (An
earlier "construct the sensor before the camera" guard was rejected as too indirect.)
**Decided:** Added a `[camera] enabled` flag (default **false**); config validation **refuses live
mode unless `enabled = true`**, with a message naming the flag — so activating the camera is an
explicit, validated configuration step, not a side effect of the mode. Faithful to the point that
on a non-Pi machine with a real USB-I²C BME680, enabling the camera is a legitimate, deliberate
operator choice. Demo mode never opens a camera. (An intermediate "diagnostic script" idea was
proposed and **rejected by the user**, then removed.)

### 18. Presentation preparation — fill the gaps, plan the tour
**Prompt:** Asked whether the folder structure is genuinely clean, whether the textbook documents
the *whole* project well enough to build the talk from, and for help with the 15-minute code tour.
**Decided / Outcome:** Confirmed the layout is intentional and gave the one-line defence (above).
Audited the textbook and filled its **two real gaps** — the **composition root / dependency
injection** (`factory.py` was only name-dropped) and the **demo scenario mechanism** (back-dated
pressure window; *time as data* via the injected clock) — so every module a tour touches now has a
section. Added `docs/PRAESENTATION_CODEBASE.md`: a 15-minute tour that **follows one
`GET /api/recommendation`** through the system (Controller → cache/no-DB rationale → sampler+locks →
ports/adapters → factory → decision matrix → live demo finale), with timing, the folder one-liner,
and a likely-questions table. Extended the ML guide with the full design-debate argument chain
(Appendix C) and a step-by-step training-pipeline appendix.

---

## Session 4 — Hardening the risk logic: tendency method, input validation, honest UNKNOWN

Outcome: the storm-risk path reworked — boundary-validated readings, a meteorologically-grounded
and denoised pressure tendency with an 80%-coverage gate and an exposed observed-span, and a
`_classify_tendency` that is total and defaults to UNKNOWN rather than the extreme; staleness kept
in the state layer. Tests + mypy green throughout.

### 1. Scrutinising the pressure-tendency computation
**Prompt:** Questioned `tendency_hpa_3h` — is scaling the first-vs-last difference to "per 3 h" a
real extrapolation, or does it understate fast changes? And why store a full 3-hour window but use
only the two endpoints, rather than averaging (say) the first and last few minutes?
**Decided:** Clarified the maths is a *rate* normalised to the WMO 3-hour synoptic unit — it
*amplifies* short spans (up to ×6 during warm-up), never understates — so the direction of the
worry was inverted. But the endpoints-only approach is genuinely noise-fragile (two single
readings, worst exactly when the ×6 factor compounds during warm-up). Adopted the user's
averaging idea.

### 2. Meteorological fidelity vs robustness; the classify fallback
**Prompt:** Insisted the method stay meteorologically grounded and documented; worried
least-squares regression is outlier-sensitive; flagged that `classify_tendency` silently falls
through to SEVERE for bad input and that the UNKNOWN handling felt scattered.
**Decided:** Rejected regression — the WMO tendency *is* an endpoint difference (now vs 3 h ago),
so a least-squares slope would be both less standard and outlier-prone. Chose the endpoint
difference with each end a **mean of a short sub-window** (denoise without leaving the
definition); rejected multi-bin averaging as over-engineering for a single scalar. Confirmed the
`None` case is already handled upstream (→ UNKNOWN), but agreed the duplicated UNKNOWN and the
silent SEVERE-on-NaN were real defects. Corrected a conflation: risk depends **only** on pressure;
the camera and humidity feed *yield*, not risk.

### 3. Where to validate input
**Prompt:** Asked whether ensuring values are real, plausible numbers is (or should be) handled at
the sensor I/O boundary rather than deep in the risk maths.
**Decided:** Validate at the boundary. Put finiteness + plausibility checks in
`EnvReading.__post_init__`, so no source can inject garbage; the real adapter's existing
`try/except` turns a rejected reading into an ordinary `SensorError` (skipped like any failed
read), and it is testable off-Pi. This keeps the domain functions clean and reuses the existing
failure path — a bad value never reaches the window, the API, or the risk maths.

### 4. Coverage confidence and sensor-agnostic bounds
**Prompt:** Raised the intermittent-sensor case (works, dies for hours, works again) — a window
full of gaps shouldn't yield a confident reading — and asked for a confidence check at the
averaging step. Also objected that tying `EnvReading` bounds to the BME680 datasheet contradicts
the hardware-agnostic port.
**Decided:** Added an **80%-coverage gate** — at least 80% of the readings expected over the
observed span must be present, else UNKNOWN — so a gappy window can't produce a confident number.
Set the plausibility bounds to **sensor-agnostic Earth-surface** values (pressure 700–1200 hPa,
temperature −100…80 °C, humidity 0–100 %, gas > 0), not device specs. Flagged the consequence: the
coverage gate is incompatible with the demo's sparse seeding and the sparse unit tests, so both had
to move to dense data.

### 5. Implementing the risk-hardening set
**Prompt:** Approved building it.
**Decided / Outcome:** `EnvReading` validation; tendency = mean-of-first/last-10-min endpoint
difference using the two centroids as the baseline (exact for a linear ramp, denoised over ~120
samples/end); the 80% coverage gate; `observed_span_minutes` exposed on `RiskResult` and
`/api/risk` with an "extrapolated from N min" note on short spans; `_classify_tendency` made
private and total (None/NaN/inf → UNKNOWN). The demo now seeds a **dense interpolated 3-hour
recording** and the risk unit tests fill dense ramps, so both exercise the same path as live mode.
Docs updated (textbook risk chapter, architecture, README).

### 6. Staleness belongs in the state layer (a revert)
**Prompt:** Disagreed with moving the blind-sensor → UNKNOWN decision out of `LatestState.risk` —
isn't staleness squarely that layer's job?
**Decided:** Reverted. Staleness is the state/caching layer's concern (it owns freshness), so
`LatestState.risk` keeps the blind-sensor → UNKNOWN decision, and `assess_risk(window)` takes only
the window and owns the *data* UNKNOWN cases (too little / too sparse). Passing a `sensor_fresh`
flag into the pure pressure function had leaked the freshness concept into the domain — the wrong
layering. Two distinct UNKNOWN concerns, each kept in its owning layer.

### 7. The open-ended SEVERE catch-all → a physical plausibility ceiling
**Prompt:** Objected that the final "everything else → SEVERE" maps any large finite value to the
extreme; is it good practice to *assume* nothing implausible ever reaches it? Also asked whether
such cases should raise instead of returning UNKNOWN.
**Decided:** Drew the line: *data* conditions → UNKNOWN (graceful, per §11); *programming bugs*
(e.g. a wrong type) → fail loud, and must not be masked as UNKNOWN. An implausibly large but
finite tendency is a data artifact, so UNKNOWN — not an exception (raising would crash the advisory
on a data anomaly, and `state.risk` feeds request handlers). Added a grounded physical ceiling
`_MAX_PLAUSIBLE_TENDENCY = 50` hPa/3h (real 3-hour tendencies stay well under ~25; the bomb-cyclone
threshold is ~3), as a named constant to match the existing band constants; beyond ±50 either sign
→ UNKNOWN.

### 8. Make SEVERE explicit; default to UNKNOWN, not the extreme
**Prompt:** Still objected that SEVERE remained the *fall-through* even with the cap — why default
to the most extreme level?
**Decided:** Agreed and restructured `_classify_tendency` so every band is an **explicit
interval** and the catch-all is **UNKNOWN**, not SEVERE. Rationale: a fall-through should default
to the least-committal state ("can't tell"), never the extreme — equally safe (UNKNOWN and SEVERE
both retract) but honest, and robust to any future gap in the earlier branches. The function stays
total (mypy-verified), with UNKNOWN now the reachable residual for implausible magnitudes.

---

## Session 5 — First hardware bring-up: live deployment, the no-RTC clock bug, field test & deploy docs

Outcome: the assistant ran on real hardware for the first time and was verified end-to-end — BME680
on I²C, a USB webcam, the real TFLite model doing live inference, all served over the REST API with
every source healthy. A no-real-time-clock pitfall (wrong clock → wrong sun angle) was found and
documented; the `pi` dependency extra was corrected for current Raspberry Pi OS; and
`deploy/README.md` was rewritten to be connection-agnostic, with a hardware bill of materials,
timekeeping, live monitoring, and get-the-code / redeploy guidance. Field-tested tethered, with the
cloud classifications and the orientation output sanity-checked against reality. Project status moved
from "live mode code-complete but not hardware-validated" to "brought up and verified on a Pi 4".

### 1. Deployment approach and a USB camera
**Prompt:** Wanted to deploy to the Pi, and noted the actual camera is USB-based, not the CSI module
the docs assumed.
**Decided:** Deploy by copying the code onto the Pi and running it as the existing `systemd` service.
Treat *how one reaches the Pi* (access method, choice of network) as each user's own concern,
deliberately kept out of the public repo — which is why the deploy guide was later made
connection-agnostic. Confirmed the project already supports a USB webcam via the
`[camera] source = "usb"` path added in Session 3.

### 2. Dependency reality on current Raspberry Pi OS
**Prompt:** Installing the runtime dependencies on the Pi.
**Decided/Outcome:** Current Pi OS ships **Python 3.13**, for which **`tflite-runtime` has no
installable wheel** — the documented install would fail. The runtime that installs is
**`ai-edge-litert`** (the renamed successor to tflite-runtime, i.e. LiteRT), which the codebase
*already* auto-detects — it had been the off-Pi test runtime since Session 2. Also found: `picamera2`
is CSI-only and does not build in a venv (better installed via `apt`), and the Adafruit BME680 driver
pulls in `RPi.GPIO`, which needs `build-essential` / `python3-dev`. Decision: corrected the `pi`
extra in `pyproject.toml` to install `ai-edge-litert` and to drop `picamera2` (documented instead as
an `apt` step for CSI users), so `pip install -e ".[pi]"` works out of the box for the USB case.

### 3. Full pipeline verified on hardware
**Decided/Outcome:** The first real-hardware bring-up succeeded end-to-end: the BME680 answered on
I²C with the correct chip identity, the USB webcam captured frames, and the **real TFLite model ran
live inference** served over the REST API — all three sources reporting healthy. The README's
work-in-progress status banner was updated from "not yet hardware-validated" to "brought up and
verified on a Raspberry Pi 4"; remaining work reframed as field tuning, not bring-up.

### 4. No real-time clock (found in the field)
**Decided/Outcome:** During the outdoor field test the recommendation came out wrong because a Pi 4
has **no battery-backed clock**: booted away from a network (plugged into power outside), it starts
with a stale time, and the clock-driven sun angle then misplaces the sun. Fixed by injecting the
correct time; documented as a "set the correct time" deployment step (a hardware RTC is the permanent
offline fix).

### 5. Field test
**Decided/Outcome:** Field-tested the running system live. Confirmed the sky classifier produces
live classifications from the real camera, and sanity-checked the orientation recommendation against
actual solar geometry for the location and time — both the dual- and single-axis outputs were
physically correct.

### 6. Where the risk warm-up / extrapolation is reported
**Prompt:** Didn't see the system indicate it was extrapolating during the ~30-minute risk warm-up.
**Decided/Outcome:** Clarified where the signal lives: the extrapolation note is in **`/api/risk`**
(`reasons`: "extrapolated from N min of data"), not in `/api/recommendation`, which carries only the
risk level. Three phases: **< 30 min → UNKNOWN** (warming up); **30 min – 3 h → a real level, flagged
as extrapolated**; **≥ 3 h → full window, no note**. The behaviour was already correct; the live
monitoring loop was updated to include `/api/risk` so the caveat is visible while watching.

### 7. Connection-agnostic deployment documentation
**Prompt:** Adjust the guides — keep SSH/access details out (each user has their own Pi, possibly on
Wi-Fi), but do document timekeeping, dependency install, live monitoring, and code transfer; and
make sure examiners can run demo mode on their own machines.
**Decided/Outcome:** Rewrote `deploy/README.md` to be **connection-agnostic** (all direct-link
specifics removed): a hardware bill of materials with BME680 wiring (noting the breakout's SPI-style
labels — `SDI`→SDA, `SCK`→SCL), the corrected dependency install, the "set the correct time" section,
a **live-monitoring `curl` loop**, an explanation of the `[api] host` binding (all-interfaces vs. a
single address to control who can reach the API), and explicit **get-the-code** and **redeploy**
(`rsync` with sensible excludes, protecting the Pi's live `config.toml`) steps. Added a prominent
**demo-mode quickstart for examiners** to the top-level README (no hardware; Python 3.11+; runs the
real model on real photos) — verified working. `README.md` mentions of `tflite-runtime` and the `pi`
extra were pointed at the deploy guide so the repo no longer names an install path that fails.

---

## Session 6 — Presentation preparation, a per-endpoint coverage guard, and the anonymized submission

Outcome: the sun and recommendation logic reviewed and confirmed sound; a per-endpoint coverage
guard added to the pressure tendency (with a regression test); a 25-minute presentation designed
around a single data-flow spine, with fact-checked training slides and self-contained slide
diagrams; and an anonymized submission assembled (identity/course references removed, training data
excluded, model provided separately). Tests + mypy green throughout.

### 1. Reviewing the sun and recommendation logic with the risk-review lens
**Prompt:** After the risk hardening, asked whether `sun.py` and `recommendation.py` share the same
problems, suspecting not, because they take a single input or compute instantly rather than
aggregating a window.
**Decided:** Both are sound, and for exactly that reason. `SunPosition` is pure maths (total, no
runtime failure); `decide_mode` is already total over every (risk, yield) pair with an explicit,
commented UNKNOWN catch-all (the good pattern). The only notes: a naive-datetime timezone risk,
closed off because time always comes from the injected `Clock` (UTC-aware); and `_rationale`
reading `reasons[0]`, safe given current callers. No refactor made.

### 2. A per-endpoint coverage guard for the pressure tendency
**Prompt:** Observed that the overall 80% coverage gate can pass while the gaps all fall on one
10-minute endpoint, leaving that averaged end a single un-denoised reading; asked to guard each
endpoint without breaking anything.
**Decided / Outcome:** Made `_endpoint` return `None` when its own 10-minute sub-window holds under
80% of the readings expected across it (reusing the existing constants); `tendency_hpa_3h` treats
that like any other unusable-history case → UNKNOWN. Added a regression test (a window dense overall
but starved on one end); confirmed it fails on the old code and passes now, the 80% boundary is
exact, and the fully-dense case is untouched. Docs updated.

### 3. Designing the 25-minute presentation
**Prompt:** Needed a talk (a robotics sim-vs-real intro, ~5 min on the training misadventures, a
15-minute code tour showing understanding without drowning in detail; 6–8 slides, code as the main
vehicle); a past attempt had failed by covering too many, non-concise examples.
**Decided:** A single spine — follow one pressure reading from sensor to advice — with one deep stop
(the risk logic) and signature-level treatment everywhere else. Hexagon and decision matrix become
their own slides; the code tour is split in two so it hands off cleanly to the risk-function slides.

### 4. Making the training slides accurate and evidence-based
**Prompt:** Rejected vague or wrong training slides; wanted the real story (which model, why train
only the head, which library) and concrete proof it works.
**Decided / Outcome:** Corrected the runtime facts (trained with full TensorFlow/Keras on a laptop;
the Pi runs the quantized `model.tflite` on LiteRT / `ai-edge-litert`, not TensorFlow) and explained
transfer learning, freezing, the small head, and the two-library split from first principles.
Re-ran the exported model over the held-out split for current numbers: **527/533 = 98.9%
clear-vs-cloudy** (baseline "bright = clear" 42.6%; 12-class genus 47.3%, not the decision metric),
and the two held-out demo images classify correctly (clear 99%, cumulonimbus 100%). Kept the
data-contamination and sun-shortcut stories as the misadventures.

### 5. Slide diagrams and delivery aids
**Decided / Outcome:** Produced self-contained local HTML for the hexagon architecture, the
colour-coded decision matrix, and a two-part data-flow rail (for screenshotting into the slides),
plus a German presentation plan with paste-ready bullets and speaker notes.

### 6. The anonymized submission
**Prompt:** Assemble a submission with only the permitted files: exclude the training data, provide
the model separately, include the code plus the teaching docs and this prompt log, and remove any
reference to the author, the university, or the course.
**Decided / Outcome:** Built the submission from the working tree: scrubbed the author name
(`LICENSE`), the course/university lines (`README`, `REQUIREMENTS`, `CLAUDE.md`), and an identifying
URL in `fetch_clear_sky.py`; excluded the training datasets (kept the scripts) and the presentation
working files; kept `model.tflite` present but git-ignored, so the app runs locally while the model
travels separately. Included `CLAUDE.md` and `TEXTBOOK.md` (scrubbed) and this session log. Verified
the code compiles and no identity/course references remain.
