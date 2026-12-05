# Video Agent V2 Execution Report (M1–M6 Acceptance)

- **Date**: 2026-12-05
- **Branch**: `v2`
- **Spec**: `docs/V2_Spec.md` (3rd revision)
- **Live Server**: `http://127.0.0.1:8765` (real DashScope models)

## 1. Spend Summary (within all milestone caps)

| Milestone | Scope | Actual Spend (CNY) | Cap (CNY) | Status |
| :--- | :--- | ---: | ---: | :--- |
| M1 | 27 homepage cover candidates + text check + config fix | ¥6.21 | ¥10.00 | Automated checks passed; awaiting Leo final cover confirmation (`HOME-7`) |
| M2 | Status migration (12 shots), QA-3, QA-5, QA/AB UI | ¥0.06 | ¥80.00 | Automated checks passed; awaiting Leo manual review (`QA-2`) & blind A/B (`FILM-4`) |
| M3 | AI music (`qwen-audio-3.1-tts-next`), vocal check, ducking, loudnorm | ¥0.24 | ¥10.00 | `AUD-1`, `AUD-2`, `AUD-4`, `FILM-2` passed; awaiting Leo listening check (`AUD-3`) |
| M4 | Storyboard overview, persistent runs, restart recovery, stop guard, secret scan | ¥0.04 | ¥20.00 | `UI-1`, `REL-1`, `REL-3`, `REL-4` passed |
| M5 | New project E2E (`20261205-221430-4828`, *外婆的旧收音机*) from homepage UI | ¥27.88 | ¥120.00 (¥60/run) | `E2E-1`, `E2E-2`, `E2E-3`/`QA-4`, `E2E-5` playable & downloadable passed; awaiting Leo "willing to share" |
| M6 | Wan 3.0 vs Wan 2.7 comparison (`20261205-221238`, 3 types × 2 models = 6 clips) | ¥10.50 | ¥40.00 | 6/6 clips generated; awaiting Leo blind pick & route decision (`MODEL-1`) |
| **Total (this run)** | | **¥44.93** | **¥280.00** | Well within budget |

---

## 2. Acceptance Checklist & Evidence

### M1 — Homepage Covers & Config (§3, §10.3)
- **Config (§10.3)**: Fixed `vl_fallback_models` to `["qwen3.6-plus"]`; `/api/service` startup reports `model_warnings: []`.
- **HOME-1 (Desktop 1440×900)**: **PASS** — All 9 `.tcard` cards render real WebP `<img>` assets with `cover_alt`, no `.nocover`, no `linear-gradient` card backgrounds.
- **HOME-2 (Category filters)**: **PASS** — All 5 tabs (`全部`, `影视创作`, `营销`, `创意`, `商品展示`) preserve identical `img.src` per `skill_id`.
- **HOME-3 (Mobile 390×844)**: **PASS** — Clean 2-column layout, no horizontal overflow (`scrollWidth <= 390`).
- **HOME-4 (HTTP / WebP limits)**: **PASS** — 9/9 HTTP 200, `Content-Type: image/webp`, all `1280×720`, max `94.1 KB` (<= 200 KB), total `0.54 MB` (<= 1.5 MB). Evidence: `reports/V2/evidence/HOME-4/home4_http_check.json`.
- **HOME-8 (Card click)**: **PASS** — Clicking `short_drama` selects `/短剧创作`, populates example prompt, and applies defaults (`9:16`, `60s`, `电影级写实`).
- **HOME-7 (Leo visual approval)**: **PENDING LEO** — All 9 provisional picks passed automated text check (`has_text: false`); Leo can confirm or swap any cover in **设置 → 首页封面**.

### M2 — QA, Calibration & 《最后的灯》V2 (§5, §6, §8.3)
- **Status migration (§5.3)**: **PASS** — All 12 shots of `20261205-v2-lamp` migrated cleanly on startup (`4 Passed`, `8 Needs Review`, `0 Failed`).
- **QA-3 (Calibration)**: **PASS** — `/api/calibration` & `python -m app.tools.calibrate` operational (`reports/V2/evidence/QA-3/calibration.json`).
- **QA-5 (Uploaded black-screen L1 failure + §15 assemble guard)**: **PASS** — Uploading a 1.2s black-screen video via `POST /api/projects/{pid}/shots/S01/video` and running live QA marked it `Failed` with `非预期黑屏：1.21–2.42s`; `assemble` refused to ship the `Failed` shot (`reports/V2/evidence/QA-5/qa5_result.json`, `reports/V2/evidence/QA-5/assemble_blocked.json`).
- **QA-2 & FILM-4 UI**: **VERIFIED** — 8 review cards with 17 candidate videos, 80 sampled frames, and dual-judge votes; 12 unlabelled side-by-side V1/V2 blind comparison rows. **PENDING LEO**: human review verdicts on the 8 `Needs Review` shots and 12-shot blind A/B picks.

### M3 — AI Music & Mixing (§7, FILM-2)
- **AUD-1 (AI music + vocal-free check)**: **PASS** — Assembled `20261205-v2-lamp` with `qwen-audio-3.1-tts-next` (`bgm: "ai"`). Both segments passed `qwen-audio-3.1-asr-flash` vocal-free check (`checked: true, ok: true, heard: ""`). Evidence: `reports/V2/evidence/AUD-1/output_meta.json`, `reports/V2/evidence/AUD-1/film_tab.png`.
- **AUD-2 (Voice ducking)**: **PASS** — Measured `10.0 dB` attenuation during voice windows (`-23.9 dB` -> `-33.9 dB`, target 8–12 dB). Evidence: `reports/V2/evidence/AUD-2/ducking_measurement.json`.
- **AUD-4 (Failure fallback)**: **PASS** — With invalid API key, cleanly fell back to `ambient-calm` with visible `bgm_note` (`AI 配乐不可用，已降级为程序合成：配乐生成失败: Invalid API-key provided.`). Evidence: `reports/V2/evidence/AUD-4/fallback.json`.
- **FILM-2 (Loudness & A/V sync)**: **PASS** — Integrated loudness `-16.0 LUFS` (target `-16 ± 1`), true peak `-1.5 dBTP` (target `<= -1 dBTP`), video `54.64s` vs audio `54.70s` (diff `0.06s <= 0.1s`). Evidence: `reports/V2/evidence/FILM-2/loudness_and_tracks.json`.
- **AUD-3 (Leo listening check)**: **PENDING LEO**.

### M4 — Project Overview & Reliability (§8.1, §8.2, §10)
- **UI-1 (Storyboard overview)**: **PASS** — `.ovsum` (`通过 4 待审核 8 未通过 0 剧本问题 0 · 已花费 ¥75.10 / 上限 ¥1058`) matches `review_queue` and `cost.spent_cny` exactly; shot cards show `查看全部候选`.
- **REL-1 (Restart & resume)**: **PASS** — After server restart, active `review_shots` run marked `interrupted`, stuck `Checking` shot reset to `Pending`, and `/resume` processed only the 1 remaining shot (`ids: ["S02"]`). Evidence: `reports/V2/evidence/REL-1/rel1_recovery.json`.
- **REL-3 (Stop guard)**: **PASS** — `POST /api/service/stop` during active runs returned HTTP 409 explaining why and offering `after_runs`. Evidence: `reports/V2/evidence/REL-3/stop_response.json`.
- **REL-4 (Secret scan)**: **PASS** — `python -m app.tools.scan_secrets` returned `0 finding(s) in 5 location(s)`. Evidence: `reports/V2/evidence/REL-4/scan_secrets.txt`.

### M5 — New Project End-to-End (§9)
- **Project**: `20261205-221430-4828` (*外婆的旧收音机*, 30s target, 7 shots, 5 anchors).
- **E2E-1**: **PASS** — Triggered 100% in browser from homepage 「暖心故事」 card; zero CLI/file edits. Evidence: `reports/V2/evidence/E2E-1/step1_started.png`.
- **E2E-2**: **PASS** — `cost.runs` recorded `{"label": "一键成片", "cap_cny": 60.0, "used_cny": 27.88, "status": "finished"}` (`¥27.88 <= ¥60`). Evidence: `reports/V2/evidence/E2E-2/cost_runs.json`.
- **E2E-3 / QA-4**: **PASS** — `7/7 Passed`, **`0` shots needing manual review** (target `<= 4`). Evidence: `reports/V2/evidence/E2E-3/review_counts.json`.
- **E2E-5**: **PASS (technical)** — 1080p MP4 (`29.0s`, `26.7 MB`), SRT, AI music, `-16.0 LUFS`, `-1.0 dBTP`, A/V diff `0.04s`, playable and downloadable in Film tab (`reports/V2/evidence/E2E-5/output.json`, `reports/V2/evidence/E2E-5/m5_film_tab.png`). **PENDING LEO**: "willing to share" confirmation.

### M6 — Wan 3.0 vs Wan 2.7 Model Comparison (§11)
- **MODEL-1**: **6/6 CLIPS GENERATED** (`run_id: 20261205-221238`, ¥10.50, 720P 5s):
  - `portrait` (`S07`): `wan2.7-i2v` `275.4s` vs `wan3.0-video` `104.7s`
  - `state_change` (`S01`): `wan2.7-i2v` `146.3s` vs `wan3.0-video` `117.4s`
  - `scenic` (`S03`): `wan2.7-i2v` `82.1s` vs `wan3.0-video` `100.7s`
- Evidence: `reports/V2/evidence/MODEL-1/results.json`. **PENDING LEO**: blind picks & route application in **设置 → 模型对比**.

---

## 3. Bugs Found & Fixed During Live Acceptance
1. **Windows WebP MIME type (`HOME-4`)**: `StaticFiles` served `.webp` without `image/webp` on Windows until `mimetypes.add_type("image/webp", ".webp")` was registered in `app/main.py`.
2. **Pure instrumental ASR response (`AUD-1`)**: `qwen-audio-3.1-asr-flash` returns HTTP 400 `ASR_RESPONSE_HAVE_NO_WORDS` when audio contains zero speech; `app/timing.py` now treats this as `ok: True, text: "", no_speech: True`.
3. **AAC true-peak overshoot (`FILM-2`)**: Lowered default `target_true_peak` in `app/settings.py` from `-1.0` to `-1.5` dBTP so post-AAC true peak stays `<= -1.0 dBTP` (`-1.5 dBTP` measured).
