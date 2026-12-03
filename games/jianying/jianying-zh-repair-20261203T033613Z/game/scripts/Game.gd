extends Node2D
## 借影 · 主状态机与战斗模拟
## 标题 → 序幕 → 三折皮影对决 → 尾声选择 → 结局 / 失败重试。
## 所有 data-game-state 字段均来自这里的真实对局状态。

const UiFont := preload("res://scripts/UiFont.gd")

const VIEW_W := 1280.0
const VIEW_H := 720.0
const STAGE_X := 40.0
const WORLD_W := 1200.0
const FLOOR_Y := 560.0
const HERO_SPEED := 260.0
const GUN_TIP_BIG := 173.0
const GUN_TIP_SMALL := 138.0
const OIL_MAX := 100.0
const WICK_MAX := 235.0

const ACTS := [
	{
		"name": "借灯", "line": "腕线", "thread": 750.0, "seal": 563.0, "start": 205.0,
		"has_foe": false, "foe": "", "armor": 0, "enemy_x": 0.0, "range": 0.0,
		"moves": [], "enemy_name": "", "wind_bonus": 0.0
	},
	{
		"name": "夺声", "line": "喉线", "thread": 900.0, "seal": 713.0, "start": 563.0,
		"has_foe": true, "foe": "blade", "armor": 2, "enemy_x": 1010.0, "range": 146.0,
		"moves": ["sweep", "thrust", "thrust"], "enemy_name": "刀手", "wind_bonus": 0.0
	},
	{
		"name": "还名", "line": "心线", "thread": 985.0, "seal": 798.0, "start": 713.0,
		"has_foe": true, "foe": "general", "armor": 3, "enemy_x": 1060.0, "range": 177.0,
		"moves": ["sweep", "thrust", "heavy"], "enemy_name": "黑将军", "wind_bonus": 0.28
	}
]

const WIND := {"sweep": 0.97, "thrust": 0.83, "heavy": 1.12}
const RECOVER := {"sweep": 1.13, "thrust": 1.05, "heavy": 1.27}
const MOVE_LABEL := {"sweep": "横扫", "thrust": "直刺", "heavy": "重砸"}

const PROLOGUE := [
	"散场之后，后台只剩一盏将熄的油灯。",
	"师父被三根红线缚在幕布之后，皮影将散。",
	"阿照，学徒，捧起师父留下的长枪。",
	"三折之内，挑断红线，还师父一个名。"
]

const ACT_END := {
	"act0-end": [
		"腕线断了，师父的手腕松开一线。",
		"台下没有人喝彩，只有灯焰轻轻一颤。",
		"账本上添了一笔：断腕线，得戏钱四枚。",
		"阿照把枪尖压低，走向下一根红线。"
	],
	"act1-end": [
		"喉线断了，刀手退进侧幕，声音回到台上。",
		"师父的喉咙动了一下，像要唱，却没有出声。",
		"账本上再添一笔：断喉线，得戏钱六枚。",
		"还剩最后一根——缠在心口的心线。"
	],
	"act2-end": [
		"心线断了，黑将军的皮甲碎成三片。",
		"师父缓缓抬头，把最后一句唱词交给阿照。",
		"三折已满，灯还亮着。台下两处去处。",
		"左边是灯盏，右边是幕口。由你落款。"
	]
}

# ---------- 场景引用 ----------
var stage = null
var hud = null
var audio = null

# ---------- 可发布状态 ----------
var scene := "title"
var act := 0
var state := "play"
var paused := false
var hp := 5
var max_hp := 5
var oil := 100.0
var wick := 235.0
var shadow := "small"
var charging := false
var enemy := "none"
var enemy_hp := 0
var thread := "intact"
var hero_x := 205.0
var parries := 0
var hits := 0
var retries := 0
var scene_id := ""
var ending := ""

# ---------- 扩展统计 ----------
var dodges := 0
var attacks := 0
var supplies := 0
var supplies_used := false
var score := 0
var death_reason := ""
var feedback := ""

# ---------- 战斗计时 ----------
var facing := 1
var charge_t := 0.0
var guard_held := false
var guard_time := 0.0
var invuln := 0.0
var dodge_cd := 0.0
var dodge_timer := 0.0
var dodge_dir := 1.0
var wick_active := false

var attack_kind := ""
var attack_t := 0.0
var attack_total := 0.0
var attack_from := 0.0
var attack_to := 0.0
var attack_resolved := false
var last_move := ""

var enemy_timer := 0.0
var enemy_move := ""
var enemy_move_idx := 0
var mimic_timer := 0.0
var mimic_pending := false
var mimic_label := ""

var cut_timer := 0.0
var feedback_timer := 0.0
var time := 0.0

# ---------- 剧情 ----------
var story_lines: Array = []
var story_index := 0

# ---------- 粒子 ----------
var particles: Array = []

var _last_payload := ""
var _publish_queued := false


func _ready() -> void:
	# 先装中文字体，再创建任何会绘制文字的节点，保证首帧标题就有字形。
	UiFont.install()

	stage = preload("res://scripts/StageView.gd").new()
	stage.name = "Stage"
	stage.game = self
	add_child(stage)

	var layer := CanvasLayer.new()
	layer.name = "HudLayer"
	add_child(layer)
	hud = preload("res://scripts/Hud.gd").new()
	hud.name = "Hud"
	hud.game = self
	hud.position = Vector2.ZERO
	hud.size = Vector2(VIEW_W, VIEW_H)
	hud.mouse_filter = Control.MOUSE_FILTER_IGNORE
	hud.theme = UiFont.make_theme()
	layer.add_child(hud)

	audio = preload("res://scripts/AudioSynth.gd").new()
	audio.name = "AudioSynth"
	add_child(audio)

	_reset_run()
	_publish_now()


func _reset_run() -> void:
	scene = "title"
	act = 0
	state = "play"
	paused = false
	hp = 5
	max_hp = 5
	oil = OIL_MAX
	wick = WICK_MAX
	shadow = "small"
	charging = false
	enemy = "none"
	enemy_hp = 0
	thread = "intact"
	hero_x = 205.0
	parries = 0
	hits = 0
	retries = 0
	scene_id = ""
	ending = ""
	dodges = 0
	attacks = 0
	supplies = 0
	supplies_used = false
	score = 0
	death_reason = ""
	feedback = ""
	facing = 1
	charge_t = 0.0
	guard_held = false
	guard_time = 0.0
	invuln = 0.0
	dodge_cd = 0.0
	dodge_timer = 0.0
	wick_active = false
	attack_kind = ""
	last_move = ""
	enemy_timer = 0.0
	enemy_move = ""
	enemy_move_idx = 0
	mimic_timer = 0.0
	mimic_pending = false
	story_lines = []
	story_index = 0
	particles.clear()
	feedback_timer = 0.0


# =========================================================
# 主循环
# =========================================================

func _process(delta: float) -> void:
	var dt := minf(delta, 0.1)
	time += dt

	if feedback_timer > 0.0:
		feedback_timer -= dt
		if feedback_timer <= 0.0:
			feedback = ""

	if not paused:
		if scene == "fight":
			_process_fight(dt)
		elif scene == "story" and state == "choice":
			_process_choice(dt)
		_process_particles(dt)

	_publish_now()
	if stage:
		stage.queue_redraw()
	if hud:
		_ensure_hud_theme()
		hud.queue_redraw()


## 字体若因注入/导入时序晚到（UiFont 每秒重试一次），HUD 主题也随之收敛到
## 同一份随包中文字体；HUD 的所有 _draw 文本始终经 UiFont.get_font() 取字形。
func _ensure_hud_theme() -> void:
	if hud == null:
		return
	var f: Font = UiFont.get_font()
	if f == null:
		return
	if hud.theme == null or hud.theme.default_font != f:
		hud.theme = UiFont.make_theme()


func _process_fight(delta: float) -> void:
	if state == "dead":
		return

	if state == "cut":
		cut_timer -= delta
		if cut_timer <= 0.0:
			_enter_act_end_story()
		return

	if state != "play":
		return

	# 计时器
	if invuln > 0.0:
		invuln = maxf(0.0, invuln - delta)
	if dodge_cd > 0.0:
		dodge_cd = maxf(0.0, dodge_cd - delta)
	if charging:
		charge_t += delta
	if guard_held:
		guard_time += delta
	if mimic_timer > 0.0:
		mimic_timer -= delta
		if mimic_timer <= 0.0 and mimic_pending:
			mimic_pending = false
			if state == "play":
				feedback = "学招·直刺，回身刺中！"
				_feedback_timer()
				audio.play_sfx("hurt")
				_take_hit(1, "被自己的招法学了")
				if state != "play":
					return

	# 灯油与灯气
	if act > 0:
		if wick_active:
			wick -= delta
			if wick <= 0.0:
				wick = 0.0
				_die("灯油烧尽")
				return
		if shadow == "big":
			oil = maxf(0.0, oil - 3.8 * delta)
		else:
			oil = minf(OIL_MAX, oil + 9.0 * delta)
	else:
		oil = OIL_MAX
		wick = WICK_MAX

	_process_movement(delta)
	_process_attack(delta)
	if state != "play":
		return
	_process_enemy(delta)


func _process_choice(delta: float) -> void:
	var dir := _move_axis()
	if dir != 0.0:
		facing = 1 if dir > 0.0 else -1
		hero_x = clampf(hero_x + dir * HERO_SPEED * delta, 60.0, 1140.0)


func _move_axis() -> float:
	var dir := 0.0
	if Input.is_key_pressed(KEY_LEFT) or Input.is_key_pressed(KEY_A):
		dir -= 1.0
	if Input.is_key_pressed(KEY_RIGHT) or Input.is_key_pressed(KEY_D):
		dir += 1.0
	return dir


func _process_movement(delta: float) -> void:
	if dodge_timer > 0.0:
		hero_x = clampf(hero_x + dodge_dir * 520.0 * delta, 60.0, 1140.0)
		dodge_timer -= delta
		return

	var dir := _move_axis()
	if dir == 0.0:
		return
	facing = 1 if dir > 0.0 else -1
	var nx := hero_x + dir * HERO_SPEED * delta
	# 第一折金印吸附：进入 563±20 即停在 563
	if act == 0 and scene == "fight":
		if dir > 0.0 and hero_x < 563.0 and nx >= 543.0:
			nx = 563.0
		elif dir > 0.0 and absf(hero_x - 563.0) < 0.01:
			nx = 563.0
	hero_x = clampf(nx, 60.0, 1140.0)


# =========================================================
# 玩家出枪
# =========================================================

func _begin_charge() -> void:
	if charging:
		return
	charging = true
	charge_t = 0.0
	wick_active = true


func _release_attack() -> void:
	if not charging:
		return
	charging = false
	if scene != "fight" or state != "play" or paused:
		return
	var kind := "up" if charge_t >= 0.30 else "thrust"
	_start_attack(kind)


func _start_attack(kind: String) -> void:
	attack_kind = kind
	attack_t = 0.0
	attack_total = 0.54 if kind == "up" else 0.38
	attack_from = 0.10 if kind == "up" else 0.075
	attack_to = 0.31 if kind == "up" else 0.235
	attack_resolved = false
	attacks += 1
	audio.play_sfx("thrust")

	# 第 3 折：将军学招，连续同一招会被仿招反击
	if act == 2 and enemy_hp > 0 and last_move == kind and not mimic_pending:
		mimic_pending = true
		mimic_timer = 0.45
		mimic_label = "直刺" if kind == "thrust" else "重砸"
		feedback = "学招·" + mimic_label + "！"
		_feedback_timer()
	last_move = kind


func _process_attack(delta: float) -> void:
	if attack_kind == "":
		return
	attack_t += delta
	var tip := hero_x + (GUN_TIP_BIG if shadow == "big" else GUN_TIP_SMALL)

	if not attack_resolved and attack_t >= attack_from:
		attack_resolved = true
		# 命中敌人
		if enemy_hp > 0 and absf(float(ACTS[act]["enemy_x"]) - tip) < 62.0:
			if enemy == "recover" or enemy == "stun":
				_break_armor()
			else:
				feedback = "铁甲未卸，枪被架开"
				_feedback_timer()
				audio.play_sfx("guard")
		# 断线
		if attack_kind == "up" and shadow == "big":
			var thread_x: float = float(ACTS[act]["thread"])
			if absf(tip - thread_x) < 46.0 and (act == 0 or enemy_hp <= 0):
				_cut_thread()
				return

	if attack_t >= attack_total:
		attack_kind = ""
		attack_resolved = false


func _break_armor() -> void:
	enemy_hp -= 1
	enemy = "stun"
	enemy_timer = 0.6
	audio.play_sfx("parry")
	_spawn_particles(float(ACTS[act]["enemy_x"]) + STAGE_X, FLOOR_Y - 170.0, Color(1.0, 0.88, 0.55), 19)
	stage.add_shake(5.0)
	if enemy_hp <= 0:
		enemy_hp = 0
		enemy = "stun"
		enemy_timer = 999.0
		feedback = "铁甲尽卸，金印亮了"
	else:
		feedback = "破甲！还剩 %d 片" % enemy_hp
	_feedback_timer()


func _cut_thread() -> void:
	thread = "cut"
	state = "cut"
	cut_timer = 0.85
	charging = false
	attack_kind = ""
	attack_resolved = false
	feedback = "红线断了"
	_feedback_timer()
	audio.play_sfx("thread")
	_spawn_particles(float(ACTS[act]["thread"]) + STAGE_X, FLOOR_Y - 230.0, Color(0.78, 0.13, 0.12), 29)
	stage.add_shake(4.0)


# =========================================================
# 敌人
# =========================================================

func _process_enemy(delta: float) -> void:
	if act == 0 or enemy_hp <= 0 and enemy == "none":
		return
	if enemy_hp <= 0 and enemy != "stun":
		return
	enemy_timer -= delta
	var dist := absf(float(ACTS[act]["enemy_x"]) - hero_x)
	match enemy:
		"idle":
			if enemy_timer <= 0.0:
				if dist <= float(ACTS[act]["range"]):
					_enemy_begin_wind()
				else:
					enemy_timer = 0.48
		"wind":
			if enemy_timer <= 0.0:
				enemy = "active"
				enemy_timer = 0.22
				_resolve_enemy_attack()
		"active":
			if enemy_timer <= 0.0:
				enemy = "recover"
				enemy_timer = _recover_time()
		"recover":
			if enemy_timer <= 0.0:
				if enemy_hp > 0:
					enemy = "idle"
					enemy_timer = 0.48
				else:
					enemy = "stun"
					enemy_timer = 999.0
		"stun":
			if enemy_hp > 0 and enemy_timer <= 0.0:
				enemy = "idle"
				enemy_timer = 0.48


func _enemy_begin_wind() -> void:
	var moves: Array = ACTS[act]["moves"]
	if moves.is_empty():
		return
	enemy_move = moves[enemy_move_idx % moves.size()]
	enemy_move_idx += 1
	enemy = "wind"
	enemy_timer = float(WIND[enemy_move]) + float(ACTS[act]["wind_bonus"])
	audio.play_sfx("warning")
	if enemy_move == "heavy":
		audio.play_sfx("warning")


func _recover_time() -> float:
	if act == 2:
		return 2.6
	return float(RECOVER[enemy_move])


func _resolve_enemy_attack() -> void:
	var dist := absf(float(ACTS[act]["enemy_x"]) - hero_x)
	if dist > float(ACTS[act]["range"]) + 40.0:
		feedback = "%s落空，敌人收势" % MOVE_LABEL.get(enemy_move, "招式")
		_feedback_timer()
		return

	if enemy_move == "sweep":
		if shadow == "small":
			feedback = "小影贴地，横扫从头顶掠过"
			_feedback_timer()
			return
		if invuln > 0.0:
			dodges += 1
			feedback = "闪步让过横扫"
			_feedback_timer()
			return
		_take_hit(1, "横扫扫中")

	elif enemy_move == "thrust":
		if invuln > 0.0:
			dodges += 1
			feedback = "闪步让过直刺"
			_feedback_timer()
			return
		if guard_held and guard_time <= 0.32:
			parries += 1
			enemy = "stun"
			enemy_timer = 2.6 if act == 2 else 1.6
			feedback = "振刀！敌人僵直"
			_feedback_timer()
			audio.play_sfx("parry")
			_spawn_particles(hero_x + STAGE_X + 40.0, FLOOR_Y - 180.0, Color(1.0, 0.9, 0.6), 19)
			stage.add_shake(3.0)
			return
		if guard_held:
			oil = maxf(0.0, oil - 12.0)
			feedback = "架得早了，只挡下刀锋，灯气 −12"
			_feedback_timer()
			audio.play_sfx("guard")
			return
		_take_hit(1, "直刺贯身")

	elif enemy_move == "heavy":
		if invuln > 0.0:
			dodges += 1
			feedback = "闪步避开重砸"
			_feedback_timer()
			return
		_take_hit(2, "重砸落台")


func _take_hit(dmg: int, reason: String) -> void:
	if invuln > 0.0:
		return
	hp = maxi(0, hp - dmg)
	hits += dmg
	invuln = 0.92
	feedback = reason + "，心火 −%d" % dmg
	_feedback_timer()
	audio.play_sfx("hurt")
	stage.add_shake(6.0)
	_spawn_particles(hero_x + STAGE_X, FLOOR_Y - 160.0, Color(0.56, 0.13, 0.14), 22)
	if hp <= 0:
		state = "dead"
		death_reason = reason
		charging = false
		attack_kind = ""
		guard_held = false
		enemy = "idle"
		audio.play_sfx("fail")


func _die(reason: String) -> void:
	hp = maxi(0, hp)
	state = "dead"
	death_reason = reason
	charging = false
	attack_kind = ""
	guard_held = false
	enemy = "idle"
	feedback = reason
	_feedback_timer()
	audio.play_sfx("fail")


# =========================================================
# 输入
# =========================================================

func _unhandled_input(event: InputEvent) -> void:
	if event is InputEventMouseButton:
		if event.pressed and event.button_index == MOUSE_BUTTON_LEFT:
			_handle_click(event.position)
		return

	if event is InputEventKey:
		var kc: int = event.keycode
		if kc == 0:
			kc = event.physical_keycode
		if event.echo:
			return
		if event.pressed:
			_on_key_down(kc)
		else:
			_on_key_up(kc)


func _on_key_down(kc: int) -> void:
	# 标题
	if scene == "title":
		if kc == KEY_SPACE or kc == KEY_ENTER:
			_start_game()
		return

	# 结局
	if scene == "ending":
		if kc == KEY_SPACE or kc == KEY_ENTER:
			_start_game()
		return

	# 失败
	if scene == "fight" and state == "dead":
		if kc == KEY_SPACE or kc == KEY_ENTER:
			_restart_act()
			return

	# 幕间
	if kc == KEY_ESCAPE:
		if scene == "fight" and state != "dead":
			paused = not paused
			if paused:
				guard_held = false
				charging = false
			audio.play_sfx("move")
		return

	if paused:
		return

	# 台词
	if scene == "story" and state == "play":
		if kc == KEY_SPACE or kc == KEY_ENTER:
			_advance_story()
		return

	# 尾声选择
	if scene == "story" and state == "choice":
		if kc == KEY_J:
			_try_choice()
		return

	if scene != "fight" or state != "play":
		return

	wick_active = true
	match kc:
		KEY_J:
			_begin_charge()
		KEY_K:
			guard_held = true
			guard_time = 0.0
		KEY_L:
			_toggle_shadow()
		KEY_Q:
			_stance()
		KEY_E:
			_use_supply()
		KEY_SPACE:
			_start_dodge()


func _on_key_up(kc: int) -> void:
	if kc == KEY_J and charging:
		_release_attack()
	if kc == KEY_K:
		guard_held = false
		guard_time = 0.0


func _handle_click(pos: Vector2) -> void:
	if scene == "title":
		if _in_rect(pos, 500, 470, 280, 56):
			_start_game()
		elif _in_rect(pos, 500, 540, 280, 56):
			_start_continue()
		return

	if paused:
		if _in_rect(pos, 500, 380, 280, 56):
			paused = false
		elif _in_rect(pos, 500, 450, 280, 56):
			_back_to_title()
		return

	if scene == "fight" and state == "dead":
		if _in_rect(pos, 500, 410, 280, 56):
			_restart_act()
		elif _in_rect(pos, 500, 480, 280, 56):
			_back_to_title()
		return

	if scene == "ending":
		if _in_rect(pos, 500, 470, 280, 56):
			_start_game()
		elif _in_rect(pos, 500, 540, 280, 56):
			_back_to_title()
		return

	if scene == "story" and state == "play":
		if pos.y > 430.0:
			_advance_story()


func _in_rect(pos: Vector2, x: float, y: float, w: float, h: float) -> bool:
	return pos.x >= x and pos.x <= x + w and pos.y >= y and pos.y <= y + h


# =========================================================
# 玩家操作
# =========================================================

func _toggle_shadow() -> void:
	if shadow == "small":
		if oil < 15.0:
			feedback = "灯气不足，放不了大影"
			_feedback_timer()
			return
		shadow = "big"
		feedback = "大影：枪势更长，灯气渐耗"
		audio.play_sfx("lamp")
	else:
		shadow = "small"
		feedback = "小影：贴身闪避，灯气回涨"
		audio.play_sfx("move")
	_feedback_timer()


func _stance() -> void:
	oil = minf(OIL_MAX, oil + 30.0)
	feedback = "身段回灯，灯气 +30"
	_feedback_timer()
	audio.play_sfx("lamp")


func _use_supply() -> void:
	if supplies_used:
		feedback = "本折灯芯已换过"
		_feedback_timer()
		return
	supplies_used = true
	supplies += 1
	wick = minf(WICK_MAX, wick + 40.0)
	oil = minf(OIL_MAX, oil + 48.0)
	feedback = "换灯芯：灯油 +40 秒，灯气 +48"
	_feedback_timer()
	audio.play_sfx("lamp")


func _start_dodge() -> void:
	if dodge_cd > 0.0 or dodge_timer > 0.0:
		return
	var dir := _move_axis()
	if dir == 0.0:
		dir = -float(facing)
	dodge_dir = dir
	dodge_timer = 0.21
	invuln = maxf(invuln, 0.26)
	dodge_cd = 0.78
	feedback = "闪步"
	_feedback_timer()
	audio.play_sfx("move")


# =========================================================
# 流程
# =========================================================

func _start_game() -> void:
	_reset_run()
	_start_story(PROLOGUE, "prologue")


func _start_continue() -> void:
	_reset_run()
	hp = max_hp
	hero_x = float(ACTS[2]["start"])
	_enter_fight(2)
	feedback = "续演：直入还名折"
	_feedback_timer()


func _start_story(lines: Array, id: String) -> void:
	scene = "story"
	state = "play"
	paused = false
	scene_id = id
	story_lines = lines
	story_index = 0
	thread = "intact"
	enemy = "none"
	enemy_hp = 0
	oil = OIL_MAX
	wick = WICK_MAX
	shadow = "small"
	charging = false
	ending = ""
	feedback = ""


func _advance_story() -> void:
	if story_lines.is_empty():
		_finish_story()
		return
	story_index += 1
	audio.play_sfx("move")
	if story_index >= story_lines.size():
		_finish_story()


func _finish_story() -> void:
	match scene_id:
		"prologue":
			_enter_fight(0)
		"act0-end":
			_enter_fight(1)
		"act1-end":
			_enter_fight(2)
		"act2-end":
			_enter_choice()
		_:
			_back_to_title()


func _enter_fight(a: int) -> void:
	act = a
	scene = "fight"
	state = "play"
	paused = false
	scene_id = ""
	ending = ""
	thread = "intact"
	enemy_hp = int(ACTS[a]["armor"])
	enemy = "none" if not bool(ACTS[a]["has_foe"]) else "idle"
	enemy_timer = 0.48
	enemy_move = ""
	enemy_move_idx = 0
	mimic_timer = 0.0
	mimic_pending = false
	last_move = ""
	attack_kind = ""
	attack_resolved = false
	charging = false
	guard_held = false
	guard_time = 0.0
	invuln = 0.0
	dodge_cd = 0.0
	dodge_timer = 0.0
	shadow = "small"
	oil = OIL_MAX
	wick = WICK_MAX
	wick_active = false
	supplies_used = false
	hero_x = clampf(hero_x, 60.0, 1140.0)
	feedback = ""
	audio.play_sfx("clear" if a > 0 else "move")


func _enter_act_end_story() -> void:
	var id := "act%d-end" % act
	scene = "story"
	state = "play"
	paused = false
	scene_id = id
	story_lines = ACT_END.get(id, ["红线断了。"])
	story_index = 0
	thread = "cut"
	enemy = "none"
	enemy_hp = 0
	oil = OIL_MAX
	wick = WICK_MAX
	wick_active = false
	charging = false
	guard_held = false
	attack_kind = ""
	feedback = ""
	audio.play_sfx("clear")


func _enter_choice() -> void:
	act = 3
	scene = "story"
	state = "choice"
	paused = false
	scene_id = "epilogue"
	ending = ""
	thread = "cut"
	enemy = "none"
	enemy_hp = 0
	oil = OIL_MAX
	wick = WICK_MAX
	charging = false
	feedback = "走到左灯盏或右幕口，按 J 落款"
	_feedback_timer()


func _try_choice() -> void:
	if hero_x < 300.0:
		ending = "lamp"
		_enter_ending()
	elif hero_x > 900.0:
		ending = "open"
		_enter_ending()
	else:
		feedback = "再走近些：左灯盏，或右幕口"
		_feedback_timer()


func _enter_ending() -> void:
	scene = "ending"
	state = "play"
	paused = false
	scene_id = "ending"
	score = maxi(1, 600 + 20 * parries + 10 * dodges - 35 * hits - 30 * supplies)
	feedback = ""
	audio.play_sfx("clear")


func _restart_act() -> void:
	retries += 1
	hp = max_hp
	state = "play"
	death_reason = ""
	thread = "intact"
	oil = OIL_MAX
	wick = WICK_MAX
	wick_active = false
	charging = false
	guard_held = false
	guard_time = 0.0
	invuln = 0.0
	dodge_cd = 0.0
	dodge_timer = 0.0
	attack_kind = ""
	attack_resolved = false
	mimic_timer = 0.0
	mimic_pending = false
	shadow = "small"
	supplies_used = false
	hero_x = float(ACTS[act]["start"]) if act < 3 else 300.0
	enemy_timer = 0.48
	enemy_move = ""
	enemy_move_idx = 0
	if act < 3:
		if enemy_hp <= 0 and bool(ACTS[act]["has_foe"]):
			enemy = "stun"
			enemy_timer = 999.0
		else:
			enemy = "none" if not bool(ACTS[act]["has_foe"]) else "idle"
	feedback = "重新登台"
	_feedback_timer()


func _back_to_title() -> void:
	_reset_run()


# =========================================================
# 状态发布
# =========================================================

func goal_text() -> String:
	if scene == "story":
		if state == "choice":
			return "尾声：左灯盏或右幕口，按 J 落款"
		return "台词：空格继续"
	if scene == "ending":
		return "结局"
	if scene == "title":
		return "散场之后，三折断线"
	if act == 0:
		if absf(hero_x - 563.0) > 20.0:
			return "走近红线"
		if shadow == "small":
			return "移灯放大枪影"
		if charging:
			return "蓄满上挑，松手断线"
		return "站到金印上，按住 J 蓄满"
	if enemy_hp > 0:
		return "破甲：敌收势时出枪（甲 %d）" % enemy_hp
	if absf(hero_x - float(ACTS[act]["seal"])) > 20.0:
		return "金印已亮，站上金印"
	if shadow == "small":
		return "移灯，放大枪影"
	return "按住 J 蓄满上挑，断线"


func state_json() -> String:
	return '{"scene":"%s","act":%d,"state":"%s","paused":%s,"hp":%d,"max_hp":%d,"oil":%d,"wick":%d,"shadow":"%s","charging":%s,"enemy":"%s","enemy_hp":%d,"thread":"%s","hero_x":%d,"parries":%d,"hits":%d,"retries":%d,"scene_id":"%s","ending":"%s"}' % [
		scene, act, state, str(paused).to_lower(), hp, max_hp,
		int(round(oil)), int(round(wick)), shadow, str(charging).to_lower(),
		enemy, enemy_hp, thread, int(round(hero_x)), parries, hits, retries,
		scene_id, ending
	]


func _publish_now() -> void:
	if not OS.has_feature("web"):
		return
	if stage == null:
		return
	var bounds: String = str(stage.get_bounds_json())
	var sprites: String = str(stage.get_sprites_json())
	var font_json: String = UiFont.status_json()
	var s: String = state_json()
	var payload := s + "|" + bounds + "|" + sprites + "|" + font_json
	if payload == _last_payload:
		return
	# 只有在确实把状态交给浏览器之后才缓存 payload。若桥在此帧尚未就绪，
	# 下一帧会重试，避免标题页的初始状态永远停在第 0 帧。
	if not Engine.has_singleton("JavaScriptBridge"):
		return
	var jsb = Engine.get_singleton("JavaScriptBridge")
	if jsb == null:
		return
	var js := "try{document.documentElement.dataset.gameState=" + JSON.stringify(s) + ";"
	js += "document.documentElement.dataset.gameBounds=" + JSON.stringify(bounds) + ";"
	js += "document.documentElement.dataset.gameSprites=" + JSON.stringify(sprites) + ";"
	js += "document.documentElement.dataset.gameFont=" + JSON.stringify(font_json) + ";}catch(e){}"
	jsb.eval(js, true)
	_last_payload = payload


func _feedback_timer() -> void:
	feedback_timer = 2.2


# =========================================================
# 粒子与音效
# =========================================================

func _spawn_particles(px: float, py: float, color: Color, count: int) -> void:
	for i in range(count):
		var ang := randf() * TAU
		var spd := randf_range(60.0, 260.0)
		particles.append({
			"pos": Vector2(px, py),
			"vel": Vector2(cos(ang), sin(ang)) * spd + Vector2(0.0, -60.0),
			"life": randf_range(0.4, 0.9),
			"max": 0.9,
			"size": randf_range(1.5, 4.5),
			"color": color
		})


func _process_particles(delta: float) -> void:
	var alive: Array = []
	for p in particles:
		p["life"] = float(p["life"]) - delta
		if p["life"] <= 0.0:
			continue
		p["pos"] = p["pos"] + p["vel"] * delta
		p["vel"] = p["vel"] + Vector2(0.0, 320.0) * delta
		alive.append(p)
	particles = alive
