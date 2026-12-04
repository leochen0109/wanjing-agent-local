# 扩展与定制

## 新增一个技能（`/` 命令）

编辑 `app/agents/skills.py` 的 `SKILLS`：

```python
{
    "id": "tutorial", "name": "教程讲解", "tagline": "一分钟学会一件事", "category": "营销",
    "defaults": {"aspect": "9:16", "target_duration": 60, "narrative_mode": "narration", "style_id": "commercial_ad"},
    "guide": "知识教程：开头抛出问题→3个步骤演示（每步一个特写镜头）→总结。旁白口语化，不编造数据。",
    "example": "如何用手冲壶做一杯好咖啡",
}
```

`guide` 会注入编剧和导演 Agent 的提示词，`defaults` 决定新项目的画幅、时长、叙事方式和画风。重启后首页和 `/` 菜单自动出现。

## 新增画风

在 `skills.py` 的 `_EXTRA_STYLES` 里加一项（`positive_prompt` 只描述光影、色调、材质、媒介，不写具体人物和物体），
或者直接在项目的「项目设置」里填自定义画风提示词。

## 换模型

在「设置」页修改即可，无需改代码：

- 大脑：任何支持 function calling 的 OpenAI 兼容接口（填 Base URL / Key / 模型名）。
- 图像：`wan2.7-image-pro`、`wan2.7-image`、`qwen-image-2.0-pro` 等走同一个 image-generation 接口的模型。
- 视频：`wan2.7-i2v` / `wan2.7-r2v` / `happyhorse-1.0-i2v` / `happyhorse-1.0-r2v`。
- 配音：`qwen3-tts-flash`，音色列表在 `app/providers/dashscope.py` 的 `VOICES`。

## 接入其它视频 / 图像服务商

实现与 `app/providers/dashscope.py` 中 `DashScope` 相同的三个方法：

```python
class MyProvider:
    def image(self, prompt, out, size, refs=None, negative="", **kw) -> Path: ...
    def video(self, prompt, out, *, mode, image=None, refs=None, audio=None, duration=5, ratio="16:9", negative="", **kw) -> Path: ...
    def tts(self, text, out, voice) -> Path: ...
```

然后在 `app/pipeline.py` 的 `Media.__init__` 里按设置选择你的 provider。

## 给 Agent 增加工具

1. 在 `app/agents/orchestrator.py` 的 `TOOLS` 里加一个 `_fn(name, description, properties, required)`。
2. 在 `Runner` 类里加同名方法，返回一个可 JSON 序列化的 dict（会回传给大模型）。
3. 在 `LABELS` 里登记中文显示名（左侧对话里的工具卡片标题）。
4. 如果需要进度条，在方法里调用 `self.progress(done, total, label)`。

## 修改 Agent 的行为

- 制片人的工作原则：`orchestrator.py` 的 `SYSTEM`。
- 编剧 / 主体设计 / 导演 / 提示词工程师 / 质检的提示词：`crew.py` 顶部的 `*_SYS` 常量。
