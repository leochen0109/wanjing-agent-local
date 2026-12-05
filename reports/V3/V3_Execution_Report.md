# V3 Execution Report

Date: 2026-12-06 (UTC+8). Branch `v3`. Spec: `docs/V3_Spec.md`.

## 1. Status

V3 is not done. It was closed on a change of scope (section 8).

| Definition of done (spec section 8) | State |
| :--- | :--- |
| 1. Code and tests committed to `v3` and pushed | Committed with this report, not pushed. 102 tests pass locally |
| 2. Live acceptance with evidence in `reports/V3/evidence/` | M0 to M4 have evidence. M3 film not assembled (S02 Failed) |
| 3. `scan_secrets` 0 findings | Met |
| 4. Leo's verdicts recorded | M1 recorded. M3 blind A/B and lip-sync review pending. E2E rating recorded below, not a clear yes |

## 2. Not carried out (were waiting on Leo)

1. Blind A/B, 12 shot pairs: project "最后的灯 · V3" (`20261205-232819-e520`), tab 新旧版对比. For S02 judge the picture only: the V3 clip has no voice (mixed in at assembly), the V2 clip does.
2. Lip-sync verdict for S04, S09, S10, and a listen to the new S02 voice line (verified by ASR only).
3. S02 decision: accept it with the flashlight still lit, or change the action text and re-render. The film cannot be assembled while S02 is Failed.

## 3. Verdicts recorded

M1 blind comparison, run `20261205-232747` (Leo):

| Shot type | Winner | Seconds (video / prime) |
| :--- | :--- | :--- |
| Portrait (S07) | `wan3.0-video` | 121.6 / 88.5 |
| State change (S01) | same | 120.0 / 89.8 |
| Scenic (S03) | `wan3.0-video-prime` | 137.5 / 94.1 |

Applied: default stays `wan3.0-video-prime`; portrait routes to `wan3.0-video`, scenic to `wan3.0-video-prime`. The preference is a 1 to 1 tie with one "same"; prime was faster.

E2E "willing to share" (墨染山河, `20261205-232902-6ff6`), Leo's words: "it is somehow ok, still some minor problems, but that is not our focus". S03 was approved by Claude on Leo's instruction. S01 is still Needs Review.

S02 voice: Leo delegated the choice. 12 TTS takes in `evidence/M3/s02_voice/takes.json`; used `v0_1.wav` (original script text, ASR similarity 1.0).

## 4. M3: The Last Lamp V3 remake

- 12 shots rendered, 1920x1080. Spend ¥120.31 of the ¥150 cap (V2 project: ¥75.1). Per-shot data in `evidence/M3/shots.json`, frames in `evidence/M3/sheets/`.
- Automatic QA: 4 Passed (S04, S10, S11, S12), 7 Needs Review (S01, S03, S05 to S09), 1 Failed (S02).
- Speech check: similarity 1.0 on all 7 voiced lines that were evaluated.
- Lip-sync, automatic only: S04 Pass, S10 Pass, S09 Manual Review. S02 is a wide shot (voice overlay).
- Weak shots seen by QA: S02 flashlight never goes out (6 attempts), S03 boat nearly leaves the frame, S06 lamp already lit in the first frame, S07 lamp and lens action incoherent (lowest score).

The QA scores are automatic and the V2 and V3 scores are not a substitute for the blind A/B.

## 5. Problems found and fixed in this round

| Problem | Fix |
| :--- | :--- |
| A blind preference for `wan3.0-video` could never become a route | `apply_routes` only skips a Wan 2.x baseline |
| Failed post lip-sync silently kept an unsynced mouth | Voice is kept, a marker is written, QA fails the shot |
| A wrong TTS line caused paid video retries | Retries stop on TTS speech mismatch |
| V3 clone dropped end keyframes (S08, S11, S12) | Clone copies them; restored before those shots rendered |
| Wan 3.0 burned made-up captions into S10 (3 attempts) | Prompt forbids captions on post lip-sync shots; next attempt was clean |
| Repairing a wide dialogue shot sent audio to Wan 3.0, which the API rejects | One shared rule for dialogue input in all render and repair paths |
| Restart left chat tool cards "running" | Closed as failed on startup |
| Spec 4.4 agreement trend missing | Shown in 设置, 质检校准 |
| Spec 5.2 shortcuts only in blind A/B | QA review: Space, 1/2/3, Enter (keeps draft, moves on, records nothing) |
| Spec 5.1 model comparison re-rendered during playback | Refresh waits while a video plays |
| A/B labels said V1/V2 for a V2/V3 pair | Now old / new version |

## 6. Success metrics (spec section 1)

| Metric | Target | Now |
| :--- | :--- | :--- |
| V3 vs V2 blind preference | 9 of 12 or tie, 0 severe regressions | Pending Leo |
| Human lip-sync pass rate | 85% | Pending Leo |
| QA hard-fail precision | 0.85 on 30 labels | Not met: 13 labels; the one L1 flag was a false positive |
| New-project E2E | 1080P, "willing to share" | 1080P film made (13.8 s, ¥33.14); rating above |
| Reliability | 0 silent failures, 0 leaked secrets | Scan clean. Silent lip-sync fallback fixed (unit test only, not triggered live) |

Calibration (`python -m app.tools.calibrate`): `qwen3.6-plus` 0.778 vs `qwen3-vl-plus` 0.556 on 9 state cases. No check is eligible to auto-fail.

## 7. Known limits

- `qwen3-tts-instruct-flash` is unavailable on this key, so voices use `qwen3-tts-flash` without emotion instructions.
- Wan 3.0 does not accept audio with a first frame, so dialogue uses `videoretalk` post processing.
- Spec section 6 points to `LLM Data Data Processing Solutions/spec.md`. During this round that file was removed and `LDPS_Spec_v1.1.md` added by something other than this work; those changes are left out of the V3 commit.

## 8. Closing note (2026-12-06)

Leo's direction: video generation quality is the video model's business, and this project focuses on workflow quality. V3 is closed here without meeting its definition of done. The blind A/B, the lip-sync review and the S02 decision were not carried out, and the M3 film was not assembled. Next work is in `docs/V4_Spec.md`.

Raw video and audio evidence (about 43 MB) stays on the local machine and is not committed, as in earlier versions.
