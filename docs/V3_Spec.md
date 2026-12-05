# Video Agent V3 Spec (Draft)

| Field | Value |
| :--- | :--- |
| Version | V3 Spec (Revision 1) |
| Date | 2026-12-05 |
| Baseline | Branch `v2` (`06d0eaf`), V2 Execution Report (`reports/V2/V2_Execution_Report.md`), `reports/V2/ab_review.json`, `reports/V2/evidence/MODEL-1/results.json` |
| Language | English (adopted as the standard spec language from V3 onward) |
| Status | Approved (2026-12-05). Execution order: complete all M0–M4 code & automated tests first, then run live verification |

---

## 0. Why V3: Empirical Findings from V2

V2 proved the end-to-end engineering foundation (9 static WebP covers, L1/L2 QA + calibration, AI music with 10 dB ducking and `-16.0 LUFS / -1.5 dBTP` loudness, persistent resumable runs, and a ¥27.88 zero-CLI new-project E2E run). However, real-world review surfaced clear bottlenecks that V3 must solve:

1. **Base video model ceiling (`wan2.7-i2v`)**: In *The Last Lamp* V1/V2 blind review (`ab_review.json`: 3 V2 better / 8 same / 1 V1 better), Leo observed that from S04 onward, `wan2.7-i2v` repeatedly produced clipping, unnatural physics, and broken lip-sync—defects that prompt-rewriting alone cannot fix.
2. **Wan 3.0 superiority (`MODEL-1`)**: In the 6-clip head-to-head comparison (`20261205-221238`), `wan3.0-video` succeeded 3/3, ran significantly faster on portrait (`104.7s` vs `275.4s`) and state-change (`117.4s` vs `146.3s`), and was unambiguously preferred by Leo across all three shot types.
3. **Judge calibration signal (`QA-3`)**: Across the first 12 human labels, `qwen3.6-plus` achieved **77.8%** agreement with human verdicts vs. **55.6%** for `qwen3-vl-plus`.
4. **Quality-first model policy**: Choosing cheaper or lower-tier DashScope/Bailian models (or 720P defaults) degrades final film quality and wastes retry cycles. V3 adopts a **quality-first** model stack across every stage (LLM, vision, image, video, lip-sync, TTS, music, ASR).

---

## 1. Product Goals & Success Metrics

By the end of V3, a user creating a short film from scratch (or remaking *The Last Lamp* on V3) should get **noticeably higher visual, physical, and lip-sync fidelity** with fewer retries.

| Metric | Target | Measurement |
| :--- | :--- | :--- |
| V3 vs. V2 blind preference (*The Last Lamp*) | >= 9/12 shots preferred V3 (or tie), **0** severe physics/clipping regressions | Blind A/B UI -> `reports/V3/ab_review.json` |
| Lip-sync pass rate on dialogue shots | >= 85% human-acceptable lip-sync on first or second attempt | Human review + dual-omni check |
| Automatic QA precision on hard-fail | >= 0.85 on >= 30 cumulative calibration labels | `python -m app.tools.calibrate` |
| New-project E2E quality | 1080P native output, playable & downloadable, Leo rates "willing to share" | Live browser E2E run |
| Run reliability | 0 silent failures, 0 leaked secrets, full restart recovery | `scan_secrets` + live restart test |

### Non-Goals
- Do **not** rewrite the frontend into a heavy SPA framework (keep vanilla JS + FastAPI).
- Do **not** merge **Agent Eval Studio** (`LLM Data Data Processing Solutions/`) into this codebase; keep it as a separate project with a clean export/import contract (§6).

---

## 2. Quality-First Bailian / DashScope Model Policy (P0)

**Core rule**: Never downgrade to a cheaper model tier just to save a few RMB per run. Every pipeline stage must use the strongest verified model available on the user's DashScope/Bailian key, backed by an automated capability probe (`python -m app.tools.probe_models`) before coding/acceptance.

### 2.1 Target Model Matrix (to be verified by M0 capability probe)

| Stage | V2 Default | V3 Target (Quality-First) | Notes / Fallback |
| :--- | :--- | :--- | :--- |
| Orchestrator & Writing LLM | `qwen3.7-plus` | Strongest available Qwen flagship (`qwen3.7-plus` / `qwen-max` / newest probed flagship) | Probe tool-calling + JSON reliability |
| Vision QA & State Judging | `qwen3-vl-plus` (primary) + `qwen3.6-plus` | **`qwen3.6-plus`** primary + strongest secondary multimodal model available on key | Promoted based on 77.8% vs 55.6% V2 calibration |
| Image / Anchor / Keyframe | `wan2.7-image-pro` | `wan2.7-image-pro` (or newer Wan 3.0 image flagship if available on key) | Multi-ref consistency up to 9 refs |
| Video Generation (general) | `wan2.7-i2v` (720P) | **`wan3.0-video-prime`** (primary) / **`wan3.0-video`** (fallback), **1080P** default | Probe `wan3.0-video-prime` I2V, FLF, and 1080P parameters |
| Video Generation (lip-sync / dialogue) | `wan2.7-i2v` (`driving_audio`) | Probe `wan3.0-video` / `wan3.0-video-prime` audio-driven or native dialogue capability; evaluate dedicated talking-head / lip-sync model on Bailian if superior | Never silently degrade to un-synced mouth movement |
| First+Last Frame (state transition) | `wan2.7-i2v` FLF -> `wan2.2-kf2v-flash` | Probe Wan 3.0 FLF support first; fallback to `wan2.7-i2v` FLF / `wan2.2-kf2v-flash` | Required for discrete state transitions (e.g., lamp turning off) |
| Voice (TTS) | `qwen3-tts-flash` | **`qwen3-tts-instruct-flash`** (emotion/acting instructions by default) or highest-fidelity Qwen3 TTS on key | Emotion-aware dialogue & narration |
| AI Music | `qwen-audio-3.1-tts-next` | `qwen-audio-3.1-tts-next` (or stronger instrumental model if available) | Keep ASR vocal-free gate |
| Audio / Video Omni Judge | `qwen3.5-omni-plus` | `qwen3.5-omni-plus` (primary) + strongest secondary omni model | Used for lip-sync & audio-visual checks |
| ASR (Timing & Speech L1) | `qwen-audio-3.1-asr-flash` | `qwen-audio-3.1-asr-flash` (keep `ASR_RESPONSE_HAVE_NO_WORDS` vocal-free handling) | Word-level timestamps |

### 2.2 Capability Probe Tool (`python -m app.tools.probe_models`)
- Probes every candidate model on the configured key with minimal-cost requests (or dry parameter checks where possible).
- Writes `data/model_capabilities.json` recording: HTTP availability, supported resolutions (720P/1080P), FLF support, `driving_audio` / native speech support, and latency.
- Startup warnings (`settings.model_warnings`) read from probed results rather than only a hard-coded list.

---

## 3. Video Generation & Lip-Sync Upgrade (P0)

### 3.1 Wan 3.0 / `wan3.0-video-prime` Promotion
- Make `wan3.0-video-prime` (if probe passes) or `wan3.0-video` the default `video_model` and `1080P` the default `video_resolution`.
- Run a 3-shot blind comparison (`wan3.0-video-prime` vs `wan3.0-video`) on *The Last Lamp* (portrait, state change, scenic) to confirm whether `prime` justifies its latency/cost over standard `wan3.0-video`.
- Keep per-shot-type routing (`video_model_routes`) so specialized models can still be pinned per shot class.

### 3.2 Dialogue & Lip-Sync Overhaul
Leo identified mismatched speech/mouth motion as a top pain point on `wan2.7-i2v`. V3 will:
1. Probe whether `wan3.0-video` / `wan3.0-video-prime` supports `driving_audio` or native Chinese dialogue with accurate lip-sync.
2. Probe any dedicated Bailian digital-human / lip-sync post-processing model (e.g. `videoretalk` / `emo` / `liveportrait` family if open on this key).
3. Add a **lip-sync strategy selector** in settings (`wan3_native` | `tts_drive` | `post_lipsync` | `overlay`) with an empirical 2-shot test on S02/S10 of *The Last Lamp* before rolling out globally.
4. For shots where the speaker's face is small or turned away (wide/over-the-shoulder), automatically avoid forcing close-up lip-sync mode so the video model doesn't distort faces.

### 3.3 Physics & Temporal Coherence Guardrails
- Add explicit negative/motion constraints in `Prompt Engineer` for high-motion shots (water, fire, hands, running) to reduce clipping and anatomical distortion.
- Support optional **last-frame chaining** between consecutive shots in the same scene (using the previous shot's ending frame as a visual continuity reference for the next shot's keyframe).

---

## 4. Calibrated QA Engine V3.1 (P1)

1. **Promote `qwen3.6-plus` as primary visual judge**: Based on V2 calibration (77.8% vs 55.6% agreement), swap primary/secondary roles so `qwen3.6-plus` leads visual QA and state confirmation.
2. **Physics / clipping / anatomy detection**: Add a dedicated L2 flag `physics_artifact` (clipping, extra limbs, impossible object motion) evaluated across 6 sampled frames, tracked in `data/calibration/labels.jsonl` until it reaches the `>= 20 labels, >= 0.80 precision` autofail gate.
3. **S05 regression protection**: Add a regression check ensuring that a shot which passes V1/human review is never silently replaced by a lower-rated candidate without human confirmation.
4. **Calibration dashboard improvements**: Show per-model human agreement trend and per-check precision/recall directly in Settings -> **质检校准**.

---

## 5. UX & Workflow Polish (P1)

1. **Non-destructive interactive tabs**: Extend the in-place DOM update pattern (fixed for A/B blind review in `06d0eaf`) to **QA 审核** and **模型对比** so background polls or single-item actions never clear unsaved text inputs or interrupt video playback.
2. **Keyboard shortcuts in Review & Blind A/B**: Space (play/pause), `1`/`2`/`3` (Left / Same / Right), `Enter` (save comment & jump to next shot) so reviewing 12 shots takes < 3 minutes.
3. **One-click "Remake with V3 models"**: Allow cloning any existing project (keeping script, anchors, and storyboard) into a fresh V3 copy with `source_project` linked for instant blind A/B against V2.
4. **Exportable project bundle**: One-click ZIP download containing final MP4, SRT, script JSON, and QA/cost summary.

---

## 6. Agent Eval Studio Integration Contract (P2 — Separate Project)

**Architecture decision**: **Agent Eval Studio** (`LLM Data Data Processing Solutions/`) remains an independent project with its own repository/folder-level spec (`LLM Data Data Processing Solutions/spec.md`), tests, and release cycle.

This project (`wanjing-agent-local`) only implements a **thin, unidirectional export bridge**:
- `POST /api/projects/{pid}/export_eval` (and CLI `python -m app.tools.export_eval <pid>`): Exports shot candidates, L1/L2 QA flags, human verdicts, and blind A/B outcomes into a standard JSONL schema (`eval_export.jsonl`) consumable by Agent Eval Studio's Video Review importer.
- No runtime coupling or shared database between the two apps.

---

## 7. Milestones & Budget Caps

Execution order remains **code + automated tests first, then unified live acceptance**.

| Milestone | Scope | Est. Spend | Cap |
| :--- | :--- | ---: | ---: |
| **M0** | Model capability probe (`probe_models`): verify `wan3.0-video-prime`, lip-sync options, `qwen3-tts-instruct-flash`, flagship LLM/VL on this key | ¥5 | ¥15 |
| **M1** | Quality-first model stack upgrade + `wan3.0-video-prime` vs `wan3.0-video` 3-shot blind comparison + lip-sync strategy test (S02/S10) | ¥30 | ¥60 |
| **M2** | QA V3.1 (`qwen3.6-plus` primary, `physics_artifact` flag, calibration UI) + UX polish (in-place review updates, keyboard shortcuts, one-click V3 clone) | ¥10 | ¥25 |
| **M3** | *The Last Lamp* V3 remake (using V3 model stack) + blind A/B vs V2 + calibration update | ¥60–90 | ¥150 |
| **M4** | New-project 1080P E2E verification + Eval Studio JSONL export bridge | ¥50–70 | ¥100 |
| **Total** | | **~¥155–205** | **¥350** |

---

## 8. Definition of Done (V3)

A requirement is complete only when:
1. Code and unit/API tests are committed to branch `v3` and pushed to GitHub.
2. Live acceptance steps run against real DashScope APIs in the running app, with evidence saved in `reports/V3/evidence/<ID>/`.
3. `python -m app.tools.scan_secrets` reports `0` findings.
4. Human-judgment gates (blind A/B, lip-sync review, E2E "willing to share") have Leo's recorded verdict in `reports/V3/V3_Execution_Report.md`.
