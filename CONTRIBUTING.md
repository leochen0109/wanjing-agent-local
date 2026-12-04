# Contributing / 参与贡献

欢迎 Issue 和 PR！

## 开发环境

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
python run.py --demo        # 不需要任何 Key 的演示模式
pytest -q                   # 测试全部离线运行（演示大脑 + 模拟画面）
python -m pyflakes app run.py tests
```

## 约定

- 后端：纯 Python 3.10+，FastAPI；新增生成能力放在 `app/providers/`，生产步骤放在 `app/pipeline.py`。
- 前端：`web/` 下的原生 JS / CSS，不引入构建工具。
- 给 Agent 增加能力 = 在 `app/agents/orchestrator.py` 的 `TOOLS` 里加 schema，在 `Runner` 里加同名方法，并在 `LABELS` 里登记显示名。
- 不要提交 `data/`、`.env` 或任何 API Key。
- 提交前请确保 `pytest` 通过。
