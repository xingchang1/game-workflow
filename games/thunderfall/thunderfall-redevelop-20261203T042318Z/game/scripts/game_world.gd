extends Node2D

## Draws the scrolling playfield, enemies, projectiles, drops and effects.
## The three Seedream images are loaded from the manifest paths.  When a file is
## absent (or still importing) every entity has a procedural fallback, so the
## game remains fully playable and readable.

const Assets = preload("res://scripts/game_assets.gd")

const ENEMY_COLORS := {
	"scout": Color(0.95, 0.52, 0.33),
	"interceptor": Color(0.98, 0.42, 0.58),
	"gunship": Color(0.72, 0.72, 0.80),
	"laser": Color(0.95, 0.80, 0.38),
	"carrier": Color(0.60, 0.80, 0.95),
	"mine": Color(0.95, 0.62, 0.90),
}
const DROP_COLORS := {
	"P": Color(0.41, 0.73, 1.00),
	"L": Color(0.48, 0.94, 0.72),
	"A": Color(0.78, 0.58, 1.00),
	"N": Color(1.00, 0.83, 0.42),
}
const DROP_LETTERS := {"P": "P", "L": "L", "A": "A", "N": "N"}

var main
var bg_texture: Texture2D
var bg_sprites: Array = []
var bg_scale := 1.0
var bg_spacing := 800.0
var ship_texture: Texture2D
var ship_regions: Array = []
var boss_texture: Texture2D
var boss_region: Dictionary = {}
var player_sprite: Sprite2D
var boss_sprite: Sprite2D
var applied_ship := -1
var base_ship_scale := 1.0
var base_boss_scale := 1.0
var stars: Array = []
var clouds: Array = []


func setup(main_ref) -> void:
	main = main_ref
	_build_stars()
	_load_background()
	_load_ships()
	_load_boss()
	applied_ship = -1
	sync()


func _build_stars() -> void:
	var rng := RandomNumberGenerator.new()
	rng.seed = 90210
	stars.clear()
	for i in range(84):
		stars.append({
			"x": rng.randf_range(0.0, 480.0),
			"y": rng.randf_range(0.0, 800.0),
			"r": rng.randf_range(0.5, 1.8),
			"speed": rng.randf_range(0.25, 1.1),
			"alpha": rng.randf_range(0.12, 0.55),
		})
	clouds.clear()
	for i in range(8):
		clouds.append({
			"x": rng.randf_range(-40.0, 520.0),
			"y": rng.randf_range(0.0, 800.0),
			"w": rng.randf_range(90.0, 210.0),
			"h": rng.randf_range(24.0, 64.0),
			"alpha": rng.randf_range(0.035, 0.08),
		})


func _load_background() -> void:
	bg_texture = Assets.load_texture(Assets.BG_PATH)
	if bg_texture == null:
		return
	bg_scale = 480.0 / float(bg_texture.get_width())
	bg_spacing = float(bg_texture.get_height()) * bg_scale
	if bg_spacing < 10.0:
		bg_spacing = 800.0
	var count := int(ceil(800.0 / bg_spacing)) + 2
	for i in range(count):
		var s := Sprite2D.new()
		s.texture = bg_texture
		s.centered = false
		s.scale = Vector2(bg_scale, bg_scale)
		s.z_index = -10
		s.modulate = Color(0.60, 0.72, 0.82, 1.0)
		add_child(s)
		bg_sprites.append(s)


func _load_ships() -> void:
	ship_texture = Assets.load_texture(Assets.SHIP_PATH)
	ship_regions = Assets.ship_regions(ship_texture)
	player_sprite = Sprite2D.new()
	player_sprite.z_index = 1
	player_sprite.centered = true
	player_sprite.visible = false
	add_child(player_sprite)


func _load_boss() -> void:
	boss_texture = Assets.load_texture(Assets.BOSS_PATH)
	boss_region = Assets.boss_region(boss_texture)
	boss_sprite = Sprite2D.new()
	boss_sprite.z_index = 1
	boss_sprite.centered = true
	boss_sprite.visible = false
	if not boss_region.is_empty():
		boss_sprite.texture = boss_region["texture"]
		var size: Vector2 = (boss_region["texture"] as Texture2D).get_size()
		base_boss_scale = 196.0 / maxf(size.x, 1.0)
		boss_sprite.scale = Vector2(base_boss_scale, base_boss_scale)
	add_child(boss_sprite)


func _apply_ship_texture(index: int) -> void:
	applied_ship = index
	if player_sprite == null:
		return
	if index < 0 or index >= ship_regions.size():
		player_sprite.visible = false
		return
	var info: Dictionary = ship_regions[index]
	player_sprite.texture = info["texture"]
	var size: Vector2 = (info["texture"] as Texture2D).get_size()
	base_ship_scale = 64.0 / maxf(size.x, size.y)
	player_sprite.scale = Vector2(base_ship_scale, base_ship_scale)


func sync() -> void:
	if main == null:
		return
	_sync_background()
	_sync_player()
	_sync_boss()
	queue_redraw()


func _sync_background() -> void:
	if bg_sprites.is_empty():
		return
	var tint: Color = main.stage_tint()
	var playing: bool = main.mode == "playing" or main.mode == "paused"
	var scroll := 0.0
	if playing:
		scroll = main.stage_time * 48.0
	else:
		scroll = main.ui_time * 16.0
	var offset := fmod(scroll, bg_spacing)
	var boost := 1.0
	if main.mode == "hangar":
		tint = Color(0.62, 0.80, 0.95)
	elif main.mode == "victory":
		tint = Color(1.0, 0.85, 0.55)
	for i in range(bg_sprites.size()):
		var s: Sprite2D = bg_sprites[i]
		s.position = Vector2(0.0, -bg_spacing + offset + float(i) * bg_spacing)
		s.modulate = Color(tint.r * 0.72 * boost, tint.g * 0.80 * boost, tint.b * 0.88 * boost, 1.0)


func _sync_player() -> void:
	if player_sprite == null:
		return
	if main.selected_ship != applied_ship:
		_apply_ship_texture(int(main.selected_ship))
	var has_texture: bool = applied_ship >= 0 and applied_ship < ship_regions.size()
	if main.mode == "hangar":
		player_sprite.visible = has_texture
		player_sprite.position = Vector2(240.0, 574.0)
		player_sprite.scale = Vector2(base_ship_scale, base_ship_scale) * 1.45
		player_sprite.modulate = Color(1.0, 1.0, 1.0, 0.95)
		return
	if main.mode != "playing" and main.mode != "paused":
		player_sprite.visible = false
		return
	player_sprite.visible = has_texture and int(main.player["hull"]) > 0
	player_sprite.position = main.player["pos"]
	player_sprite.scale = Vector2(base_ship_scale, base_ship_scale) * 1.08
	var alpha := 1.0
	if float(main.player["invuln"]) > 0.0:
		alpha = 0.42 + 0.42 * absf(sin(main.ui_time * 30.0))
	player_sprite.modulate = Color(1.0, 1.0, 1.0, alpha)


func _sync_boss() -> void:
	if boss_sprite == null:
		return
	if not main.boss_active or main.boss.is_empty():
		boss_sprite.visible = false
		return
	boss_sprite.visible = not boss_region.is_empty() and (main.mode == "playing" or main.mode == "paused")
	boss_sprite.position = main.boss["pos"]
	var tint: Color = main.stage_tint()
	if int(main.boss["phase"]) == 2:
		tint = Color(1.0, 0.55, 0.45)
	boss_sprite.modulate = Color(tint.r, tint.g, tint.b, 1.0)
	if float(main.boss["invuln"]) > 0.0:
		var pulse := 0.72 + 0.28 * absf(sin(main.ui_time * 14.0))
		boss_sprite.modulate = Color(tint.r * pulse, tint.g * pulse, tint.b * pulse, 1.0)


func get_sprite_report() -> Dictionary:
	var out := {}
	var p_visible := player_sprite != null and player_sprite.visible
	var p_region: Array = []
	if applied_ship >= 0 and applied_ship < ship_regions.size():
		var box: Rect2i = ship_regions[applied_ship]["region"]
		p_region = [box.position.x, box.position.y, box.size.x, box.size.y]
	out["player"] = {
		"texture": Assets.SHIP_PATH if not ship_regions.is_empty() else "",
		"region": p_region,
		"visible": p_visible,
		"position": [player_sprite.position.x, player_sprite.position.y] if player_sprite != null else [0.0, 0.0],
	}
	var b_visible := boss_sprite != null and boss_sprite.visible
	var b_region: Array = []
	if not boss_region.is_empty():
		var box2: Rect2i = boss_region["region"]
		b_region = [box2.position.x, box2.position.y, box2.size.x, box2.size.y]
	out["boss"] = {
		"texture": Assets.BOSS_PATH if not boss_region.is_empty() else "",
		"region": b_region,
		"visible": b_visible,
		"position": [boss_sprite.position.x, boss_sprite.position.y] if boss_sprite != null else [0.0, 0.0],
	}
	out["background"] = {
		"texture": Assets.BG_PATH if bg_texture != null else "",
		"visible": bg_texture != null,
		"tile_height": bg_spacing,
	}
	return out


func get_bounds_report() -> Dictionary:
	var out := {}
	if player_sprite != null and player_sprite.visible and player_sprite.texture != null:
		var r: Rect2 = player_sprite.global_transform * player_sprite.get_rect()
		out["player"] = [r.position.x, r.position.y, r.size.x, r.size.y]
	if boss_sprite != null and boss_sprite.visible and boss_sprite.texture != null:
		var r2: Rect2 = boss_sprite.global_transform * boss_sprite.get_rect()
		out["boss"] = [r2.position.x, r2.position.y, r2.size.x, r2.size.y]
	return out


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

func _draw() -> void:
	if main == null:
		return
	var tint: Color = main.stage_tint()
	var scroll: float = main.stage_time * 48.0
	if not (main.mode == "playing" or main.mode == "paused"):
		scroll = main.ui_time * 16.0
	if bg_texture == null:
		_draw_procedural_background(tint, scroll)
	else:
		draw_rect(Rect2(0, 0, 480, 800), Color(0.02, 0.05, 0.08, 0.10))
	_draw_ambient(tint, scroll)
	if main.mode == "hangar":
		_draw_hangar_ship()
		_draw_hangar_decor(tint)
	else:
		_draw_lasers()
		_draw_enemies()
		_draw_drops()
		_draw_player_bullets()
		if main.mode == "playing" or main.mode == "paused":
			_draw_player_fallback()
			if main.boss_active:
				_draw_boss_fallback()
		_draw_enemy_bullets()
		_draw_effects()
		_draw_floaters()
	_draw_hud_backdrop()


func _draw_procedural_background(tint: Color, scroll: float) -> void:
	var top := Color(0.015, 0.045, 0.070)
	var bottom := Color(0.035, 0.095, 0.125)
	for i in range(20):
		var f := float(i) / 19.0
		var c := top.lerp(bottom, f)
		c = c.lerp(Color(tint.r * 0.10, tint.g * 0.13, tint.b * 0.15), 0.15)
		draw_rect(Rect2(0.0, float(i) * 40.0, 480.0, 41.0), c)
	# Sea light band
	draw_rect(Rect2(0, 300, 480, 240), Color(0.04, 0.12, 0.16, 0.22))
	for c in clouds:
		var cy := fmod(float(c["y"]) + scroll * 0.16, 920.0) - 60.0
		draw_circle(Vector2(float(c["x"]), cy), float(c["w"]) * 0.5, Color(tint.r * 0.5, tint.g * 0.6, tint.b * 0.7, float(c["alpha"])))
		draw_circle(Vector2(float(c["x"]) + float(c["w"]) * 0.28, cy + 8.0), float(c["w"]) * 0.28, Color(tint.r * 0.45, tint.g * 0.55, tint.b * 0.65, float(c["alpha"]) * 0.8))
	# Sparse metal structures hugging the edges.
	var structure_color := Color(0.10, 0.16, 0.20, 0.65)
	var edge_color := Color(tint.r * 0.22, tint.g * 0.28, tint.b * 0.32, 0.55)
	draw_colored_polygon(PackedVector2Array([Vector2(0, 180), Vector2(76, 230), Vector2(58, 330), Vector2(0, 360)]), structure_color)
	draw_colored_polygon(PackedVector2Array([Vector2(480, 420), Vector2(398, 470), Vector2(420, 600), Vector2(480, 640)]), structure_color)
	draw_colored_polygon(PackedVector2Array([Vector2(0, 560), Vector2(88, 610), Vector2(70, 700), Vector2(0, 738)]), Color(0.08, 0.13, 0.17, 0.6))
	for i in range(6):
		var yy := 120.0 + i * 118.0
		draw_line(Vector2(8, yy), Vector2(72, yy + 20), edge_color, 1.0)
		draw_line(Vector2(408, yy + 30), Vector2(472, yy + 12), edge_color, 1.0)
	# faint grid
	for i in range(1, 12):
		draw_line(Vector2(0, float(i) * 72.0), Vector2(480, float(i) * 72.0), Color(0.35, 0.6, 0.7, 0.025), 1.0)


func _draw_ambient(tint: Color, scroll: float) -> void:
	for s in stars:
		var yy := fmod(float(s["y"]) + scroll * float(s["speed"]), 800.0)
		var x := float(s["x"])
		var col := Color(tint.r, tint.g, tint.b, float(s["alpha"]))
		draw_circle(Vector2(x, yy), float(s["r"]), col)
	if main.mode != "hangar":
		draw_rect(Rect2(0, 88, 480, 2), Color(tint.r, tint.g, tint.b, 0.16))
		draw_rect(Rect2(0, 796, 480, 4), Color(0, 0, 0, 0.35))


func _draw_hangar_decor(tint: Color) -> void:
	draw_line(Vector2(42, 520), Vector2(438, 520), Color(tint.r, tint.g, tint.b, 0.22), 1.0)
	draw_line(Vector2(42, 520), Vector2(110, 500), Color(tint.r, tint.g, tint.b, 0.18), 1.0)
	draw_line(Vector2(438, 520), Vector2(370, 500), Color(tint.r, tint.g, tint.b, 0.18), 1.0)
	for i in range(11):
		var x := 50.0 + i * 38.0
		draw_line(Vector2(x, 526), Vector2(x, 536), Color(tint.r, tint.g, tint.b, 0.24), 1.0)


func _draw_hangar_ship() -> void:
	var has_texture: bool = applied_ship >= 0 and applied_ship < ship_regions.size()
	if not has_texture:
		_draw_player_shape(Vector2(240, 574), 1.45, int(main.selected_ship), 1.0, true)


func _draw_lasers() -> void:
	for l in main.lasers:
		var origin: Vector2 = l["origin"]
		var dir: Vector2 = l["dir"]
		var end := origin + dir * float(l["length"])
		if float(l["warn"]) > 0.0:
			var blink := 0.45 + 0.55 * absf(sin(main.ui_time * 36.0))
			draw_line(origin, end, Color(1.0, 0.24, 0.22, 0.25 * blink), 6.0)
			draw_line(origin, end, Color(1.0, 0.36, 0.28, 0.85 * blink), 1.6)
			var d := end - origin
			var step := d.length() / 12.0
			for i in range(12):
				var p := origin + d.normalized() * step * float(i)
				draw_circle(p, 2.2, Color(1.0, 0.5, 0.4, 0.65 * blink))
		else:
			var w := float(l["width"])
			draw_line(origin, end, Color(1.0, 0.3, 0.2, 0.20), w * 2.6)
			draw_line(origin, end, Color(1.0, 0.42, 0.26, 0.95), w)
			draw_line(origin, end, Color(1.0, 0.95, 0.85, 0.95), maxf(1.5, w * 0.28))


func _draw_enemies() -> void:
	for e in main.enemies:
		var pos: Vector2 = e["pos"]
		var r := float(e["radius"])
		var base: Color = ENEMY_COLORS.get(String(e["type"]), Color(0.9, 0.6, 0.5))
		if float(e["hit_flash"]) > 0.0:
			base = Color(1.0, 1.0, 1.0)
		match String(e["type"]):
			"scout":
				draw_colored_polygon(PackedVector2Array([pos + Vector2(-16, -9), pos + Vector2(16, -9), pos + Vector2(0, 17)]), base)
				draw_circle(pos + Vector2(0, -1), 3.2, Color(1.0, 0.88, 0.62))
			"interceptor":
				draw_colored_polygon(PackedVector2Array([pos + Vector2(-19, -3), pos + Vector2(0, -14), pos + Vector2(19, 0), pos + Vector2(0, 15)]), base)
				draw_line(pos + Vector2(-10, -7), pos + Vector2(10, -7), Color(1, 1, 1, 0.5), 1.5)
			"gunship":
				draw_rect(Rect2(pos + Vector2(-16, -18), Vector2(32, 34)), base)
				draw_colored_polygon(PackedVector2Array([pos + Vector2(-16, -4), pos + Vector2(-31, 8), pos + Vector2(-26, 16), pos + Vector2(-14, 12)]), base.darkened(0.18))
				draw_colored_polygon(PackedVector2Array([pos + Vector2(16, -4), pos + Vector2(31, 8), pos + Vector2(26, 16), pos + Vector2(14, 12)]), base.darkened(0.18))
				draw_circle(pos + Vector2(0, 5), 5.0, Color(1.0, 0.55, 0.28))
			"laser":
				draw_colored_polygon(PackedVector2Array([pos + Vector2(0, -24), pos + Vector2(20, -4), pos + Vector2(12, 18), pos + Vector2(-12, 18), pos + Vector2(-20, -4)]), base.darkened(0.15))
				draw_circle(pos + Vector2(0, 12), 5.5, Color(1.0, 0.35, 0.28))
			"carrier":
				draw_colored_polygon(PackedVector2Array([pos + Vector2(0, -26), pos + Vector2(30, -12), pos + Vector2(34, 12), pos + Vector2(0, 26), pos + Vector2(-34, 12), pos + Vector2(-30, -12)]), base.darkened(0.2))
				draw_rect(Rect2(pos + Vector2(-13, -7), Vector2(26, 18)), Color(0.15, 0.25, 0.30))
				draw_circle(pos + Vector2(0, 2), 5.0, Color(0.55, 0.92, 1.0))
			"mine":
				for i in range(6):
					var a := TAU * float(i) / 6.0
					draw_line(pos, pos + Vector2.from_angle(a) * (r + 5.0), base.darkened(0.15), 3.0)
				draw_circle(pos, r, base.darkened(0.25))
				draw_circle(pos, r * 0.42, Color(1.0, 0.85, 0.95))
		if float(e["hp"]) < float(e["max_hp"]) and String(e["type"]) in ["gunship", "laser", "carrier"]:
			var w := r * 1.7
			draw_rect(Rect2(pos + Vector2(-w * 0.5, -r - 13), Vector2(w, 3.0)), Color(0, 0, 0, 0.55))
			draw_rect(Rect2(pos + Vector2(-w * 0.5, -r - 13), Vector2(w * clampf(float(e["hp"]) / float(e["max_hp"]), 0.0, 1.0), 3.0)), Color(1.0, 0.62, 0.35))


func _draw_drops() -> void:
	var font: Font = main.font
	for d in main.drops:
		var pos: Vector2 = d["pos"]
		var kind := String(d["kind"])
		var col: Color = DROP_COLORS.get(kind, Color.WHITE)
		var blink := 1.0
		if float(d["ttl"]) < 2.0:
			blink = 0.45 + 0.55 * absf(sin(main.ui_time * 18.0))
		draw_circle(pos, 13.0, Color(0.02, 0.05, 0.07, 0.85))
		draw_arc(pos, 12.0, 0.0, TAU, 24, Color(col.r, col.g, col.b, 0.9 * blink), 2.0)
		draw_circle(pos, 9.0, Color(col.r, col.g, col.b, 0.18 * blink))
		if font != null:
			var letter := String(DROP_LETTERS.get(kind, "?"))
			var tw := font.get_string_size(letter, HORIZONTAL_ALIGNMENT_LEFT, -1, 15).x
			draw_string(font, pos + Vector2(-tw * 0.5, 6.0), letter, HORIZONTAL_ALIGNMENT_LEFT, -1, 15, Color(col.r, col.g, col.b, blink))


func _draw_player_bullets() -> void:
	for b in main.pbullets:
		var pos: Vector2 = b["pos"]
		var kind := String(b["kind"])
		match kind:
			"pulse", "nova_side":
				draw_line(pos, pos + Vector2(0, 12), Color(0.45, 0.80, 1.0, 0.55), 3.0)
				draw_circle(pos, 4.2, Color(0.80, 0.96, 1.0))
			"laser":
				var vel_l: Vector2 = b["vel"]
				var dir := vel_l.normalized()
				draw_line(pos - dir * 16.0, pos, Color(0.35, 0.95, 0.70, 0.35), 7.0)
				draw_line(pos - dir * 16.0, pos, Color(0.75, 1.0, 0.88, 0.95), 2.5)
			"homing":
				draw_circle(pos, 6.0, Color(0.78, 0.58, 1.0, 0.25))
				draw_colored_polygon(PackedVector2Array([pos + Vector2(0, -6), pos + Vector2(4, 0), pos + Vector2(0, 6), pos + Vector2(-4, 0)]), Color(0.88, 0.74, 1.0))
			"nova":
				draw_circle(pos, 9.0, Color(1.0, 0.80, 0.35, 0.30))
				draw_circle(pos, 5.5, Color(1.0, 0.90, 0.55))
				draw_arc(pos, float(b["blast_radius"]) * 0.5, 0.0, TAU, 16, Color(1.0, 0.72, 0.3, 0.18), 1.0)
			_:
				draw_circle(pos, 3.0, Color(0.8, 0.95, 1.0))


func _draw_enemy_bullets() -> void:
	for b in main.ebullets:
		var pos: Vector2 = b["pos"]
		var r := float(b["radius"])
		var col: Color = b["color"]
		draw_circle(pos, r * 1.9, Color(col.r, col.g, col.b, 0.14))
		draw_circle(pos, r + 1.6, Color(1.0, 1.0, 1.0, 0.92))
		draw_circle(pos, r, col)
		draw_circle(pos + Vector2(-r * 0.25, -r * 0.25), r * 0.32, Color(1.0, 1.0, 1.0, 0.55))


func _draw_effects() -> void:
	for x in main.explosions:
		var t := float(x["t"]) / maxf(float(x["dur"]), 0.001)
		var pos: Vector2 = x["pos"]
		var rad := float(x["radius"]) * (0.25 + 0.75 * t)
		var col: Color = x["color"]
		draw_circle(pos, rad * 0.55, Color(col.r, col.g, col.b, 0.16 * (1.0 - t)))
		draw_arc(pos, rad, 0.0, TAU, 28, Color(col.r, col.g, col.b, 0.78 * (1.0 - t)), 2.2)
		draw_arc(pos, rad * 0.55, 0.0, TAU, 20, Color(1.0, 0.92, 0.75, 0.5 * (1.0 - t)), 1.2)


func _draw_floaters() -> void:
	var font: Font = main.font
	if font == null:
		return
	for f in main.floaters:
		var t := float(f["t"]) / maxf(float(f["dur"]), 0.001)
		var pos: Vector2 = f["pos"]
		var col: Color = f["color"]
		var text := String(f["text"])
		var tw := font.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, 13).x
		draw_string(font, pos + Vector2(-tw * 0.5, 0), text, HORIZONTAL_ALIGNMENT_LEFT, -1, 13, Color(col.r, col.g, col.b, 1.0 - t))


func _draw_player_fallback() -> void:
	if player_sprite != null and player_sprite.visible:
		return
	if int(main.player["hull"]) <= 0:
		return
	var alpha := 1.0
	if float(main.player["invuln"]) > 0.0:
		alpha = 0.45 + 0.4 * absf(sin(main.ui_time * 30.0))
	_draw_player_shape(main.player["pos"], 1.08, int(main.player["ship"]), alpha, false)


func _draw_player_shape(pos: Vector2, scale_mul: float, ship_index: int, alpha: float, large: bool) -> void:
	var s := scale_mul
	var colors := [
		Color(0.95, 0.38, 0.34),
		Color(0.42, 0.76, 1.0),
		Color(0.95, 0.75, 0.32),
	]
	var body: Color = colors[clampi(ship_index, 0, 2)]
	body.a = alpha
	# engine exhaust
	var flame := Color(0.45, 0.80, 1.0, 0.55 * alpha)
	draw_colored_polygon(PackedVector2Array([pos + Vector2(-5, 20) * s, pos + Vector2(5, 20) * s, pos + Vector2(0, (38 + 5.0 * sin(main.ui_time * 24.0)) * s)]), flame)
	var points: PackedVector2Array
	match ship_index:
		0:
			points = PackedVector2Array([pos + Vector2(-7, -30) * s, pos + Vector2(7, -30) * s, pos + Vector2(11, -7) * s, pos + Vector2(31, 9) * s, pos + Vector2(30, 17) * s, pos + Vector2(9, 11) * s, pos + Vector2(5, 26) * s, pos + Vector2(-5, 26) * s, pos + Vector2(-9, 11) * s, pos + Vector2(-30, 17) * s, pos + Vector2(-31, 9) * s, pos + Vector2(-11, -7) * s])
		1:
			points = PackedVector2Array([pos + Vector2(-6, -31) * s, pos + Vector2(6, -31) * s, pos + Vector2(14, 1) * s, pos + Vector2(29, -9) * s, pos + Vector2(26, 12) * s, pos + Vector2(8, 20) * s, pos + Vector2(4, 27) * s, pos + Vector2(-4, 27) * s, pos + Vector2(-8, 20) * s, pos + Vector2(-26, 12) * s, pos + Vector2(-29, -9) * s, pos + Vector2(-14, 1) * s])
		_:
			points = PackedVector2Array([pos + Vector2(-12, -27) * s, pos + Vector2(12, -27) * s, pos + Vector2(16, -2) * s, pos + Vector2(34, 10) * s, pos + Vector2(32, 22) * s, pos + Vector2(12, 15) * s, pos + Vector2(8, 29) * s, pos + Vector2(-8, 29) * s, pos + Vector2(-12, 15) * s, pos + Vector2(-32, 22) * s, pos + Vector2(-34, 10) * s, pos + Vector2(-16, -2) * s])
	draw_colored_polygon(points, body)
	draw_polyline(points, Color(1, 1, 1, 0.35 * alpha), 1.0)
	var cockpit := Vector2(0, -9) * s + pos
	draw_circle(cockpit, (5.5 if large else 4.0) * s, Color(0.82, 0.96, 1.0, alpha))
	if float(main.player["overdrive"]) > 0.0 and not large:
		draw_arc(pos, 42.0 * s, 0.0, TAU, 28, Color(0.55, 0.9, 1.0, 0.32), 2.0)


func _draw_boss_fallback() -> void:
	if boss_sprite != null and boss_sprite.visible:
		return
	var pos: Vector2 = main.boss["pos"]
	var tint: Color = main.stage_tint()
	var armor := Color(0.22, 0.25, 0.31)
	var armor2 := Color(0.14, 0.16, 0.21)
	var wing := Color(tint.r * 0.38, tint.g * 0.40, tint.b * 0.46)
	draw_colored_polygon(PackedVector2Array([pos + Vector2(0, -48), pos + Vector2(58, -32), pos + Vector2(96, 4), pos + Vector2(74, 24), pos + Vector2(30, 12), pos + Vector2(20, 46), pos + Vector2(0, 58), pos + Vector2(-20, 46), pos + Vector2(-30, 12), pos + Vector2(-74, 24), pos + Vector2(-96, 4), pos + Vector2(-58, -32)]), armor)
	draw_colored_polygon(PackedVector2Array([pos + Vector2(-58, -32), pos + Vector2(-96, 4), pos + Vector2(-74, 24), pos + Vector2(-30, 12), pos + Vector2(-20, 46), pos + Vector2(0, 58), pos + Vector2(20, 46), pos + Vector2(30, 12), pos + Vector2(74, 24), pos + Vector2(96, 4), pos + Vector2(58, -32), pos + Vector2(0, -24)]), wing)
	draw_colored_polygon(PackedVector2Array([pos + Vector2(-20, -32), pos + Vector2(20, -32), pos + Vector2(30, 16), pos + Vector2(0, 40), pos + Vector2(-30, 16)]), armor2)
	var core_color := Color(1.0, 0.35, 0.28)
	if int(main.boss["phase"]) == 2:
		core_color = Color(1.0, 0.62, 0.2)
	var pulse := 0.7 + 0.3 * sin(main.ui_time * 8.0)
	draw_circle(pos + Vector2(0, 2), 22.0 * pulse, Color(core_color.r, core_color.g, core_color.b, 0.20))
	draw_circle(pos + Vector2(0, 2), 11.0, core_color)
	draw_circle(pos + Vector2(0, 2), 5.0, Color(1.0, 0.95, 0.85))
	for ex in [-42, 42]:
		draw_circle(pos + Vector2(float(ex), -10), 5.0, Color(0.9, 0.5, 0.35))
		draw_circle(pos + Vector2(float(ex), 22), 4.0, Color(0.9, 0.5, 0.35))


func _draw_hud_backdrop() -> void:
	# Layered letterbox tones; HUD labels live on their own CanvasLayer.
	draw_rect(Rect2(0, 0, 480, 88), Color(0.01, 0.03, 0.045, 0.72))
	draw_rect(Rect2(0, 88, 480, 1), Color(0.45, 0.78, 0.95, 0.30))
	draw_rect(Rect2(0, 744, 480, 56), Color(0.01, 0.03, 0.045, 0.74))
	draw_rect(Rect2(0, 744, 480, 1), Color(0.45, 0.78, 0.95, 0.22))
