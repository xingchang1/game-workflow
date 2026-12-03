extends Control
## HUD、标题、台词、幕间、失败与结局界面。
## 所有数值都读取 Game 的真实状态，不保存独立副本。

const GOLD := Color(1.0, 0.85, 0.53)
const BONE := Color(0.94, 0.88, 0.76)
const DIM := Color(0.72, 0.66, 0.56)
const RED := Color(0.78, 0.28, 0.22)
const INK := Color(0.075, 0.06, 0.08)

const ACT_NAMES := ["借灯", "夺声", "还名"]

const UiFont := preload("res://scripts/UiFont.gd")

var game = null


func _draw() -> void:
	if game == null:
		return
	# 所有 HUD / 标题 / 台词 / 按钮文字都使用随包中文字体。
	var f: Font = UiFont.get_font()
	if game.scene == "title":
		_draw_title(f)
		return
	if game.scene == "ending":
		_draw_ending(f)
		return

	_draw_topbar(f)
	_draw_status(f)
	_draw_bottom(f)

	if game.scene == "story":
		if game.state == "choice":
			_draw_choice(f)
		else:
			_draw_story(f)
	elif game.scene == "fight" and game.state == "dead":
		_draw_dead(f)

	if game.paused:
		_draw_pause(f)


# =========================================================
# HUD
# =========================================================

func _act_label() -> String:
	if int(game.act) >= 3:
		return "尾声 · 由你落款"
	return "第 %d 折 · %s" % [int(game.act) + 1, ACT_NAMES[int(game.act)]]


func _draw_topbar(f: Font) -> void:
	draw_rect(Rect2(0, 0, 1280, 56), Color(0.055, 0.045, 0.065, 0.92))
	draw_line(Vector2(0, 56), Vector2(1280, 56), Color(0.83, 0.66, 0.38, 0.45), 1.5)

	if game.scene == "fight" or game.scene == "story":
		draw_string(f, Vector2(24, 36), _act_label(), HORIZONTAL_ALIGNMENT_LEFT, 460, 22, GOLD)
	else:
		draw_string(f, Vector2(24, 36), "借影", HORIZONTAL_ALIGNMENT_LEFT, 460, 22, GOLD)

	var goal: String = game.goal_text()
	draw_string(f, Vector2(440, 35), goal, HORIZONTAL_ALIGNMENT_CENTER, 400, 19, BONE)

	var wick_s := int(ceil(float(game.wick)))
	var mm := wick_s / 60
	var ss := wick_s % 60
	var wick_text := "灯油 %02d:%02d" % [mm, ss]
	var wick_col := RED if wick_s < 30 else DIM
	if int(game.act) == 0 and game.scene == "fight":
		wick_text = "灯油 练习"
		wick_col = DIM
	draw_string(f, Vector2(980, 35), wick_text, HORIZONTAL_ALIGNMENT_RIGHT, 280, 19, wick_col)


func _draw_status(f: Font) -> void:
	# 状态条底色：把 心火/灯气 从舞台插画上分离出来，保证小字号也清晰可读。
	draw_rect(Rect2(0, 56, 1280, 44), Color(0.055, 0.045, 0.065, 0.62))
	draw_line(Vector2(0, 100), Vector2(1280, 100), Color(0.83, 0.66, 0.38, 0.16), 1.0)

	# 心火
	draw_string(f, Vector2(24, 95), "心火", HORIZONTAL_ALIGNMENT_LEFT, 62, 22, Color(1.0, 0.93, 0.82))
	for i in range(int(game.max_hp)):
		var cx := 84.0 + i * 26.0
		var cy := 84.0
		var pts := PackedVector2Array([
			Vector2(cx, cy - 9), Vector2(cx + 9, cy), Vector2(cx, cy + 9), Vector2(cx - 9, cy)
		])
		if i < int(game.hp):
			draw_colored_polygon(pts, Color(0.88, 0.34, 0.26))
		else:
			draw_polyline(PackedVector2Array([pts[0], pts[1], pts[2], pts[3], pts[0]]),
				Color(0.55, 0.45, 0.40), 1.5, true)

	# 灯气
	draw_string(f, Vector2(220, 95), "灯气", HORIZONTAL_ALIGNMENT_LEFT, 58, 22, Color(1.0, 0.93, 0.82))
	draw_rect(Rect2(282, 78, 170, 14), Color(0.13, 0.10, 0.09, 0.92))
	draw_rect(Rect2(282, 78, 170.0 * clampf(float(game.oil) / 100.0, 0.0, 1.0), 14),
		Color(0.96, 0.72, 0.32) if game.shadow == "big" else Color(0.92, 0.80, 0.52))
	draw_rect(Rect2(282, 78, 170, 14), Color(0.80, 0.66, 0.42, 0.6), false, 1.0)
	draw_string(f, Vector2(460, 92), "%d" % int(round(game.oil)), HORIZONTAL_ALIGNMENT_LEFT, 40, 16, DIM)

	# 影态
	var shadow_text := "大影 · 枪势长，灯气耗" if game.shadow == "big" else "小影 · 贴地，灯气回"
	draw_string(f, Vector2(520, 92), shadow_text, HORIZONTAL_ALIGNMENT_LEFT, 300, 17,
		Color(0.98, 0.82, 0.55) if game.shadow == "big" else DIM)

	if game.scene == "fight" and int(game.act) > 0 and int(game.enemy_hp) > 0:
		draw_string(f, Vector2(830, 92), "敌甲 %d" % int(game.enemy_hp),
			HORIZONTAL_ALIGNMENT_LEFT, 120, 17, Color(0.85, 0.55, 0.42))


func _draw_bottom(f: Font) -> void:
	draw_rect(Rect2(0, 640, 1280, 80), Color(0.045, 0.038, 0.052, 0.90))
	draw_line(Vector2(0, 640), Vector2(1280, 640), Color(0.83, 0.66, 0.38, 0.30), 1.0)

	var msg: String = game.feedback
	if msg == "":
		if int(game.act) == 0 and game.scene == "fight":
			msg = "走近红线，按 L 移灯放大枪影，按住 J 蓄满再松手上挑"
		elif game.scene == "fight":
			msg = "敌人收势或僵直时出枪破甲；破甲后站上金印断线"
		else:
			msg = ""
	if msg != "":
		draw_string(f, Vector2(40, 676), msg, HORIZONTAL_ALIGNMENT_LEFT, 860, 18, BONE)

	draw_string(f, Vector2(890, 664), "J 出枪 0.3秒上挑 · K 架枪 · L 移灯",
		HORIZONTAL_ALIGNMENT_RIGHT, 350, 16, Color(0.90, 0.84, 0.72))
	draw_string(f, Vector2(890, 689), "空格+方向 闪步 · Q 回灯 · E 灯芯 · Esc 幕间",
		HORIZONTAL_ALIGNMENT_RIGHT, 350, 16, Color(0.90, 0.84, 0.72))


# =========================================================
# 标题
# =========================================================

func _draw_title(f: Font) -> void:
	draw_rect(Rect2(0, 0, 1280, 720), Color(0.035, 0.028, 0.045, 0.55))
	draw_rect(Rect2(0, 0, 1280, 130), Color(0.02, 0.02, 0.03, 0.55))
	draw_rect(Rect2(0, 590, 1280, 130), Color(0.02, 0.02, 0.03, 0.62))

	draw_string(f, Vector2(0, 268), "借影", HORIZONTAL_ALIGNMENT_CENTER, 1280, 94, GOLD)
	draw_string(f, Vector2(0, 318), "散场之后，三折断线", HORIZONTAL_ALIGNMENT_CENTER, 1280, 24, BONE)
	draw_line(Vector2(520, 344), Vector2(760, 344), Color(0.83, 0.45, 0.30, 0.7), 2.0)

	_button(Rect2(500, 470, 280, 56), "开始正篇", true)
	_button(Rect2(500, 540, 280, 56), "续演 · 还名折", false)

	draw_string(f, Vector2(0, 632), "←/→ 或 A/D 走位 · J 出枪 · K 架枪 · L 移灯 · 空格 闪步",
		HORIZONTAL_ALIGNMENT_CENTER, 1280, 17, DIM)
	draw_string(f, Vector2(0, 660), "台词按 空格 推进 · 失败后 空格 重新登台",
		HORIZONTAL_ALIGNMENT_CENTER, 1280, 15, Color(0.60, 0.55, 0.48))
	draw_string(f, Vector2(0, 692), "皮影戏 · 一局约五至十分钟", HORIZONTAL_ALIGNMENT_CENTER, 1280, 14,
		Color(0.52, 0.47, 0.42))


# =========================================================
# 台词
# =========================================================

func _draw_story(f: Font) -> void:
	draw_rect(Rect2(70, 380, 1140, 250), Color(0.045, 0.036, 0.05, 0.92))
	draw_rect(Rect2(70, 380, 1140, 250), Color(0.83, 0.66, 0.38, 0.45), false, 1.5)

	var line := ""
	var idx := int(game.story_index)
	if idx >= 0 and idx < game.story_lines.size():
		line = str(game.story_lines[idx])
	else:
		line = "……"

	draw_string(f, Vector2(110, 428), "旁白", HORIZONTAL_ALIGNMENT_LEFT, 200, 20, GOLD)
	draw_multiline_string(f, Vector2(110, 476), line, HORIZONTAL_ALIGNMENT_LEFT, 1040, 26, -1, BONE)

	var total: int = game.story_lines.size()
	var shown: int = mini(idx + 1, total)
	draw_string(f, Vector2(1000, 604), "%d / %d" % [shown, total],
		HORIZONTAL_ALIGNMENT_RIGHT, 170, 16, DIM)
	draw_string(f, Vector2(930, 604), "空格 继续", HORIZONTAL_ALIGNMENT_RIGHT, 100, 16, GOLD)

	# 本折奖赏
	if str(game.scene_id).begins_with("act"):
		var reward := "4"
		if str(game.scene_id).begins_with("act1"):
			reward = "6"
		elif str(game.scene_id).begins_with("act2"):
			reward = "8"
		draw_string(f, Vector2(70, 366), "本折收场 · 戏钱 +%s" % reward,
			HORIZONTAL_ALIGNMENT_LEFT, 500, 17, Color(0.88, 0.72, 0.44))


func _draw_choice(f: Font) -> void:
	draw_rect(Rect2(300, 628, 680, 54), Color(0.045, 0.036, 0.05, 0.92))
	draw_rect(Rect2(300, 628, 680, 54), Color(0.83, 0.66, 0.38, 0.45), false, 1.5)
	draw_string(f, Vector2(300, 662), "尾声 · 由你落款：左灯盏，或右幕口，按 J 选择",
		HORIZONTAL_ALIGNMENT_CENTER, 680, 19, BONE)


# =========================================================
# 幕间 / 失败
# =========================================================

func _draw_pause(f: Font) -> void:
	draw_rect(Rect2(0, 0, 1280, 720), Color(0.02, 0.015, 0.025, 0.72))
	draw_string(f, Vector2(0, 300), "幕 间", HORIZONTAL_ALIGNMENT_CENTER, 1280, 52, GOLD)
	draw_string(f, Vector2(0, 336), "台上暂时静场", HORIZONTAL_ALIGNMENT_CENTER, 1280, 18, DIM)
	_button(Rect2(500, 380, 280, 56), "继续登台", true)
	_button(Rect2(500, 450, 280, 56), "回封面", false)
	draw_string(f, Vector2(0, 536), "Esc 返回台上", HORIZONTAL_ALIGNMENT_CENTER, 1280, 16, DIM)


func _draw_dead(f: Font) -> void:
	draw_rect(Rect2(0, 0, 1280, 720), Color(0.03, 0.012, 0.016, 0.76))
	draw_string(f, Vector2(0, 286), "心 火 已 熄", HORIZONTAL_ALIGNMENT_CENTER, 1280, 56, Color(0.86, 0.34, 0.26))
	var reason := "灯油烧尽" if str(game.death_reason) == "灯油烧尽" else ("心火归零" if int(game.hp) <= 0 else "灯熄了")
	draw_string(f, Vector2(0, 328), reason + "，本折未能断线", HORIZONTAL_ALIGNMENT_CENTER, 1280, 20, DIM)
	draw_string(f, Vector2(0, 362), "重新登台：心火与灯油回满，已破的甲保留",
		HORIZONTAL_ALIGNMENT_CENTER, 1280, 16, Color(0.66, 0.58, 0.50))
	_button(Rect2(500, 410, 280, 56), "重新登台（空格）", true)
	_button(Rect2(500, 480, 280, 56), "回封面", false)


# =========================================================
# 结局
# =========================================================

func _draw_ending(f: Font) -> void:
	draw_rect(Rect2(600, 150, 660, 460), Color(0.055, 0.05, 0.065, 0.78))
	draw_rect(Rect2(600, 150, 660, 460), Color(0.83, 0.66, 0.38, 0.35), false, 1.5)

	var is_lamp := str(game.ending) == "lamp"
	var title := "结局 · 留灯" if is_lamp else "结局 · 开幕"
	var body := ""
	if is_lamp:
		body = "阿照吹熄台口的灯，把师父的皮影一层层收进木匣。\n明天没有戏，可灯还留着，火还温着。"
	else:
		body = "阿照推开右幕，晨光落在空台上。\n他替师父唱了第一句；台下没有人，只有风在听。"

	draw_string(f, Vector2(660, 220), title, HORIZONTAL_ALIGNMENT_LEFT, 560, 36, GOLD)
	draw_multiline_string(f, Vector2(660, 278), body, HORIZONTAL_ALIGNMENT_LEFT, 540, 21, -1, BONE)

	draw_string(f, Vector2(660, 386), "得分  %d" % int(game.score), HORIZONTAL_ALIGNMENT_LEFT, 300, 28, GOLD)
	draw_string(f, Vector2(660, 424), "还枪 %d 次 · 振刀 %d 次" % [int(game.attacks), int(game.parries)],
		HORIZONTAL_ALIGNMENT_LEFT, 520, 18, BONE)
	draw_string(f, Vector2(660, 454), "闪避 %d 次 · 受伤 %d · 补给 %d · 重试 %d" % [
		int(game.dodges), int(game.hits), int(game.supplies), int(game.retries)
	], HORIZONTAL_ALIGNMENT_LEFT, 540, 16, DIM)
	draw_string(f, Vector2(660, 486), "三折已满，红线尽断。", HORIZONTAL_ALIGNMENT_LEFT, 540, 16, Color(0.72, 0.62, 0.48))

	_button(Rect2(500, 470, 280, 56), "重开第一折", true)
	_button(Rect2(500, 540, 280, 56), "回封面", false)
	draw_string(f, Vector2(0, 688), "空格 重开第一折", HORIZONTAL_ALIGNMENT_CENTER, 1280, 15, DIM)


# =========================================================
# 按钮
# =========================================================

func _button(rect: Rect2, label: String, primary: bool) -> void:
	var f: Font = UiFont.get_font()
	var fill := Color(0.30, 0.13, 0.11, 0.92) if primary else Color(0.10, 0.085, 0.09, 0.92)
	var edge := Color(0.96, 0.78, 0.42, 0.95) if primary else Color(0.62, 0.54, 0.44, 0.8)
	draw_rect(rect, fill)
	draw_rect(rect, edge, false, 2.0)
	var col := Color(1.0, 0.92, 0.74) if primary else Color(0.82, 0.76, 0.66)
	draw_string(f, Vector2(rect.position.x, rect.position.y + rect.size.y * 0.5 + 8.0),
		label, HORIZONTAL_ALIGNMENT_CENTER, rect.size.x, 20, col)
