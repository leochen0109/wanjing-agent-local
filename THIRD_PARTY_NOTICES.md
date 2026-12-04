# Third-party notices

## alibaba/lumenx — MIT License
https://github.com/alibaba/lumenx
Copyright (c) 2026 Alibaba
- `app/data/style_presets.json` is copied from `src/apps/comic_gen/style_presets.json`.
- DashScope request formats in `app/providers/dashscope.py` (Wan image/video, HappyHorse, Qwen3-TTS,
  temporary OSS upload) and the TTS voice list are adapted from `src/models/wanx.py`, `src/models/image.py`,
  `src/audio/tts.py`. Storyboard/entity prompt structure in `app/agents/crew.py` is inspired by `src/apps/comic_gen/llm.py`.

## HKUDS/ViMax — MIT License
https://github.com/HKUDS/ViMax
Copyright (c) 2025 HKUDS
- Multi-agent decomposition (screenwriter / storyboard / reference consistency / VLM review) is inspired by ViMax.

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to
permit persons to whom the Software is furnished to do so, subject to the following conditions:
The above copyright notice and this permission notice shall be included in all copies or substantial portions of
the Software.
THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND.
