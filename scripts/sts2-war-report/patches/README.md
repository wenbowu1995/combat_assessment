# SpireMentor 本地补丁

## `spire-mentor-dingy-dagger-multilevel.patch`

**问题**：游戏里的黯淡匕首（`DINGY_DAGGER`，中文名按升级次数显示为黯淡/精致/无瑕匕首）可以升级任意次，例如 `+2` 时伤害为 16。固定版本的 SpireMentor 场景构建器只接受 `+1`，所以牌组里有 `DINGY_DAGGER+2` 时，WarReport 每次预测都会在建场景时报：

```text
ValueError: bad upgrade suffix in card id "DINGY_DAGGER+2": STS2 cards are single-level, expected +1
```

**修复**：只改 `tools\spire-mentor\sts2-rs\crates\sts2-wire\src\scenario.rs`，让场景卡牌 id 的 `+N` 按等级逐次升级。Rust 引擎（`sts2-core`）已经实现了黯淡匕首的多次升级（7→11→16→22…），无需改模拟逻辑。普通卡仍是单级升级：例如 `STRIKE_IRONCLAD+2` 仍会被拒绝。

**应用**（在仓库根目录，SpireMentor 已检出固定提交 `5ef4abfb6173f089ced47fa24728682773070fe8`）：

```powershell
git -C tools/spire-mentor/sts2-rs apply (Join-Path $PWD 'scripts\sts2-war-report\patches\spire-mentor-dingy-dagger-multilevel.patch')
```

**重编**：补丁改的是 Rust 扩展，必须重新编译 `sts2_rs` 并替换 `.venv\Lib\site-packages\sts2_rs\sts2_rs.pyd`，然后重启 8765 服务：

```powershell
cd tools\spire-mentor\sts2-rs
cargo build -p sts2-py --profile pyext --features pyo3/extension-module
# 把 target\pyext\sts2_rs.dll 复制为 ..\sts2-pycli\.venv\Lib\site-packages\sts2_rs\sts2_rs.pyd
```

没有 VS `link.exe` 时，可使用 GNU Rust 目标和 MinGW 的 `gcc`（本机实际这样构建）。构建前备份旧 `.pyd`，替换后验证：

```python
import sts2_rs
cs = sts2_rs.build_scenario_state(seed=1, character="Ironclad", deck=["DINGY_DAGGER+2"],
                                  hp=70, max_hp=80, relics=[], encounter="SLITHERING_STRANGLER_NORMAL",
                                  ascension=0, potions=[], monsters=None, game_version="v0.115.0")
sd = sts2_rs.state_to_dict(cs)  # 黯淡匕首应为 upgrade_level=2, base_damage=16
```

未修补的 C# `RunSimulator` 只用于上游的 parity 测试，WarReport 的自动预测走的是 Rust `sts2_rs` MCTS，因此不依赖它。
