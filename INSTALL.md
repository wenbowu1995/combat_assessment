# 安装与验证

本文件面向第一次接触 Combat Assessment（WarReport）的人，也适合直接交给 AI 代理按步骤执行。

> **先说结论**：这不是一键安装包。本仓库只包含 WarReport 的 MOD 源码、Python 服务、启动脚本和文档；游戏本体、SpireMentor、训练权重和游戏文本都需要你自己准备。下面的步骤在 Windows 上核对过，但**尚未在全新机器上从零完整演练过**；上游依赖首次编译需要联网，可能需要几分钟。

已验证环境：Windows 10/11；Slay the Spire 2 **v0.115.0**（Steam public-beta，标准模式）；SpireMentor 提交 **`5ef4abfb6173f089ced47fa24728682773070fe8`**（2026-12-18）；Python 3.13；PyMySQL 1.2.4；cryptography 48.0.0；.NET 9。

> 上游 SpireMentor 的文字 README 有些地方还写着 v0.111.1 / v0.113.0，但它在该提交的代码已经包含 v0.115.0 支持，并包含 WarReport 依赖的 `SimStateCopy.BuildState`。**以固定提交和本文件为准，不要直接跟随上游 README 去装最新版。**

## 给 AI 代理的最小检查清单

1. 确认当前是 **Windows**；本项目其余平台（Linux/macOS）不能用这里的 `.bat` / `.ps1` 流程，先把情况告诉用户，不要硬改环境。
2. 确认用户有自己购买并安装的 Slay the Spire 2 **v0.115.0**；不要下载或分发游戏本体、DLL、美术、音频、游戏文本。
3. 把 SpireMentor 克隆到本仓库的 `tools\spire-mentor\`，并 checkout 到提交 `5ef4abfb6173f089ced47fa24728682773070fe8`。**不要直接使用上游最新 HEAD**；WarReport 通过反射调用 `SpireMentor.SimStateCopy.BuildState`，SpireMentor 的签名变化会让它读不到状态。
4. 按下面步骤安装上游工具链、Python `.venv`（需要能 `import sts2_rs`）、前端普通构建和本项目 Python 驱动。
5. 前端必须用普通的 `npm run build`；**不要用 `just workbench-local` 或 `workbench_static.py build` 代替**。后者是 static/WASM 构建，本项目启动脚本需要的是能调用 Python 后端 `/api` 的构建。
6. 编译并复制 WarReport MOD，确保游戏已加载 SpireMentor MOD；启动 8077 / 8078 / 8765 三个本地服务。
7. 最后跑“自检命令”，把每项结果报告给用户；任何一项失败，先按“常见故障”排查，不要用修改代码来掩盖环境问题。
8. 永远不要把 `tools/`、`build/`、`tmp/`、`.venv/`、`web/dist/`、`localization_zhs*/`、游戏内容或数据库密码提交到 Git。

## 前置条件

| 项目 | 要求 | 说明 |
|---|---|---|
| 操作系统 | Windows 10/11 | 本项目只在 Windows 上开发/验证；脚本与 MOD 均为 Windows 路径 |
| 游戏 | Slay the Spire 2，Steam，**v0.115.0** | 标准模式；`WarReport.json` 的 `min_game_version` 是 `0.115.0` |
| Git | 任意较新版本 | clone 两个仓库 |
| Rust | 1.99.1（由 `rust-toolchain` 固定） | 首次 `uv sync` 会编译 `sts2_rs` 的 Rust 扩展 |
| uv | 最新版 | 管理 Python 3.13 和 `.venv` |
| Node.js | 20+ | 构建工作台前端 |
| .NET SDK | 9 | 编译 WarReport MOD（上游 MOD 也需要） |
| VS Build Tools 2022 | 含“使用 C++ 的桌面开发”工作负载 | Rust 链接器需要；上游安装脚本不会替你安装 |
| MySQL | 8.0+（可选） | 只有自动记录/统计需要；只做 F3 预测可先跳过 |

上游的 `install-windows-deps.ps1` 会安装其余大部分工具（`just`、`cargo-nextest`、Python 3.13、.NET 9、Node、wasm-bindgen 等），但要求系统里已经有 `rustup` / `cargo`、`uv`、`git` 和 VS Build Tools。

## 目录约定

本仓库的脚本把 SpireMentor 固定放在：

```text
<本仓库>/
  tools/
    spire-mentor/                 # 从上游克隆，整个目录被 .gitignore 忽略
      sts2-pycli/
        .venv/                    # uv sync 生成
        web/dist/                 # npm run build 生成
```

不能放在别的位置；除非你自己同时修改所有启动脚本。

## 步骤 1：克隆本仓库和固定版本的 SpireMentor

在一个新的 PowerShell 窗口里，从你想存放项目的目录开始：

```powershell
git clone https://github.com/wenbowu1995/combat_assessment.git
cd combat_assessment

New-Item -ItemType Directory -Force -Path tools | Out-Null
git clone https://github.com/tfriedel/spire-mentor.git tools/spire-mentor
git -C tools/spire-mentor checkout 5ef4abfb6173f089ced47fa24728682773070fe8

# 必须：应用黯淡匕首多级升级补丁（不应用时，牌组里有 DINGY_DAGGER+2 等会让预测 500）
git -C tools/spire-mentor/sts2-rs apply (Join-Path $PWD 'scripts\sts2-war-report\patches\spire-mentor-dingy-dagger-multilevel.patch')
```

`tools/` 被本仓库的 `.gitignore` 忽略，不会被提交。SpireMentor 是 MIT 项目；这里只引用上游仓库，不再分发它的代码或权重。

这个补丁只改固定提交里 `sts2-wire` 的场景构建器：上游把卡牌升级后缀限制为 `+1`，但游戏里的黯淡匕首（`DINGY_DAGGER`）可以升级任意次（7→11→16→22…），Rust 引擎本身已经支持多级升级。补丁允许场景里的 `+N` 逐级应用，普通卡超出上限仍会报错；它不改变其他游戏逻辑。若跳过补丁，含多级升级卡的牌组在构建预测场景时会抛 `bad upgrade suffix ... expected +1`。

## 步骤 2：安装上游工具链

从仓库根目录执行：

```powershell
cd tools\spire-mentor
.\install-windows-deps.ps1
```

如果 PowerShell 阻止执行脚本：

```powershell
powershell -ExecutionPolicy Bypass -File .\install-windows-deps.ps1
```

安装脚本是幂等的，可以重复运行。完成后**关闭并新开一个终端**，让新的 PATH 环境变量生效。

注意：

- 它可能要你安装 .NET 9、Node.js LTS 和 Python 3.13，并会尝试把 BaseLib 装进游戏的 `mods\`。
- 固定提交的 SpireMentor MOD 要求 **BaseLib >= 3.4.7**（本项目实测使用创意工坊版 **3.4.10**）；上游安装脚本在固定提交时可能只安装 3.4.1。如果游戏提示 BaseLib 版本不满足 SpireMentor 的要求，请用 Steam 创意工坊或 BaseLib 发布页安装 3.4.10（或至少满足 manifest 要求的版本）。最省事的方式是直接订阅 Steam 创意工坊的 SpireMentor，它会一并安装相匹配的 BaseLib。
- 如果只想运行本项目的 MCTS 预测，不需要运行 `just import-game` 导入美术和音效；占位图不影响数值模拟。需要真实美术/音效时再按上游 README 操作。

## 步骤 3：生成 Python 环境（含 `sts2_rs`）

回到仓库根目录（如果还在上一步的 `tools\spire-mentor`，先 `cd ..\..`），然后：

```powershell
cd tools\spire-mentor\sts2-pycli
uv sync --dev

# 必须能打印 OK
.\.venv\Scripts\python.exe -c "import sts2_rs; print('sts2_rs OK')"
cd ..\..\..
```

首次 `uv sync` 会用 Rust 编译 `sts2_rs` 扩展，可能需要几分钟。如果这里失败，先解决 Rust 工具链或 VS Build Tools，不要继续往下装。

如果是在应用补丁**之后**重编，必须让 `sts2_rs` 重新编译并安装到 `.venv`（重新跑 `uv sync --dev` 即可；确认用的是刚编出的 `target\pyext\sts2_rs.dll`）。本机没有 Visual Studio 的 `link.exe` 时，可用已安装的 GNU Rust 目标加工作区的 MinGW `gcc` 构建：

```powershell
cd tools\spire-mentor\sts2-rs
cargo build -p sts2-py --profile pyext --features pyo3/extension-module
# 然后将 target\pyext\sts2_rs.dll 复制为 ..\sts2-pycli\.venv\Lib\site-packages\sts2_rs\sts2_rs.pyd
```

> 注意：SpireMentor 的 AI 代打（F7）也会通过 `mods\SpireMentor\SimAdvisor.cmd` 执行 `uv run`。如果源码改动后 uv 需要重建 `sts2_rs` 而本机缺少 MSVC 链接器，AI 代打会在 `%LOCALAPPDATA%\SpireMentor\advisor_stdout.log` 报 `maturin failed` 后退出。要么用上面的 GNU 方式让 uv 重建成功，要么在确认 `.venv` 已装好修复版 `sts2_rs` 后，把该 cmd 的 `uv run` 改成 `uv run --no-sync`（详见 `scripts\sts2-war-report\patches\README.md`）。

> 上游的 `setup.sh` 是 bash 脚本，包含 C# headless/DLL 等额外准备；本项目只依赖 `sts2_rs` 的 MCTS，`uv sync --dev` 生成的 `.venv` 足够。若你要使用上游的 CLI/parity 功能，再按上游 `sts2-pycli/README.md` 跑它的 setup。

## 步骤 4：安装项目自己的 Python 驱动

从仓库根目录执行：

```powershell
uv pip install --python tools\spire-mentor\sts2-pycli\.venv\Scripts\python.exe -r scripts\sts2-war-report\requirements.txt
```

检查：

```powershell
tools\spire-mentor\sts2-pycli\.venv\Scripts\python.exe -c "import pymysql, cryptography; print('db deps OK')"
```

注意：`uv sync` 可能会把锁文件之外的包移除；如果你之后重新跑了 `uv sync`，请重跑上面的 `uv pip install -r ...`。

## 步骤 5：构建工作台前端（普通构建）

从仓库根目录执行：

```powershell
cd tools\spire-mentor\sts2-pycli\web
npm install
npm run build
cd ..\..\..\..
Test-Path tools\spire-mentor\sts2-pycli\web\dist\index.html
```

最后一行应输出 `True`。

**不要**用下面两种方式代替本步骤：

- `just workbench-local`
- `python scripts/workbench_static.py build`

它们是 static/WASM 构建，本项目启动脚本走的是 Python 后端 `/api`；用 static 构建会导致 SimLab 批量接口（例如 `/api/sweeps`）不可用。上游 `just workbench-server` 的目标之一就是为 Python 后端提供普通 SPA，本项目则直接用 `python -m workbench` 启动。

## 步骤 6：MySQL（可跳过，但自动记录需要）

只做 F3 手动预测可以先跳过这一节；完整的自动战斗记录、SL 识别和统计视图需要 MySQL。

1. 安装 MySQL Server 8.0+（本机验证 8.4.9）。

2. 用 root 登录并建库、建用户：

   ```sql
   CREATE DATABASE warreport CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
   CREATE USER 'warreport'@'localhost' IDENTIFIED BY '换成你自己的密码';
   GRANT ALL PRIVILEGES ON warreport.* TO 'warreport'@'localhost';
   FLUSH PRIVILEGES;
   ```

3. 在仓库根目录导入表结构和视图：

   ```powershell
   mysql -u warreport -p warreport < scripts\sts2-war-report\schema.sql
   mysql -u warreport -p warreport < scripts\sts2-war-report\views.sql
   ```

4. 新建 `%LOCALAPPDATA%\WarReport\db.json`：

   ```json
   {"host":"127.0.0.1","port":3306,"user":"warreport","password":"换成你自己的密码","database":"warreport","charset":"utf8mb4"}
   ```

   （也可以放到被忽略的 `tmp\sts2-war-report\db.json`，或用 `WARREPORT_DB_*` 环境变量覆盖。）

MySQL 是不可省略的写入依赖；数据库不可用时，服务端会打印 traceback，预测/结算显示仍可继续，但不会留下自动记录。

## 步骤 7：准备游戏内 MOD

### 7.1 SpireMentor MOD（必需）

WarReport 通过反射调用 `SpireMentor.SimStateCopy.BuildState`，所以游戏必须成功加载 SpireMentor MOD。本项目验证的 SpireMentor MOD 版本是 **0.11.11-beta.3**（由上面的固定提交构建）。

- **最简单**：在 Steam 创意工坊订阅 [Spire Mentor](https://steamcommunity.com/sharedfiles/filedetails/?id=3821016481)，Steam 会一并处理 BaseLib。
- **固定版本构建**（与模拟器版本一致）：

  ```powershell
  cd tools\spire-mentor\spire-mentor-mod
  dotnet build
  ```

  上游脚本通常会自动部署到 `<游戏目录>\mods\SpireMentor\`。自动找游戏失败时，用 `-p:STS2_GAME_DIR="<游戏目录>"` 指定。需要 BaseLib 满足 `SpireMentor.json` 的 `min_version`（见步骤 2 的注意）。构建完成后回到仓库根目录（`cd ..\..\..`）。

启动游戏后确认 MOD 已被加载，再继续。

### 7.2 编译并安装 WarReport MOD

从仓库根目录执行（把游戏目录换成你的实际路径）：

```powershell
dotnet build projects\sts2\sts2-war-report\WarReport.csproj -c Release -p:Sts2GameDir="D:\SteamLibrary\steamapps\common\Slay the Spire 2"
```

产物在 `build\sts2-war-report\bin\WarReport.dll`。先关闭游戏，再复制 DLL 和 manifest：

```powershell
$game = "D:\SteamLibrary\steamapps\common\Slay the Spire 2"
New-Item -ItemType Directory -Force "$game\mods\WarReport" | Out-Null
Copy-Item build\sts2-war-report\bin\WarReport.dll "$game\mods\WarReport\" -Force
Copy-Item projects\sts2\sts2-war-report\WarReport.json "$game\mods\WarReport\" -Force
```

然后重新启动游戏，让游戏加载新的 WarReport MOD。

## 步骤 8：启动并自检

推荐后台版（隐藏运行 8077 / 8078 / 8765，关闭启动窗口后服务仍在）：

```powershell
scripts\sts2-war-report\start-war-report-background.bat
```

等它输出“全部就绪”。然后检查：

```powershell
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8765/api/war/health | Select-Object -ExpandProperty Content
# 期望：{"ok": true}

Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:8077/api/simlab/catalog?game_version=v0.115.0" | Select-Object -ExpandProperty StatusCode
# 期望：200

Test-Path tools\spire-mentor\sts2-pycli\web\dist\index.html
# 期望：True

tools\spire-mentor\sts2-pycli\.venv\Scripts\python.exe -c "import sts2_rs, pymysql, cryptography; print('imports OK')"
# 期望：imports OK
```

也可以打开 <http://127.0.0.1:8077/simlab.html> 看工作台是否正常。之后启动游戏，在地图选节点界面按 **F3**；日志在 `tmp\sts2-war-report\logs\`。

停止服务：

```powershell
scripts\sts2-war-report\stop-war-report.bat
```

## 常见故障

| 现象 | 可能原因与处理 |
|---|---|
| `找不到 Python：...\.venv\Scripts\python.exe` | 没做步骤 3，或 `tools\spire-mentor` 不在约定目录 |
| `ModuleNotFoundError: sts2_rs` | `uv sync --dev` 失败，或缺少 Rust / VS Build Tools；重新执行并看完整报错 |
| 工作台页面空白、`/simlab.html` 打不开 | 前端没构建；做步骤 5，确认 `web\dist\index.html` 存在 |
| 页面能开但 `/api/sweeps`、批量推演返回 404 | 用了 static 构建；删除 `web\dist` 后在 `web` 目录重新 `npm run build` |
| `未加载 SpireMentor 程序集` / `找不到 SpireMentor.SimStateCopy` / `找不到 BuildState` | SpireMentor MOD 未加载、版本不对，或签名变了；确认游戏加载了固定提交的 SpireMentor/0.11.11-beta.3，重启游戏 |
| `dotnet` 不是内部或外部命令 | .NET 9 没装或没开新终端；上游安装脚本需要重新运行后开新窗口 |
| `dotnet build` 找不到 `sts2.dll` / `GodotSharp.dll` | `Sts2GameDir` 路径不对；游戏目录应包含 `data_sts2_windows_x86_64\sts2.dll` |
| 8077 / 8078 / 8765 没有监听 | 看 `tmp\sts2-war-report\logs\` 下的 out/err 日志；确认 `.venv`、端口占用和黑框启动的失败输出 |
| 数据库写入失败、自动记录为空 | MySQL 服务未启动、`db.json` 不存在/密码不对，或没导入 `schema.sql`；先用上面的 health 与 `pymysql` 导入检查 |
| `uv sync` 后 PyMySQL 不见了 | `uv sync` 会同步环境，重跑步骤 4 的 `uv pip install -r ...` |

## 尚未验证的部分

- 本指南的固定提交、文件布局、Python 导入、前端构建和三个本地健康检查在开发机上核对过；**没有在全新 Windows 机器上从零跑完整流程**。
- 美术/音效导入（`just import-game`）不是本项目必需项，未纳入上述步骤；需要时按上游 README 准备 `ilspycmd`、`cwebp`、`ffmpeg`。
- 上游工具链版本更新、网络/代理、Steam 创意工坊版本可能随时间变化；固定提交是本次验证的基准。

## 许可

- 本仓库的原创代码采用 **MIT License**（Copyright (c) 2026 wenbowu1995），见 [LICENSE](LICENSE)。允许使用、复制、修改、合并、发布、再分发和销售，需保留版权与许可声明。
- 游戏本体、DLL、美术、音频、PCK、提取出的游戏文本都不入库，也不在本项目的 MIT 许可范围内；SpireMentor 的代码、权重也不入库（它同样是独立的 MIT 项目）。不要把 `localization_zhs*`、`tools/`、`build/`、`tmp/`、`.venv/` 或数据库密码提交到 Git。
