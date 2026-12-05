# Changelog

## 0.2.0 (2026-12-05) — verified end to end against live DashScope (Beijing)
- Fix: Wan 2.7 / 3.0 image-to-video and reference-to-video now use the `input.media` protocol
  (`first_frame`, `driving_audio`, `reference_image`); the old `img_url` / `reference_image_urls`
  fields were rejected with `Field required: input.media`.
- Fix: Qwen3-TTS returns streaming WAVs with a placeholder length header; durations are now derived
  from the file size (was reporting 44,739 s for a 3 s line).
- Fix: the final film's video track could end early (frozen picture under full-length audio) when a
  clip's requested length was a fraction of a frame longer than its source. Clips are now frame-exact,
  crossfade offsets use measured lengths, and every render is verified stream-by-stream.
- New: real transitions in the final cut (叠化 crossfade, 淡入/淡出/黑场 dip-to-black, 闪白, 划像).
- New: 1080p high-quality render (CRF 18, configurable) and an auto-generated ambient score when no BGM is uploaded.
- New UI: live production stage tracker, per-shot generation spinners, a 素材 tab listing every generated
  asset with preview/download, Markdown rendering of agent replies, responsive layout.

## 0.1.0 (2026-12-05)
- First public release.
- Agent mode: producer agent with 19 function-calling tools; screenwriter, anchor designer, director, prompt engineer, QA (vision) sub-agents.
- Anchors (主体) with character sheets / scene plates / prop shots, uploads, locking, per-character voices, asset library.
- Storyboard editing, per-shot regeneration with version history.
- DashScope providers: Wan 2.7 Image (multi-reference), Wan 2.7 I2V with TTS-driven lip-sync, R2V, HappyHorse, Qwen3-TTS.
- Free mock / animatic mode and an offline `--demo` mode.
- ffmpeg assembly with timed subtitles, SRT export, BGM.
- Windows `start.bat`, macOS/Linux `start.sh`, tests and CI.
