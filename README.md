<div align="center">

# 万镜 Agent · 本地版

**对话式多 Agent AI 视频创作：一句话 → 剧本 → 主体锚点 → 故事板 → 配音 → 成片**

本地复刻阿里云「万镜一刻（WonderClip）」的 Agent 模式，基于阿里云百炼 Qwen + Wan 2.7 + Qwen3-TTS

[![CI](https://github.com/leochen0109/wanjing-agent-local/actions/workflows/ci.yml/badge.svg)](https://github.com/leochen0109/wanjing-agent-local/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)

[中文](README.md) · [English](README_EN.md) · [架构](docs/ARCHITECTURE.md) · [API](docs/API.md) · [扩展](docs/CUSTOMIZATION.md)

</div>

> 非官方开源项目，与阿里云 / 万镜一刻无关联。需要使用你自己的阿里云百炼 API Key。

![首页](docs/images/home.png)

## ✨ 特性

- **对话即创作**：在左侧和「制片人 Agent」聊天，它调度编剧、主体设计师、导演、提示词工程师、摄影、配音师、剪辑师、质检一起干活，右侧实时出现剧本 / 主体 / 故事板 / 成片。
- **主体锚点，全片不崩脸**：自动提取角色、场景、道具，生成角色三视图、场景空镜、道具特写；之后每个镜头都带着这些设定图作为参考图生成。可上传真人照、商品图并锁定。
- **专业故事板**：景别、角度、运镜、时长、台词、旁白、出镜主体、转场、提示词全部可编辑，单镜重绘，历史版本一键切换。
- **声画同步**：每个角色绑定音色，台词先用 Qwen3-TTS 配音，再作为驱动音频让 Wan 2.7 图生视频对口型。
- **自动剪辑**：拼接、混音、定时字幕（另导出 SRT）、背景音乐、淡入淡出，导出 MP4。
- **改哪里只重做哪里**：「把第 3 镜改成特写」「白璃换成红衣服」「台词更有张力」，Agent 只返工受影响的部分。
- **9 个技能**：`/短剧创作` `/电影创作` `/资讯播报` `/商品种草` `/APP推广` `/暖心故事` `/创意美学` `/商品展示` `/音乐MV`，以及 20+ 画风预设。
- **省钱模式**：「动态分镜」用首帧做推拉摇移，免费预览节奏；满意的镜头再单独生成 AI 视频。没有 Key 时自动进入模拟模式。
- **资产库**：好用的角色 / 场景存起来，跨项目复用同一形象。
- **轻量**：纯 Python + 原生 JS，无需 Node / 数据库，ffmpeg 自带，Windows 双击启动。

## 📸 截图

| 故事板 | 主体锚点 |
|---|---|
| ![故事板](docs/images/storyboard.png) | ![主体](docs/images/anchors.png) |
| **剧本** | **成片** |
| ![剧本](docs/images/script.png) | ![成片](docs/images/film.png) |

> 截图为 `--demo` 演示模式（占位画面）。配置 DashScope Key 后由 Wan 2.7 生成真实画面与视频。

## 🚀 快速开始

### Windows

1. 安装 [Python 3.10+](https://www.python.org/downloads/)（或 Anaconda）。
2. 下载本仓库（`Code → Download ZIP` 或 `git clone`），双击 **`start.bat`**。
   首次运行会自动创建虚拟环境、安装依赖，并打开 http://127.0.0.1:8765
3. 左侧 **设置** → 填写 **DashScope API Key**（[百炼控制台](https://bailian.console.aliyun.com/) → API-KEY）→ **测试连接**。
4. 回到首页输入创意，例如：`/短剧创作 霸总误把女主当成小偷，结果发现她是失散多年的妹妹`，发送。

> 不想花钱先体验？双击 **`demo.bat`**：固定剧本 + 模拟画面，不需要任何 Key。

### macOS / Linux

```bash
git clone https://github.com/leochen0109/wanjing-agent-local.git
cd wanjing-agent-local
./start.sh          # 正式模式
./demo.sh           # 演示模式
```

### 手动安装

```bash
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python run.py [--port 8765] [--demo] [--no-browser]
```

也可以把 Key 写进 `.env`（参考 `.env.example`）。

## 🎬 工作流程

```
你：雨夜狐仙借伞，60 秒，国风
 └─ 制片人 Agent：说明计划，开始调度
     ├─ 编剧         → 分场剧本（对白 / 旁白 / 第一人称）
     ├─ 主体设计师   → 角色·场景·道具锚点 + 角色音色
     ├─ 美术         → 设定图（三视图 / 空镜 / 道具特写）
     ├─ 导演         → 分镜：景别 / 角度 / 运镜 / 时长 / 台词
     ├─ 提示词工程师 → 每镜首帧提示词 + 运动提示词
     ├─ 摄影         → 首帧（多参考图保持一致）→ 镜头视频
     ├─ 配音师       → 按角色音色配音，驱动口型
     ├─ 质检(可选)   → 视觉模型比对锚点，不合格自动重画
     └─ 剪辑师       → 混音 + 字幕 + 配乐 → MP4 / SRT
```

## 🧩 对照万镜一刻 Agent 模式

| 万镜一刻 | 本项目 |
|---|---|
| 首页「你想创作什么，告诉 Agent」，创作 / 视频 / 图片 / 音乐 | ✅ 同样的入口；视频、图片模式直接出单条素材；音乐模式上传配乐 |
| `/` 技能与模板卡片 | ✅ 9 个技能，可在 `skills.py` 自定义 |
| 编剧、导演、提示词工程师等多 Agent 协同 | ✅ 制片人 + 8 个专家 Agent，function calling 调度 |
| 剧本解析：对白解说 / 第一人称解说 | ✅ 对白演绎 / 旁白解说 / 第一人称解说 |
| 主体创作（角色 / 场景 / 道具）一致性 | ✅ 设定图作为多参考图；上传锁定；资产库复用 |
| 故事板、运镜指令 | ✅ 可视化逐镜编辑与重生成 |
| 生视频、声画同步 | ✅ Wan 2.7 I2V + TTS 驱动口型；也支持 R2V / HappyHorse |
| 在线剪辑、字幕、配乐 | ✅ 自动剪辑（暂无时间线手动剪辑） |
| 无限画布、3D 影棚、团队协同 | ❌ 不在本项目范围 |

## ⚙️ 配置

所有设置都能在 Web「设置」页修改，保存在本地 `data/settings.json`。

| 项 | 默认 | 说明 |
|---|---|---|
| DashScope API Key | 空 | 不填 = 模拟模式 |
| 地域 | 中国内地（北京） | 国际站 Key 选新加坡 |
| LLM | `qwen3.7-plus` → `qwen3.6-plus` → `qwen-plus` | 可换任何支持 function calling 的 OpenAI 兼容接口（DeepSeek、OpenAI、LM Studio…） |
| 图像模型 | `wan2.7-image-pro` | 最多 9 张参考图 |
| 视频模型 | `wan2.7-i2v` / `wan2.7-r2v` | 也可填 `happyhorse-1.0-i2v` |
| 配音 | `qwen3-tts-flash` | 22 个音色可选 |
| 镜头视频方式 | 首帧图生视频 | 参考图生视频 / 动态分镜（免费） |
| 台词音频 | TTS 驱动口型 | 后期叠加 / 模型原生 |
| 质检 Agent | 关 | 开启后更稳但更贵更慢 |

> 💰 视频生成是主要成本。推荐先用「动态分镜」确认分镜与节奏，再对满意的镜头点「生成视频」。默认 720P。

## 📁 项目结构

```
run.py                       启动入口
start.bat / demo.bat         Windows 一键启动 / 演示
start.sh / demo.sh           macOS / Linux
app/
  main.py                    FastAPI 接口
  settings.py  store.py      设置与项目存储（纯 JSON）
  llm.py                     OpenAI 兼容 LLM 客户端（模型回退、JSON 修复、视觉）
  pipeline.py                生产流水线：设定图 / 首帧 / 配音 / 视频 / 合成
  media.py                   ffmpeg：动态分镜、字幕、混音、拼接
  demo_llm.py                离线演示大脑
  agents/orchestrator.py     制片人 Agent + 19 个工具
  agents/crew.py             专家 Agent 提示词
  agents/skills.py           技能与画风
  providers/dashscope.py     百炼：Wan 图像/视频、HappyHorse、Qwen3-TTS、临时上传
web/                         前端（原生 JS，无构建）
tests/                       离线测试（pytest）
docs/                        架构、API、扩展文档
data/                        运行后生成：设置、项目、资产库（已 gitignore）
```

## 🧰 V2 工具（规格第 3 版）

| 命令 / 位置 | 用途 |
| :--- | :--- |
| 设置页「首页封面」或 `python -m app.tools.covers generate` / `select` | 为九个技能生成封面候选、人工挑选，选定后写入 `web/assets/covers/`（WebP + `manifest.json`） |
| 项目页「QA 审核」 | 处理 `Needs Review` 镜头：人工通过（可选候选）、人工判失败（可附修复要求并重新生成）、标记剧本问题 |
| 项目页「V1/V2 对比」 | 对有来源项目的 V2 项目逐镜盲选，结果写入 `reports/V2/ab_review.json` |
| `python -m app.tools.calibrate [--apply]` | 用人工结论统计各类模型检查的精确率与召回率；达到门槛的检查才可单独判失败 |
| 设置页「模型对比」或 `python -m app.tools.model_compare run --project <id>` | Wan 3.0 与 Wan 2.7 盲选对比，按选择设置镜头类型路由 |
| `python -m app.tools.scan_secrets` | 扫描日志、报告、项目数据中是否出现 API Key |
| 设置页「服务状态」 | 查看运行时长、正在进行的运行、今日花费；有运行时拒绝直接停止 |

后台运行（制作、质检、修复）会写入 `data/projects/<id>/runs/`，服务重启后显示为“已中断”，可在故事板顶部点「继续」，只处理未完成的部分；已提交给模型的任务会在重启后继续取回结果，不会重复付费。

## 🧪 开发与测试

```bash
pip install -r requirements-dev.txt
pytest -q              # 全部离线：演示大脑 + 模拟画面 + 伪造的 DashScope 请求
```

CI 在 Windows 与 Ubuntu、Python 3.10 / 3.12 上运行。详见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## ❓ 常见问题

- **双击 start.bat 闪退 / 找不到 Python**：从「Anaconda Prompt」或命令行进入本目录运行 `start.bat`，或安装 Python 时勾选 *Add to PATH*。
- **报「模型不可用」**：不同地域开放的模型不同，到设置里换成你账号可用的模型名。
- **某个镜头显示「动态分镜」**：视频模型失败时会自动用首帧代替，保证成片可合成；把鼠标移到标签上能看到原因，点「重新生成视频」重试。
- **数据在哪**：`data/projects/<项目id>/`，`project.json` 可直接查看和备份。

## 🧪 配套：Agent 评测与持续改进平台

[`LLM Data Data Processing Solutions/`](LLM%20Data%20Data%20Processing%20Solutions/) 是给本 Agent 配套的评测平台（Agent Eval Studio）：把真实需求变成带版本的评测任务和 Rubric，跑 Mock V1/V2/V3 与真实万镜 Agent，自动评分 + 人工复核，在冻结的数据集上做版本对比、失败分析和回归检测。启动：进入该目录双击 `start.bat`，打开 http://127.0.0.1:8790。规格见其中的 `spec.md`。

V2 规划（生成质量 QA、场景一致性、音频、首页封面）见 [`docs/V2_Spec.md`](docs/V2_Spec.md)，尚未实现。

## 🙏 致谢

- [alibaba/lumenx](https://github.com/alibaba/lumenx)（MIT）：百炼 API 调用格式、画风预设。
- [HKUDS/ViMax](https://github.com/HKUDS/ViMax)（MIT）：多 Agent 分工与参考图一致性思路。
- 阿里云百炼：Qwen、Wan、Qwen3-TTS 模型。

详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 📄 License

[MIT](LICENSE) © 2026 Leo Chen
