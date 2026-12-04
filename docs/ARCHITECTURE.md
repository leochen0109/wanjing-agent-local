# 架构说明

## 总览

```
浏览器 (web/)  ──REST/轮询──▶  FastAPI (app/main.py)
                                   │
                    ┌──────────────┴───────────────┐
                    ▼                              ▼
     制片人 Agent (orchestrator.py)        卡片按钮直接操作 (ACTIONS)
       LLM function calling 循环                    │
                    │                              │
                    ▼                              ▼
     专家 Agent (crew.py)  ◀─────────────▶  生产流水线 (pipeline.py)
     编剧 / 主体设计师 / 导演 /               设定图 / 首帧 / 配音 /
     提示词工程师 / 质检                      镜头视频 / 合成
                    │                              │
                    ▼                              ▼
          llm.py (OpenAI 兼容)        providers/dashscope.py  ·  media.py (ffmpeg)
          Qwen / 任意兼容模型          Wan 2.7 / HappyHorse / Qwen3-TTS
                                   │
                                   ▼
                    store.py → data/projects/<id>/project.json + 素材
```

## Agent 分工

| Agent | 位置 | 输入 → 输出 |
|---|---|---|
| 制片人 (Producer) | `agents/orchestrator.py` | 用户对话 → 调用 19 个工具，汇报进度 |
| 编剧 (Screenwriter) | `crew.write_script` | 创意 / 上传文本 / 技能指引 → 分场剧本 JSON |
| 主体设计师 (Anchor designer) | `crew.design_anchors` | 剧本 → 角色 / 场景 / 道具锚点 + 角色音色 |
| 导演 (Director) | `crew.plan_storyboard` | 剧本 + 锚点 → 镜头列表（景别、角度、运镜、时长、台词、旁白、转场） |
| 提示词工程师 (Prompt engineer) | `crew.engineer_prompts` | 镜头 + 锚点外观 → 首帧提示词 + 视频运动提示词 |
| 摄影 (Camera) | `pipeline.render_keyframes / render_videos` | 提示词 + 锚点参考图 → 首帧 / 镜头视频 |
| 配音师 (Voice) | `pipeline.synth_voices` | 台词 / 旁白 + 音色 → wav（并自动加长镜头时长） |
| 剪辑师 (Editor) | `pipeline.assemble` | 全部镜头 → 混音 + 定时字幕 + 配乐 → MP4 + SRT |
| 质检 (QA) | `crew.review_keyframe` | 首帧 + 参考图 → 评分，低于 7 分自动带修正提示重画一次（可选） |

## 一致性（锚点）是怎么做的

1. 每个锚点先生成一张设定图：角色是白底三视图 + 面部特写，场景是无人空镜，道具是居中特写。用户也可以上传照片并锁定。
2. 生成某个镜头的首帧时，取出该镜头出镜的所有锚点设定图（最多 9 张），按「图1是角色【A】，图2是场景【B】…」的说明一起传给 Wan 2.7 Image。
3. 镜头视频默认用首帧做图生视频，所以视频继承首帧的一致性；台词的 TTS 音频作为驱动音频让口型对上。
4. 修改锚点（外观、上传新图、从资产库导入）会把相关镜头的首帧标记为「待更新」，只重做受影响的部分。

## 数据模型（project.json 摘要）

```jsonc
{
  "id": "20261205-024541-a583", "title": "雨夜借伞", "skill": "short_drama",
  "settings": { "aspect": "9:16", "target_duration": 60, "narrative_mode": "dialogue",
                "style_id": "guofeng_anime", "style_prompt": "...", "negative_prompt": "..." },
  "script": { "title": "", "logline": "", "scenes": [ { "heading": "", "lines": [ { "type": "dialogue", "speaker": "", "text": "" } ] } ] },
  "anchors": [ { "id": "char_1", "type": "character", "name": "白璃", "visual_prompt": "", "voice": "Cherry",
                 "image": "anchors/char_1_*.png", "locked": false, "history": [] } ],
  "shots": [ { "id": "S01", "scene": "江南小巷", "characters": ["白璃"], "props": [], "shot_size": "中景",
               "angle": "平视", "movement": "缓慢推进", "duration": 5, "action": "", "dialogue": "", "speaker": "",
               "narration": "", "image_prompt": "", "video_prompt": "", "keyframe": "keyframes/S01_*.png",
               "audio": "audio/S01_dialogue_*.wav", "video": "videos/S01_*.mp4", "video_real": true,
               "video_has_voice": true, "status": { "keyframe": "done", "video": "done" } } ],
  "output": { "video": "render/final_*.mp4", "srt": "render/final_*.srt", "duration": 58.2, "stale": false },
  "chat": [ /* 显示用对话记录（含工具卡片与进度） */ ],
  "llm_messages": [ /* 制片人与大模型的原始消息（含 tool calls） */ ]
}
```

## 容错设计

- 所有生成步骤幂等：已完成的跳过，`force` 才重做；随时可以停止后继续。
- 视频模型失败 → 自动用首帧生成动态分镜代替，成片仍可合成；驱动音频被拒 → 改为无声生成 + 后期配音。
- 大模型主模型不可用 → 依次尝试备用模型；JSON 解析失败 → 自动要求重写。
- 并发：图片和视频各自线程池，写入 project.json 有项目级锁，接口读取使用快照。
