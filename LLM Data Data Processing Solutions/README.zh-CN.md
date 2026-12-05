# Agent Eval Studio · LLM 数据处理解决方案

[English](README.md) | 简体中文

一个面向 Agent 的评测与持续改进平台，第一个场景是视频 Agent：把真实需求变成结构化、带版本的评测任务，
让不同版本的 Agent 去执行，按加权评分标准（Rubric）给每个结果打分，把不确定的结果交给人工审核，
并在冻结的基准数据集上对比版本，从而回答三个问题：改动是否真的有效、哪里变差了、下一步该修什么。

规格说明：[`spec.md`](spec.md)（v1.1）。下文所列功能均已实现并有测试覆盖。

```
需求 → 任务 → 能力分类 → 子任务 → 评分标准 → Agent 执行 → 轨迹 + 产物
     → AI 标注 → 人工审核 → 数据集版本 → 基准测试 → 失败分析 → 改进 → 回归测试
```

## 功能一览

| 页面 | 作用 |
|---|---|
| 总览 | 关键指标（任务数、执行数、成功率、质量分、待审数量、数据集版本、最新基准、真实执行数）、版本趋势、失败与类别分布、最近执行。每个指标和图表都可以点击下钻。 |
| 实时评测台 | 输入一条需求，实时观看 8 个真实阶段：解析、分类、拆解、评分标准、执行（模拟 V1/V2/V3 与真实万镜 Agent）、产物、AI 评估、最终报告；一键把任务加入数据集。 |
| 需求 | 录入真实或专家需求，预览解析结果，生成任务、模板变体（SYNTHETIC）与边界样例（EDGE）。 |
| 任务浏览 | 搜索与筛选任务；任务详情含来源、解析槽位、子任务、评分标准、全部执行记录，并可按版本直接运行。 |
| 能力分类 | 基于 tax-v1 的覆盖度旭日图、覆盖空缺、可编辑的关键词与能力、新增子类。 |
| 评分标准 | 编辑评分项、权重、硬性 / 软性类型与验证方式。保存即生成新版本，旧结果仍指向打分时使用的版本。 |
| 执行记录 | 全部运行与筛选；三栏轨迹查看器（时间线、步骤 / 工具调用详情、视频与产物），以及每位评委对每个评分项的依据。 |
| 视频审核 | 按 review-policy-v1 分流的待审队列；播放视频、重新打分、确认 / 修改 / 拒绝。人工结论成为最终结果，标记为 VERIFIED。 |
| 数据集 | 带版本的数据集，开发 / 验证 / 隐藏划分防泄漏，质量检查，发布（不可修改）与冻结（需要审批人），并可发起基准测试。 |
| 基准对比 | V1 / V2 / V3（以及 REAL）对比：分组指标、版本趋势、类别 × 版本热力图、质量与成本、逐任务差异并高亮回归。 |
| 失败分析 | 失败分类分布、按任务类型与难度的失败率、类别 × 版本热力图、失败在版本间的变化、最差案例并可跳转轨迹。 |
| 改进追踪 | 由基准失败自动生成的改进提议（模板或 Qwen），采纳 / 实现 / 在下一版本上验证，并列出改进与回归的类别。 |

界面支持英文和简体中文：点击侧边栏底部的 `EN / 中文` 按钮切换（会记住选择；首次访问跟随浏览器语言）。
用户写的或模型生成的文字（需求原文、视觉评委的依据、LLM 生成的提议）按原文显示；后端固定模板产生的文字
（如评分项描述、规则评委的依据）会按所选语言显示。

所有数据都带来源标记：REAL（真实用户需求或真实 Agent 执行）、EXPERT（团队编写）、SYNTHETIC（合成变体）、
EDGE（边界样例）、MOCK（确定性模拟器生成，视频画面本身带有“MOCK · Vx”水印）、VERIFIED（经人工审核）。
模拟结果永远不会被当作真实结果展示。

## 快速开始

Windows：双击 `start.bat`。macOS / Linux：运行 `./start.sh`。然后打开 http://127.0.0.1:8790 。

首次启动会创建 `.venv`、安装 Python 依赖、在缺少 `web/` 且装有 npm 时构建界面，并导入示例数据和三组预置基准
（约 3 分钟，全程离线）。之后启动只需几秒。

环境要求：Python 3.11+。只有需要重新构建界面时才需要 Node.js 20+（`web/` 是由 FastAPI 直接提供的静态导出，运行时不需要
Node）。ffmpeg 通过 `imageio-ffmpeg` 自带。

手动运行：

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt     # Windows 用 .venv\Scripts\pip
cd frontend && npm install && npm run build && cd ..                  # 输出到 ../web
LDPS_FAST=1 .venv/bin/python -m backend.seed                          # 加 --reset 可从头重建
.venv/bin/python -m uvicorn backend.main:app --port 8790
```

前端热更新开发：后端跑在 8790，然后执行
`cd frontend && NEXT_PUBLIC_API=http://127.0.0.1:8790 npm run dev`，打开 http://localhost:3000 。

## 3 分钟演示

详见 [`docs/demo_script.zh-CN.md`](docs/demo_script.zh-CN.md)。简要流程：实时评测台 → “海滩示例” → 开始评测。

输入：“Generate a 10-second cinematic video of a person running on a beach at sunset, with a 16:9 aspect ratio.”

| 步骤 | 结果（由 `tests/integration/test_playground_flow.py` 复现） |
|---|---|
| 解析 | 主体 person，场景 beach · sunset，动作 running，风格 cinematic，10 秒，16:9 |
| 分类 | 视频生成 / 文生视频，难度中等 |
| 评分标准 | 7 项：3 个硬性项（时长、画幅、可播放）、4 个软性项（主体、场景、动作、风格），权重合计 100 |
| V1 | 生成 6 秒片段 → 硬性项“时长”不通过 → 任务失败，类别为约束违反 |
| V2 | 硬性项全部通过，质量 ≥ 0.70 → 成功 |
| 基准 | 在冻结的“视频 Agent 核心集”v1 上：V1 成功率 12%，V2 73%，V3 85%（离线导入、未含真实执行）；V3 修好了字幕类任务，但部分 9:16 任务出现回归（回归率 > 0），可在基准对比与改进追踪中看到 |

## 真实 Agent 与模型评委

- 真实视频 Agent：启动同级目录的 [万镜 Agent](https://github.com/leochen0109/wanjing-agent-local)（`../start.bat`，端口 8765）。
  侧边栏会显示其状态；在实时评测台勾选“REAL”，或在任务详情页点击运行。真实运行会调用付费的百炼 API，耗时以分钟计；
  结果标记为 REAL，并保存完整对话、工具调用、分镜图、片段、音频与成片。
- 导入已有万镜项目：`POST /api/executions/import-wanjing`（不带参数时导入同级目录下最新完成的项目）。`backend.seed` 会自动导入已完成的项目。
- Qwen 解析与 Qwen3-VL 评委：设置 `DASHSCOPE_API_KEY`（或复用万镜 Agent 已保存的密钥）。没有密钥或设置 `LDPS_OFFLINE=1` 时，
  全部使用规则解析器、规则评委，以及针对模拟输出的启发式评委。没有视觉评委时，真实执行的视觉类评分项记为 N/A，
  并因证据不足进入人工审核。

## 评分规则（scoring-v1）

- 每个评分项得分为 0–1 或 N/A。硬性项由规则直接检查实际文件：时长误差在 max(0.5 秒, 5%) 以内（需求写“约”时为 15%）、
  画幅误差 2% 以内、首帧可解码、短边不低于要求的分辨率、存在字幕轨或 SRT、存在音轨。软性项由视觉评委（真实执行）
  或启发式评委（模拟执行，读取模拟清单，已标注）打分。
- 加权得分 = Σ 权重 × 得分（不计 N/A 项）。成功 = 执行成功 ∧ 全部硬性项通过 ∧ 加权得分 ≥ 0.70。若超过 30% 的权重为 N/A，
  结论为“待审”。
- 人工审核分流（review-policy-v1）：置信度低（< 0.7）、评委冲突（差值 ≥ 0.5）、即将进入隐藏测试集、无法归类的失败、
  证据不足，以及确定性的 10% 抽检。
- 数据划分（split-v1）：同一需求族与近似重复（字符 3-gram Jaccard ≥ 0.6）归为一组，按哈希分到开发 60% / 验证 20% / 隐藏 20%，
  近似重复不会跨划分。隐藏任务除基准测试外在各处均被遮蔽，实时评测台也不会复用它们。

每条标注都记录评分标准版本、评委组合与计分版本；每次基准运行都记录数据集版本、评分标准、评委与计分版本，并复用缓存的执行，
因此重跑会得到完全相同的数字。

## 目录结构

```
spec.md                  规格说明（v1.1）
README.md / README.zh-CN.md
start.bat / start.sh     一键启动
backend/
  main.py                FastAPI 应用，提供 web/ 与 /api
  api/routes.py          REST API（spec §5.10），OpenAPI 文档在 /docs
  core/                  配置、数据库（SQLAlchemy 2）、ID、版本号、媒体（ffmpeg）
  models.py              全部实体（spec §5.3–5.4）
  services/              需求、分类、拆解、评分标准、执行、标注、数据集、基准、分析、评测台、LLM
  adapters/              mock_agent（V1/V2/V3）、wanjing（通过 HTTP 调用真实 Agent）
  evaluation/            评委（规则 / 启发式 / 视觉）、计分（纯函数）
  seed.py                示例数据与预置基准
frontend/                Next.js 16 + React 19 + TypeScript + Tailwind 4 + ECharts（静态导出到 web/）
  src/lib/i18n.tsx       中英文切换；src/lib/zh.ts 为中文词条
web/                     预构建的界面
tests/                   单元 / 集成 / 端到端（Playwright）
docs/                    架构、数据模型、流程、演示脚本
data/                    SQLite 数据库与产物（运行时生成，不入库）
```

## 测试

```bash
pip install -r requirements-dev.txt && python -m playwright install chromium
python -m pytest            # 39 个测试：单元、API 集成，以及覆盖每个页面和语言切换的浏览器测试
```

测试使用临时数据目录，全程离线。未构建 `web/` 或未安装浏览器时会跳过端到端测试。

## 配置

见 [`.env.example`](.env.example)。使用 PostgreSQL：设置 `DATABASE_URL=postgresql+psycopg://…` 并 `pip install "psycopg[binary]"`，
或在构建界面后运行 `docker compose up --build`。

## 已知限制

- 模拟输出的启发式评委读取的是模拟器自己的清单，用于演示流程，并不是真正的视觉评委。真实视频的视觉类评分需要
  Qwen3-VL 评委（百炼密钥）或人工审核。
- 剪辑 / 导出 / 理解类任务在模拟器中都以渲染片段代替，只有真实 Agent 才会产生真实的剪辑结果。
- PostgreSQL 路径已接通（SQLAlchemy + docker-compose），但自动化测试只在 SQLite 上运行。
- 界面翻译覆盖固定文字与后端模板；任务标题等由解析器生成的英文描述按原文显示。
