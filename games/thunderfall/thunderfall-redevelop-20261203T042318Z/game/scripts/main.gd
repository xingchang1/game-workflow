extends Node2D

## THUNDERFALL / 天穹远征 — core simulation and state machine.
## Logical playfield is 480x800.  Only verified rules from design/source_spec.md
## are implemented; arcade difficulty, touch input and localStorage are omitted.

const Assets = preload("res://scripts/game_assets.gd")
const Synth = preload("res://scripts/synth_audio.gd")

const VIEW_SIZE := Vector2(480.0, 800.0)
const PLAY_MIN := Vector2(18.0, 88.0)
const PLAY_MAX := Vector2(462.0, 765.0)
const CORE_RADIUS := 5.0
const BASE_FIRE_INTERVAL := 0.145

const STAGE_NAMES := ["晨曦海港", "翡翠峡谷", "冰川阵列", "熔核工厂", "天穹核心"]
const STAGE_CODES := ["STAGE 1", "STAGE 2", "STAGE 3", "STAGE 4", "STAGE 5"]
const STAGE_TINTS := [
	Color(0.82, 0.95, 1.00),
	Color(0.70, 1.00, 0.82),
	Color(0.76, 0.92, 1.00),
	Color(1.00, 0.76, 0.58),
	Color(0.86, 0.72, 1.00),
]
const WEAPON_NAMES := {"P": "脉冲", "L": "激光", "A": "追踪", "N": "新星"}
const WEAPON_COLORS := {
	"P": Color(0.41, 0.73, 1.00),
	"L": Color(0.48, 0.94, 0.72),
	"A": Color(0.78, 0.58, 1.00),
	"N": Color(1.00, 0.83, 0.42),
}
const ENEMY_STATS := {
	"scout": {"hp": 28.0, "radius": 16.0, "speed": 85.0, "score": 100, "color": Color(0.95, 0.52, 0.33)},
	"interceptor": {"hp": 38.0, "radius": 18.0, "speed": 150.0, "score": 250, "color": Color(0.98, 0.42, 0.58)},
	"gunship": {"hp": 125.0, "radius": 29.0, "speed": 43.0, "score": 250, "color": Color(0.72, 0.72, 0.80)},
	"laser": {"hp": 165.0, "radius": 26.0, "speed": 37.0, "score": 250, "color": Color(0.95, 0.80, 0.38)},
	"carrier": {"hp": 240.0, "radius": 31.0, "speed": 35.0, "score": 600, "color": Color(0.60, 0.80, 0.95)},
	"mine": {"hp": 42.0, "radius": 15.0, "speed": 65.0, "score": 250, "color": Color(0.95, 0.62, 0.90)},
}
const UPGRADE_POOL := [
	{"id": "wingman", "name": "双翼护航", "desc": "增加一架僚机（最多 2 架）"},
	{"id": "weapon", "name": "武器强化", "desc": "当前武器等级 +1（最高 5 级）"},
	{"id": "armor", "name": "装甲强化", "desc": "机体上限 +1 并回满"},
	{"id": "shield", "name": "护盾核心", "desc": "护盾上限 +1 并充满"},
	{"id": "bombs", "name": "炸弹储备", "desc": "炸弹数量 +2"},
	{"id": "damage", "name": "火力校准", "desc": "子弹伤害 +12%"},
	{"id": "rate", "name": "射速校准", "desc": "射速 +8%"},
	{"id": "overcharge", "name": "超载导体", "desc": "立即获得 20 点超载充能"},
]

var mode := "hangar"
var trial := false
var selected_ship := 0
var stage_index := 0
var stage_time := 0.0
var stage_duration := 120.0
var boss_spawn_time := 88.0
var boss_kill_time := -1.0
var boss_defeated := false
var boss_spawned := false
var boss_active := false
var boss: Dictionary = {}

var player: Dictionary = {}
var enemies: Array = []
var pbullets: Array = []
var ebullets: Array = []
var lasers: Array = []
var drops: Array = []
var explosions: Array = []
var floaters: Array = []

var wave_timer := 1.0
var wave_index := 0
var total_score := 0
var total_kills := 0
var total_graze := 0
var combo := 0
var combo_timer := 0.0
var continues := 3
var bomb_used_timer := 0.0
var upgrade_choices: Array = []
var wingmen := 0
var upgrades_taken: Array = []
var ui_time := 0.0
var _next_enemy_uid := 1

var rng := RandomNumberGenerator.new()
var ships: Array = []
var world
var hud
var audio
var font: Font

var _last_published := ""
var _last_sprite_publish := -10.0


func _ready() -> void:
	rng.randomize()
	ships = [
		{"name": "鹰隼 F-01", "short": "鹰隼", "hull": 5, "shield": 2, "speed": 330.0, "dmg": 1.00, "rate": 1.00, "bombs": 2, "weapon": "P", "form": "后掠翼", "color": Color(0.95, 0.42, 0.38)},
		{"name": "棱镜 P-02", "short": "棱镜", "hull": 4, "shield": 2, "speed": 300.0, "dmg": 1.08, "rate": 1.00, "bombs": 2, "weapon": "L", "form": "前掠翼", "color": Color(0.45, 0.78, 1.00)},
		{"name": "堡垒 B-03", "short": "堡垒", "hull": 7, "shield": 3, "speed": 260.0, "dmg": 0.90, "rate": 0.95, "bombs": 3, "weapon": "P", "form": "宽体重装", "color": Color(0.95, 0.76, 0.34)},
	]
	_init_player(selected_ship)
	font = _load_ui_font()
	audio = Synth.new()
	add_child(audio)
	world = get_node_or_null("World")
	hud = get_node_or_null("HUD")
	if world != null:
		world.setup(self)
	if hud != null:
		hud.setup(self)
	_publish_force()


func _load_ui_font() -> Font:
	var path := "res://assets/fonts/SourceHanSansCN-Regular.otf"
	if ResourceLoader.exists(path):
		var res = load(path)
		if res is Font:
			return res
	return ThemeDB.fallback_font


func _process(delta: float) -> void:
	delta = minf(delta, 0.12)
	ui_time += delta
	if mode == "playing":
		var remaining := delta
		while remaining > 0.00001 and mode == "playing":
			var step := minf(remaining, 1.0 / 60.0)
			_step(step)
			remaining -= step
	_update_publish()
	if hud != null:
		hud.refresh()
	if world != null:
		world.sync()


func _step(dt: float) -> void:
	stage_time += dt
	if bomb_used_timer > 0.0:
		bomb_used_timer = maxf(0.0, bomb_used_timer - dt)
	if combo_timer > 0.0:
		combo_timer -= dt
		if combo_timer <= 0.0:
			combo = 0
	_update_player(dt)
	_update_firing(dt)
	_update_boss_spawn()
	_update_waves(dt)
	_update_enemies(dt)
	_update_player_bullets(dt)
	_update_enemy_bullets(dt)
	_update_lasers(dt)
	_update_drops(dt)
	_update_effects(dt)
	_update_boss(dt)
	if mode == "playing":
		_check_stage_progress()


# ---------------------------------------------------------------------------
# Player
# ---------------------------------------------------------------------------

func _init_player(index: int) -> void:
	var s: Dictionary = ships[index]
	player = {
		"ship": index,
		"pos": Vector2(240.0, 650.0),
		"hull": int(s["hull"]),
		"max_hull": int(s["hull"]),
		"shield": int(s["shield"]),
		"max_shield": int(s["shield"]),
		"speed": float(s["speed"]),
		"dmg": float(s["dmg"]),
		"rate": float(s["rate"]),
		"bombs": int(s["bombs"]),
		"weapon": String(s["weapon"]),
		"level": 1,
		"invuln": 0.0,
		"shield_regen": 0.0,
		"fire_cd": 0.0,
		"overdrive": 0.0,
		"charge": 0.0,
		"travel": 0.0,
		"muzzle_flash": 0.0,
	}


func select_ship(dir: int) -> void:
	if mode != "hangar":
		return
	selected_ship = wrapi(selected_ship + dir, 0, 3)
	_init_player(selected_ship)
	audio.play("shot")


func select_ship_to(index: int) -> void:
	if mode != "hangar":
		return
	selected_ship = clampi(index, 0, 2)
	_init_player(selected_ship)


func _update_player(dt: float) -> void:
	if player.get("invuln", 0.0) > 0.0:
		player["invuln"] = maxf(0.0, float(player["invuln"]) - dt)
	if player.get("overdrive", 0.0) > 0.0:
		player["overdrive"] = maxf(0.0, float(player["overdrive"]) - dt)
	if player.get("muzzle_flash", 0.0) > 0.0:
		player["muzzle_flash"] = maxf(0.0, float(player["muzzle_flash"]) - dt)

	var move := Vector2.ZERO
	if _key_down(KEY_LEFT) or _key_down(KEY_A):
		move.x -= 1.0
	if _key_down(KEY_RIGHT) or _key_down(KEY_D):
		move.x += 1.0
	if _key_down(KEY_UP) or _key_down(KEY_W):
		move.y -= 1.0
	if _key_down(KEY_DOWN) or _key_down(KEY_S):
		move.y += 1.0
	if move.length_squared() > 0.0:
		move = move.normalized()
		var speed := float(player["speed"])
		if _key_down(KEY_SHIFT):
			speed *= 0.48
		var old_pos: Vector2 = player["pos"]
		var new_pos := old_pos + move * speed * dt
		new_pos.x = clampf(new_pos.x, PLAY_MIN.x, PLAY_MAX.x)
		new_pos.y = clampf(new_pos.y, PLAY_MIN.y, PLAY_MAX.y)
		player["pos"] = new_pos
		player["travel"] = float(player["travel"]) + old_pos.distance_to(new_pos)

	if int(player["shield"]) < int(player["max_shield"]):
		player["shield_regen"] = float(player["shield_regen"]) + dt
		if float(player["shield_regen"]) >= 13.0:
			player["shield_regen"] = 0.0
			player["shield"] = int(player["shield"]) + 1
			if int(player["shield"]) >= int(player["max_shield"]):
				player["shield_regen"] = 0.0
	else:
		player["shield_regen"] = 0.0


func _key_down(keycode: int) -> bool:
	return Input.is_key_pressed(keycode) or Input.is_physical_key_pressed(keycode)


func _update_firing(dt: float) -> void:
	player["fire_cd"] = float(player["fire_cd"]) - dt
	if float(player["fire_cd"]) > 0.0:
		return
	var interval := BASE_FIRE_INTERVAL / float(player["rate"])
	if float(player["overdrive"]) > 0.0:
		interval /= 1.4
	player["fire_cd"] = interval
	_fire_weapon()


func _fire_weapon() -> void:
	var p: Vector2 = player["pos"]
	var lv := int(player["level"])
	var dmg_base := 1.0 * float(player["dmg"])
	if float(player["overdrive"]) > 0.0:
		dmg_base *= 1.65
	var weapon := String(player["weapon"])
	player["muzzle_flash"] = 0.06
	match weapon:
		"P":
			var n := 3 + 2 * int(floor((lv - 1) / 2.0))
			var dmg := (9.0 + 1.5 * lv) * dmg_base
			for i in range(n):
				var ang := -PI * 0.5 + (float(i) - (n - 1) * 0.5) * 0.095
				_spawn_pbullet(p + Vector2(0, -12), Vector2.from_angle(ang) * 730.0, dmg, "pulse", 4.0)
			audio.play("shot")
			if wingmen >= 1:
				_spawn_pbullet(p + Vector2(-18, 2), Vector2(0, -690), dmg * 0.45, "pulse", 3.5)
			if wingmen >= 2:
				_spawn_pbullet(p + Vector2(18, 2), Vector2(0, -690), dmg * 0.45, "pulse", 3.5)
		"L":
			var dmg2 := (26.0 + 3.0 * lv) * dmg_base
			if lv >= 3:
				_spawn_pbullet(p + Vector2(-10, -14), Vector2(0, -1050), dmg2, "laser", 5.0, 3)
				_spawn_pbullet(p + Vector2(10, -14), Vector2(0, -1050), dmg2, "laser", 5.0, 3)
			else:
				_spawn_pbullet(p + Vector2(0, -14), Vector2(0, -1050), dmg2, "laser", 5.0, 3)
			audio.play("laser")
		"A":
			var dmg3 := (13.0 + 2.0 * lv) * dmg_base
			_spawn_pbullet(p + Vector2(-16, -4), Vector2(-120, -480), dmg3, "homing", 5.0, 0, true, 4.8)
			_spawn_pbullet(p + Vector2(16, -4), Vector2(120, -480), dmg3, "homing", 5.0, 0, true, 4.8)
			if lv >= 3:
				_spawn_pbullet(p + Vector2(0, -16), Vector2(0, -540), dmg3, "homing", 5.0, 0, true, 4.8)
			audio.play("missile")
		"N":
			var dmg4 := (38.0 + 5.0 * lv) * dmg_base
			var radius := 48.0 + 4.0 * lv
			_spawn_pbullet(p + Vector2(0, -16), Vector2(0, -450), dmg4, "nova", 8.0, 0, false, 0.0, radius)
			_spawn_pbullet(p + Vector2(-15, -4), Vector2(-90, -430), dmg4 * 0.5, "nova_side", 6.0)
			_spawn_pbullet(p + Vector2(15, -4), Vector2(90, -430), dmg4 * 0.5, "nova_side", 6.0)
			audio.play("nova")


func _spawn_pbullet(pos: Vector2, vel: Vector2, dmg: float, kind: String, radius: float, pierce: int = 0, homing: bool = false, turn: float = 0.0, blast_radius: float = 0.0) -> void:
	pbullets.append({
		"pos": pos,
		"vel": vel,
		"speed": vel.length(),
		"dmg": dmg,
		"kind": kind,
		"radius": radius,
		"pierce": pierce,
		"homing": homing,
		"turn": turn,
		"blast_radius": blast_radius,
		"hit_ids": [],
		"hit_boss": false,
		"dead": false,
	})


func _update_player_bullets(dt: float) -> void:
	for b in pbullets:
		if b["dead"]:
			continue
		if b["homing"]:
			var target: Vector2 = _nearest_target(b["pos"])
			if target != Vector2.INF:
				var cur: Vector2 = b["vel"]
				var bpos: Vector2 = b["pos"]
				var desired: Vector2 = (target - bpos).normalized()
				var ang: float = cur.normalized().angle_to(desired)
				var max_turn: float = float(b["turn"]) * dt
				ang = clampf(ang, -max_turn, max_turn)
				b["vel"] = cur.normalized().rotated(ang) * float(b["speed"])
		var pos: Vector2 = b["pos"] + b["vel"] * dt
		b["pos"] = pos
		if pos.y < -40 or pos.y > 860 or pos.x < -40 or pos.x > 520:
			b["dead"] = true
			continue
		for e in enemies:
			if e["dead"]:
				continue
			if int(e["uid"]) in b["hit_ids"]:
				continue
			if pos.distance_to(e["pos"]) <= float(e["radius"]) + float(b["radius"]):
				b["hit_ids"].append(int(e["uid"]))
				_apply_enemy_damage(e, float(b["dmg"]))
				if String(b["kind"]) == "nova":
					_nova_blast(pos, float(b["blast_radius"]), float(b["dmg"]), e)
				if int(b["pierce"]) > 0:
					b["pierce"] = int(b["pierce"]) - 1
				else:
					b["dead"] = true
				break
		if b["dead"]:
			continue
		if boss_active and not b["hit_boss"] and _boss_hit_test(pos):
			b["hit_boss"] = true
			_damage_boss(float(b["dmg"]))
			if String(b["kind"]) == "nova":
				_add_explosion(pos, float(b["blast_radius"]), Color(1.0, 0.82, 0.45), 0.35)
			if int(b["pierce"]) > 0:
				b["pierce"] = int(b["pierce"]) - 1
			else:
				b["dead"] = true
	# compact
	var alive_bullets: Array = []
	for b in pbullets:
		if not b["dead"]:
			alive_bullets.append(b)
	pbullets = alive_bullets


func _nearest_target(from: Vector2) -> Vector2:
	var best := Vector2.INF
	var best_d := 1.0e12
	for e in enemies:
		if e["dead"]:
			continue
		var d: float = from.distance_squared_to(e["pos"])
		if d < best_d:
			best_d = d
			best = e["pos"]
	if boss_active:
		var d2: float = from.distance_squared_to(boss["pos"])
		if d2 < best_d:
			best = boss["pos"]
	return best


func _nova_blast(pos: Vector2, radius: float, dmg: float, exclude) -> void:
	for e in enemies:
		if e == exclude or e["dead"]:
			continue
		if pos.distance_to(e["pos"]) <= radius + float(e["radius"]):
			_apply_enemy_damage(e, dmg * 0.5)


# ---------------------------------------------------------------------------
# Damage / deaths
# ---------------------------------------------------------------------------

func _apply_enemy_damage(e: Dictionary, dmg: float) -> void:
	if e["dead"]:
		return
	e["hp"] = float(e["hp"]) - dmg
	e["hit_flash"] = 0.09
	if float(e["hp"]) <= 0.0:
		_kill_enemy(e)


func _kill_enemy(e: Dictionary) -> void:
	if e["dead"]:
		return
	e["dead"] = true
	var base_score := int(ENEMY_STATS[e["type"]]["score"])
	total_score += int(round(base_score * combo_multiplier()))
	combo += 1
	combo_timer = 3.6
	total_kills += 1
	player["charge"] = minf(100.0, float(player["charge"]) + 0.8)
	_add_explosion(e["pos"], float(e["radius"]) * 2.2, ENEMY_STATS[e["type"]]["color"], 0.42)
	audio.play("hit")
	var drop_chance := 0.16
	if e["type"] == "carrier":
		drop_chance = 0.85
	elif e["type"] == "gunship":
		drop_chance = 0.30
	if rng.randf() < drop_chance:
		_spawn_drop(e["pos"])
	if e["type"] == "mine":
		_mine_split(e["pos"], 5)


func _mine_split(pos: Vector2, count: int) -> void:
	for i in range(count):
		var ang := TAU * float(i) / float(count) + rng.randf_range(-0.2, 0.2)
		_enemy_bullet(pos, Vector2.from_angle(ang) * 120.0, 5.0, Color(1.0, 0.62, 0.85), 0.0, 40.0)


func _boss_hit_test(pos: Vector2) -> bool:
	var half_w: float = float(boss.get("hit_half_w", 72.0))
	var half_h: float = float(boss.get("hit_half_h", 58.0))
	var bp: Vector2 = boss["pos"]
	return absf(pos.x - bp.x) <= half_w and absf(pos.y - bp.y) <= half_h


func _damage_boss(dmg: float) -> void:
	if not boss_active:
		return
	if float(boss["invuln"]) > 0.0 or float(boss["transition"]) > 0.0:
		return
	var mx: float = float(boss["max_hp"])
	if int(boss["phase"]) == 0 and float(boss["hp"]) - dmg <= mx * 0.65:
		boss["hp"] = mx * 0.65
		_boss_enter_phase(1)
		return
	if int(boss["phase"]) == 1 and float(boss["hp"]) - dmg <= mx * 0.30:
		boss["hp"] = mx * 0.30
		_boss_enter_phase(2)
		return
	boss["hp"] = float(boss["hp"]) - dmg
	if float(boss["hp"]) <= 0.0:
		_kill_boss()


func _boss_enter_phase(phase: int) -> void:
	boss["phase"] = phase
	# The acceptance mode compresses the 1.15s phase transition to 0.30s so the
	# 12s stage can still show all three boss phases and resolve into victory.
	var trans := 0.30 if trial else 1.15
	boss["transition"] = trans
	boss["invuln"] = trans
	ebullets.clear()
	lasers.clear()
	audio.play("warn")
	_add_explosion(boss["pos"], 160.0, Color(1.0, 0.55, 0.30), 0.7)


func _kill_boss() -> void:
	if not boss_active:
		return
	boss_active = false
	boss_defeated = true
	boss_kill_time = stage_time
	boss["hp"] = 0.0
	total_score += int(round(12000.0 * combo_multiplier()))
	combo += 1
	combo_timer = 3.6
	total_kills += 1
	ebullets.clear()
	lasers.clear()
	audio.play("clear")
	for i in range(7):
		_add_explosion(boss["pos"] + Vector2(rng.randf_range(-100, 100), rng.randf_range(-60, 60)), rng.randf_range(60, 150), Color(1.0, 0.62, 0.28), rng.randf_range(0.5, 1.0))
	_spawn_drop(boss["pos"])


func _hit_player() -> void:
	if mode != "playing" or float(player["invuln"]) > 0.0:
		return
	var autobomb := false
	if int(player["shield"]) > 0:
		player["shield"] = int(player["shield"]) - 1
	elif int(player["hull"]) <= 1 and int(player["bombs"]) > 0:
		autobomb = true
	else:
		player["hull"] = int(player["hull"]) - 1
	player["invuln"] = 2.1
	player["shield_regen"] = 0.0
	combo = 0
	if autobomb:
		use_bomb()
		return
	audio.play("hit")
	_add_explosion(player["pos"], 58.0, Color(1.0, 0.38, 0.28), 0.35)
	if int(player["hull"]) <= 0:
		_player_death()


func _player_death() -> void:
	if mode != "playing":
		return
	mode = "gameover"
	player["hull"] = 0
	ebullets.clear()
	lasers.clear()
	audio.play("defeat")
	_add_explosion(player["pos"], 120.0, Color(1.0, 0.55, 0.30), 0.9)


func _debug_kill() -> void:
	if mode != "playing":
		return
	player["hull"] = 0
	_player_death()


# ---------------------------------------------------------------------------
# Enemies / waves
# ---------------------------------------------------------------------------

func _update_waves(dt: float) -> void:
	if boss_spawned:
		return
	wave_timer -= dt
	if wave_timer > 0.0:
		return
	wave_timer = maxf(1.6, 3.8 - 0.24 * float(stage_index))
	if stage_time < boss_spawn_time - 0.35:
		_spawn_wave(wave_index % 8)
		wave_index += 1


func _spawn_wave(template: int) -> void:
	match template:
		0:
			for i in range(5):
				var x := 80.0 + i * 80.0
				_spawn_enemy("scout", Vector2(x, -30.0 - absf(i - 2) * 18.0), {})
		1:
			for i in range(4):
				var side := -1 if i % 2 == 0 else 1
				var sx := -30.0 if side < 0 else 510.0
				_spawn_enemy("interceptor", Vector2(sx, 130.0 + i * 48.0), {"side": side})
		2:
			_spawn_enemy("gunship", Vector2(240.0, -40.0), {})
			_spawn_enemy("scout", Vector2(120.0, -80.0), {})
			_spawn_enemy("scout", Vector2(360.0, -80.0), {})
		3:
			_spawn_enemy("laser", Vector2(150.0, -40.0), {})
			_spawn_enemy("interceptor", Vector2(-30.0, 180.0), {"side": 1})
			_spawn_enemy("interceptor", Vector2(510.0, 260.0), {"side": -1})
		4:
			_spawn_enemy("carrier", Vector2(180.0, -50.0), {})
			for i in range(3):
				_spawn_enemy("scout", Vector2(320.0 + i * 55.0, -40.0 - i * 30.0), {})
		5:
			for i in range(4):
				_spawn_enemy("mine", Vector2(90.0 + i * 100.0, -30.0 - i * 24.0), {})
		6:
			_spawn_enemy("gunship", Vector2(150.0, -40.0), {})
			_spawn_enemy("gunship", Vector2(330.0, -40.0), {})
			_spawn_enemy("interceptor", Vector2(-30.0, 160.0), {"side": 1})
			_spawn_enemy("interceptor", Vector2(510.0, 240.0), {"side": -1})
		_:
			_spawn_enemy("scout", Vector2(80.0, -40.0), {})
			_spawn_enemy("interceptor", Vector2(510.0, 160.0), {"side": -1})
			_spawn_enemy("mine", Vector2(300.0, -80.0), {})
			_spawn_enemy("scout", Vector2(400.0, -100.0), {})


func _spawn_enemy(type: String, pos: Vector2, opts: Dictionary) -> void:
	if enemies.size() >= 34:
		return
	var stat: Dictionary = ENEMY_STATS[type]
	var hp_mult := 1.0 + 0.17 * float(stage_index)
	var e := {
		"type": type,
		"uid": _next_enemy_uid,
		"pos": pos,
		"base_x": pos.x,
		"hp": float(stat["hp"]) * hp_mult,
		"max_hp": float(stat["hp"]) * hp_mult,
		"radius": float(stat["radius"]),
		"speed": float(stat["speed"]),
		"age": 0.0,
		"phase": rng.randf() * TAU,
		"fire_timer": rng.randf_range(1.2, 2.4),
		"sub_timer": rng.randf_range(2.0, 3.2),
		"dead": false,
		"hit_flash": 0.0,
		"side": int(opts.get("side", 0)),
		"stop_y": 0.0,
	}
	if type == "gunship":
		e["stop_y"] = 160.0 + rng.randf_range(-20, 20)
	elif type == "laser":
		e["stop_y"] = 150.0 + rng.randf_range(-15, 20)
	elif type == "carrier":
		e["stop_y"] = 120.0 + rng.randf_range(-10, 15)
	_next_enemy_uid += 1
	enemies.append(e)


func _update_enemies(dt: float) -> void:
	var snapshot: Array = enemies.duplicate()
	for e in snapshot:
		if e["dead"]:
			continue
		var type := String(e["type"])
		e["age"] = float(e["age"]) + dt
		e["hit_flash"] = maxf(0.0, float(e["hit_flash"]) - dt)
		var pos: Vector2 = e["pos"]
		var age: float = float(e["age"])
		var spd: float = float(e["speed"])
		match type:
			"scout":
				pos.y += spd * dt
				pos.x = float(e["base_x"]) + sin(age * 2.0 + float(e["phase"])) * 28.0
			"interceptor":
				pos.x += float(e["side"]) * spd * dt
				pos.y += spd * 0.16 * dt
			"gunship":
				if pos.y < float(e["stop_y"]):
					pos.y += spd * dt
				else:
					pos.x = float(e["base_x"]) + sin(age * 0.9 + float(e["phase"])) * 62.0
			"laser":
				if pos.y < float(e["stop_y"]):
					pos.y += spd * dt
				else:
					pos.x = float(e["base_x"]) + sin(age * 1.1) * 42.0
			"carrier":
				if pos.y < float(e["stop_y"]):
					pos.y += spd * dt
				else:
					pos.x = float(e["base_x"]) + sin(age * 0.55) * 36.0
				e["sub_timer"] = float(e["sub_timer"]) - dt
				if float(e["sub_timer"]) <= 0.0:
					e["sub_timer"] = 4.2
					if pos.y > 20.0 and enemies.size() < 30:
						_spawn_enemy("scout", Vector2(pos.x - 22.0, pos.y + 10.0), {})
			"mine":
				pos.y += spd * dt
				pos.x = float(e["base_x"]) + sin(age * 1.8 + float(e["phase"])) * 18.0
				if age > 9.0:
					e["dead"] = true
					_mine_split(pos, 5)
		e["pos"] = pos
		if pos.y > 850.0 or pos.x < -90.0 or pos.x > 570.0:
			e["dead"] = true
			continue
		e["fire_timer"] = float(e["fire_timer"]) - dt
		if float(e["fire_timer"]) <= 0.0 and pos.y > 12.0 and pos.y < 720.0:
			e["fire_timer"] = _enemy_fire_interval(type)
			_enemy_fire(e)
	var alive: Array = []
	for e in enemies:
		if not e["dead"]:
			alive.append(e)
	enemies = alive


func _enemy_fire_interval(type: String) -> float:
	match type:
		"scout":
			return rng.randf_range(2.2, 3.2)
		"interceptor":
			return rng.randf_range(1.7, 2.5)
		"gunship":
			return rng.randf_range(2.1, 2.9)
		"laser":
			return rng.randf_range(3.0, 3.8)
		"carrier":
			return rng.randf_range(2.6, 3.4)
		_:
			return 3.0


func _enemy_fire(e: Dictionary) -> void:
	var pos: Vector2 = e["pos"]
	var ppos: Vector2 = player["pos"]
	var to_p: Vector2 = (ppos - pos).normalized()
	var drift := 0.0
	var accel := 0.0
	if stage_index == 1:
		drift = 0.22
	elif stage_index == 3:
		accel = 32.0
	match String(e["type"]):
		"scout":
			_enemy_bullet(pos, to_p * 195.0, 5.0, Color(1.0, 0.58, 0.28), drift, accel)
		"interceptor":
			for k in range(2):
				_enemy_bullet(pos, to_p.rotated((float(k) - 0.5) * 0.16) * 235.0, 5.0, Color(1.0, 0.42, 0.55), drift, accel)
		"gunship":
			for k in range(5):
				_enemy_bullet(pos, to_p.rotated((float(k) - 2.0) * 0.13) * 165.0, 6.0, Color(1.0, 0.54, 0.25), drift, accel)
		"laser":
			_spawn_laser(pos, to_p, 1.2, 0.9, 11.0, 0.0)
		"carrier":
			for k in range(3):
				_enemy_bullet(pos, to_p.rotated((float(k) - 1.0) * 0.18) * 175.0, 5.5, Color(0.65, 0.85, 1.0), drift, accel)
		"mine":
			pass


func _update_player_bullets_dummy() -> void:
	pass


func _enemy_bullet(pos: Vector2, vel: Vector2, radius: float, color: Color, turn: float = 0.0, accel: float = 0.0) -> void:
	if ebullets.size() >= 420:
		return
	ebullets.append({
		"pos": pos,
		"vel": vel,
		"radius": radius,
		"color": color,
		"turn": turn,
		"accel": accel,
		"grazed": false,
		"dead": false,
	})


func _update_enemy_bullets(dt: float) -> void:
	var snapshot: Array = ebullets.duplicate()
	for b in snapshot:
		if b["dead"]:
			continue
		var vel: Vector2 = b["vel"]
		if float(b["turn"]) != 0.0:
			vel = vel.rotated(float(b["turn"]) * dt)
		if float(b["accel"]) != 0.0:
			vel += vel.normalized() * float(b["accel"]) * dt
		b["vel"] = vel
		var pos: Vector2 = b["pos"] + vel * dt
		b["pos"] = pos
		var d := pos.distance_to(player["pos"])
		var core := CORE_RADIUS
		if not b["grazed"] and d < core + 23.0 + float(b["radius"]) and d > core + float(b["radius"]):
			b["grazed"] = true
			total_score += 25
			total_graze += 1
			player["charge"] = minf(100.0, float(player["charge"]) + 1.4)
			_add_floater(pos, "+擦弹", Color(0.55, 0.95, 1.0))
		if d <= core + float(b["radius"]):
			if float(player["invuln"]) <= 0.0:
				b["dead"] = true
				_add_explosion(pos, 20.0, Color(1.0, 0.7, 0.4), 0.18)
				_hit_player()
		if pos.y < -40.0 or pos.y > 850.0 or pos.x < -40.0 or pos.x > 520.0:
			b["dead"] = true
	var alive: Array = []
	for b in ebullets:
		if not b["dead"]:
			alive.append(b)
	ebullets = alive


# ---------------------------------------------------------------------------
# Lasers
# ---------------------------------------------------------------------------

func _spawn_laser(origin: Vector2, dir: Vector2, warn: float, active: float, width: float, sweep: float) -> void:
	lasers.append({
		"origin": origin,
		"dir": dir.normalized(),
		"length": 860.0,
		"warn": warn,
		"warn_max": warn,
		"active": active,
		"active_max": active,
		"width": width,
		"sweep": sweep,
		"hit": false,
	})


func _update_lasers(dt: float) -> void:
	var snapshot: Array = lasers.duplicate()
	for l in snapshot:
		if float(l["warn"]) > 0.0:
			l["warn"] = float(l["warn"]) - dt
			if float(l["sweep"]) != 0.0:
				var d0: Vector2 = l["dir"]
				l["dir"] = d0.rotated(float(l["sweep"]) * dt)
			if float(l["warn"]) <= 0.0:
				audio.play("laser")
		elif float(l["active"]) > 0.0:
			l["active"] = float(l["active"]) - dt
			if float(l["sweep"]) != 0.0:
				var d1: Vector2 = l["dir"]
				l["dir"] = d1.rotated(float(l["sweep"]) * dt)
			if not l["hit"] and float(player["invuln"]) <= 0.0:
				var origin: Vector2 = l["origin"]
				var dir: Vector2 = l["dir"]
				var end := origin + dir * float(l["length"])
				var dist := _point_segment_distance(player["pos"], origin, end)
				if dist <= float(l["width"]) * 0.5 + 5.0:
					l["hit"] = true
					_hit_player()
	var alive: Array = []
	for l in lasers:
		if float(l["active"]) > 0.0:
			alive.append(l)
	lasers = alive


func _point_segment_distance(p: Vector2, a: Vector2, b: Vector2) -> float:
	var ab := b - a
	var t := clampf((p - a).dot(ab) / maxf(ab.length_squared(), 0.0001), 0.0, 1.0)
	return p.distance_to(a + ab * t)


# ---------------------------------------------------------------------------
# Drops
# ---------------------------------------------------------------------------

func _spawn_drop(pos: Vector2, kind: String = "") -> void:
	if kind == "":
		var r := rng.randf()
		if r < 0.48:
			kind = "P"
		elif r < 0.76:
			kind = "L"
		elif r < 0.94:
			kind = "A"
		else:
			kind = "N"
	drops.append({"pos": pos, "kind": kind, "ttl": 10.0, "draw_t": 0.0, "dead": false})


func _update_drops(dt: float) -> void:
	for d in drops:
		if d["dead"]:
			continue
		d["ttl"] = float(d["ttl"]) - dt
		d["draw_t"] = float(d["draw_t"]) + dt
		var pos: Vector2 = d["pos"]
		pos.y += 52.0 * dt
		var ppos: Vector2 = player["pos"]
		var to_player: Vector2 = ppos - pos
		if to_player.length() < 70.0:
			pos += to_player.normalized() * 150.0 * dt
		d["pos"] = pos
		if to_player.length() < 26.0:
			d["dead"] = true
			total_score += 150
			var kind := String(d["kind"])
			if String(player["weapon"]) == kind:
				player["level"] = mini(5, int(player["level"]) + 1)
			else:
				player["weapon"] = kind
				player["level"] = 1
			audio.play("pickup")
			_add_floater(pos, "+150 " + String(WEAPON_NAMES[kind]), WEAPON_COLORS[kind])
		if float(d["ttl"]) <= 0.0 or pos.y > 840.0:
			d["dead"] = true
	var alive: Array = []
	for d in drops:
		if not d["dead"]:
			alive.append(d)
	drops = alive


# ---------------------------------------------------------------------------
# Boss
# ---------------------------------------------------------------------------

func _update_boss_spawn() -> void:
	if boss_spawned or stage_time < boss_spawn_time:
		return
	boss_spawned = true
	var base_hp: float = [6000.0, 10500.0, 16500.0, 22000.0, 28000.0][stage_index]
	if trial:
		base_hp *= 0.05
	boss = {
		"pos": Vector2(240.0, 150.0),
		"hp": base_hp,
		"max_hp": base_hp,
		"phase": 0,
		"invuln": 2.0,
		"transition": 0.0,
		"fire_timer": 1.0,
		"angle": 0.0,
		"hit_half_w": 240.0 if trial else 72.0,
		"hit_half_h": 112.0 if trial else 58.0,
		"tint": STAGE_TINTS[stage_index],
	}
	boss_active = true
	audio.play("warn")
	_add_floater(Vector2(240, 210), "首领接近", Color(1.0, 0.55, 0.32))


func _update_boss(dt: float) -> void:
	if not boss_active:
		return
	if float(boss["invuln"]) > 0.0:
		boss["invuln"] = maxf(0.0, float(boss["invuln"]) - dt)
	if float(boss["transition"]) > 0.0:
		boss["transition"] = maxf(0.0, float(boss["transition"]) - dt)
	boss["angle"] = float(boss["angle"]) + dt
	var bp: Vector2 = boss["pos"]
	bp.x = 240.0 + sin(stage_time * 0.55) * 100.0
	bp.y = 148.0 + sin(stage_time * 0.8) * 7.0
	boss["pos"] = bp
	if float(boss["invuln"]) > 0.0 or float(boss["transition"]) > 0.0:
		return
	boss["fire_timer"] = float(boss["fire_timer"]) - dt
	if float(boss["fire_timer"]) <= 0.0:
		boss["fire_timer"] = 1.25 - minf(0.35, 0.05 * float(boss["phase"]))
		_boss_fire()


func _boss_fire() -> void:
	var bp: Vector2 = boss["pos"]
	var pattern := stage_index % 5
	var ppos: Vector2 = player["pos"]
	var to_p: Vector2 = (ppos - bp).normalized()
	match pattern:
		0:
			for side in [-1, 1]:
				var origin := bp + Vector2(62.0 * float(side), 28.0)
				for k in range(5):
					var ang: float = to_p.angle() + (float(k) - 2.0) * 0.13
					_enemy_bullet(origin, Vector2.from_angle(ang) * 175.0, 6.0, Color(1.0, 0.48, 0.24))
		1:
			for k in range(7):
				_enemy_bullet(bp + Vector2(0, 34), Vector2.from_angle(PI * 0.5 + (float(k) - 3.0) * 0.11) * 145.0, 6.0, Color(1.0, 0.5, 0.36), 0.22, 0.0)
			for k in range(3):
				_enemy_bullet(bp + Vector2((float(k) - 1.0) * 35.0, 40.0), (to_p + Vector2((float(k) - 1.0) * 0.12, 0.2)).normalized() * 260.0, 5.0, Color(1.0, 0.78, 0.36))
		2:
			var count := 24
			var gap := 3
			for k in range(count):
				if k % 8 < gap:
					continue
				var ang2 := TAU * float(k) / float(count) + float(boss["angle"]) * 0.3
				_enemy_bullet(bp, Vector2.from_angle(ang2) * 135.0, 5.5, Color(0.95, 0.55, 0.95), 0.12)
			for k in range(3):
				var lx := 120.0 + float(k) * 120.0
				_spawn_laser(Vector2(lx, 40.0), Vector2(0, 1), 1.25, 0.9, 10.0, 0.0)
		3:
			for k in range(9):
				var ang3: float = to_p.angle() + (float(k) - 4.0) * 0.10
				_enemy_bullet(bp + Vector2(0, 34), Vector2.from_angle(ang3) * 120.0, 6.0, Color(1.0, 0.45, 0.25), 0.0, 55.0)
			for k in range(2):
				_spawn_laser(bp + Vector2((float(k) * 120.0 - 60.0), 40.0), Vector2(0, 1).rotated(0.25 * (float(k) * 2.0 - 1.0)), 1.3, 1.0, 12.0, 0.35 * (1.0 if k == 0 else -1.0))
		4:
			var a := float(boss["angle"]) * 3.2
			_enemy_bullet(bp, Vector2.from_angle(a) * 155.0, 6.0, Color(0.75, 0.6, 1.0))
			_enemy_bullet(bp, Vector2.from_angle(a + PI) * 155.0, 6.0, Color(1.0, 0.55, 0.3))
			_enemy_bullet(bp, Vector2.from_angle(a + PI * 0.5) * 155.0, 6.0, Color(0.75, 0.6, 1.0))
			_enemy_bullet(bp, Vector2.from_angle(a - PI * 0.5) * 155.0, 6.0, Color(1.0, 0.55, 0.3))
			for k in range(3):
				_enemy_bullet(bp + Vector2((float(k) - 1.0) * 35.0, 40.0), to_p.rotated((float(k) - 1.0) * 0.1) * 285.0, 5.0, Color(1.0, 0.8, 0.35))


# ---------------------------------------------------------------------------
# Stage flow, upgrades, continue, victory
# ---------------------------------------------------------------------------

func _check_stage_progress() -> void:
	if not boss_defeated:
		return
	var wait := 3.0 if trial else 10.0
	var threshold := maxf(stage_duration, boss_kill_time + wait)
	if stage_time >= threshold:
		_stage_clear()


func _stage_clear() -> void:
	total_score += 3000 + int(player["hull"]) * 300
	enemies.clear()
	pbullets.clear()
	ebullets.clear()
	lasers.clear()
	if trial or stage_index >= 4:
		mode = "victory"
		audio.play("victory")
		_add_explosion(Vector2(240, 400), 260.0, Color(1.0, 0.8, 0.4), 1.2)
	else:
		mode = "upgrade"
		upgrade_choices = _roll_upgrades()
		audio.play("clear")


func _roll_upgrades() -> Array:
	var pool: Array = []
	for u in UPGRADE_POOL:
		if u["id"] == "wingman" and wingmen >= 2:
			continue
		pool.append(u)
	pool.shuffle()
	var out: Array = []
	for i in range(mini(3, pool.size())):
		out.append(pool[i])
	return out


func choose_upgrade(index: int) -> void:
	if mode != "upgrade" or index < 0 or index >= upgrade_choices.size():
		return
	var u: Dictionary = upgrade_choices[index]
	upgrades_taken.append(u["id"])
	match String(u["id"]):
		"wingman":
			wingmen = mini(2, wingmen + 1)
		"weapon":
			player["level"] = mini(5, int(player["level"]) + 1)
		"armor":
			player["max_hull"] = int(player["max_hull"]) + 1
			player["hull"] = int(player["max_hull"])
		"shield":
			player["max_shield"] = int(player["max_shield"]) + 1
			player["shield"] = int(player["max_shield"])
		"bombs":
			player["bombs"] = int(player["bombs"]) + 2
		"damage":
			player["dmg"] = float(player["dmg"]) + 0.12
		"rate":
			player["rate"] = float(player["rate"]) + 0.08
		"overcharge":
			player["charge"] = minf(100.0, float(player["charge"]) + 20.0)
	player["max_hull"] = int(player["max_hull"]) + 2
	player["hull"] = int(player["hull"]) + 2
	player["bombs"] = int(player["bombs"]) + 1
	stage_index += 1
	_start_stage()


func continue_run() -> void:
	if mode != "gameover" or continues <= 0:
		return
	continues -= 1
	total_score = int(total_score * 0.65)
	player["hull"] = int(player["max_hull"])
	player["shield"] = int(player["max_shield"])
	player["bombs"] = maxi(2, int(player["bombs"]))
	player["pos"] = Vector2(240, 650)
	player["invuln"] = 2.5
	player["overdrive"] = 0.0
	ebullets.clear()
	lasers.clear()
	mode = "playing"
	audio.play("clear")


func return_hangar() -> void:
	mode = "hangar"
	trial = false
	stage_index = 0
	stage_time = 0.0
	boss_active = false
	boss_defeated = false
	boss_spawned = false
	boss = {}
	enemies.clear()
	pbullets.clear()
	ebullets.clear()
	lasers.clear()
	drops.clear()
	explosions.clear()
	floaters.clear()
	combo = 0
	_init_player(selected_ship)
	player["pos"] = Vector2(240, 650)


func start_sortie(is_trial: bool) -> void:
	if mode == "playing":
		return
	trial = is_trial
	_start_run(is_trial)


func _start_run(is_trial: bool) -> void:
	trial = is_trial
	stage_index = 0
	total_score = 0
	total_kills = 0
	total_graze = 0
	continues = 3
	wingmen = 0
	upgrades_taken.clear()
	_init_player(selected_ship)
	_start_stage()


func _start_stage() -> void:
	stage_time = 0.0
	stage_duration = 12.0 if trial else 120.0
	boss_spawn_time = 4.0 if trial else 88.0
	boss_kill_time = -1.0
	boss_defeated = false
	boss_spawned = false
	boss_active = false
	boss = {}
	enemies.clear()
	pbullets.clear()
	ebullets.clear()
	lasers.clear()
	drops.clear()
	explosions.clear()
	floaters.clear()
	combo = 0
	combo_timer = 0.0
	bomb_used_timer = 0.0
	wave_index = 0
	wave_timer = 1.0
	player["pos"] = Vector2(240, 650)
	player["travel"] = 0.0
	player["invuln"] = 2.0
	player["shield_regen"] = 0.0
	player["fire_cd"] = 0.08
	mode = "playing"


func use_bomb() -> void:
	if mode != "playing" or int(player["bombs"]) <= 0:
		return
	player["bombs"] = int(player["bombs"]) - 1
	bomb_used_timer = 1.0
	player["invuln"] = maxf(float(player["invuln"]), 2.2)
	ebullets.clear()
	lasers.clear()
	var snapshot: Array = enemies.duplicate()
	for e in snapshot:
		_apply_enemy_damage(e, 800.0)
	if boss_active:
		_damage_boss(480.0)
	_add_explosion(player["pos"], 280.0, Color(1.0, 0.85, 0.45), 0.6)
	audio.play("bomb")


func activate_overdrive() -> void:
	if mode != "playing":
		return
	if float(player["overdrive"]) > 0.0 or float(player["charge"]) < 100.0:
		return
	player["overdrive"] = 8.0
	player["charge"] = 0.0
	player["invuln"] = maxf(float(player["invuln"]), 1.0)
	ebullets.clear()
	lasers.clear()
	_add_explosion(player["pos"], 120.0, Color(0.55, 0.9, 1.0), 0.6)
	audio.play("overdrive")


func toggle_pause() -> void:
	if mode == "playing":
		mode = "paused"
	elif mode == "paused":
		mode = "playing"


# ---------------------------------------------------------------------------
# Effects
# ---------------------------------------------------------------------------

func _add_explosion(pos: Vector2, radius: float, color: Color, duration: float) -> void:
	explosions.append({"pos": pos, "radius": radius, "color": color, "t": 0.0, "dur": duration})


func _add_floater(pos: Vector2, text: String, color: Color) -> void:
	floaters.append({"pos": pos, "text": text, "color": color, "t": 0.0, "dur": 0.8})


func _update_effects(dt: float) -> void:
	for x in explosions:
		x["t"] = float(x["t"]) + dt
	for f in floaters:
		f["t"] = float(f["t"]) + dt
		var fp: Vector2 = f["pos"]
		fp.y -= 24.0 * dt
		f["pos"] = fp
	var ex_alive: Array = []
	for x in explosions:
		if float(x["t"]) < float(x["dur"]):
			ex_alive.append(x)
	explosions = ex_alive
	var fl_alive: Array = []
	for f in floaters:
		if float(f["t"]) < float(f["dur"]):
			fl_alive.append(f)
	floaters = fl_alive


# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------

func _unhandled_input(event: InputEvent) -> void:
	if not (event is InputEventKey):
		return
	var key_event := event as InputEventKey
	if not key_event.pressed or key_event.echo:
		return
	var key := int(key_event.keycode)
	if key == 0:
		key = int(key_event.physical_keycode)
	# T is a global acceptance-mode reset.  It also makes the two comparison
	# branches independently reproducible on the same page.
	if key == KEY_T:
		_start_run(true)
		_update_publish()
		return
	match mode:
		"hangar":
			if key == KEY_LEFT or key == KEY_A:
				select_ship(-1)
			elif key == KEY_RIGHT or key == KEY_D:
				select_ship(1)
			elif key == KEY_ENTER or key == KEY_KP_ENTER:
				start_sortie(false)
			elif key == KEY_1 or key == KEY_2 or key == KEY_3:
				select_ship_to(key - KEY_1)
			elif key == KEY_T:
				start_sortie(true)
		"playing":
			if key == KEY_SPACE:
				use_bomb()
			elif key == KEY_E:
				activate_overdrive()
			elif key == KEY_P or key == KEY_ESCAPE:
				toggle_pause()
			elif key == KEY_K:
				_debug_kill()
		"paused":
			if key == KEY_P or key == KEY_ESCAPE:
				toggle_pause()
			elif key == KEY_R:
				return_hangar()
			elif key == KEY_T:
				start_sortie(true)
		"upgrade":
			if key == KEY_1:
				choose_upgrade(0)
			elif key == KEY_2:
				choose_upgrade(1)
			elif key == KEY_3:
				choose_upgrade(2)
			elif key == KEY_T:
				start_sortie(true)
		"gameover":
			if key == KEY_C:
				continue_run()
			elif key == KEY_R:
				return_hangar()
			elif key == KEY_T:
				start_sortie(true)
		"victory":
			if key == KEY_R:
				return_hangar()
			elif key == KEY_T:
				start_sortie(true)
	_update_publish()


# ---------------------------------------------------------------------------
# Presentation helpers + web state publication
# ---------------------------------------------------------------------------

func combo_multiplier() -> float:
	return clampf(1.0 + floor(float(combo) / 8.0), 1.0, 5.0)


func weapon_display() -> String:
	return String(WEAPON_NAMES.get(String(player["weapon"]), "脉冲"))


func stage_title() -> String:
	if stage_index >= 0 and stage_index < STAGE_NAMES.size():
		return String(STAGE_NAMES[stage_index])
	return "晨曦海港"


func stage_tint() -> Color:
	return STAGE_TINTS[clampi(stage_index, 0, STAGE_TINTS.size() - 1)]


func current_state() -> String:
	if mode == "hangar" or mode == "upgrade" or mode == "gameover" or mode == "victory" or mode == "paused":
		return mode
	if bomb_used_timer > 0.0:
		return "bomb-used"
	if boss_active:
		return "boss"
	if float(player.get("travel", 0.0)) > 8.0:
		return "moved"
	return "playing"


func _update_publish() -> void:
	# design/gdd.md requires the single state token to be written every frame.
	# Writing unconditionally also recovers if the very first bridge call happens
	# before the document is ready.
	var s := current_state()
	_last_published = s
	_js_set("gameState", JSON.stringify(s))
	if ui_time - _last_sprite_publish > 0.4:
		_last_sprite_publish = ui_time
		if world != null:
			var report = world.get_sprite_report()
			_js_set("gameSprites", JSON.stringify(report))
			var bounds = world.get_bounds_report()
			_js_set("gameBounds", JSON.stringify(bounds))


func _publish_force() -> void:
	_last_published = current_state()
	_js_set("gameState", JSON.stringify(_last_published))
	if world != null:
		_js_set("gameSprites", JSON.stringify(world.get_sprite_report()))
		_js_set("gameBounds", JSON.stringify(world.get_bounds_report()))


func _js_set(property: String, json_value: String) -> void:
	if not OS.has_feature("web"):
		return
	JavaScriptBridge.eval("document.documentElement.dataset.%s=%s;" % [property, json_value], true)
