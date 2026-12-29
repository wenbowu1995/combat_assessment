# AGENTS.md — 给 AI 代理的仓库指引

本仓库是 **Combat Assessment / WarReport**：Slay the Spire 2 的战前预测、自动记录与战后对照工具。只在 **Windows 10/11 + 游戏 v0.115.0** 上验证。

## 如果用户让你安装、部署或验证

**严格按 [INSTALL.md](INSTALL.md) 执行**，并把其中“给 AI 代理的最小检查清单”当作验收标准。

关键约束：

- SpireMentor 必须克隆到 `tools\spire-mentor\`，并固定到提交
  `5ef4abfb6173f089ced47fa24728682773070fe8`；不要自动升级到上游最新版。
- WarReport 通过反射调用 `SpireMentor.SimStateCopy.BuildState`；SpireMentor 版本不对/未加载会导致读不到状态，不要用改代码来绕过。
- `tools\spire-mentor\sts2-pycli\.venv` 必须存在且能 `import sts2_rs`。
- 工作台前端用普通的 `npm run build`；不要用 `just workbench-local` 或 `workbench_static.py build` 代替（static/WASM 构建会让本项目需要的 Python `/api` 不可用）。
- 依赖 `scripts\sts2-war-report\requirements.txt`（PyMySQL、cryptography）装在 `.venv` 里；`uv sync` 后可能需要重装。
- 不要下载、复制或提交游戏本体、DLL、美术、音频、PCK、游戏文本、SpireMentor 代码/权重。
- `tools/`、`build/`、`tmp/`、`.venv/`、`web/dist/`、`localization_zhs*/` 和数据库密码都不要提交到 Git。
- 如果前置条件不满足（不是 Windows、没有游戏、没有 .NET/Rust/MySQL 等），先报告缺什么，不要假装安装成功。

完成后运行 INSTALL.md 的自检命令，并报告：Python 导入、`web\dist\index.html`、`/api/war/health`、`/api/simlab/catalog?game_version=v0.115.0` 的结果。

## 开发代码时

- 本项目是较大的 Windows 工具仓库；修改代码前先读 README，不要为了“装环境”改业务逻辑。
- 本仓库的原创代码使用 MIT License（见 `LICENSE`）；不要移除版权与许可声明。游戏本体、DLL、美术、音频、PCK、游戏文本不在本项目许可范围内。
