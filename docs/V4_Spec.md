# Video Agent V4 Spec (Draft)

| Field | Value |
| :--- | :--- |
| Version | V4 Spec (Revision 1) |
| Date | 2026-12-06 |
| Baseline | Branch `v3`, including the V3 remake fixes. Evidence: `reports/V3/V3_Execution_Report.md` |
| Language | English |
| Status | Draft, awaiting Leo's approval. Targets and caps marked "proposed" are not agreed yet |

## 0. Why V4

Leo's direction (2026-12-06): how good a random video generation turns out is the video model's business. This project is responsible for the quality of the workflow: user input, script, storyboard, prompt generation and tool invocation.

V3 judged the workflow mostly by looking at finished clips. Several weak clips in the V3 remake of The Last Lamp trace back to what the workflow asked for:

| Shot | What went in | Source |
| :--- | :--- | :--- |
| S02 | A man collapsing on stairs, a flashlight rolling and then going out, in 4 seconds | Storyboard text |
| S06 | Action is lighting a lamp, but the first frame already shows it lit | Frame viewed |
| S07 | Placing a lamp, pushing a handle, a lens turning and a beam firing in 5 seconds, with an orbiting camera | Storyboard and prompt text |
| S10 | Prompt asked for speaking without audio, and made-up captions were burned in (fixed in V3) | Frames viewed |
| S11 | A raincoat hung on a rail while the character still wears one | Automatic QA, frames viewed |
| S12 | Calm sea shot given a stormy sea reference | Automatic QA only, not checked by eye |

Gaps found by reading the code (not yet reproduced by tests unless stated):

1. LLM outputs are barely validated. The storyboard clamps duration to 2 to 15 seconds, but nothing checks dialogue length, one speaker per shot, shot size, angle or movement values, anchor names, or total duration.
2. The director sees only anchor names and types, not what each reference looks like. A scene anchor fixes lighting and time of day, so one anchor cannot serve both storm and calm.
3. Shots have no start state or end state. State changes are detected by a keyword list.
4. End frames are generated only during retries and repairs, never when the storyboard is planned. Repairs also refuse an end frame for any dialogue shot, even a wide shot whose audio is not sent to the video model.
5. `edit_shot`: changing the action replaces `image_prompt` with a template and leaves `video_prompt` describing the old action.
6. `edit_shot`: changing dialogue drops the audio but does not mark a voiced video stale, so assembling right away can keep the old line.
7. A shot the prompt engineer skips silently falls back to the raw action text.
8. Orchestrator: unparsable tool arguments become empty arguments, unknown arguments are dropped, and the 18 step limit ends a turn without saying so.
9. No record is kept of what each text stage received and returned, so a bad shot cannot be traced to the stage that caused it.

## 1. Scope

### Goal

Given a user request, the agent produces a script, anchors, storyboard, prompts and tool calls that are correct, consistent with each other and traceable, before any video is generated.

### Non-Goals

- Judging or improving the video model's output quality (motion, physics, anatomy, lip-sync realism, "gacha" luck).
- Blind A/B preference between video clips, human lip-sync pass rate, and video QA precision targets. These V3 gates are retired.
- Agent Eval Studio (`LLM Data Data Processing Solutions/`). It has its own spec and commits. The existing export bridge is left as it is.
- A frontend rewrite.

## 2. Stage Quality Contract

| Stage | Input | Output | Must hold |
| :--- | :--- | :--- | :--- |
| Intake | Request, uploads, skill, settings | Intent, constraints | Aspect, duration, narrative mode and uploads are carried forward. A question is asked only when the request is too thin to start |
| Script | Intake | Scenes and lines | Valid schema. Duration within 15% of target (proposed). Stable names. Follows the skill guide |
| Anchors | Script | Characters, scenes, props, state variants | Every named subject has an anchor. A visibly different state or outfit has its own variant |
| Storyboard | Script, anchors with descriptions | Shots with start and end state | One main action per shot. Dialogue fits the duration. One speaker. Known anchor names. Allowed enum values |
| Prompts | Shot, anchors, style, neighbour shots | Image, end image and video prompts | First frame shows the start state. Video prompt describes only the change. No contradiction with references |
| Tool calls | Plan and project state | Model, mode, references, audio, parameters | Parameters are accepted by the chosen model. Nothing is silently dropped |
| Assembly | Clips, voices, subtitles | Film | Each line in the film is the current script line |

## 3. Requirements

| ID | Priority | Requirement |
| :--- | :--- | :--- |
| W1 Stage traces | P0 | Save each text stage's model, prompt version, input, raw output, validation result and any repair under the project folder. No API keys in traces |
| W2 Validators | P0 | Deterministic validators for script, anchors, storyboard and prompts. On failure, send the errors back to the same agent once. If it still fails, show the problem to the user instead of continuing |
| W3 Shot feasibility | P0 | The storyboard splits shots that pack too many actions or state changes into the duration. Proposed rule: at most one state change and two sequential actions per shot |
| W4 Shot state | P0 | Each shot carries `start_state` and `end_state`. A state change produces an end frame at planning time where the model supports it, including wide dialogue shots that use overlay voice. Replaces the keyword list |
| W5 Reference selection | P0 | Director and prompt engineer receive anchor descriptions. Shots pick the variant matching their state. A check flags a reference that contradicts the shot |
| W6 Edit consistency | P0 | Any edit marks every downstream item stale: prompts, first frame, end frame, voice, video, film. `edit_shot` and the UI edit regenerate prompts through the prompt engineer |
| W7 Tool invocation | P0 | Bad or unknown arguments return an error to the agent. Step limit and truncation are reported. Model, mode and media types are checked against the capability probe before a paid call |
| W8 Spend default | P1 | One video attempt by default (separate from image retries). Automatic checks keep only workflow errors: file missing or broken, wrong voice line, failed lip-sync call, API rejection. Model-based video review becomes optional |
| W9 Skipped output | P1 | A shot missing from the prompt engineer's reply is requested again, never silently filled with the raw action |

## 4. Evaluation

Runs with real LLM calls and mocked image and video generation, so it can be repeated cheaply.

Fixtures:

- 10 requests: one per built-in skill (9) plus The Last Lamp as a regression case.
- 8 edit conversations, for example change a line, change a character's outfit, delete a shot, change aspect ratio.

Checks, in this order:

1. Deterministic rules from section 2.
2. An LLM judge for meaning: does the storyboard cover the script, do prompts match the shot's state and references.
3. Leo's spot review of 30 shots (text only).

| Metric | Proposed target |
| :--- | :--- |
| Shots passing all hard rules after at most one repair | 100% |
| Unknown or contradicting references | 0 |
| Edit conversations with the expected tool calls and stale marks | 8 of 8 |
| Spot review: storyboard and prompts acceptable | 26 of 30 or better |

The same fixtures are run on the V3 code first, to record a baseline before changing anything.

## 5. Milestones

| Milestone | Scope | Proposed cap |
| :--- | :--- | ---: |
| M0 | Stage traces, fixtures, evaluation runner, V3 baseline | ¥20 |
| M1 | Validators with one repair, shot feasibility, skipped output (W1 to W3, W9) | ¥20 |
| M2 | Shot state, end frames, reference variants (W4, W5) | ¥20 |
| M3 | Edit consistency and tool invocation (W6 to W8) | ¥20 |
| M4 | One short live film, only to prove every tool call succeeds. Visual quality is not graded | ¥40 |

## 6. Definition of Done

1. Code and tests committed to branch `v4`, and pushed when Leo asks.
2. Evaluation results, with the V3 baseline, saved in `reports/V4/`.
3. `python -m app.tools.scan_secrets` reports 0 findings.
4. Leo's spot review verdict recorded in `reports/V4/V4_Execution_Report.md`.

## 7. Open Questions for Leo

1. Are the proposed targets and caps right?
2. Should model-based video review be off by default, or removed from the main flow?
3. When a crowded shot like S02 is split into two, may the agent do it on its own even though the shot count changes, or should it ask first?
