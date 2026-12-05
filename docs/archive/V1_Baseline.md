# V1 Baseline Record

V1 did not have a standalone `V1_Spec.md`; its behavior is frozen at Git tag `v1` and documented in `README.md`, `docs/ARCHITECTURE.md`, and `docs/API.md`.

## Frozen Artifacts
- **Git tag**: `v1`
- **Reference project (read-only)**: `data/projects/20261205-123321-574f` (*The Last Lamp* / 《最后的灯》, 12 shots, 284 MB)

## Capabilities at V1
1. Multi-agent conversational orchestrator (`Producer`, `Screenwriter`, `Anchor Designer`, `Director/Storyboard`, `Prompt Engineer`, `Cinematographer`, `Voice`, `Editor`).
2. Single-pass media generation via DashScope (`wan2.7-image-pro`, `wan2.7-i2v`, `qwen3-tts-flash`) with optional mock/animatic mode.
3. Cross-shot anchor consistency (character/scene/prop reference sheets + local asset library).
4. FFmpeg clip normalization, xfade assembly, burned-in + SRT subtitles, and procedural ambient BGM.

## Known V1 Limitations (Addressed in V2 / V3)
- Homepage skill cards used hard-coded CSS gradients instead of real covers.
- No automated video QA, retry rewriting, calibration set, or manual review queue.
- Procedural ambient BGM only; no AI music, voice ducking, or EBU R128 loudness normalization.
- In-memory run tracking only; server restart lost progress and could resubmit remote tasks.
- Base `wan2.7-i2v` generation exhibited physics/clipping/lip-sync artifacts on complex shots.
