using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Reflection;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;
using Godot;
using MegaCrit.Sts2.Core.Context;
using MegaCrit.Sts2.Core.Logging;
using MegaCrit.Sts2.Core.Modding;
using MegaCrit.Sts2.Core.Runs;

namespace WarReport
{
    /// <summary>
    /// 战损仪表 v0.1 —— 只显示数字，不给打法建议。
    /// F3 开关面板：地图选节点界面显示“玩家可见规则”下的候选遭遇；
    /// 点候选 → 本地服务跑 MCTS 100 个起手 → 显示 中位 / P90 / 胜率；
    /// “战后结算”读取当前 HP 与上一条预测对照。
    /// 需要同进程的 SpireMentor MOD（反射取它的 Copy-state 状态）与本地服务 127.0.0.1:8765。
    /// </summary>
    [ModInitializer("ModLoaded")]
    public static class WarReportMod
    {
        public const string ModVersion = "0.1.0";
        private const string Service = "http://127.0.0.1:8765";
        private const int Trials = 100;

        private static CanvasLayer _layer;
        private static PanelContainer _panel;
        private static Label _stateLine;
        private static VBoxContainer _rows;
        private static Label _status;
        private static bool _init;
        private static bool _visible;
        private static bool _f3Down;
        private static string _lastStateJson;
        private static bool _inCombat;
        private static bool _postPending;
        private static bool _recordedThisFight;
        private static int _currentFightTurns;
        private static ulong _lastPollMs;
        private static string _lastRunSeed = "";
        private static string _runEndReported = "";
        private static bool _dragPressed;
        private static bool _dragDragging;
        private static Vector2 _dragPressPos;
        private static Vector2 _dragOffset;
        private static readonly System.Net.Http.HttpClient Http = new System.Net.Http.HttpClient { Timeout = TimeSpan.FromSeconds(240) };
        // --- service health: game-wide banner, independent of the F3 panel ---
        private static readonly System.Net.Http.HttpClient HealthHttp = new System.Net.Http.HttpClient { Timeout = TimeSpan.FromSeconds(4) };
        private static Label _healthBanner;
        private static volatile bool _healthInFlight;
        private static volatile bool _healthDone;
        private static volatile string _healthText = "";
        private static string _healthShown = "";
        private static ulong _healthNextMs;

        public static void ModLoaded()
        {
            try
            {
                TryInit("ModLoaded");
                if (!_init)
                {
                    var mgr = RunManager.Instance;
                    if (mgr != null)
                    {
                        mgr.RunStarted += OnRunStarted;
                    }
                }
            }
            catch (Exception ex)
            {
                Log.Info("[WarReport] ModLoaded error: " + ex);
            }
        }

        private static void OnRunStarted(RunState runState)
        {
            _inCombat = false;
            _postPending = false;
            _recordedThisFight = false;
            _currentFightTurns = 0;
            _runEndReported = "";
            try
            {
                string seed = runState?.Rng?.StringSeed ?? "";
                if (!string.IsNullOrEmpty(seed)) _lastRunSeed = seed;
            }
            catch { }
            try { TryInit("RunStarted"); } catch (Exception ex) { Log.Info("[WarReport] RunStarted: " + ex); }
        }

        private static void TryInit(string why)
        {
            if (_init) return;
            var tree = Engine.GetMainLoop() as SceneTree;
            if (tree == null) { Log.Info("[WarReport] no SceneTree at " + why); return; }
            _init = true;

            _layer = new CanvasLayer { Name = "WarReportLayer", Layer = 101 };
            _panel = new PanelContainer { Name = "WarReportPanel", Visible = false };
            _panel.Position = new Vector2(18, 96);
            _panel.CustomMinimumSize = new Vector2(440, 0);
            _panel.AddThemeStyleboxOverride("panel", new StyleBoxFlat
            {
                BgColor = new Color(0.03f, 0.04f, 0.06f, 0.90f),
                BorderColor = new Color(1f, 1f, 1f, 0.16f),
                BorderWidthLeft = 1, BorderWidthRight = 1, BorderWidthTop = 1, BorderWidthBottom = 1,
                CornerRadiusTopLeft = 6, CornerRadiusTopRight = 6,
                CornerRadiusBottomLeft = 6, CornerRadiusBottomRight = 6,
                ContentMarginLeft = 10, ContentMarginRight = 10,
                ContentMarginTop = 8, ContentMarginBottom = 8,
            });

            var vb = new VBoxContainer { MouseFilter = Control.MouseFilterEnum.Ignore };
            vb.AddThemeConstantOverride("separation", 5);
            var header = new Label { Text = "战损仪表 · F3 开关", MouseFilter = Control.MouseFilterEnum.Ignore };
            header.AddThemeFontSizeOverride("font_size", 17);
            header.AddThemeColorOverride("font_color", new Color(0.92f, 0.88f, 0.62f));
            vb.AddChild(header);

            _stateLine = WrapLabel("读取状态…", 460);
            vb.AddChild(_stateLine);

            _rows = new VBoxContainer { MouseFilter = Control.MouseFilterEnum.Ignore };
            _rows.AddThemeConstantOverride("separation", 3);
            vb.AddChild(_rows);

            _status = WrapLabel("", 460);
            _status.AddThemeColorOverride("font_color", new Color(0.95f, 0.90f, 0.55f));
            vb.AddChild(_status);

            var bar = new HBoxContainer { MouseFilter = Control.MouseFilterEnum.Ignore };
            bar.AddThemeConstantOverride("separation", 6);
            var refresh = new Button { Text = "刷新" };
            refresh.Pressed += () => Refresh();
            bar.AddChild(refresh);
            vb.AddChild(bar);

            _panel.Connect(Control.SignalName.GuiInput, Callable.From<InputEvent>(OnPanelGuiInput));
            _panel.AddChild(vb);
            _layer.AddChild(_panel);

            // Always-on status banner.  It is a sibling of the F3 panel, so a
            // missing API / MySQL / workbench backend is visible without
            // opening F3.  PollHealth() turns it off again when all is well.
            _healthBanner = new Label
            {
                Name = "WarReportHealthBanner",
                Text = "",
                Visible = false,
                MouseFilter = Control.MouseFilterEnum.Ignore,
                HorizontalAlignment = Godot.HorizontalAlignment.Center,
            };
            _healthBanner.AnchorLeft = 0f;
            _healthBanner.AnchorRight = 1f;
            _healthBanner.AnchorTop = 0f;
            _healthBanner.AnchorBottom = 0f;
            _healthBanner.OffsetLeft = 0f;
            _healthBanner.OffsetRight = 0f;
            _healthBanner.OffsetTop = 8f;
            _healthBanner.OffsetBottom = 0f;
            _healthBanner.AddThemeFontSizeOverride("font_size", 16);
            _healthBanner.AddThemeColorOverride("font_color", new Color(1f, 0.52f, 0.36f));
            _healthBanner.AddThemeColorOverride("font_outline_color", new Color(0f, 0f, 0f, 0.90f));
            _healthBanner.AddThemeConstantOverride("outline_size", 5);
            _layer.AddChild(_healthBanner);

            var timer = new Godot.Timer { WaitTime = 0.15, Autostart = true, OneShot = false };
            timer.Timeout += OnTick;
            _layer.AddChild(timer);

            tree.Root.AddChild(_layer);
            Log.Info("[WarReport] v" + ModVersion + " UI ready (" + why + ")");
        }

        private static Label WrapLabel(string text, int width)
        {
            var l = new Label
            {
                Text = text,
                AutowrapMode = TextServer.AutowrapMode.WordSmart,
                CustomMinimumSize = new Vector2(width, 0),
                MouseFilter = Control.MouseFilterEnum.Ignore,
            };
            l.AddThemeFontSizeOverride("font_size", 14);
            return l;
        }

        private static void OnTick()
        {
            bool down = Input.IsKeyPressed(Key.F3);
            if (down && !_f3Down) Toggle();
            _f3Down = down;
            ulong now = Time.GetTicksMsec();
            if (now - _lastPollMs < 500) return;
            _lastPollMs = now;
            PollHealth(now);
            try { PollAuto(); }
            catch (Exception ex) { Log.Info("[WarReport] poll: " + ex.Message); }
        }

        private static void Toggle()
        {
            _visible = !_visible;
            _panel.Visible = _visible;
            if (_visible) Refresh();
        }

        /// <summary>Drag the whole panel by any non-button area.</summary>
        private static void OnPanelGuiInput(InputEvent ev)
        {
            try
            {
                if (ev is InputEventMouseButton mb && mb.ButtonIndex == MouseButton.Left)
                {
                    if (mb.Pressed)
                    {
                        _dragPressed = true;
                        _dragDragging = false;
                        _dragPressPos = mb.GlobalPosition;
                        _dragOffset = mb.GlobalPosition - _panel.Position;
                    }
                    else
                    {
                        _dragPressed = false;
                        _dragDragging = false;
                    }
                    return;
                }
                if (ev is InputEventMouseMotion mm && _dragPressed)
                {
                    if (!_dragDragging && mm.GlobalPosition.DistanceTo(_dragPressPos) < 4f) return;
                    _dragDragging = true;
                    var view = _panel.GetViewportRect();
                    float maxX = Math.Max(0f, view.Size.X - 80f);
                    float maxY = Math.Max(0f, view.Size.Y - 30f);
                    _panel.Position = new Vector2(
                        Math.Clamp(mm.GlobalPosition.X - _dragOffset.X, -_panel.Size.X + 80f, maxX),
                        Math.Clamp(mm.GlobalPosition.Y - _dragOffset.Y, 0f, maxY));
                }
            }
            catch (Exception ex) { Log.Info("[WarReport] drag: " + ex.Message); }
        }

        private static void PollAuto()
        {
            string err;
            string state = TryGetStateJson(out err);
            string advice = "";
            int round = 0;
            bool hasRun = false;
            if (state != null)
            {
                try
                {
                    using var d = JsonDocument.Parse(state);
                    advice = d.RootElement.TryGetProperty("advice_for", out var af) ? (af.GetString() ?? "") : "";
                    round = d.RootElement.TryGetProperty("round", out var rr) && rr.ValueKind == JsonValueKind.Number ? rr.GetInt32() : 0;
                    hasRun = d.RootElement.TryGetProperty("run_state", out _);
                    string seed = d.RootElement.TryGetProperty("seed", out var sd) && sd.ValueKind == JsonValueKind.String
                        ? (sd.GetString() ?? "") : "";
                    if (!string.IsNullOrEmpty(seed)) _lastRunSeed = seed;
                }
                catch { ApplyAsync(); return; }
            }
            CheckRunEnding();
            if (state == null) { _inCombat = false; ApplyAsync(); return; }
            bool inCombat = advice == "combat_action";
            if (inCombat)
            {
                if (!_inCombat)
                {
                    _inCombat = true;
                    _postPending = false;
                    _recordedThisFight = false;
                    _recOk = false;
                    _recDone = false;
                    _currentFightTurns = Math.Max(1, round);
                    if (round <= 1 && !_recInFlight) StartRecordFight(state);
                }
                else if (round > _currentFightTurns) _currentFightTurns = round;
            }
            else if (_inCombat)
            {
                _inCombat = false;
                if (_recordedThisFight || _recInFlight) _postPending = true;
            }
            bool gameOver = advice == "game_over";
            ApplyAsync();
            if (_postPending && (hasRun || gameOver) && !_postInFlight && _recordedThisFight) StartPost(state, gameOver);
        }

        /// <summary>Victory room / RunManager.IsAbandoned are how SpireMentor tells
        /// a win or an abandon apart from a death (NGameOverScreen =&gt; game_over).</summary>
        private static void CheckRunEnding()
        {
            try
            {
                var mgr = RunManager.Instance;
                if (mgr == null) return;
                if (mgr.IsAbandoned)
                {
                    ReportRunEnd("abandoned");
                    return;
                }
                var run = mgr.DebugOnlyGetState();
                if (run == null) return;
                if (run.CurrentRoom != null && run.CurrentRoom.IsVictoryRoom)
                {
                    try
                    {
                        string seed = run.Rng?.StringSeed ?? "";
                        if (!string.IsNullOrEmpty(seed)) _lastRunSeed = seed;
                    }
                    catch { }
                    ReportRunEnd("victory");
                }
            }
            catch { }
        }

        private static void ReportRunEnd(string outcome)
        {
            string seed = _lastRunSeed ?? "";
            // A main-menu abandon can happen after a restart, when this mod has
            // never seen the run's seed: then the server marks the latest
            // still-open run as abandoned.
            if (string.IsNullOrEmpty(seed) && outcome != "abandoned") return;
            string tag = seed + ":" + outcome;
            if (_runEndReported == tag) return;
            _runEndReported = tag;
            string payload = "{\"seed\":" + JsonSerializer.Serialize(seed) + ",\"outcome\":\"" + outcome + "\"}";
            Task.Run(() =>
            {
                try { Post(Service + "/api/war/runend", payload); }
                catch (Exception ex)
                {
                    Log.Info("[WarReport] runend: " + ex.Message);
                    if (_runEndReported == tag) _runEndReported = "";
                }
            });
        }

        /// <summary>Temporary boss-check troubleshooting trace (remove after diagnosis).</summary>
        private static void BossTrace(string message)
        {
            try
            {
                string dir = System.IO.Path.Combine(
                    System.Environment.GetFolderPath(System.Environment.SpecialFolder.LocalApplicationData),
                    "WarReport");
                Directory.CreateDirectory(dir);
                lock (LogLock) File.AppendAllText(System.IO.Path.Combine(dir, "boss_trace.log"),
                    DateTime.Now.ToString("HH:mm:ss.fff") + " " + message + "\n", Encoding.UTF8);
            }
            catch { }
        }

        private static readonly object LogLock = new object();

        private static volatile bool _recInFlight;
        private static volatile bool _recDone;
        private static volatile bool _recOk;
        private static volatile bool _postInFlight;
        private static volatile bool _postDone;
        private static volatile bool _postOk;
        private static volatile string _postText;
        private static string _postErr;
        private static volatile bool _bossDone;
        private static volatile bool _bossOk;
        private static volatile string _bossText;
        private static string _bossErr;

        /// <summary>Background poll of /api/war/health every 5 seconds.  The
        /// banner reports 8765 down, MySQL (db=false) down, or 8077/8078 down;
        /// it hides again when everything answers.  Never blocks the game.</summary>
        private static void PollHealth(ulong now)
        {
            if (_healthInFlight || now < _healthNextMs) return;
            _healthNextMs = now + 5000;
            _healthInFlight = true;
            Task.Run(async () =>
            {
                string text = "";
                try
                {
                    using var resp = await HealthHttp.GetAsync(Service + "/api/war/health").ConfigureAwait(false);
                    string body = await resp.Content.ReadAsStringAsync().ConfigureAwait(false);
                    if (!resp.IsSuccessStatusCode)
                    {
                        text = "WarReport 服务异常（8765）：战损可能无法保存";
                    }
                    else
                    {
                        using var d = JsonDocument.Parse(body);
                        var r = d.RootElement;
                        bool ok = !r.TryGetProperty("ok", out var okp) || okp.ValueKind != JsonValueKind.False;
                        bool dbKnown = r.TryGetProperty("db", out var dbp)
                            && (dbp.ValueKind == JsonValueKind.True || dbp.ValueKind == JsonValueKind.False);
                        bool db = dbKnown && dbp.GetBoolean();
                        bool simAutoKnown = r.TryGetProperty("sim_auto", out var sap);
                        bool simFastKnown = r.TryGetProperty("sim_fast", out var sfp);
                        bool simKnown = simAutoKnown && simFastKnown;
                        bool simAuto = simAutoKnown && sap.ValueKind == JsonValueKind.True;
                        bool simFast = simFastKnown && sfp.ValueKind == JsonValueKind.True;
                        if (!ok) text = "WarReport 服务异常（8765）：战损可能无法保存";
                        else if (dbKnown && !db) text = "MySQL 未启动：本局战损不会保存（请启动 MySQL84 服务）";
                        else if (simKnown && (!simAuto || !simFast)) text = "推演后端未启动（8077 自动 / 8078 快速）：预测可能失败";
                    }
                }
                catch (Exception)
                {
                    text = "WarReport 服务未启动（8765）：本局战损与预测不会保存";
                }
                _healthText = text;
                _healthDone = true;
                _healthInFlight = false;
            });
        }

        /// <summary>Main thread: apply results the background tasks finished.</summary>
        private static void ApplyAsync()
        {
            if (_healthDone)
            {
                _healthDone = false;
                string htext = _healthText ?? "";
                if (_healthBanner != null && _healthShown != htext)
                {
                    _healthShown = htext;
                    _healthBanner.Text = htext;
                    _healthBanner.Visible = htext.Length > 0;
                    if (htext.Length > 0) Log.Info("[WarReport] health: " + htext);
                }
            }
            if (_autoDone)
            {
                _autoDone = false;
                if (_autoSeqDone == _autoSeq)
                {
                    if (_autoOk && _autoResp != null) RenderAutoResponse(_autoResp);
                    else _status.Text = "预测失败：" + (_autoErr ?? "?");
                }
            }
            if (_recDone)
            {
                _recDone = false;
                if (_recOk) _recordedThisFight = true;
                else _postPending = false;
            }
            if (_postDone)
            {
                _postDone = false;
                if (_postOk && _postText != null)
                {
                    _visible = true;
                    _panel.Visible = true;
                    ClearRows();
                    AddRow("战斗结束 — 自动结算", new Color(0.75f, 0.86f, 0.95f));
                    _stateLine.Text = "战后自动结算（按 F3 刷新可看当前状态）";
                    _status.Text = _postText;
                }
                else
                {
                    Log.Info("[WarReport] autopost failed: " + (_postErr ?? "?"));
                }
            }
            if (_bossDone)
            {
                _bossDone = false;
                if (_bossOk && _bossText != null)
                {
                    if (_postText != null)
                    {
                        _postText = _postText + "\n" + _bossText;
                        _status.Text = _postText;
                    }
                    else
                    {
                        _status.Text = _status.Text + "\n" + _bossText;
                    }
                }
                else
                {
                    Log.Info("[WarReport] boss win failed: " + (_bossErr ?? "?"));
                }
            }
        }

        /// <summary>Background: run the post-battle comparison, never block the game.</summary>
        private static void StartPost(string state, bool gameOver)
        {
            _postPending = false;
            _postInFlight = true;
            _postDone = false;
            _postOk = false;
            _postText = null;
            _postErr = null;
            string st = state;
            int actualTurns = Math.Max(1, _currentFightTurns);
            string payload;
            if (gameOver)
            {
                // The game_over screen message has no run_state; read the
                // player's current HP directly (0 on death, remaining on win).
                int hpNow = Math.Max(0, TryGetCurrentHpFromGame() ?? 0);
                payload = "{\"hp_now\":" + hpNow + ",\"game_over\":true,\"actual_turns\":" + actualTurns + ",\"state\":" + st + "}";
            }
            else
            {
                payload = "{\"actual_turns\":" + actualTurns + ",\"state\":" + st + "}";
            }
            bool victoryRoom = false;
            try { victoryRoom = RunManager.Instance?.DebugOnlyGetState()?.CurrentRoom?.IsVictoryRoom == true; } catch { }
            bool awaitingSecond = false;
            try
            {
                using var ad = JsonDocument.Parse(st);
                if (ad.RootElement.TryGetProperty("run_state", out var ars)
                    && ars.TryGetProperty("awaiting_second_boss", out var aab)
                    && aab.ValueKind == JsonValueKind.True)
                    awaitingSecond = true;
            }
            catch { }
            string bossState = (gameOver || victoryRoom) ? null : st;
            // Only the A10 second-boss phase overrides the boss id: there the
            // state's map.boss.id may still be the first boss. Everywhere else
            // keep the old map.boss.id path.
            string bossIdNow = (!gameOver && !victoryRoom && awaitingSecond) ? TryGetUpcomingBossId(st) : "";
            long fightId = 0;
            Task.Run(() =>
            {
                try
                {
                    string resp = Post(Service + "/api/war/post", payload);
                    _postText = BuildPostText(resp);
                    try
                    {
                        using var fr = JsonDocument.Parse(resp);
                        if (fr.RootElement.TryGetProperty("fight_id", out var fi) && fi.ValueKind == JsonValueKind.Number)
                            fightId = fi.GetInt64();
                    }
                    catch { }
                    BossTrace("post fight=" + fightId + " victoryRoom=" + victoryRoom + " gameOver=" + gameOver
                              + " awaitingSecond=" + awaitingSecond + " bossIdNow=" + bossIdNow
                              + " bossStateNull=" + (bossState == null));
                    if (bossState != null)
                    {
                        try
                        {
                            // If the fight just settled WAS this act's boss, do not
                            // re-simulate "本幕BOSS win rate" against the already
                            // defeated boss (it would confuse: 100% vs 6%).
                            using var pd = JsonDocument.Parse(resp);
                            string just = "";
                            if (pd.RootElement.TryGetProperty("candidates", out var pc) && pc.GetArrayLength() > 0)
                                just = pc[0].TryGetProperty("encounter", out var je) ? (je.GetString() ?? "") : "";
                            string bid = bossIdNow;
                            if (string.IsNullOrEmpty(bid))
                            {
                                using var sd = JsonDocument.Parse(bossState);
                                if (sd.RootElement.TryGetProperty("map", out var mp) && mp.TryGetProperty("boss", out var bb))
                                    bid = bb.TryGetProperty("id", out var bi) ? (bi.GetString() ?? "") : "";
                            }
                            // After any Boss fight there is no "next boss" to
                            // check right now: act transition / final victory.
                            bool justBoss = just.EndsWith("_BOSS", StringComparison.Ordinal);
                            // After the first of the two A10 final bosses
                            // (awaitingSecond) the next boss is real: keep that
                            // check. After any other boss there is no next boss
                            // to evaluate (act transition / final victory).
                            if (!string.IsNullOrEmpty(just) && (just == bid || (justBoss && !awaitingSecond))) bossState = null;
                            BossTrace("  check fight=" + fightId + " just=" + just + " bid=" + bid
                                      + " skip=" + (bossState == null));
                        }
                        catch { }
                    }
                    _postOk = true;
                }
                catch (Exception ex)
                {
                    _postErr = ex.Message;
                    _postOk = false;
                }
                finally
                {
                    _postInFlight = false;
                    _postDone = true;
                }
                // The settlement above is already on screen; the boss win
                // rate is a second background request appended when ready.
                if (bossState != null)
                {
                    _bossDone = false;
                    _bossOk = false;
                    _bossText = null;
                    _bossErr = null;
                    try
                    {
                        string bossPayload = "{\"fight_id\":" + fightId + ",\"boss_id\":" + JsonSerializer.Serialize(bossIdNow)
                                             + ",\"state\":" + bossState + "}";
                        string bresp = Post(Service + "/api/war/boss", bossPayload);
                        _bossText = BuildBossText(bresp);
                        _bossOk = true;
                        BossTrace("  boss ok fight=" + fightId + " text=" + _bossText);
                    }
                    catch (Exception ex)
                    {
                        _bossErr = ex.Message;
                        _bossOk = false;
                        BossTrace("  boss FAIL fight=" + fightId + " err=" + ex.Message);
                    }
                    finally
                    {
                        _bossDone = true;
                    }
                }
            });
        }

        private static string BuildBossText(string resp)
        {
            using var d = JsonDocument.Parse(resp);
            var r = d.RootElement;
            if (r.TryGetProperty("error", out var er)) throw new Exception(er.GetString());
            string bn = r.TryGetProperty("display", out var bd) ? (bd.GetString() ?? "") : "";
            return "本幕BOSS" + (string.IsNullOrEmpty(bn) ? "" : "（" + bn + "）") + "：胜率 "
                   + (Num(r, "win_rate") * 100.0).ToString("0.#") + "%";
        }

        private static int? TryGetCurrentHpFromGame()
        {
            try
            {
                var run = RunManager.Instance?.DebugOnlyGetState();
                if (run == null) return null;
                var me = LocalContext.GetMe(run);
                return me?.Creature?.CurrentHp;
            }
            catch { return null; }
        }

        /// <summary>Boss id that the next boss fight would use. On an A10 final
        /// act after the first boss, Act.SecondBossEncounter is the upcoming one.
        /// Empty when in a victory room / unknown.</summary>
        private static string TryGetUpcomingBossId(string stateJson)
        {
            try
            {
                bool awaitingSecond = false;
                try
                {
                    using var sd = JsonDocument.Parse(stateJson);
                    if (sd.RootElement.TryGetProperty("run_state", out var rs)
                        && rs.TryGetProperty("awaiting_second_boss", out var ab))
                        awaitingSecond = ab.ValueKind == JsonValueKind.True;
                }
                catch { }
                var run = RunManager.Instance?.DebugOnlyGetState();
                if (run == null) return "";
                try { if (run.CurrentRoom != null && run.CurrentRoom.IsVictoryRoom) return ""; } catch { }
                object act = null;
                try { act = run.Act; } catch { }
                if (act == null) return "";
                const BindingFlags flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
                object enc = null;
                if (awaitingSecond)
                {
                    try { enc = act.GetType().GetProperty("SecondBossEncounter", flags)?.GetValue(act); } catch { }
                }
                if (enc == null)
                {
                    try { enc = act.GetType().GetProperty("BossEncounter", flags)?.GetValue(act); } catch { }
                }
                if (enc == null) return "";
                object id = null;
                try { id = enc.GetType().GetProperty("Id", flags)?.GetValue(enc); } catch { }
                if (id == null) return "";
                try { return id.GetType().GetProperty("Entry", flags)?.GetValue(id) as string ?? ""; }
                catch { return ""; }
            }
            catch { return ""; }
        }

        /// <summary>Background: record the fight-start forecast.</summary>
        private static void StartRecordFight(string state)
        {
            _recInFlight = true;
            _recDone = false;
            _recOk = false;
            string st = state;
            Task.Run(() =>
            {
                try
                {
                    using var d = JsonDocument.Parse(st);
                    var r = d.RootElement;
                    string enc = r.TryGetProperty("encounter_id", out var e) ? (e.GetString() ?? "") : "";
                    if (string.IsNullOrEmpty(enc)) { _recOk = false; return; }
                    string rt = r.TryGetProperty("room_type", out var rp) ? (rp.GetString() ?? "Monster") : "Monster";
                    int trials = rt == "Boss" ? 30 : rt == "Elite" ? 30 : 10;
                    string payload = "{\"trials\":" + trials + ",\"encounter\":\"" + enc + "\",\"state\":" + st + "}";
                    Post(Service + "/api/war/fightstart", payload);
                    _recOk = true;
                }
                catch (Exception ex)
                {
                    Log.Info("[WarReport] fightstart: " + ex.Message);
                    _recOk = false;
                }
                finally
                {
                    _recInFlight = false;
                    _recDone = true;
                }
            });
        }

        private static string BuildPostText(string resp)
        {
            using var d = JsonDocument.Parse(resp);
            var r = d.RootElement;
            if (r.TryGetProperty("error", out var er)) throw new Exception(er.GetString());
            var sb = new StringBuilder();
            sb.Append("战后：实际掉 " + Num(r, "actual").ToString("0") + " HP（" + Num(r, "hp_before").ToString("0")
                      + "→" + Num(r, "hp_now").ToString("0") + "）");
            if (r.TryGetProperty("candidates", out var cands))
            {
                foreach (var cd in cands.EnumerateArray())
                {
                    string nm = cd.TryGetProperty("display", out var ed) ? (ed.GetString() ?? "") : "";
                    sb.Append("\n  " + nm + "：胜率 " + (Num(cd, "win_rate") * 100.0).ToString("0.#") + "% · 中位 "
                              + Num(cd, "median").ToString("0.#") + " · P90 " + Num(cd, "p90").ToString("0.#")
                              + " → 第 " + Num(cd, "percentile").ToString("0") + " 百分位");
                }
            }
            if (r.TryGetProperty("boss", out var boss) && boss.ValueKind == JsonValueKind.Object)
            {
                if (boss.TryGetProperty("error", out var be) && be.ValueKind == JsonValueKind.String)
                {
                    sb.Append("\n本幕BOSS胜率：计算失败（" + be.GetString() + "）");
                }
                else
                {
                    string bn = boss.TryGetProperty("display", out var bd) ? (bd.GetString() ?? "") : "";
                    sb.Append("\n本幕BOSS" + (string.IsNullOrEmpty(bn) ? "" : "（" + bn + "）") + "：胜率 "
                              + (Num(boss, "win_rate") * 100.0).ToString("0.#") + "%");
                }
            }
            return sb.ToString();
        }

        private static void ClearRows()
        {
            foreach (Node c in _rows.GetChildren()) c.QueueFree();
        }

        private static void AddRow(string text, Color color)
        {
            var l = WrapLabel(text, 430);
            l.AddThemeColorOverride("font_color", color);
            _rows.AddChild(l);
        }

        private static void Refresh()
        {
            ClearRows();
            _status.Text = "";
            string err;
            string stateJson = TryGetStateJson(out err);
            if (stateJson == null)
            {
                _stateLine.Text = "读不到状态：" + err;
                return;
            }
            _lastStateJson = stateJson;
            try
            {
                using var doc = JsonDocument.Parse(stateJson);
                var root = doc.RootElement;
                string adviceFor = root.TryGetProperty("advice_for", out var af) ? (af.GetString() ?? "") : "";
                if (!root.TryGetProperty("run_state", out var rs))
                {
                    _stateLine.Text = "这份状态没有 run_state（界面：" + adviceFor + "）。请到地图选节点界面再打开。";
                    return;
                }
                string ch = rs.TryGetProperty("character", out var c) ? (c.GetString() ?? "") : "";
                int hp = rs.TryGetProperty("hp", out var h) ? h.GetInt32() : 0;
                int mhp = rs.TryGetProperty("max_hp", out var mh) ? mh.GetInt32() : 0;
                int asc = rs.TryGetProperty("ascension", out var a) ? a.GetInt32() : 0;
                int floor = root.TryGetProperty("floor", out var fl) ? fl.GetInt32() : 0;
                string actName = root.TryGetProperty("act_name", out var an) ? (an.GetString() ?? "") : "";
                int deckN = rs.TryGetProperty("master_deck", out var dk) ? dk.GetArrayLength() : 0;
                int relicN = rs.TryGetProperty("relics", out var rl) ? rl.GetArrayLength() : 0;
                int potionN = 0;
                if (rs.TryGetProperty("potions", out var ps) && ps.ValueKind == JsonValueKind.Array)
                    foreach (var p in ps.EnumerateArray())
                        if (p.ValueKind == JsonValueKind.Object && p.TryGetProperty("empty", out var em) && !em.GetBoolean()) potionN++;
                _stateLine.Text = ch + " A" + asc + " · " + actName + " · 第" + floor + "层 · HP " + hp + "/" + mhp
                                  + " · 牌 " + deckN + " · 遗物 " + relicN + " · 药水 " + potionN;
                if (adviceFor != "map_select")
                {
                    AddRow("当前界面：" + adviceFor + "（请在地图选节点界面按 F3 查看下一场）", new Color(0.8f, 0.8f, 0.85f));
                    return;
                }
                string st = stateJson;
                _status.Text = "计算中…（后台进行，界面不卡）";
                _autoSeq++;
                int mySeq = _autoSeq;
                _autoDone = false;
                _autoOk = false;
                _autoResp = null;
                _autoErr = null;
                Task.Run(() =>
                {
                    try
                    {
                        _autoResp = Post(Service + "/api/war/auto", st);
                        _autoOk = true;
                    }
                    catch (Exception ex)
                    {
                        _autoErr = ex.Message;
                        _autoOk = false;
                    }
                    finally { _autoSeqDone = mySeq; _autoDone = true; }
                });
                return;
            }
            catch (Exception ex)
            {
                _status.Text = "刷新失败：" + ex.Message;
                Log.Info("[WarReport] Refresh: " + ex);
            }
        }

        private static volatile bool _autoDone;
        private static volatile bool _autoOk;
        private static volatile string _autoResp;
        private static volatile int _autoSeq;
        private static volatile int _autoSeqDone;
        private static string _autoErr;

        /// <summary>Main thread: render /api/war/auto's response.</summary>
        private static void RenderAutoResponse(string resp)
        {
            try
            {
                using var rd = JsonDocument.Parse(resp);
                if (!rd.RootElement.TryGetProperty("nodes", out var nodes))
                {
                    AddRow("候选服务返回异常", new Color(1f, 0.6f, 0.6f));
                    return;
                }
                foreach (var n in nodes.EnumerateArray())
                {
                    string type = n.TryGetProperty("type", out var t) ? (t.GetString() ?? "") : "";
                    int idx = n.TryGetProperty("index", out var ix) ? ix.GetInt32() : 0;
                    string why = n.TryGetProperty("why", out var w) ? (w.GetString() ?? "") : "";
                    int tr = n.TryGetProperty("trials", out var tv) ? tv.GetInt32() : 0;
                    var lbl = WrapLabel("[" + idx + "] " + type + "  " + why + "  （×" + tr + "）", 430);
                    lbl.AddThemeColorOverride("font_color", new Color(0.75f, 0.86f, 0.95f));
                    _rows.AddChild(lbl);
                    if (!n.TryGetProperty("results", out var results) || results.GetArrayLength() == 0)
                    {
                        AddRow("    （无候选：不预测这个节点）", new Color(0.65f, 0.65f, 0.7f));
                        continue;
                    }
                    var grid = new GridContainer { Columns = 4, MouseFilter = Control.MouseFilterEnum.Ignore };
                    grid.AddThemeConstantOverride("h_separation", 14);
                    grid.AddThemeConstantOverride("v_separation", 2);
                    Color headCol = new Color(0.62f, 0.68f, 0.76f);
                    Color cellCol = new Color(0.88f, 0.9f, 0.86f);
                    AddGridCell(grid, "遭遇", 200, headCol, 13, false);
                    AddGridCell(grid, "胜率", 62, headCol, 13, true);
                    AddGridCell(grid, "中位", 56, headCol, 13, true);
                    AddGridCell(grid, "P90", 56, headCol, 13, true);
                    foreach (var res in results.EnumerateArray())
                    {
                        string disp = res.TryGetProperty("display", out var dp) ? (dp.GetString() ?? "") : "";
                        double win = Num(res, "win_rate") * 100.0;
                        double med = Num(res, "median");
                        double p90 = Num(res, "p90");
                        AddGridCell(grid, disp, 200, cellCol, 14, false);
                        AddGridCell(grid, win.ToString("0.#") + "%", 62, cellCol, 14, true);
                        AddGridCell(grid, med.ToString("0.#"), 56, cellCol, 14, true);
                        AddGridCell(grid, p90.ToString("0.#"), 56, cellCol, 14, true);
                    }
                    _rows.AddChild(grid);
                }
                _status.Text = "全部候选已推演（" + Num(rd.RootElement, "wall_s").ToString("0.0") + " 秒）";
            }
            catch (Exception ex)
            {
                _status.Text = "渲染失败：" + ex.Message;
            }
        }

        private static void AddGridCell(GridContainer grid, string text, int width, Color color, int fontSize, bool right)
        {
            var l = new Label
            {
                Text = text,
                CustomMinimumSize = new Vector2(width, 0),
                HorizontalAlignment = right ? HorizontalAlignment.Right : HorizontalAlignment.Left,
                MouseFilter = Control.MouseFilterEnum.Ignore,
            };
            l.AddThemeFontSizeOverride("font_size", fontSize);
            l.AddThemeColorOverride("font_color", color);
            grid.AddChild(l);
        }

        private static void Simulate(string enc, string shownName)
        {
            if (_lastStateJson == null) return;
            _status.Text = "推演中… " + (string.IsNullOrEmpty(shownName) ? enc : shownName) + "（MCTS × " + Trials + " 起手，几秒）";
            try
            {
                string payload = "{\"encounter\":\"" + enc + "\",\"trials\":" + Trials + ",\"state\":" + _lastStateJson + "}";
                string resp = Post(Service + "/api/war/simulate", payload);
                using var d = JsonDocument.Parse(resp);
                var r = d.RootElement;
                if (r.TryGetProperty("error", out var er))
                {
                    _status.Text = "推演失败：" + er.GetString();
                    return;
                }
                double win = r.TryGetProperty("win_rate", out var wr) && wr.ValueKind == JsonValueKind.Number ? wr.GetDouble() : 0;
                double mean = Num(r, "mean");
                double median = Num(r, "median");
                double p90 = Num(r, "p90");
                double max = Num(r, "max");
                double wall = Num(r, "wall_s");
                _status.Text = (string.IsNullOrEmpty(shownName) ? enc : shownName) + "\n胜率 " + (win * 100).ToString("0.#") + "% · 中位 " + median.ToString("0.#")
                               + " · P90 " + p90.ToString("0.#") + " · 均值 " + mean.ToString("0.##")
                               + " · 最差 " + max.ToString("0.#") + " · " + wall.ToString("0.0") + " 秒";
            }
            catch (Exception ex)
            {
                _status.Text = "推演连接失败（8765 服务开了吗？）：" + ex.Message;
            }
        }

        private static double Num(JsonElement r, string name)
        {
            return r.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetDouble() : 0;
        }

        private static void PostForecast()
        {
            string err;
            string st = TryGetStateJson(out err);
            if (st == null) { _status.Text = "读不到状态：" + err; return; }
            try
            {
                string resp = Post(Service + "/api/war/post", st);
                using var d = JsonDocument.Parse(resp);
                var r = d.RootElement;
                if (r.TryGetProperty("error", out var er))
                {
                    _status.Text = "无法结算：" + er.GetString();
                    return;
                }
                var sb = new StringBuilder();
                sb.Append("战后：实际掉 " + Num(r, "actual").ToString("0") + " HP（" + Num(r, "hp_before").ToString("0")
                          + "→" + Num(r, "hp_now").ToString("0") + "）");
                if (r.TryGetProperty("candidates", out var cands))
                {
                    foreach (var cd in cands.EnumerateArray())
                    {
                        string nm = cd.TryGetProperty("display", out var ed) ? (ed.GetString() ?? "") : "";
                        sb.Append("\n  " + nm + "：胜率 " + (Num(cd, "win_rate") * 100.0).ToString("0.#") + "% · 中位 "
                                  + Num(cd, "median").ToString("0.#") + " · P90 " + Num(cd, "p90").ToString("0.#")
                                  + " → 第 " + Num(cd, "percentile").ToString("0") + " 百分位");
                    }
                }
                _status.Text = sb.ToString();
            }
            catch (Exception ex)
            {
                _status.Text = "结算连接失败：" + ex.Message;
            }
        }

        private static string Post(string url, string body)
        {
            using var content = new StringContent(body, Encoding.UTF8, "application/json");
            using var resp = Http.PostAsync(url, content).GetAwaiter().GetResult();
            string text = resp.Content.ReadAsStringAsync().GetAwaiter().GetResult();
            if (!resp.IsSuccessStatusCode) throw new Exception("HTTP " + (int)resp.StatusCode + ": " + text);
            return text;
        }

        private static string TryGetStateJson(out string err)
        {
            err = "";
            try
            {
                var asm = AppDomain.CurrentDomain.GetAssemblies().FirstOrDefault(a => a.GetName().Name == "SpireMentor");
                if (asm == null) { err = "未加载 SpireMentor 程序集"; return null; }
                var t = asm.GetType("SpireMentor.SimStateCopy");
                if (t == null) { err = "找不到 SpireMentor.SimStateCopy"; return null; }
                var m = t.GetMethod("BuildState", BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public);
                if (m == null) { err = "找不到 BuildState"; return null; }
                var dict = m.Invoke(null, null) as Dictionary<string, object>;
                if (dict == null) { err = "没有进行中的对局"; return null; }
                return JsonSerializer.Serialize(dict);
            }
            catch (Exception ex)
            {
                err = ex.GetType().Name + ": " + ex.Message;
                return null;
            }
        }
    }
}
