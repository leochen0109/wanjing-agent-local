# LLM Data Processing Solution · Spec v1.1

## Agent Evaluation & Continuous Improvement Platform

> 项目规划与实施方案 · Version 1.1（spec）\
> 核心场景：Video Agent\
> 项目目标：将真实用户需求转化为可执行、可验证、可复现的评测任务，建立从数据采集、质量复核、Benchmark
> 到 Agent 持续改进的完整闭环。

------------------------------------------------------------------------

## v1.1 变更说明（相对 v1.0 项目规划）

v1.0 的方向与模块划分保持不变。v1.1 把它从"规划"补成"可以直接编码和验收的规格"，主要补充：

| 编号 | 补充内容 | 原因 |
|---|---|---|
| C1 | §0 范围与关键技术决策（本机环境、数据库、前端交付方式） | v1.0 推荐 Next.js + PostgreSQL + Docker，但同时要求"本地一键启动"；目标机器没有 PostgreSQL，npm 走代理不稳定，需要明确取舍 |
| C2 | §5.4 数据实体字段与数据来源标签 `origin` | v1.0 只有实体名，无法建表；"模拟/真实/人工确认"的区分需要落到字段上 |
| C3 | §5.5 评分算法（硬约束门槛、加权分、成功判定、N/A 规则、置信度） | v1.0 只有原则，没有可实现、可复现的公式 |
| C4 | §5.6 Mock Agent V1 / V2 / V3 的确定性行为规格 | "可重复的不同结果"需要明确的种子与概率表；增加 V3 用于演示"改进 + 回归" |
| C5 | §5.7 真实 Video Agent Adapter：接入本机已跑通的「万镜 Agent 本地版」 | v1.0 只预留接口；现在已有可用的真实 Agent 和真实成片《最后的灯》 |
| C6 | §5.8 人工复核路由规则 | v1.0 只列了机制，没有触发条件和阈值 |
| C7 | §5.9 数据集划分与防泄漏算法 | v1.0 要求"相似样本不跨集"，需要具体算法 |
| C8 | §5.10 API 契约 | 前后端真实连接的前提 |
| C9 | §8 Demo 的预期结果数值、§9 验收项与自动化测试的映射 | 让 Demo 与验收可以被测试证明，而不是口头描述 |
| C10 | §11 目录结构按实际工程更新 | 与交付代码一致 |

------------------------------------------------------------------------

## 0. 范围与关键技术决策（v1.1 新增）

### 0.1 目标环境

- 开发与演示机器：Windows 11，Python 3.11（已安装），Node.js / npm / Git / Docker 已安装，无 PostgreSQL。
- 已有资产：同目录上级的「万镜 Agent 本地版」（`../`，FastAPI，`http://127.0.0.1:8765`），以及它真实生成的项目《最后的灯》（12 镜、54.2 s、1080p）。
- 外部模型：阿里云百炼（北京地域）Key 已验证可用（Qwen、Qwen-VL、Wan 2.7）。必须有离线降级。

### 0.2 关键决策

| 决策 | 选择 | 理由 / 降级 |
|---|---|---|
| D1 前端 | Next.js 16 + React 19 + TypeScript + Tailwind 4 + ECharts，`output: "export"` 静态导出 | 保持 v1.0 推荐栈；构建产物 `web/` 随仓库提供并由后端直接托管，运行时不需要 npm |
| D2 后端 | Python 3.11 + FastAPI + SQLAlchemy 2 | 与 v1.0 一致 |
| D3 数据库 | 默认 SQLite（`data/ldps.db`）；`DATABASE_URL` 可切换 PostgreSQL；提供 `docker-compose.yml` | 满足一键启动；模型只用可移植类型，PostgreSQL 为生产形态 |
| D4 产物存储 | 本地 `data/artifacts/`，数据库只存元数据（路径、大小、时长、哈希） | 与 v1.0 一致，后续可换 OSS |
| D5 工作流 | 纯 Python 模块化流水线 + 后台线程；每个阶段写入 `PipelineRun.stages` | 足够支撑 MVP，不引入 LangGraph |
| D6 Judge | 规则 Judge（ffmpeg 读元数据/解码）+ VLM Judge（qwen3-vl-plus 抽帧）+ LLM Judge（Qwen，用于需求解析与改进建议）；无 Key 时用 Heuristic Judge（读取 Mock 产物清单，明确标注） | 外部 API 不可用时核心链路仍可完整演示 |
| D7 Mock 产物 | 由 ffmpeg 现场合成的合法示例视频（画面内带 `MOCK · Vx` 水印），时长、画幅按 Mock 行为表生成 | 产物真实可播放、可被规则 Judge 校验，且不会被误认为真实生成 |
| D8 实时更新 | 前端轮询（700 ms）`PipelineRun` | 简单可靠，无需 WebSocket |

### 0.3 本期交付范围

- 完整交付：Phase 0、Phase 1、Phase 2、Phase 3。
- Phase 4 交付核心：Failure Analysis、Improvement Tracker（AI 建议 + 人工确认）、基于固定 Benchmark 的回归对比（V2 → V3）。
- 不在本期：多用户与鉴权（API 层预留）、对象存储、LangGraph、跨机器分布式执行。

### 0.4 数据来源标签（全局约束）

所有核心实体都带 `origin` 字段，界面上必须以徽标显示：

| origin | 含义 | 界面徽标 |
|---|---|---|
| `real` | 真实用户需求，或真实 Agent 的真实执行与产物 | 绿色 REAL |
| `expert` | 产品 / 领域专家手工编写 | 蓝色 EXPERT |
| `synthetic` | AI 合成的任务变体 | 紫色 SYNTHETIC |
| `edge_case` | AI 或专家构造的边界 / 异常案例 | 橙色 EDGE |
| `mock` | Mock Agent 的模拟执行与产物 | 灰色 MOCK |
| `human_verified` | 经人工复核确认的标签与评分 | 青色 VERIFIED |

------------------------------------------------------------------------

## 1. 项目概述

### 1.1 项目定位

LLM Data Processing Solution 不应只是一个 AI
出题或自动打分工具，而应建设为一套 **Agent Evaluation & Continuous
Improvement Platform（智能体评测与持续改进平台）**。

平台围绕真实用户需求，建立标准化的数据处理和评测流程：

**真实需求 → 任务生成 → Taxonomy 分类 → 任务拆解 → Rubric 验收标准 →
Agent 执行 → 过程数据采集 → AI 自动标注 → 人工复核 → 测评集 → Benchmark
→ 失败分析 → 产品改进 → 回归测试**

平台第一阶段以 Video Agent
为落地场景，但底层架构应尽量通用，未来能够扩展到其他类型的 Agent。

### 1.2 核心价值

1.  **需求真实：**
    以真实用户目标和实际使用场景为起点，避免只按照开发团队的主观想象设计测试题。
2.  **任务标准化：**
    将自然语言需求转化为有分类、有边界、有输入输出定义的结构化任务。
3.  **结果可验收：** 依据最终交付产物是否满足要求进行评估，而不是仅判断
    Agent 是否执行了某个流程。
4.  **过程可追溯：** 保存 Agent
    输入、输出、工具调用、执行轨迹、错误和产物。
5.  **标签可信：** 通过 AI
    自动标注、规则校验和人工复核建立可靠的数据资产。
6.  **评测可复现：** 固定数据集、Rubric、Agent
    版本和评测配置，支持公平比较。
7.  **改进有依据：** 从失败类型和 Benchmark
    变化中定位产品问题，指导后续迭代。

### 1.3 核心设计原则

-   真实需求优先，AI 合成任务用于补充覆盖，而不是替代真实需求。
-   每个任务都应有明确的预期产物和验收标准。
-   硬性约束与主观质量分开评估。
-   原始执行数据不可被后续人工修订覆盖。
-   AI 评分结果应保留证据、置信度和评审版本。
-   开发集、验证集和隐藏测试集严格隔离。
-   Benchmark 结果必须可追溯、可复现。
-   Demo 使用的模拟数据必须明确标注，不得伪装成真实 Agent 结果。

------------------------------------------------------------------------

## 2. 总体业务流程

### 2.1 端到端流程

  --------------------------------------------------------------------------------------
  阶段                    核心工作                               主要输出
  ----------------------- -------------------------------------- -----------------------
  1\. 需求输入            收集真实用户需求，补充场景和约束       Raw Requirements

  2\. 任务生成            AI 生成候选任务、变体和边界案例        Candidate Tasks

  3\. Taxonomy 分类       将任务映射到能力分类体系               Classified Tasks

  4\. 任务拆解            拆解为可独立检查的子任务               Structured Tasks

  5\. Rubric 定义         定义成功条件、权重、判定方式和证据     Evaluation Rubrics

  6\. Agent 执行          调用真实或 Mock Video Agent            Execution Records

  7\. 过程采集            记录输入、输出、工具调用、日志和视频   Trajectories &
                                                                 Artifacts

  8\. 自动标注            AI 分类、评分、识别失败原因            AI Annotations

  9\. 质量复核            规则校验、人工抽检和争议复核           Verified Labels

  10\. 测评集构建         整理成功、失败、边界和困难案例         Versioned Dataset

  11\. Benchmark          固定任务和标准，对比不同 Agent 版本    Benchmark Reports

  12\. 产品改进           分析失败原因，制定改进方案             Improvement Records

  13\. 回归测试           使用固定测试集重新评测                 Regression Reports
  --------------------------------------------------------------------------------------

### 2.2 关键闭环

**Benchmark → Failure Analysis → Improvement → Re-evaluation →
Regression Testing → Dataset Update**

每次产品迭代都应回答三个问题：

-   哪些能力提升了？
-   哪些能力退化了？
-   哪些问题仍然没有解决？

------------------------------------------------------------------------

## 3. 功能模块规划

### Module 1：Requirement & Task Generation

**目标：** 将真实用户需求转化为结构化、可执行的候选任务。

#### 输入来源

-   Real：真实用户需求、历史使用记录、客户反馈。
-   Synthetic：AI 根据真实需求扩展出的任务变体。
-   Edge Case：AI 专门构造的异常、极端和边界场景。
-   Expert-curated：产品或领域专家手动创建的任务。

#### 核心功能

-   自然语言需求录入。
-   用户意图、目标产物和约束提取。
-   需求完整性检查。
-   缺失信息和歧义提示。
-   AI 生成候选任务。
-   任务去重和相似度检查。
-   任务来源与生成过程记录。
-   人工编辑、确认和发布。

#### 输出字段

-   Requirement ID
-   Original Requirement
-   User Intent
-   Scenario
-   Expected Deliverable
-   Constraints
-   Task Source
-   Generation Method
-   Provenance
-   Status

**重要规则：** 真实需求与 AI
合成需求必须保留不同来源标签，后续分析时可以分别统计，避免合成数据掩盖真实用户需求分布。

### Module 2：Taxonomy & Task Decomposition

**目标：** 建立可扩展的 Agent
能力分类体系，并将复杂需求拆解为可评测任务。

#### Video Agent 初始 Taxonomy 建议

  一级分类              二级任务                     核心能力
  --------------------- ---------------------------- ------------------------
  Video Generation      Text-to-Video                Prompt 理解、视频生成
  Video Generation      Image-to-Video               图像理解、运动生成
  Video Generation      Reference-based Generation   参考内容理解与一致性
  Video Editing         Video Trimming               时间轴与片段操作
  Video Editing         Scene Editing                场景修改与内容保持
  Video Editing         Subtitle & Audio             字幕、音频和同步
  Video Understanding   Scene Recognition            场景和对象识别
  Video Understanding   Temporal Understanding       时序和动作理解
  Video Delivery        Export & Format              格式、分辨率和文件交付
  Video Delivery        Storage & Sharing            文件保存、链接和交付

以上是 MVP
的初始分类，不应视为最终固定结构。应根据真实任务和产品能力逐步调整。

#### 每个任务应包含

-   Task ID
-   Parent Category
-   Subcategory
-   Scenario
-   Required Capabilities
-   Difficulty
-   Input Requirements
-   Expected Deliverables
-   Constraints
-   Dependencies
-   Source
-   Taxonomy Version

#### 任务拆解要求

复杂任务应拆分为能够独立检查的子任务。例如：

用户需求：生成一段 10 秒、16:9、一个人在日落海边奔跑的电影感视频。

可拆解为：

1.  正确理解主体：一个人。
2.  正确理解场景：日落海边。
3.  正确理解动作：奔跑。
4.  正确理解风格：电影感。
5.  正确生成时长：10 秒。
6.  正确输出比例：16:9。
7.  文件正常生成并可播放。

注意：子任务拆解用于分析和检查，但最终仍需评估整体交付物是否满足用户目标。

### Module 3：Rubric Definition

**目标：** 为每个任务定义清晰、可执行、可复核的验收标准。

#### Rubric 结构

  字段                  说明
  --------------------- --------------------------------
  Criterion ID          验收项 ID
  Dimension             评估维度
  Description           验收项说明
  Expected Result       预期结果
  Verification Method   判定方式
  Weight                权重
  Threshold             通过阈值
  Evidence Required     所需证据
  Criterion Type        Hard Constraint / Soft Quality
  Rubric Version        标准版本

#### 示例：视频生成任务

任务：生成一段 10 秒、16:9、包含一个人在海边奔跑的视频。

  验收项             判断方式           权重 类型
  ------------------ ---------------- ------ ------
  视频时长为 10 秒   程序读取元数据      15% Hard
  视频比例为 16:9    程序读取分辨率      10% Hard
  包含人物           VLM 视觉识别        15% Soft
  场景为海边         VLM 语义判断        20% Soft
  人物存在奔跑动作   视频时序分析        20% Soft
  视频文件正常播放   程序验证            20% Hard

#### 评分原则

-   Hard
    Constraints：例如文件损坏、格式错误、关键时长或尺寸不符合要求，可设置为直接失败或触发严重扣分。
-   Soft Quality：例如画面美观度、动作自然度、语义匹配度，采用分级评分。
-   每项评分应提供证据或解释。
-   不适用的验收项应明确标记为 N/A，不应随意计为通过。
-   权重和通过阈值应经过验证，不能只由生成 Rubric 的同一个模型自行决定。

### Module 4：Agent Execution & Trajectory Collection

**目标：** 接入 Video Agent，完整记录执行过程和最终产物。

#### Agent Adapter

建立统一的 Agent Adapter 接口，屏蔽不同 Agent API 的差异。

初期提供：

-   Mock Video Agent V1
-   Mock Video Agent V2
-   Real Video Agent Adapter（接口预留）

Mock Agent 应具有可配置、可重复的性能差异，例如：

-   V1：任务理解较好，但视频质量和约束遵循能力较弱。
-   V2：整体完成率更高，但部分复杂场景仍会失败。

Mock 结果应可复现，并明确标注为模拟数据。

#### 采集内容

-   Task Input
-   Agent Input
-   Agent Version
-   Model / Prompt / Configuration
-   Tool Calls
-   Intermediate Events
-   Execution Timeline
-   Error Logs
-   Execution Status
-   Final Output
-   Video Artifacts
-   Latency
-   Estimated Cost
-   Retry Count

#### 执行状态

-   Pending
-   Running
-   Succeeded
-   Failed
-   Timeout
-   Cancelled
-   Needs Review

原始轨迹应只追加、不覆盖。修正后的标注和评分应作为独立记录保存。

### Module 5：AI Annotation & Human Review

**目标：** 根据 Taxonomy 和 Rubric
自动标注，再通过质量控制形成可信标签。

#### 自动标注流程

1.  识别任务类别。
2.  标注任务难度和能力维度。
3.  检查最终产物。
4.  根据 Rubric 逐项评分。
5.  识别完成状态。
6.  归纳失败原因。
7.  输出证据和置信度。
8.  交由规则校验和人工复核。

#### 质量控制机制

-   AI 自动标注。
-   程序化规则验证。
-   低置信度样本进入人工队列。
-   AI 与规则结果冲突时进入人工队列。
-   高风险和关键 Benchmark 样本进行人工确认。
-   对一定比例的普通样本进行人工抽检。
-   保存修改前后结果和审阅记录。

#### Failure Taxonomy

  失败类别               示例
  ---------------------- --------------------------
  Intent Understanding   未理解用户目标
  Planning               任务拆解或执行计划错误
  Tool Usage             工具调用失败
  Execution              执行中断、异常或超时
  Quality                最终视频质量不达标
  Constraint Violation   时长、比例等要求不满足
  Delivery               文件损坏、保存或交付失败

AI
自动评审不等于人工复核。对关键测试集，应建立经过专家确认的参考结果，并定期抽查
AI Judge 的一致性。

### Module 6：Evaluation Dataset Management

**目标：** 将经过确认的任务和执行样本整理为长期可复用的评测数据资产。

#### 样本类型

-   Successful Cases
-   Failed Cases
-   Edge Cases
-   Difficult Tasks
-   Regression Cases
-   Human-verified Reference Cases

#### 数据集划分

  数据集            用途                 是否用于日常调试
  ----------------- -------------------- ------------------
  Development Set   开发和调试           是
  Validation Set    比较方案和选择配置   有限使用
  Hidden Test Set   独立正式评测         否

#### 管理能力

-   数据集创建、编辑和发布。
-   数据集版本管理。
-   样本来源追踪。
-   重复样本检测。
-   任务覆盖率统计。
-   难度和类别分布统计。
-   样本冻结和解冻审批。
-   数据集变更记录。

不要将同一用户需求的近似变体随机拆到开发集和隐藏测试集，避免数据泄漏。

### Module 7：Benchmark & Evaluation Engine

**目标：** 使用统一任务和验收标准，对不同 Agent 版本进行可复现的比较。

#### Benchmark 输入

-   Dataset Version
-   Taxonomy Version
-   Rubric Version
-   Agent Version
-   Evaluation Configuration
-   Judge Version

#### 核心指标

  指标                        说明
  --------------------------- ------------------------
  Task Success Rate           任务整体成功率
  Hard Constraint Pass Rate   硬性约束通过率
  Average Quality Score       平均质量评分
  Category Success Rate       不同任务类别成功率
  Failure Rate                失败率
  Average Latency             平均执行耗时
  Cost per Task               单任务成本
  Retry Rate                  重试比例
  Regression Rate             相对上一版本的退化比例

#### Benchmark 功能

-   选择固定数据集。
-   运行指定 Agent 版本。
-   逐任务评分。
-   对比多个 Agent 版本。
-   按 Taxonomy、难度和来源筛选。
-   查看具体失败案例。
-   生成 Benchmark Report。
-   保留历史评测结果。

正式比较时，应尽量固定任务、Rubric、Judge
和配置。若评测器发生变化，应单独标记并记录版本。

### Module 8：Continuous Improvement & Regression Testing

**目标：** 将评测结果转化为产品迭代行动。

#### 改进流程

1.  识别表现较差的任务类别。
2.  聚合主要失败原因。
3.  查看代表性失败样本和执行轨迹。
4.  生成改进建议。
5.  产品或研发人员确认改进方案。
6.  调整 Agent、Prompt、工具链或模型。
7.  使用固定 Benchmark 重新测试。
8.  对比改进前后表现。
9.  记录是否解决问题以及是否引入新的回归。

改进建议可以由 AI 生成，但是否实施应由产品或研发人员确认。

------------------------------------------------------------------------

## 4. 产品界面与可视化设计

### 4.1 设计定位

平台应呈现为专业的 AI SaaS 产品，而不是普通的数据管理后台。

设计要求：

-   现代、简洁、专业。
-   清晰的信息层级。
-   统一的字体、间距和组件风格。
-   支持 Light / Dark Theme。
-   侧边栏导航。
-   数据表格、筛选器、详情面板。
-   可交互图表。
-   视频预览和执行轨迹查看。
-   所有关键数据都能从 Dashboard 下钻到具体样本。

### 4.2 页面规划

  页面                         核心内容                        优先级
  ---------------------------- ------------------------------- --------
  Overview Dashboard           KPI、趋势、任务分布、失败分析   P0
  Live Evaluation Playground   输入需求并运行完整评测          P0
  Task Explorer                任务列表、搜索、筛选和详情      P0
  Taxonomy Explorer            层级分类和任务覆盖率            P0
  Rubric Editor                验收标准查看和编辑              P0
  Execution Viewer             执行时间线、工具调用和日志      P0
  Video Review                 视频预览、评分和人工复核        P1
  Dataset Manager              数据集、版本和样本管理          P1
  Benchmark Dashboard          Agent 版本对比                  P1
  Failure Analysis             失败类别、热力图和案例分析      P1
  Improvement Tracker          改进记录和回归情况              P2

### 4.3 Overview Dashboard

建议展示：

-   Total Tasks
-   Total Executions
-   Task Success Rate
-   Average Quality Score
-   Pending Human Reviews
-   Active Dataset Versions
-   Latest Benchmark
-   Agent Version Trend
-   Task Category Distribution
-   Failure Category Distribution
-   Recent Execution Records

每个 KPI 应支持点击下钻，进入对应任务或记录列表。

### 4.4 Live Evaluation Playground

这是平台最重要的演示入口。

用户可以输入自然语言需求，然后看到：

1.  Requirement Parsing
2.  Taxonomy Classification
3.  Task Decomposition
4.  Rubric Generation
5.  Agent Execution
6.  Artifact Generation
7.  AI Evaluation
8.  Final Report

要求：

-   实时展示执行状态。
-   支持 Mock Agent 和真实 Agent。
-   展示生成的视频或模拟产物。
-   展示逐项 Rubric 评分。
-   展示失败原因和证据。
-   支持将确认后的任务加入 Dataset。

### 4.5 Execution Trace Viewer

建议采用三栏布局：

-   左栏：执行步骤和时间线。
-   中栏：输入、工具调用、日志和中间输出。
-   右栏：视频及最终产物。

点击某一步时，应展示该步骤的详细信息，并支持跳转到对应输出文件。

### 4.6 Benchmark Comparison

支持 V1、V2、V3 横向对比：

-   Overall Success Rate
-   Average Quality Score
-   Category-level Performance
-   Average Latency
-   Cost per Task
-   Regression Detection

推荐使用：

-   柱状图：版本指标对比。
-   折线图：历史版本趋势。
-   热力图：任务类别 × Agent 版本。
-   散点图：质量与成本关系。
-   明细表：具体任务的评分差异。

### 4.7 Failure Analysis

支持：

-   失败原因分布。
-   不同任务类型失败率。
-   不同难度失败率。
-   代表性失败案例。
-   Agent 版本间失败变化。
-   从失败统计下钻到执行轨迹和视频产物。

------------------------------------------------------------------------

## 5. 技术架构建议

### 5.1 技术栈（v1.1 已确定，见 §0.2）

| 层级 | 技术 | 用途 |
|---|---|---|
| Frontend | Next.js 16 + React 19 + TypeScript（静态导出） | Web 应用，构建产物由后端托管 |
| UI | Tailwind CSS 4 + 自建 shadcn 风格组件 | 统一界面，Light / Dark 主题 |
| Charts | Apache ECharts | 柱状图、折线图、热力图、散点图、饼图 |
| Backend | Python 3.11 + FastAPI | API 与业务服务 |
| Workflow | 模块化 Python 流水线 + 后台线程 | 需求 → 任务 → Rubric → 执行 → 评测 |
| Database | SQLite（默认）/ PostgreSQL（`DATABASE_URL`） | 结构化业务数据 |
| Artifact Storage | 本地 `data/artifacts/` | 视频和文件 |
| Evaluation | 规则 Judge（ffmpeg）+ VLM Judge（qwen3-vl-plus）+ LLM（Qwen）+ Heuristic Judge（离线） | 自动评测 |
| Testing | Pytest + Playwright | 后端和前端测试 |

可选研究项目：

-   Langfuse：参考 Trace、Dataset、Score 和 LLM Observability。
-   Arize Phoenix：参考 Agent Trace 和 Evaluation 工作流。
-   3DCodeFactory：参考 Taxonomy、Task Synthesis、Rubric、Trajectory
    和验证机制。

这些项目是架构和交互设计参考，不要求直接复制或强制集成。

### 5.2 架构分层

1.  Presentation Layer：Dashboard、表格、图表、视频查看器。
2.  API Layer：FastAPI 路由、鉴权和数据接口。
3.  Workflow Layer：任务生成、分类、执行、标注、评测和复测。
4.  Agent Adapter Layer：Mock Agent 和真实 Video Agent。
5.  Evaluation Layer：规则引擎、LLM Judge、VLM Judge。
6.  Data Layer：PostgreSQL 和文件存储。

### 5.3 核心数据实体

建议至少建立以下实体：

-   Requirement
-   Task
-   TaxonomyNode
-   Subtask
-   Rubric
-   RubricCriterion
-   Agent
-   AgentVersion
-   Execution
-   ExecutionEvent
-   ToolCall
-   Artifact
-   Annotation
-   HumanReview
-   Dataset
-   DatasetVersion
-   DatasetSample
-   BenchmarkRun
-   EvaluationResult
-   ImprovementRecord

实体应使用稳定 ID、创建时间、更新时间和版本信息。

原始执行记录、AI
标注、人工修订和最终评分应分开存储，避免数据被覆盖后无法追溯。

------------------------------------------------------------------------

### 5.4 数据实体字段（v1.1 新增）

通用字段：所有实体都有 `id`（带前缀的稳定 ID，如 `req_`、`task_`、`exe_`）、`created_at`、`updated_at`；可版本化的实体有 `version`。复杂结构用 JSON 列，保证 SQLite / PostgreSQL 可移植。

| 实体 | 关键字段 |
|---|---|
| Requirement | text, language, source(`real/expert/synthetic/edge_case`), origin, intent, scenario, parsed(JSON：subject/setting/action/style/duration_s/aspect_ratio/resolution/audio/subtitles), missing_info[], ambiguities[], parser(`llm/rule`), parser_version, provenance(JSON), status(`draft/confirmed/published`) |
| Task | requirement_id, title, taxonomy_node_id, taxonomy_version, scenario, required_capabilities[], difficulty(`easy/medium/hard`), input_requirements, expected_deliverables(JSON), constraints(JSON), dependencies[], source, origin, generation_method(`manual/llm/template_variant/edge_case`), fingerprint(规范化文本哈希), group_key(防泄漏分组), status |
| TaxonomyNode | parent_id, name, level, capabilities[], keywords[], taxonomy_version |
| Subtask | task_id, order, description, aspect(`subject/setting/action/style/duration/aspect_ratio/resolution/playable/audio/subtitles`), check_type(`rule/vlm/llm`), criterion_id |
| Rubric | task_id, version, status(`draft/approved`), generator(`template-v1/llm`), approved_by, total_weight |
| RubricCriterion | rubric_id, code(C1…), dimension, description, expected, verification(`rule:duration` 等), weight, threshold, evidence_required, type(`hard/soft`) |
| Agent / AgentVersion | name, kind(`mock/real`), version, profile(JSON：Mock 行为表或真实接口配置), description |
| Execution | task_id, agent_version_id, mode(`mock/real`), origin, status(`pending/running/succeeded/failed/timeout/cancelled/needs_review`), input(JSON), config(JSON), config_hash, started_at, ended_at, latency_s, est_cost_usd, retry_count, error(JSON), output(JSON), cache_key |
| ExecutionEvent | execution_id, seq, ts, stage, kind(`step/log/error/output`), message, data(JSON)；只追加 |
| ToolCall | execution_id, seq, name, args(JSON), result(JSON), status, latency_s |
| Artifact | execution_id, kind(`video/image/audio/subtitle/json`), path, bytes, sha256, duration_s, width, height, has_audio, origin |
| Annotation | execution_id, rubric_id, judge(`rule/vlm/llm/heuristic`), judge_version, results(JSON：逐项 score/passed/evidence/confidence/na), weighted_score, hard_pass, success, failure_category, failure_reason, confidence；只追加，不覆盖 |
| HumanReview | execution_id, annotation_id, reviewer, decision(`confirm/override/reject_sample`), overrides(JSON：逐项改分与理由), final_success, final_score, notes |
| ReviewItem | execution_id, reasons[], priority, status(`open/done`)（复核队列） |
| Dataset / DatasetVersion / DatasetSample | Dataset：name, purpose；Version：dataset_id, version, status(`draft/published/frozen`), split_policy, rubric_version, changelog, sample_count, frozen_at；Sample：version_id, task_id, split(`dev/val/hidden`), sample_type(`success/failure/edge/difficult/regression/reference`), reference_execution_id |
| BenchmarkRun | dataset_version_id, agent_version_id, rubric_version, judge_version, config(JSON), status, metrics(JSON), per_task(JSON), baseline_run_id, started_at, ended_at |
| EvaluationResult | benchmark_run_id, task_id, execution_id, success, weighted_score, hard_pass, failure_category, latency_s, cost_usd |
| ImprovementRecord | title, problem, evidence(JSON：execution/benchmark id), proposal, proposed_by(`ai/human`), status(`proposed/accepted/implemented/verified/rejected`), before_agent_version, after_agent_version, before_run_id, after_run_id, outcome(JSON：提升/退化项), decided_by |
| PipelineRun | Playground 一次完整运行：text, agent_versions[], stages(JSON：每阶段 status/started/ended/output), requirement_id, task_id, rubric_id, execution_ids[], report(JSON) |

原始执行（Execution / Event / ToolCall / Artifact）与 AI 标注（Annotation）、人工复核（HumanReview）分表存储；"最终结论"在读取时按 HumanReview > 最新 Annotation 的优先级计算，从不回写原始记录。

### 5.5 评分算法（v1.1 新增，scoring-v1）

1. 每个验收项得到 `score ∈ [0,1]` 或 `N/A`，并附 `evidence`、`confidence ∈ [0,1]`、`judge`、`judge_version`。
2. 硬约束（Hard）：`passed = (score == 1)`，由规则 Judge 判定，容差：
   - 时长：`|实际 − 目标| ≤ max(0.5 s, 5%)`；需求中明确为约数（"约 / 大约 / 左右 / about / around"）时放宽为 `max(0.5 s, 15%)`；剪辑类需求出现多个时长时，以"保留 / keep"后的时长为目标，没有该表述时取较短者；导出类需求出现多个分辨率时取最后一个（目标分辨率）；
   - 画幅：`|实际宽高比 − 目标| / 目标 ≤ 2%`；
   - 可播放：能解码且至少 1 帧，文件完整；
   - 分辨率（若要求）：短边 ≥ 目标；音频 / 字幕（若要求）：存在对应轨道或文件。
3. 软质量（Soft）：分级评分（0 / 0.25 / 0.5 / 0.75 / 1），`passed = score ≥ threshold`（默认 0.6）。
4. 加权质量分：`weighted_score = Σ wᵢ·sᵢ / Σ wᵢ`，只对非 N/A 项求和。
5. 成功判定：`success = 执行状态为 succeeded ∧ 所有硬约束通过 ∧ weighted_score ≥ 0.70`。
6. N/A 规则：N/A 不计为通过；若 N/A 项权重合计 > 30%，结论为 `needs_review`。
7. 置信度：`annotation.confidence = min(各项 confidence)`。
8. 权重来源：由 `rubric-template-v1` 按维度给出默认权重（时长 15、画幅 10、可播放 20、主体 15、场景 15、动作 15、风格 10；分辨率 / 音频 / 字幕各 5，按需加入），再归一化到 100。权重与阈值不由打分的同一个模型决定；修改 Rubric 会生成新版本。

### 5.6 Mock Agent 确定性规格（v1.1 新增）

- 随机源：`rng = Random(sha256(agent_version + "|" + task.fingerprint + "|" + config_hash))`。同一任务、同一版本、同一配置，结果与产物逐字节一致。
- 产物：ffmpeg 合成的可播放 MP4（画面含 `MOCK · <版本> · <任务标题>` 水印、移动图形、可选音轨与字幕），以及一份 `manifest.json` 记录 Mock 实际"做到了什么"（主体 / 场景 / 动作 / 风格是否正确、是否有字幕）。Heuristic Judge 只读取这份清单，并标注 `judge=heuristic`。
- 行为表（概率在规范化任务上按 rng 抽样）：

| 行为 | V1 `mock-video-agent@1.0` | V2 `mock-video-agent@2.0` | V3 `mock-video-agent@2.1`（改进版） |
|---|---|---|---|
| 工具调用失败（执行失败） | 10% | 4% | 4% |
| 时长遵循 | 总是输出 6 s | 正确 | 正确 |
| 画幅遵循 | 总是 16:9 | 正确 | 正确；但 9:16 任务有 35% 被错误裁成 1:1（引入的回归） |
| 主体 / 场景正确 | 90% / 85% | 95% / 95% | 95% / 95% |
| 动作正确 | easy 85%、medium 70%、hard 50% | easy 95%、medium 85%、hard 65% | 同 V2 |
| 风格正确 | 60% | 85% | 85% |
| 字幕 / 音频类任务 | 字幕缺失 70% | 字幕缺失 50% | 字幕缺失 5%（修复） |
| 判定含糊（Judge 置信度 0.55） | 15% | 10% | 10% |
| 模拟延迟 / 成本 | 20–40 s / $0.12 | 30–60 s / $0.18 | 30–60 s / $0.18 |

模拟延迟只记录在数据里，不真实等待（Playground 中按 10 倍速播放阶段动画）。

### 5.7 真实 Video Agent Adapter（v1.1 新增）

- 统一接口：`AgentAdapter.run(task, config) -> ExecutionResult`（事件流、工具调用、产物、状态、耗时、成本）。
- `real:wanjing-video-agent@0.2`：调用本机「万镜 Agent 本地版」HTTP API：`POST /api/projects` → `POST /api/projects/{id}/chat`（需求原文 + 画幅 / 时长）→ 轮询 `GET /api/projects/{id}` → 把对话中的工具卡片转为 ToolCall / ExecutionEvent，把成片、分镜首帧登记为 Artifact。
- 健康检查：`GET {VIDEO_AGENT_URL}/api/meta`，不可达时在界面上禁用并说明原因，不影响 Mock 链路。
- 导入已有真实执行：`POST /api/executions/import-wanjing` 读取一个 万镜 项目目录（如《最后的灯》），生成 `origin=real` 的 Requirement、Task、Execution、Artifact。
- 成本估算：按真实调用次数 × 价格表（可配置，默认值仅供估算，需在报告中注明"估算"）。

### 5.8 人工复核路由（v1.1 新增，review-policy-v1）

满足任一条件即进入复核队列（ReviewItem），原因可叠加：

1. 任一验收项 `confidence < 0.7`（`low_confidence`）。
2. 同一验收项两个 Judge 分差 ≥ 0.5（`judge_conflict`，如规则判可播放而 VLM 判画面损坏）。
3. 样本属于 hidden 集，在冻结前必须复核（`hidden_set_gate`）。
4. 执行失败但无法归入失败分类（`unknown_failure`）。
5. N/A 权重 > 30%（`insufficient_evidence`）。
6. 抽检：`int(sha256(execution_id), 16) % 10 == 0`（`spot_check`，确定性 10%）。

人工复核产生 HumanReview（可逐项改分并写理由），最终结论 `origin=human_verified`；原 Annotation 保留，界面可查看前后差异。

### 5.9 数据集划分与防泄漏（v1.1 新增，split-v1）

1. 分组：同一 Requirement 派生的所有任务共享 `group_key`；不同 Requirement 的需求文本若字符 3-gram Jaccard ≥ 0.6，合并为同一组（并查集）。
2. 分配：`bucket = int(sha256(group_key), 16) % 100`；`<60 → dev`，`<80 → val`，其余 `hidden`。整组只进一个集合。
3. hidden 集样本不出现在 Playground 与日常调试列表中，只能通过 Benchmark 访问；界面显示为锁定。
4. 已发布（published）的版本不可修改，修改即产生新版本并写 changelog；冻结（frozen）需记录审批人；解冻同样需要记录。
5. 发布时自动检查：重复样本（fingerprint 相同）、跨集合泄漏（同组出现在两个集合）、类别与难度分布。

### 5.10 API 契约（v1.1 新增，前缀 `/api`）

| 资源 | 端点 |
|---|---|
| 概览 | `GET /overview`（KPI、趋势、分布、最近执行） |
| Playground | `POST /playground/runs`，`GET /playground/runs/{id}`，`POST /playground/runs/{id}/add-to-dataset` |
| 需求 | `GET/POST /requirements`，`POST /requirements/parse`，`POST /requirements/{id}/generate-tasks` |
| 任务 | `GET /tasks`（筛选：category, difficulty, source, origin, q），`GET/PATCH /tasks/{id}` |
| Taxonomy | `GET /taxonomy`（含任务覆盖数），`POST /taxonomy/nodes`，`PATCH /taxonomy/nodes/{id}` |
| Rubric | `GET /rubrics/{id}`，`POST /tasks/{id}/rubric`（生成），`PUT /rubrics/{id}`（保存为新版本），`POST /rubrics/{id}/approve` |
| Agent | `GET /agents`（含真实 Agent 健康状态） |
| 执行 | `POST /tasks/{id}/execute`，`GET /executions`，`GET /executions/{id}`（含事件、工具调用、产物、标注、复核），`POST /executions/import-wanjing` |
| 评审 | `POST /executions/{id}/evaluate`，`GET /reviews`，`POST /reviews/{execution_id}` |
| 数据集 | `GET/POST /datasets`，`POST /datasets/{id}/versions`，`POST /dataset-versions/{id}/publish`，`POST /dataset-versions/{id}/freeze`，`GET /dataset-versions/{id}` |
| Benchmark | `POST /benchmarks`，`GET /benchmarks`，`GET /benchmarks/{id}`，`GET /benchmarks/compare?ids=` |
| 失败分析 | `GET /failures`（按类别 / 任务类型 / 难度 / 版本聚合） |
| 改进 | `GET/POST /improvements`，`PATCH /improvements/{id}`，`POST /improvements/suggest` |
| 文件 | `GET /artifacts/{id}/file` |

------------------------------------------------------------------------

## 6. 3DCodeFactory 的借鉴方式

参考项目：

https://github.com/3DCodeFactory/3DCodeFactory

建议借鉴：

  参考设计                       平台中的应用
  ------------------------------ ---------------------
  Hierarchical Taxonomy          视频 Agent 任务分类
  Task Synthesis                 AI 任务生成
  Rubric Generation              验收标准生成
  Multi-turn Rollout             执行轨迹记录
  Execution-based Verification   视频和文件验证
  Multi-dimensional Scoring      多维质量评估
  Trajectory Filtering           高质量样本筛选
  Modular Workflow               模块化处理链路

不应直接复制其 3D
领域分类、专用验证逻辑或数据结构。应提取通用工程模式，围绕 Video Agent
重新设计。

------------------------------------------------------------------------

## 7. MVP 开发路线图

### Phase 0：项目骨架与设计系统

**目标：** 建立可以运行的前后端工程和统一 UI。

交付：

-   项目目录结构。
-   前端导航和页面框架。
-   后端 API 框架。
-   PostgreSQL 数据模型。
-   示例数据。
-   统一组件和主题。
-   README 和本地启动脚本。

验收标准：

-   本地能够成功启动前后端。
-   Dashboard 可以展示示例数据。
-   页面导航和基础交互正常。

### Phase 1：核心演示链路

**目标：** 跑通从需求输入到评测报告的端到端流程。

交付：

-   Requirement 输入。
-   AI 或 Mock Task Generation。
-   Taxonomy 分类。
-   Task Decomposition。
-   Rubric Generation。
-   Mock Agent V1 / V2。
-   Execution Records。
-   自动评分。
-   Demo Report。

验收标准：

-   输入一个需求后可以完整运行流程。
-   V1 和 V2 能够呈现可重复、可解释的不同结果。
-   所有模拟结果明确标注。
-   能查看任务、执行记录和评分详情。

### Phase 2：数据采集与质量控制

**目标：** 建立可靠的数据沉淀能力。

交付：

-   Agent Adapter 接口。
-   Execution Trajectory。
-   Artifact Storage。
-   AI Annotation。
-   Rule-based Verification。
-   Human Review。
-   Annotation History。

验收标准：

-   每条执行记录可以追溯到任务和 Agent 版本。
-   视频和其他产物可以查看。
-   AI 标注可被人工修改。
-   原始数据不会被人工修订覆盖。

### Phase 3：Dataset 与 Benchmark

**目标：** 支持多版本 Agent 的标准化比较。

交付：

-   Dataset Manager。
-   Dataset Versioning。
-   Development / Validation / Hidden Test 隔离。
-   Benchmark Runner。
-   Agent Comparison。
-   历史评测报告。
-   任务类别和失败类型统计。

验收标准：

-   可以使用固定数据集比较两个 Agent 版本。
-   报告记录数据集、Rubric、Agent 和 Judge 版本。
-   可以从汇总指标下钻到具体任务。

### Phase 4：持续改进与回归测试

**目标：** 将评测结果转化为产品改进闭环。

交付：

-   Failure Analysis。
-   Improvement Tracker。
-   改进建议。
-   Regression Testing。
-   历史版本趋势。
-   数据集更新和审核机制。

验收标准：

-   能识别主要失败类别。
-   能记录改进前后 Agent 版本。
-   能用固定 Benchmark 复测。
-   能展示性能提升和回归。

------------------------------------------------------------------------

## 8. 最重要的 Demo 设计：The 3-Minute Demo

项目展示应围绕一个连贯、可重复的故事，而不是逐个介绍功能菜单。

### Demo 场景

输入：

"Generate a 10-second cinematic video of a person running on a beach at
sunset, with a 16:9 aspect ratio."

### 演示步骤

  时间         演示内容         观众看到的结果
  ------------ ---------------- --------------------
  0:00--0:20   输入需求         用户目标和约束
  0:20--0:40   自动拆解         Taxonomy 和子任务
  0:40--1:00   生成 Rubric      验收标准和权重
  1:00--1:40   运行 V1 / V2     执行过程和视频产物
  1:40--2:10   AI 自动评分      逐项得分和失败原因
  2:10--2:40   Benchmark 对比   两个版本的指标差异
  2:40--3:00   改进建议         下一轮产品优化方向

### Demo 预期结果（v1.1 新增，可由自动化测试复现）

对上面的输入，系统应稳定得到：

- 解析：主体=人，场景=日落海边，动作=奔跑，风格=电影感，时长=10 s，画幅=16:9。
- 分类：`Video Generation / Text-to-Video`，难度 medium。
- Rubric：7 项（3 项 Hard：时长、画幅、可播放；4 项 Soft：主体、场景、动作、风格），权重合计 100。
- V1：执行成功但时长为 6 s，硬约束"时长"失败，任务失败，失败类别 `Constraint Violation`。
- V2：全部硬约束通过，质量分 ≥ 0.70，任务成功。
- 若配置了真实 Agent（§5.7），可在同一页面追加一次真实执行，结果标记为 REAL。
- 预置 Benchmark：同一固定数据集上 V2 成功率明显高于 V1；V3 修复字幕类任务但在 9:16 任务上出现回归，回归率 > 0，并在 Improvement Tracker 中可见。

### Demo 的关键要求

-   不能只是静态页面或预设截图。
-   应当真正调用后端工作流。
-   Mock Agent 的输出应确定、可重复。
-   至少准备成功、失败和边界案例。
-   视频产物可以使用事先准备的合法示例文件，但必须与演示任务和模拟执行记录正确关联。
-   真实执行与模拟执行必须有清晰标识。
-   即使外部模型 API 不可用，也能完整演示核心链路。

------------------------------------------------------------------------

## 9. 项目验收标准

### 9.1 功能验收

-   [ ] 能录入真实需求。
-   [ ] 能生成 AI 候选任务。
-   [ ] 能管理 Taxonomy。
-   [ ] 能拆解任务。
-   [ ] 能生成和编辑 Rubric。
-   [ ] 能调用 Mock Agent。
-   [ ] 能保存执行轨迹和产物。
-   [ ] 能进行 AI 自动标注。
-   [ ] 能进行人工复核。
-   [ ] 能管理 Evaluation Dataset。
-   [ ] 能运行 Benchmark。
-   [ ] 能比较 Agent 版本。
-   [ ] 能分析失败原因。
-   [ ] 能记录改进和回归结果。

### 9.2 数据质量验收

-   [ ] 每个任务有来源记录。
-   [ ] 每条执行记录关联任务和 Agent 版本。
-   [ ] 每条评分关联 Rubric 和 Judge 版本。
-   [ ] 人工修订保留历史记录。
-   [ ] 测试集和开发集隔离。
-   [ ] Benchmark 可复现。
-   [ ] 模拟数据和真实数据明确区分。

### 9.3 Demo 验收

-   [ ] 能在本地一键启动。
-   [ ] 首页具有完整 Dashboard。
-   [ ] 能现场输入需求。
-   [ ] 能完整跑通演示链路。
-   [ ] 能查看执行过程。
-   [ ] 能查看视频或模拟产物。
-   [ ] 能展示逐项评分。
-   [ ] 能对比两个 Agent 版本。
-   [ ] 能生成最终评测报告。
-   [ ] 不存在只有外观、没有实际功能的关键按钮。

------------------------------------------------------------------------

### 9.4 验收项与自动化测试映射（v1.1 新增）

| 验收项 | 测试 |
|---|---|
| 需求解析、分类、拆解、Rubric 生成 | `tests/unit/test_requirement_pipeline.py` |
| 评分算法、N/A、硬约束门槛 | `tests/unit/test_scoring.py` |
| Mock V1/V2/V3 可复现且结果不同 | `tests/unit/test_mock_agents.py` |
| 复核路由规则 | `tests/unit/test_review_policy.py` |
| 数据集划分无泄漏、版本冻结 | `tests/unit/test_datasets.py` |
| Playground 端到端、执行轨迹、产物可播放 | `tests/integration/test_playground_flow.py` |
| Benchmark 可复现、版本对比、回归检测 | `tests/integration/test_benchmark.py` |
| 人工复核不覆盖原始标注 | `tests/integration/test_reviews.py` |
| 前端页面真实连接后端、关键按钮有效 | `tests/e2e/test_ui.py`（Playwright） |

## 10. 风险与应对措施

  ----------------------------------------------------------------------------------
  风险                    影响                    应对措施
  ----------------------- ----------------------- ----------------------------------
  没有真实 Video Agent    无法进行真实执行        先开发 Mock Adapter，预留真实接口
  API                                             

  LLM Judge 评分不稳定    Benchmark 不可信        规则校验、人工复核、Judge 版本管理

  AI 合成任务偏离真实需求 数据分布失真            保留来源标签，真实需求作为基准

  测试集泄漏              评测结果虚高            隐藏测试集隔离、相似样本检测

  Rubric 过于主观         不同评审结果不一致      明确标准、示例校准和一致性检查

  前端过度复杂            MVP 交付延期            优先打磨核心演示路径

  视频文件存储成本高      存储和带宽压力          文件元数据入库，产物使用对象存储

  只看综合分数            无法定位问题            支持分类指标和样本级下钻

  Mock 结果被误认为真实    评测结论失真            `origin` 字段 + 界面徽标 + 产物水印

  真实 Agent 慢且有费用    演示中断或超支          Mock 链路完整可演示；真实执行异步、可取消、成本估算
  ----------------------------------------------------------------------------------

------------------------------------------------------------------------

## 11. 项目目录结构（v1.1，按实际工程）

``` text
LLM Data Data Processing Solutions/
├── LDPS_Spec_v1.1.md       # 本规格
├── README.md
├── start.bat / start.sh    # 一键启动（创建虚拟环境、安装依赖、初始化示例数据、启动服务）
├── docker-compose.yml      # 可选：PostgreSQL
├── .env.example
├── backend/
│   ├── main.py             # FastAPI 入口，托管 web/
│   ├── core/               # 配置、数据库、ID、版本常量
│   ├── models.py           # SQLAlchemy 实体（§5.4）
│   ├── api/                # 路由（§5.10）
│   ├── services/           # requirement, taxonomy, decomposition, rubric, execution,
│   │                       # annotation, review, dataset, benchmark, improvement, playground
│   ├── adapters/           # mock_agent（V1/V2/V3）, wanjing（真实 Video Agent）
│   ├── evaluation/         # rules, vlm_judge, heuristic_judge, scoring
│   └── seed.py             # 示例数据与预置 Benchmark
├── frontend/               # Next.js 源码（npm run build → ../web）
├── web/                    # 前端构建产物（随仓库提供）
├── data/                   # 运行时：ldps.db、artifacts/
├── tests/                  # unit / integration / e2e
└── docs/                   # architecture.md, data_model.md, workflow.md, demo_script.md
```

------------------------------------------------------------------------

## 12. 给 Coding Agent 的最终实施指令

请基于本方案，在当前项目工作区中实现 LLM Data Processing Solution。

### 开发要求

1.  首先检查现有项目文件和环境，不要覆盖已有有效代码。
2.  先给出简明的架构设计、目录结构和实施计划。
3.  随后开始实际开发，不要停留在方案说明。
4.  优先完成 Phase 0 和 Phase 1，确保核心 Demo 可以运行。
5.  每完成一个模块，执行对应测试并修复问题。
6.  前后端必须真实连接，关键页面不能只使用硬编码数据。
7.  使用 Mock Agent 保证没有真实 Agent API 时仍然可以演示。
8.  为 V1 和 V2 设计可重复的不同执行结果。
9.  对模拟数据、真实数据和人工确认数据进行清晰区分。
10. 提供启动脚本、示例数据、README 和演示说明。
11. 所有需要外部 API 的功能必须有明确的配置说明和降级方案。
12. 不要一次性堆砌大量没有实际作用的页面，优先完成端到端链路。

### 最终交付

-   可运行的前端应用。
-   可运行的后端服务。
-   数据库结构和初始化脚本。
-   完整的 Mock Agent。
-   可交互的 Live Evaluation Playground。
-   Execution Trace Viewer。
-   Rubric 评分和人工复核界面。
-   Benchmark Comparison Dashboard。
-   示例视频和任务数据。
-   自动化测试。
-   完整的 README 和 Demo Script。

**最终目标：交付一个可以现场演示、可以真实运行核心工作流、可以展示 Agent
版本差异，并且能够逐步接入真实 Video Agent 的产品级 MVP。**

------------------------------------------------------------------------

## 13. 最终产品定位总结

**LLM Data Processing Solution**

*From Real User Requirements to Measurable Agent Improvement.*

平台最终需要做到三件事：

1.  **看得见（Observable）：**
    每个任务、执行过程、视频产物、评分和失败原因都可查看。
2.  **比得出（Measurable）：** 不同 Agent 版本可以通过统一 Benchmark
    进行客观比较。
3.  **跑得通（Actionable）：**
    从需求输入到自动评测、人工复核和改进报告，形成真正可运行的闭环。

第一版最重要的成功标准不是功能数量，而是能否稳定、清晰地完成一次完整的 3
分钟端到端 Demo。
