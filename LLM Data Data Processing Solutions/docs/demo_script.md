# Demo script (3 minutes)

[English](demo_script.md) | [简体中文](demo_script.zh-CN.md)

Before the demo: `start.bat` (seeded data and three benchmarks exist). Optional: start 万镜 Agent for a REAL run,
set a DashScope key for the Qwen parser and VLM judge. Everything below also works fully offline.

| Time | Do | Say / point at |
|---|---|---|
| 0:00 | Overview | "33 tasks from 19 requirements, every execution labelled MOCK or REAL. Success went from 12 % (V1) to 85 % (V3), but V3 introduced regressions." Click the trend point for V3. |
| 0:20 | Live Playground → "Beach demo" → Run evaluation (V1 + V2 ticked) | Stage 1: the parsed goal and constraints (10 s, 16:9, person, beach, sunset, running, cinematic). |
| 0:35 | Stages 2–4 | Text-to-Video, medium; 8 checkable subtasks become 7 rubric criteria: 3 HARD (duration, aspect, playable) and 4 SOFT, weights sum to 100. |
| 1:00 | Stages 5–6 | Both agents run; the trajectory streams; two real MP4 files appear, watermarked MOCK. |
| 1:30 | Stage 7 | V1: duration 6.00 s vs 10 s → hard constraint fails → Constraint Violation. V2: all hard pass, quality ≥ 0.70 → PASS. Every score has evidence. |
| 1:50 | Final report → "Trace" on V1 | Three-pane trace viewer: timeline, `generate_video` tool call args (duration_s 6.0), the output file. |
| 2:10 | Benchmarks | Same published dataset version, rubric, judges, scoring for V1/V2/V3. Category heatmap; per-task diff tab "Regressions": V3 turned some 9:16 tasks into 1:1. |
| 2:35 | Improvements | Proposals generated from V1 and V2 failures, verified on the next version: success up, regressed tasks listed. |
| 2:50 | Video Review (optional) | Queue routed by low confidence / spot check; override a score → VERIFIED becomes the final verdict. |

Edge cases to show if asked: Playground "Edge: 0.5 s" (no agent can deliver: Constraint Violation everywhere),
"Under-specified" (missing duration and aspect: scored only on what was asked).
