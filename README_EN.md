<div align="center">

# Wanjing Agent · Local

**Chat-driven multi-agent AI video creation: one sentence → script → anchors → storyboard → voice → final cut**

An unofficial local replica of the Agent mode of Alibaba Cloud's WonderClip (万镜一刻), built on Alibaba Cloud Model Studio (DashScope): Qwen + Wan 2.7 + Qwen3-TTS.

[中文](README.md) · [English](README_EN.md)

</div>

> Unofficial open-source project, not affiliated with Alibaba Cloud or WonderClip. Bring your own DashScope API key.

![home](docs/images/home.png)

## Features

- **Create by chatting.** A producer agent talks with you and dispatches a screenwriter, anchor designer, director, prompt engineer, camera, voice actor, editor and an optional QA agent through function calling. Script, anchors, storyboard and film update live in the right-hand panel.
- **Anchors keep characters consistent.** Characters, scenes and props get reference sheets (turnarounds, empty plates, product shots). Every shot is generated with the relevant sheets as reference images (up to 9). Upload your own photo or product image and lock it.
- **Editable storyboard.** Shot size, angle, camera move, duration, dialogue, narration, cast, transition and prompts per shot; regenerate any single shot; switch between versions.
- **Lip-synced dialogue.** Each character has a voice; lines are voiced with Qwen3-TTS and used as driving audio for Wan 2.7 image-to-video.
- **Automatic editing.** Concatenation, mixing, timed subtitles (plus SRT), background music, fades → MP4.
- **Targeted revisions.** "Make shot 3 a close-up" only re-renders shot 3 and re-assembles.
- **9 skills, 20+ styles, a free animatic mode, a mock mode without keys, an asset library.**
- **Lightweight.** Pure Python + vanilla JS, ffmpeg bundled via imageio-ffmpeg, one-click start on Windows.

## Quick start

```bash
git clone https://github.com/leochen0109/wanjing-agent-local.git
cd wanjing-agent-local
# Windows: double-click start.bat (or demo.bat for an offline demo)
./start.sh          # macOS / Linux
./demo.sh           # offline demo, no key needed
```

Open http://127.0.0.1:8765 → **设置 (Settings)** → paste your DashScope API key → **测试连接 (Test)**. Then type an idea on the home page, e.g. `/电影创作 a fox spirit lends an umbrella on a rainy night`.

The agent brain can be any OpenAI-compatible endpoint with function calling (DeepSeek, OpenAI, LM Studio, …): set LLM Base URL / Key / Model in Settings.

## Docs

- [Architecture](docs/ARCHITECTURE.md): agents, consistency, data model, fault tolerance
- [HTTP API](docs/API.md): drive the agent from scripts
- [Customization](docs/CUSTOMIZATION.md): add skills, styles, providers, tools

## Development

```bash
pip install -r requirements-dev.txt
pytest -q    # fully offline
```

## Companion: agent evaluation platform

[`LLM Data Data Processing Solutions/`](LLM%20Data%20Data%20Processing%20Solutions/) holds Agent Eval Studio, the evaluation and continuous-improvement platform for this agent: versioned evaluation tasks and rubrics, mock V1/V2/V3 plus the real agent, automatic scoring with human review, and version comparison, failure analysis and regression detection on a frozen dataset. Start it with `start.bat` in that folder and open http://127.0.0.1:8790. Its specification is `spec.md` there.

The V2 plan for this agent (production QA, scene consistency, audio, homepage covers) is in [`docs/V2_Spec.md`](docs/V2_Spec.md); it is not implemented yet.

## Acknowledgements

[alibaba/lumenx](https://github.com/alibaba/lumenx) (MIT) for DashScope request formats and style presets; [HKUDS/ViMax](https://github.com/HKUDS/ViMax) (MIT) for the multi-agent decomposition. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

[MIT](LICENSE) © 2026 Leo Chen
