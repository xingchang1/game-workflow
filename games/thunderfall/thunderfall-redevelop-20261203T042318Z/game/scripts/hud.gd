extends CanvasLayer

## Real-state HUD and menus.  Every label and bar is driven by main.gd's live
## simulation; overlays are separate layers above the battle canvas.

const BarsScript = preload("res://scripts/hud_bars.gd")

const COL_TEXT := Color(0.90, 0.96, 1.00)
const COL_MUTED := Color(0.55, 0.68, 0.78)
const COL_CYAN := Color(0.55, 0.87, 1.00)
const COL_GOLD := Color(1.00, 0.80, 0.38)
const COL_DANGER := Color(1.00, 0.45, 0.37)
const COL_GREEN := Color(0.55, 0.95, 0.80)

const WEAPON_CN := {"P": "脉冲", "L": "激光", "A": "追踪", "N": "新星"}
const SHIP_CODES := ["F-01", "P-02", "B-03"]
const STAGE_NAMES := ["晨曦海港", "翡翠峡谷", "冰川阵列", "熔核工厂", "天穹核心"]

var main
var font: Font
var root: Control
var bars

var hangar_root: Control
var battle_root: Control
var pause_panel: Control
var upgrade_panel: Control
var gameover_panel: Control
var victory_panel: Control

var ship_cards: Array = []
var upgrade_cards: Array = []

var stage_name_label: Label
var timer_label: Label
var score_label: Label
var combo_label: Label
var hull_label: Label
var shield_label: Label
var bombs_label: Label
var weapon_label: Label
var charge_label: Label
var boss_label: Label
var hint_label: Label

var gs_score_label: Label
var gs_stats_label: Label
var continue_button: Button
var gs_hint: Label
var vic_score_label: Label
var vic_stats_label: Label
var vic_sub_label: Label
var up_sub_label: Label
var up_fixed_label: Label

var _last_ship := -2
var _last_upgrade_key := ""


func setup(main_ref) -> void:
	main = main_ref
	font = main.font
	if font == null:
		font = ThemeDB.fallback_font
	_build_root()
	_build_battle()
	_build_hangar()
	_build_pause()
	_build_upgrade()
	_build_gameover()
	_build_victory()
	refresh()


# ---------------------------------------------------------------------------
# Construction helpers
# ---------------------------------------------------------------------------

func _build_root() -> void:
	root = Control.new()
	root.name = "HudRoot"
	root.set_anchors_preset(Control.PRESET_FULL_RECT)
	root.position = Vector2.ZERO
	root.size = Vector2(480, 800)
	root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var th := Theme.new()
	th.default_font = font
	th.default_font_size = 15
	root.theme = th
	add_child(root)


func _style(bg: Color, border: Color, radius: int = 5, width: int = 1) -> StyleBoxFlat:
	var s := StyleBoxFlat.new()
	s.bg_color = bg
	s.border_color = border
	s.set_border_width_all(width)
	s.set_corner_radius_all(radius)
	s.content_margin_left = 8
	s.content_margin_right = 8
	s.content_margin_top = 4
	s.content_margin_bottom = 4
	return s


func _mk_label(parent: Node, text: String, rect: Rect2, font_size: int, color: Color, align: int = HORIZONTAL_ALIGNMENT_LEFT) -> Label:
	var l := Label.new()
	l.text = text
	l.position = rect.position
	l.size = rect.size
	l.horizontal_alignment = align
	l.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	l.mouse_filter = Control.MOUSE_FILTER_IGNORE
	l.add_theme_font_size_override("font_size", font_size)
	l.add_theme_color_override("font_color", color)
	l.add_theme_color_override("font_outline_color", Color(0.0, 0.02, 0.03, 0.9))
	l.add_theme_constant_override("outline_size", maxi(2, font_size / 10))
	parent.add_child(l)
	return l


func _mk_rich(parent: Node, rect: Rect2, text: String, font_size: int, color: Color = COL_TEXT) -> RichTextLabel:
	var r := RichTextLabel.new()
	r.bbcode_enabled = true
	r.text = text
	r.position = rect.position
	r.size = rect.size
	r.fit_content = false
	r.scroll_active = false
	r.mouse_filter = Control.MOUSE_FILTER_IGNORE
	r.add_theme_font_override("normal_font", font)
	r.add_theme_font_override("bold_font", font)
	r.add_theme_font_override("italics_font", font)
	r.add_theme_font_size_override("normal_font_size", font_size)
	r.add_theme_color_override("default_color", color)
	parent.add_child(r)
	return r


func _mk_button(parent: Node, text: String, rect: Rect2, font_size: int, primary: bool = false) -> Button:
	var b := Button.new()
	b.text = text
	b.position = rect.position
	b.size = rect.size
	b.focus_mode = Control.FOCUS_NONE
	b.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	b.add_theme_font_size_override("font_size", font_size)
	b.add_theme_color_override("font_color", Color(0.96, 1.0, 1.0))
	b.add_theme_color_override("font_hover_color", Color(1, 1, 1))
	b.add_theme_color_override("font_pressed_color", Color(0.85, 0.95, 1.0))
	b.add_theme_color_override("font_disabled_color", Color(0.5, 0.55, 0.6))
	if primary:
		b.add_theme_stylebox_override("normal", _style(Color(0.055, 0.26, 0.35, 0.96), Color(0.52, 0.88, 1.0, 0.85), 6, 1))
		b.add_theme_stylebox_override("hover", _style(Color(0.08, 0.36, 0.46, 0.98), Color(0.68, 0.95, 1.0, 1.0), 6, 2))
		b.add_theme_stylebox_override("pressed", _style(Color(0.03, 0.18, 0.25, 1.0), Color(0.52, 0.88, 1.0, 0.9), 6, 1))
	else:
		b.add_theme_stylebox_override("normal", _style(Color(0.025, 0.075, 0.105, 0.94), Color(0.38, 0.62, 0.76, 0.55), 5, 1))
		b.add_theme_stylebox_override("hover", _style(Color(0.045, 0.13, 0.17, 0.98), Color(0.55, 0.85, 1.0, 0.9), 5, 1))
		b.add_theme_stylebox_override("pressed", _style(Color(0.02, 0.055, 0.08, 1.0), Color(0.45, 0.72, 0.9, 0.8), 5, 1))
	b.add_theme_stylebox_override("focus", _style(Color(0, 0, 0, 0), Color(0, 0, 0, 0), 5, 0))
	parent.add_child(b)
	return b


func _mk_panel(parent: Node, rect: Rect2, bg: Color = Color(0.015, 0.045, 0.065, 0.95), border: Color = Color(0.35, 0.72, 0.92, 0.55), radius: int = 8) -> Panel:
	var p := Panel.new()
	p.position = rect.position
	p.size = rect.size
	p.mouse_filter = Control.MOUSE_FILTER_STOP
	p.add_theme_stylebox_override("panel", _style(bg, border, radius, 1))
	parent.add_child(p)
	return p


func _full_dim(parent: Node, alpha: float = 0.58) -> ColorRect:
	var c := ColorRect.new()
	c.color = Color(0.0, 0.015, 0.025, alpha)
	c.position = Vector2.ZERO
	c.size = Vector2(480, 800)
	c.mouse_filter = Control.MOUSE_FILTER_STOP
	parent.add_child(c)
	return c


func _mk_overlay_root(name: String) -> Control:
	var c := Control.new()
	c.name = name
	c.position = Vector2.ZERO
	c.size = Vector2(480, 800)
	c.mouse_filter = Control.MOUSE_FILTER_IGNORE
	c.visible = false
	root.add_child(c)
	_full_dim(c)
	return c


# ---------------------------------------------------------------------------
# Battle HUD
# ---------------------------------------------------------------------------

func _build_battle() -> void:
	battle_root = Control.new()
	battle_root.name = "BattleHud"
	battle_root.position = Vector2.ZERO
	battle_root.size = Vector2(480, 800)
	battle_root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	root.add_child(battle_root)

	var top := ColorRect.new()
	top.color = Color(0.01, 0.03, 0.045, 0.42)
	top.position = Vector2.ZERO
	top.size = Vector2(480, 88)
	top.mouse_filter = Control.MOUSE_FILTER_IGNORE
	battle_root.add_child(top)
	var bottom := ColorRect.new()
	bottom.color = Color(0.01, 0.03, 0.045, 0.56)
	bottom.position = Vector2(0, 744)
	bottom.size = Vector2(480, 56)
	bottom.mouse_filter = Control.MOUSE_FILTER_IGNORE
	battle_root.add_child(bottom)

	bars = BarsScript.new()
	bars.position = Vector2.ZERO
	bars.size = Vector2(480, 800)
	bars.set("main", main)
	battle_root.add_child(bars)

	hull_label = _mk_label(battle_root, "机体 5", Rect2(8, 6, 52, 16), 11, COL_GREEN)
	shield_label = _mk_label(battle_root, "护盾 2", Rect2(8, 28, 52, 16), 11, COL_CYAN)
	bombs_label = _mk_label(battle_root, "炸弹 2", Rect2(8, 50, 52, 16), 11, COL_GOLD)
	stage_name_label = _mk_label(battle_root, "晨曦海港", Rect2(118, 1, 180, 22), 17, COL_TEXT, HORIZONTAL_ALIGNMENT_CENTER)
	timer_label = _mk_label(battle_root, "00:00 / 02:00", Rect2(118, 23, 180, 14), 9, COL_MUTED, HORIZONTAL_ALIGNMENT_CENTER)
	score_label = _mk_label(battle_root, "分数 000000", Rect2(306, 1, 164, 20), 15, COL_TEXT, HORIZONTAL_ALIGNMENT_RIGHT)
	combo_label = _mk_label(battle_root, "连击 ×1.0", Rect2(306, 22, 164, 16), 11, COL_GOLD, HORIZONTAL_ALIGNMENT_RIGHT)
	boss_label = _mk_label(battle_root, "首领", Rect2(8, 64, 70, 16), 10, COL_DANGER)
	boss_label.visible = false
	weapon_label = _mk_label(battle_root, "武器 脉冲 Lv.1", Rect2(12, 749, 220, 18), 13, COL_TEXT)
	charge_label = _mk_label(battle_root, "超载 0%", Rect2(12, 770, 78, 16), 9, COL_CYAN)
	hint_label = _mk_label(battle_root, "空格 炸弹 · E 超载\nP 暂停 · Shift 慢速", Rect2(286, 748, 182, 40), 9, COL_MUTED, HORIZONTAL_ALIGNMENT_RIGHT)


# ---------------------------------------------------------------------------
# Hangar
# ---------------------------------------------------------------------------

func _build_hangar() -> void:
	hangar_root = Control.new()
	hangar_root.name = "Hangar"
	hangar_root.position = Vector2.ZERO
	hangar_root.size = Vector2(480, 800)
	hangar_root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	root.add_child(hangar_root)

	var band := ColorRect.new()
	band.color = Color(0.01, 0.035, 0.055, 0.34)
	band.position = Vector2(0, 0)
	band.size = Vector2(480, 800)
	band.mouse_filter = Control.MOUSE_FILTER_IGNORE
	hangar_root.add_child(band)

	_mk_label(hangar_root, "T H U N D E R F A L L   //   天 穹 远 征", Rect2(20, 14, 440, 18), 10, Color(0.48, 0.76, 0.90, 0.85), HORIZONTAL_ALIGNMENT_CENTER)
	var title := _mk_label(hangar_root, "天穹远征", Rect2(20, 40, 440, 68), 44, Color(0.93, 0.98, 1.0), HORIZONTAL_ALIGNMENT_CENTER)
	title.add_theme_constant_override("outline_size", 7)
	title.add_theme_color_override("font_outline_color", Color(0.04, 0.18, 0.26, 0.95))
	_mk_label(hangar_root, "五关纵向弹幕 · 首领远征 · 擦弹蓄能", Rect2(40, 108, 400, 22), 12, Color(0.55, 0.78, 0.92), HORIZONTAL_ALIGNMENT_CENTER)
	_mk_label(hangar_root, "选择战机", Rect2(24, 164, 200, 24), 16, COL_CYAN)
	_mk_label(hangar_root, "← / → 切换", Rect2(300, 164, 156, 24), 11, COL_MUTED, HORIZONTAL_ALIGNMENT_RIGHT)

	for i in range(3):
		var b := Button.new()
		b.name = "ShipCard%d" % i
		b.text = ""
		b.position = Vector2(24.0 + float(i) * 150.0, 198.0)
		b.size = Vector2(132, 202)
		b.focus_mode = Control.FOCUS_NONE
		b.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		b.pressed.connect(_on_ship_card.bind(i))
		hangar_root.add_child(b)
		var code := _mk_label(b, SHIP_CODES[i], Rect2(0, 10, 132, 16), 10, COL_MUTED, HORIZONTAL_ALIGNMENT_CENTER)
		var nm := _mk_label(b, "", Rect2(0, 30, 132, 24), 17, COL_TEXT, HORIZONTAL_ALIGNMENT_CENTER)
		var form := _mk_label(b, "", Rect2(0, 56, 132, 16), 10, COL_MUTED, HORIZONTAL_ALIGNMENT_CENTER)
		var stats := _mk_label(b, "", Rect2(12, 82, 108, 94), 11, Color(0.76, 0.88, 0.96), HORIZONTAL_ALIGNMENT_LEFT)
		var sel := _mk_label(b, "", Rect2(0, 178, 132, 16), 11, COL_GOLD, HORIZONTAL_ALIGNMENT_CENTER)
		ship_cards.append({"button": b, "code": code, "name": nm, "form": form, "stats": stats, "selected": sel})
		_apply_ship_card_style(b, false)

	_mk_label(hangar_root, "自动开火 · 贴近敌弹擦过可积攒超载 · 受击会打断连击", Rect2(40, 408, 400, 22), 10, Color(0.55, 0.72, 0.82), HORIZONTAL_ALIGNMENT_CENTER)
	_mk_rich(hangar_root, Rect2(60, 430, 360, 34), "[center]炸弹用于脱困 · 超载用于反打 · 机体与护盾来自实时状态[/center]", 11, Color(0.58, 0.80, 0.92))
	_mk_label(hangar_root, "主力机预览", Rect2(0, 500, 480, 18), 10, Color(0.45, 0.66, 0.78), HORIZONTAL_ALIGNMENT_CENTER)

	var sortie := _mk_button(hangar_root, "出 击   ENTER", Rect2(120, 676, 240, 44), 18, true)
	sortie.pressed.connect(_on_sortie)
	var trial_btn := _mk_button(hangar_root, "验 收 模 式   T", Rect2(120, 728, 240, 34), 13, false)
	trial_btn.pressed.connect(_on_trial)

	_mk_label(hangar_root, "第 1 关 晨曦海港  →  第 5 关 天穹核心", Rect2(80, 638, 320, 20), 11, COL_MUTED, HORIZONTAL_ALIGNMENT_CENTER)


func _apply_ship_card_style(b: Button, selected: bool) -> void:
	if selected:
		b.add_theme_stylebox_override("normal", _style(Color(0.045, 0.16, 0.22, 0.96), Color(0.55, 0.90, 1.0, 0.95), 6, 2))
		b.add_theme_stylebox_override("hover", _style(Color(0.06, 0.21, 0.28, 1.0), Color(0.70, 0.96, 1.0, 1.0), 6, 2))
		b.add_theme_stylebox_override("pressed", _style(Color(0.035, 0.13, 0.18, 1.0), Color(0.55, 0.90, 1.0, 0.95), 6, 2))
	else:
		b.add_theme_stylebox_override("normal", _style(Color(0.018, 0.055, 0.078, 0.93), Color(0.28, 0.52, 0.64, 0.55), 6, 1))
		b.add_theme_stylebox_override("hover", _style(Color(0.03, 0.09, 0.12, 0.97), Color(0.45, 0.76, 0.92, 0.8), 6, 1))
		b.add_theme_stylebox_override("pressed", _style(Color(0.015, 0.05, 0.07, 1.0), Color(0.35, 0.62, 0.78, 0.8), 6, 1))


# ---------------------------------------------------------------------------
# Pause
# ---------------------------------------------------------------------------

func _build_pause() -> void:
	pause_panel = _mk_overlay_root("PauseOverlay")
	_mk_panel(pause_panel, Rect2(58, 236, 364, 328))
	_mk_label(pause_panel, "已暂停", Rect2(58, 262, 364, 50), 32, COL_CYAN, HORIZONTAL_ALIGNMENT_CENTER)
	_mk_label(pause_panel, "计时与弹幕已冻结，状态保持实时", Rect2(58, 320, 364, 22), 12, COL_MUTED, HORIZONTAL_ALIGNMENT_CENTER)
	_mk_rich(pause_panel, Rect2(78, 356, 324, 72), "[center]P 或 Esc 继续战斗\nR 放弃本次远征，返回机库[/center]", 13, COL_TEXT)
	var resume := _mk_button(pause_panel, "继 续", Rect2(96, 452, 128, 44), 16, true)
	resume.pressed.connect(_on_resume)
	var back := _mk_button(pause_panel, "返回机库", Rect2(256, 452, 128, 44), 14, false)
	back.pressed.connect(_on_hangar)


# ---------------------------------------------------------------------------
# Upgrade
# ---------------------------------------------------------------------------

func _build_upgrade() -> void:
	upgrade_panel = _mk_overlay_root("UpgradeOverlay")
	_mk_panel(upgrade_panel, Rect2(14, 70, 452, 620), Color(0.012, 0.04, 0.058, 0.965), Color(0.36, 0.76, 0.96, 0.6), 10)
	_mk_label(upgrade_panel, "选择升级", Rect2(14, 100, 452, 44), 30, COL_GOLD, HORIZONTAL_ALIGNMENT_CENTER)
	up_sub_label = _mk_label(upgrade_panel, "第 1 关完成", Rect2(14, 148, 452, 22), 13, COL_MUTED, HORIZONTAL_ALIGNMENT_CENTER)
	_mk_label(upgrade_panel, "三选一 · 升级立即生效", Rect2(14, 174, 452, 20), 11, COL_CYAN, HORIZONTAL_ALIGNMENT_CENTER)
	for i in range(3):
		var b := Button.new()
		b.name = "UpgradeCard%d" % i
		b.text = ""
		b.position = Vector2(24.0 + float(i) * 146.0, 220.0)
		b.size = Vector2(132, 300)
		b.focus_mode = Control.FOCUS_NONE
		b.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		b.add_theme_stylebox_override("normal", _style(Color(0.02, 0.075, 0.105, 0.96), Color(0.36, 0.68, 0.86, 0.65), 6, 1))
		b.add_theme_stylebox_override("hover", _style(Color(0.04, 0.15, 0.20, 1.0), Color(0.60, 0.92, 1.0, 0.95), 6, 2))
		b.add_theme_stylebox_override("pressed", _style(Color(0.015, 0.06, 0.085, 1.0), Color(0.45, 0.76, 0.94, 0.9), 6, 1))
		b.pressed.connect(_on_upgrade_card.bind(i))
		upgrade_panel.add_child(b)
		var num := _mk_label(b, str(i + 1), Rect2(12, 10, 30, 28), 22, COL_GOLD)
		var nm := _mk_label(b, "", Rect2(10, 52, 112, 24), 16, COL_TEXT, HORIZONTAL_ALIGNMENT_CENTER)
		var desc := _mk_label(b, "", Rect2(12, 96, 108, 140), 11, Color(0.72, 0.85, 0.93), HORIZONTAL_ALIGNMENT_CENTER)
		var tag := _mk_label(b, "按 %d 选择" % (i + 1), Rect2(0, 264, 132, 18), 10, COL_MUTED, HORIZONTAL_ALIGNMENT_CENTER)
		upgrade_cards.append({"button": b, "num": num, "name": nm, "desc": desc, "tag": tag})
	up_fixed_label = _mk_label(upgrade_panel, "固定补给：机体 +2 · 炸弹 +1", Rect2(14, 540, 452, 22), 12, COL_GREEN, HORIZONTAL_ALIGNMENT_CENTER)
	_mk_rich(upgrade_panel, Rect2(40, 576, 400, 70), "[center]按 1 / 2 / 3 选择升级卡\n选择后立即进入下一关[/center]", 12, COL_MUTED)


# ---------------------------------------------------------------------------
# Game over
# ---------------------------------------------------------------------------

func _build_gameover() -> void:
	gameover_panel = _mk_overlay_root("GameOverOverlay")
	_mk_panel(gameover_panel, Rect2(40, 202, 400, 398), Color(0.035, 0.018, 0.022, 0.97), Color(0.85, 0.32, 0.28, 0.7), 8)
	_mk_label(gameover_panel, "任务失败", Rect2(40, 226, 400, 52), 36, COL_DANGER, HORIZONTAL_ALIGNMENT_CENTER)
	_mk_label(gameover_panel, "机体归零 · 天穹失守", Rect2(40, 284, 400, 22), 12, Color(0.70, 0.55, 0.55), HORIZONTAL_ALIGNMENT_CENTER)
	gs_score_label = _mk_label(gameover_panel, "总分 000000", Rect2(40, 326, 400, 34), 24, COL_GOLD, HORIZONTAL_ALIGNMENT_CENTER)
	gs_stats_label = _mk_label(gameover_panel, "击杀 0 · 擦弹 0 · 到达第 1 关", Rect2(40, 364, 400, 20), 12, COL_MUTED, HORIZONTAL_ALIGNMENT_CENTER)
	continue_button = _mk_button(gameover_panel, "续关  C（剩余 3）", Rect2(85, 404, 310, 44), 16, true)
	continue_button.pressed.connect(_on_continue)
	var back := _mk_button(gameover_panel, "返回机库  R", Rect2(85, 460, 310, 38), 14, false)
	back.pressed.connect(_on_hangar)
	gs_hint = _mk_label(gameover_panel, "续关最多 3 次 · 续关后分数 ×0.65", Rect2(40, 514, 400, 20), 10, COL_MUTED, HORIZONTAL_ALIGNMENT_CENTER)


# ---------------------------------------------------------------------------
# Victory
# ---------------------------------------------------------------------------

func _build_victory() -> void:
	victory_panel = _mk_overlay_root("VictoryOverlay")
	_mk_panel(victory_panel, Rect2(40, 184, 400, 432), Color(0.025, 0.035, 0.028, 0.97), Color(0.95, 0.78, 0.38, 0.72), 8)
	_mk_label(victory_panel, "天穹已平定", Rect2(40, 210, 400, 52), 34, COL_GOLD, HORIZONTAL_ALIGNMENT_CENTER)
	vic_sub_label = _mk_label(victory_panel, "五关远征完成", Rect2(40, 268, 400, 24), 15, Color(0.86, 0.84, 0.65), HORIZONTAL_ALIGNMENT_CENTER)
	vic_score_label = _mk_label(victory_panel, "总分 000000", Rect2(40, 312, 400, 34), 25, COL_TEXT, HORIZONTAL_ALIGNMENT_CENTER)
	vic_stats_label = _mk_label(victory_panel, "击杀 0 · 擦弹 0", Rect2(40, 352, 400, 22), 13, COL_CYAN, HORIZONTAL_ALIGNMENT_CENTER)
	_mk_rich(victory_panel, Rect2(60, 390, 360, 56), "[center]五次首领战全部结束，天穹恢复平静。[/center]", 12, COL_MUTED)
	var back := _mk_button(victory_panel, "返回机库  R", Rect2(110, 470, 260, 46), 16, true)
	back.pressed.connect(_on_hangar)
	_mk_label(victory_panel, "R 返回机库 · T 再次进入验收模式", Rect2(40, 534, 400, 20), 10, COL_MUTED, HORIZONTAL_ALIGNMENT_CENTER)


# ---------------------------------------------------------------------------
# Refresh / live values
# ---------------------------------------------------------------------------

func refresh() -> void:
	if main == null:
		return
	var mode: String = main.mode
	hangar_root.visible = mode == "hangar"
	battle_root.visible = mode == "playing" or mode == "paused"
	pause_panel.visible = mode == "paused"
	upgrade_panel.visible = mode == "upgrade"
	gameover_panel.visible = mode == "gameover"
	victory_panel.visible = mode == "victory"

	if battle_root.visible:
		_update_battle()
	if hangar_root.visible:
		_update_hangar()
	if upgrade_panel.visible:
		_update_upgrade()
	if gameover_panel.visible:
		_update_gameover()
	if victory_panel.visible:
		_update_victory()
	if bars != null:
		bars.set("main", main)
		bars.queue_redraw()


func _fmt_time(seconds: float) -> String:
	var s := int(maxf(seconds, 0.0))
	return "%02d:%02d" % [s / 60, s % 60]


func _update_battle() -> void:
	var p: Dictionary = main.player
	hull_label.text = "机体 %d" % int(p["hull"])
	shield_label.text = "护盾 %d" % int(p["shield"])
	bombs_label.text = "炸弹 %d" % int(p["bombs"])
	# Keep the stage name label exactly the stage title so the frozen UI-text
	# check ("晨曦海港") matches the on-screen HUD string verbatim.
	stage_name_label.text = main.stage_title()
	if main.trial:
		timer_label.text = "验收 %s / %s" % [_fmt_time(main.stage_time), _fmt_time(main.stage_duration)]
	else:
		timer_label.text = "%s / %s" % [_fmt_time(main.stage_time), _fmt_time(main.stage_duration)]
	score_label.text = "分数 %06d" % main.total_score
	combo_label.text = "连击 ×%.1f" % main.combo_multiplier()
	var wname := String(WEAPON_CN.get(String(p["weapon"]), "脉冲"))
	if float(p["overdrive"]) > 0.0:
		weapon_label.text = "武器 %s Lv.%d · 超载 %.1fs" % [wname, int(p["level"]), float(p["overdrive"])]
	else:
		weapon_label.text = "武器 %s Lv.%d" % [wname, int(p["level"])]
	charge_label.text = "超载 %d%%" % int(clampf(float(p["charge"]), 0.0, 100.0))
	boss_label.visible = main.boss_active
	hint_label.text = "空格 炸弹 · E 超载\nP 暂停 · Shift 慢速"


func _update_hangar() -> void:
	if main.selected_ship != _last_ship:
		_last_ship = int(main.selected_ship)
		for i in range(ship_cards.size()):
			_apply_ship_card_style(ship_cards[i]["button"], i == _last_ship)
	for i in range(ship_cards.size()):
		if i >= main.ships.size():
			continue
		var s: Dictionary = main.ships[i]
		var card: Dictionary = ship_cards[i]
		var code_l: Label = card["code"]
		var name_l: Label = card["name"]
		var form_l: Label = card["form"]
		var stats_l: Label = card["stats"]
		var sel_l: Label = card["selected"]
		code_l.text = SHIP_CODES[i]
		name_l.text = String(s["short"])
		form_l.text = String(s["form"])
		var wname := String(WEAPON_CN.get(String(s["weapon"]), "脉冲"))
		stats_l.text = "机体 %d\n护盾 %d\n速度 %d\n炸弹 %d\n武器 %s" % [int(s["hull"]), int(s["shield"]), int(s["speed"]), int(s["bombs"]), wname]
		sel_l.text = "已选择" if i == int(main.selected_ship) else ""
		name_l.add_theme_color_override("font_color", COL_CYAN if i == int(main.selected_ship) else COL_TEXT)


func _update_upgrade() -> void:
	var key := ""
	for u in main.upgrade_choices:
		key += String(u["id"]) + ","
	if key != _last_upgrade_key:
		_last_upgrade_key = key
		for i in range(upgrade_cards.size()):
			var card: Dictionary = upgrade_cards[i]
			var card_btn: Button = card["button"]
			var name_l: Label = card["name"]
			var desc_l: Label = card["desc"]
			if i < main.upgrade_choices.size():
				var u: Dictionary = main.upgrade_choices[i]
				card_btn.visible = true
				name_l.text = String(u["name"])
				desc_l.text = String(u["desc"])
			else:
				card_btn.visible = false
	up_sub_label.text = "第 %d 关完成 · 下一关：%s" % [int(main.stage_index) + 1, _next_stage_name()]
	var p: Dictionary = main.player
	up_fixed_label.text = "固定补给：机体 +2 · 炸弹 +1    当前机体 %d · 炸弹 %d" % [int(p["hull"]), int(p["bombs"])]


func _next_stage_name() -> String:
	var idx := int(main.stage_index) + 1
	if idx >= 0 and idx < STAGE_NAMES.size():
		return String(STAGE_NAMES[idx])
	return "终局"


func _update_gameover() -> void:
	gs_score_label.text = "总分 %06d" % main.total_score
	gs_stats_label.text = "击杀 %d · 擦弹 %d · 到达第 %d 关" % [main.total_kills, main.total_graze, int(main.stage_index) + 1]
	continue_button.text = "续关  C（剩余 %d）" % main.continues
	continue_button.disabled = main.continues <= 0
	gs_hint.text = "续关后分数 ×0.65 · 剩余续关 %d 次" % main.continues


func _update_victory() -> void:
	vic_score_label.text = "总分 %06d" % main.total_score
	if main.trial:
		vic_stats_label.text = "击杀 %d · 擦弹 %d · 通关 1 关" % [main.total_kills, main.total_graze]
		vic_sub_label.text = "验收模式完成 · %s" % main.stage_title()
	else:
		vic_stats_label.text = "击杀 %d · 擦弹 %d · 通关 5 关" % [main.total_kills, main.total_graze]
		vic_sub_label.text = "五关远征完成 · %s" % main.stage_title()


# ---------------------------------------------------------------------------
# Button handlers
# ---------------------------------------------------------------------------

func _on_ship_card(index: int) -> void:
	if main.mode == "hangar":
		main.select_ship_to(index)


func _on_sortie() -> void:
	if main.mode == "hangar":
		main.start_sortie(false)


func _on_trial() -> void:
	if main.mode == "hangar":
		main.start_sortie(true)


func _on_resume() -> void:
	if main.mode == "paused":
		main.toggle_pause()


func _on_hangar() -> void:
	if main.mode == "paused" or main.mode == "gameover" or main.mode == "victory":
		main.return_hangar()


func _on_continue() -> void:
	if main.mode == "gameover":
		main.continue_run()


func _on_upgrade_card(index: int) -> void:
	if main.mode == "upgrade":
		main.choose_upgrade(index)
