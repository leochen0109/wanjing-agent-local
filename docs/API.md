# HTTP API

服务默认运行在 `http://127.0.0.1:8765`，前端只用到下面这些接口，你也可以用脚本直接调用。

## 元信息与设置

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/meta` | 技能、风格预设、音色、当前设置 |
| GET / POST | `/api/settings` | 读取 / 修改全局设置（Key 返回时打码） |
| POST | `/api/test_connection` | 测试大模型与 DashScope 连通性 |

## 项目

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/projects` | 项目列表 |
| POST | `/api/projects` | 新建：`{brief, skill, aspect, target_duration, style_id}` |
| GET | `/api/projects/{id}?rev=N` | 读取项目；`rev` 未变化且空闲时返回 `{unchanged:true}` |
| DELETE | `/api/projects/{id}` | 删除项目及素材 |
| POST | `/api/projects/{id}/chat` | 和 Agent 对话：`{text, mode: create|image|video|music, skill, attachments:[path]}` |
| POST | `/api/projects/{id}/cancel` | 停止当前任务 |
| POST | `/api/projects/{id}/upload` | 上传图片 / 文本 / 音频（multipart `file`） |
| PATCH | `/api/projects/{id}/settings` | 画幅、时长、叙事方式、风格、标题 |
| PATCH | `/api/projects/{id}/script` | 整体替换剧本 JSON |

## 主体（锚点）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/projects/{id}/anchors` | 新建 `{type, name, visual_prompt}` |
| PATCH | `/api/projects/{id}/anchors/{aid}` | 修改名称 / 外观 / 音色 / 锁定 / 切换历史图 |
| DELETE | `/api/projects/{id}/anchors/{aid}` | 删除 |
| POST | `/api/projects/{id}/anchors/{aid}/image` | 上传参考图并锁定 |
| POST | `/api/projects/{id}/anchors/{aid}/library` | 存入资产库 |
| GET | `/api/library` | 资产库列表 |
| POST | `/api/projects/{id}/library_import` | `{lib_id}` 从资产库导入 |

## 分镜

| 方法 | 路径 | 说明 |
|---|---|---|
| PATCH | `/api/projects/{id}/shots/{sid}` | 修改字段，或 `{keyframe}` / `{video}` 切换历史版本 |
| POST | `/api/projects/{id}/shots` | `{after: "S03", ...}` 插入镜头 |
| DELETE | `/api/projects/{id}/shots/{sid}` | 删除镜头（自动重新编号） |
| POST | `/api/projects/{id}/shots/reorder` | `{order: ["S02","S01",...]}` |

## 直接操作（不经过大模型）

`POST /api/projects/{id}/action`，body：

```json
{"action": "render_keyframes", "ids": ["S01", "S03"], "force": true}
```

`action` 可选：`design_anchors`、`render_anchors`、`plan_storyboard`、`render_keyframes`、`synth`、
`render_videos`（可带 `mode: i2v|r2v|animatic`）、`assemble`（可带 `subtitles`）、`run_production`（带 `from_step`）。

## 配乐与文件

| 方法 | 路径 | 说明 |
|---|---|---|
| POST / DELETE | `/api/projects/{id}/bgm` | 上传 / 移除背景音乐 |
| GET | `/files/{id}/{path}` | 项目内的图片、音频、视频 |
| GET | `/lib/{name}` | 资产库图片 |

## 脚本示例

```python
import requests, time
B = "http://127.0.0.1:8765"
pid = requests.post(f"{B}/api/projects", json={"brief": "外婆的旧收音机", "skill": "warm_story"}).json()["id"]
requests.post(f"{B}/api/projects/{pid}/chat", json={"text": "外婆的旧收音机，60 秒，一键成片"})
while requests.get(f"{B}/api/projects/{pid}").json()["running"]:
    time.sleep(5)
print(requests.get(f"{B}/api/projects/{pid}").json()["output"])
```
