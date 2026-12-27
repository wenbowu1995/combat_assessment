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
        private static bool _dragPressed;
        private static bool _dragDragging;
        private static Vector2 _dragPressPos;
        private static Vector2 _dragOffset;
        private static readonly System.Net.Http.HttpClient Http = new System.Net.Http.HttpClient { Timeout = TimeSpan.FromSeconds(240) };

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
            var logBtn = new Button { Text = "日志文件夹" };
            logBtn.Pressed += OpenLogFolder;
            bar.AddChild(logBtn);
            vb.AddChild(bar);

            _panel.Connect(Control.SignalName.GuiInput, Callable.From<InputEvent>(OnPanelGuiInput));
            _panel.AddChild(vb);
            _layer.AddChild(_panel);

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

        // ---------------------------------------------------------------
        // Game log: one .jsonl (structured) + one .log (readable) per run
        // under %LOCALAPPDATA%\WarReport\logs\run-<seed>.*
        // ---------------------------------------------------------------
        private static readonly object LogLock = new object();
        private static string _logDir;
        private static string _logKey1;
        private static string _logKey2;
        private static string _logSeed = "";

        private static string LogDir
        {
            get
            {
                if (_logDir == null)
                    _logDir = System.IO.Path.Combine(
                        System.Environment.GetFolderPath(System.Environment.SpecialFolder.LocalApplicationData),
                        "WarReport", "logs");
                return _logDir;
            }
        }

        private static string SafeSeed(string seed)
        {
            if (string.IsNullOrEmpty(seed)) return "unknown";
            var sb = new StringBuilder();
            foreach (char ch in seed)
                if (char.IsLetterOrDigit(ch) || ch == '_' || ch == '-') sb.Append(ch);
            return sb.Length == 0 ? "unknown" : sb.ToString();
        }

        private static void LogEvent(string kind, string dataJson, string text)
        {
            try
            {
                string ts = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff");
                string seed = _logSeed ?? "";
                string json = "{\"ts\":" + JsonSerializer.Serialize(ts) + ",\"run\":" + JsonSerializer.Serialize(seed)
                              + ",\"kind\":" + JsonSerializer.Serialize(kind) + ",\"data\":" + (dataJson ?? "null") + "}";
                string baseName = "run-" + SafeSeed(seed);
                lock (LogLock)
                {
                    Directory.CreateDirectory(LogDir);
                    File.AppendAllText(System.IO.Path.Combine(LogDir, baseName + ".jsonl"), json + "\n", Encoding.UTF8);
                    if (!string.IsNullOrEmpty(text))
                        File.AppendAllText(System.IO.Path.Combine(LogDir, baseName + ".log"), "[" + ts + "] " + text + "\n", Encoding.UTF8);
                }
            }
            catch { }
        }

        private static string GetStr(JsonElement obj, string name)
        {
            return obj.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? (v.GetString() ?? "") : "";
        }

        private static int GetInt(JsonElement obj, string name)
        {
            return obj.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number && v.TryGetInt32(out var n) ? n : 0;
        }

        private static List<string> IdList(JsonElement arr, bool skipEmptyPotions = false)
        {
            var list = new List<string>();
            if (arr.ValueKind != JsonValueKind.Array) return list;
            foreach (var e in arr.EnumerateArray())
            {
                if (e.ValueKind == JsonValueKind.String) { list.Add(e.GetString() ?? ""); continue; }
                if (e.ValueKind != JsonValueKind.Object) continue;
                if (skipEmptyPotions && e.TryGetProperty("empty", out var em) && em.ValueKind == JsonValueKind.True) continue;
                string id = GetStr(e, "id");
                if (!string.IsNullOrEmpty(id)) list.Add(id);
            }
            return list;
        }

        private static string BriefSummary(string resp)
        {
            try
            {
                using var d = JsonDocument.Parse(resp);
                var r = d.RootElement;
                string nm = GetStr(r, "display");
                if (string.IsNullOrEmpty(nm)) nm = GetStr(r, "encounter");
                return nm + " 胜率 " + (Num(r, "win_rate") * 100.0).ToString("0.#") + "% · 中位 "
                       + Num(r, "median").ToString("0.#") + " · P90 " + Num(r, "p90").ToString("0.#");
            }
            catch { return ""; }
        }

        /// <summary>Called on the main thread every poll: write a state line when
        /// the screen/floor changes (or stats change outside combat).</summary>
        private static void LogStateIfChanged(JsonElement root)
        {
            try
            {
                string advice = GetStr(root, "advice_for");
                string seed = GetStr(root, "seed");
                int act = GetInt(root, "act");
                int floor = GetInt(root, "floor");
                string actName = GetStr(root, "act_name");
                string curRoom = GetStr(root, "current_room");
                string mapPoint = GetStr(root, "map_point_type");
                string roomType = GetStr(root, "room_type");
                string encounter = GetStr(root, "encounter_id");
                string character = ""; int asc = 0, hp = 0, maxHp = 0, gold = 0;
                var deck = new List<string>(); var relics = new List<string>(); var potions = new List<string>();
                if (root.TryGetProperty("run_state", out var rs) && rs.ValueKind == JsonValueKind.Object)
                {
                    character = GetStr(rs, "character");
                    asc = GetInt(rs, "ascension");
                    hp = GetInt(rs, "hp");
                    maxHp = GetInt(rs, "max_hp");
                    gold = GetInt(rs, "gold");
                    if (rs.TryGetProperty("master_deck", out var dk)) deck = IdList(dk);
                    if (rs.TryGetProperty("relics", out var rl)) relics = IdList(rl);
                    if (rs.TryGetProperty("potions", out var ps)) potions = IdList(ps, true);
                }
                string key1 = seed + "|" + advice + "|" + floor;
                string key2 = key1 + "|" + hp + "|" + maxHp + "|" + gold + "|" + deck.Count + "|" + relics.Count + "|" + potions.Count;
                if (key1 == _logKey1 && (advice == "combat_action" || key2 == _logKey2)) return;
                _logKey1 = key1;
                _logKey2 = key2;
                _logSeed = seed;
                var data = new Dictionary<string, object>
                {
                    ["advice"] = advice, ["seed"] = seed, ["act"] = act, ["act_name"] = actName, ["floor"] = floor,
                    ["current_room"] = curRoom, ["map_point_type"] = mapPoint, ["room_type"] = roomType,
                    ["encounter_id"] = encounter, ["character"] = character, ["ascension"] = asc,
                    ["hp"] = hp, ["max_hp"] = maxHp, ["gold"] = gold,
                    ["deck_count"] = deck.Count, ["relic_count"] = relics.Count, ["potion_count"] = potions.Count,
                    ["deck"] = deck, ["relics"] = relics, ["potions"] = potions,
                };
                string text = "第" + act + "幕 " + actName + " 第" + floor + "层 | " + advice
                              + " | HP " + hp + "/" + maxHp + " 金币 " + gold + " 牌 " + deck.Count
                              + " 遗物 " + relics.Count + " 药水 " + potions.Count
                              + (string.IsNullOrEmpty(encounter) ? "" : " | " + encounter)
                              + (string.IsNullOrEmpty(curRoom) ? "" : " | 房间:" + curRoom);
                LogEvent("state", JsonSerializer.Serialize(data), text);
            }
            catch { }
        }

        private static void OpenLogFolder()
        {
            try
            {
                Directory.CreateDirectory(LogDir);
                System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo
                {
                    FileName = LogDir,
                    UseShellExecute = true,
                });
            }
            catch (Exception ex) { Log.Info("[WarReport] open log folder: " + ex.Message); }
        }

        private static void PollAuto()
        {
            string err;
            string state = TryGetStateJson(out err);
            if (state == null) { _inCombat = false; ApplyAsync(); return; }
            string advice = "";
            int round = 0;
            bool hasRun = false;
            string encounterId = "";
            string roomType = "";
            int stateFloor = 0;
            try
            {
                using var d = JsonDocument.Parse(state);
                advice = d.RootElement.TryGetProperty("advice_for", out var af) ? (af.GetString() ?? "") : "";
                round = d.RootElement.TryGetProperty("round", out var rr) && rr.ValueKind == JsonValueKind.Number ? rr.GetInt32() : 0;
                hasRun = d.RootElement.TryGetProperty("run_state", out _);
                encounterId = GetStr(d.RootElement, "encounter_id");
                roomType = GetStr(d.RootElement, "room_type");
                stateFloor = GetInt(d.RootElement, "floor");
                LogStateIfChanged(d.RootElement);
            }
            catch { ApplyAsync(); return; }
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
                    var csData = new Dictionary<string, object>
                    {
                        ["encounter"] = encounterId, ["room_type"] = roomType, ["round"] = round, ["floor"] = stateFloor,
                    };
                    LogEvent("combat_start", JsonSerializer.Serialize(csData),
                             "第" + stateFloor + "层 战斗开始：" + encounterId + "（" + roomType + "） 第" + round + "回合");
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

        /// <summary>Main thread: apply results the background tasks finished.</summary>
        private static void ApplyAsync()
        {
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
            string bossState = gameOver ? null : st;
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
                    LogEvent("settlement", resp, "战后结算：" + _postText.Replace("\n", " | "));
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
                            using var sd = JsonDocument.Parse(bossState);
                            string bid = "";
                            if (sd.RootElement.TryGetProperty("map", out var mp) && mp.TryGetProperty("boss", out var bb))
                                bid = bb.TryGetProperty("id", out var bi) ? (bi.GetString() ?? "") : "";
                            if (!string.IsNullOrEmpty(just) && just == bid) bossState = null;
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
                        string bossPayload = "{\"fight_id\":" + fightId + ",\"state\":" + bossState + "}";
                        string bresp = Post(Service + "/api/war/boss", bossPayload);
                        _bossText = BuildBossText(bresp);
                        _bossOk = true;
                        LogEvent("boss", bresp, _bossText);
                    }
                    catch (Exception ex)
                    {
                        _bossErr = ex.Message;
                        _bossOk = false;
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
                    int trials = rt == "Boss" ? 50 : rt == "Elite" ? 30 : 10;
                    string payload = "{\"trials\":" + trials + ",\"encounter\":\"" + enc + "\",\"state\":" + st + "}";
                    string fresp = Post(Service + "/api/war/fightstart", payload);
                    LogEvent("forecast", fresp, "战前自动预测：" + BriefSummary(fresp));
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
                        try
                        {
                            string dir = System.IO.Path.Combine(System.Environment.GetFolderPath(System.Environment.SpecialFolder.LocalApplicationData), "WarReport");
                            System.IO.Directory.CreateDirectory(dir);
                            System.IO.File.WriteAllText(System.IO.Path.Combine(dir, "last_auto_response.json"), _autoResp);
                        }
                        catch { }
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
                var logSb = new StringBuilder();
                foreach (var n in nodes.EnumerateArray())
                {
                    string type = n.TryGetProperty("type", out var t) ? (t.GetString() ?? "") : "";
                    int idx = n.TryGetProperty("index", out var ix) ? ix.GetInt32() : 0;
                    string why = n.TryGetProperty("why", out var w) ? (w.GetString() ?? "") : "";
                    int tr = n.TryGetProperty("trials", out var tv) ? tv.GetInt32() : 0;
                    logSb.Append("[" + type + "×" + tr + "] ");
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
                        logSb.Append(disp + " 胜率" + win.ToString("0.#") + "% 中位" + med.ToString("0.#")
                                     + " P90" + p90.ToString("0.#") + "; ");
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
