extends Control

## Custom bar/pip layer for the HUD.  All values are read from the live
## simulation every frame; nothing is pre-baked into the background image.

var main


func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE


func _draw() -> void:
	if main == null:
		return
	_draw_pips(Vector2(61, 9), int(main.player["hull"]), int(main.player["max_hull"]), Color(0.55, 0.95, 0.82))
	_draw_pips(Vector2(61, 31), int(main.player["shield"]), int(main.player["max_shield"]), Color(0.45, 0.82, 1.0))
	_draw_pips(Vector2(61, 53), int(main.player["bombs"]), maxi(5, int(main.player["bombs"])), Color(1.0, 0.77, 0.36))
	# stage progress
	var stage_ratio := clampf(main.stage_time / maxf(main.stage_duration, 0.01), 0.0, 1.0)
	draw_rect(Rect2(118, 43, 180, 4), Color(1, 1, 1, 0.12))
	draw_rect(Rect2(118, 43, 180 * stage_ratio, 4), Color(0.52, 0.88, 1.0, 0.9))
	# overdrive charge
	var charge := clampf(float(main.player["charge"]), 0.0, 100.0)
	draw_rect(Rect2(90, 778, 192, 8), Color(1, 1, 1, 0.10))
	var charge_col := Color(0.80, 0.55, 1.0)
	if charge >= 100.0:
		var pulse := 0.7 + 0.3 * absf(sin(main.ui_time * 8.0))
		charge_col = Color(1.0, 0.82, 0.38, pulse)
	draw_rect(Rect2(90, 778, 192 * charge / 100.0, 8), charge_col)
	if float(main.player["overdrive"]) > 0.0:
		var od_ratio := clampf(float(main.player["overdrive"]) / 8.0, 0.0, 1.0)
		draw_rect(Rect2(90, 778, 192 * od_ratio, 8), Color(0.55, 0.95, 1.0, 0.95))
	# boss bar
	if main.boss_active and not main.boss.is_empty():
		var ratio := clampf(float(main.boss["hp"]) / maxf(float(main.boss["max_hp"]), 1.0), 0.0, 1.0)
		draw_rect(Rect2(84, 71, 384, 9), Color(0, 0, 0, 0.55))
		var col := Color(1.0, 0.36, 0.28)
		if int(main.boss["phase"]) == 1:
			col = Color(1.0, 0.55, 0.24)
		elif int(main.boss["phase"]) == 2:
			col = Color(1.0, 0.78, 0.30)
		draw_rect(Rect2(84, 71, 384 * ratio, 9), col)
		for mark in [0.30, 0.65]:
			var x := 84.0 + 384.0 * float(mark)
			draw_line(Vector2(x, 69), Vector2(x, 82), Color(1, 1, 1, 0.55), 1.0)
		draw_rect(Rect2(84, 71, 384, 9), Color(1, 1, 1, 0.35), false, 1.0)


func _draw_pips(start: Vector2, current: int, maximum: int, color: Color) -> void:
	var count := clampi(maximum, 1, 9)
	var sz := Vector2(9.0, 7.0)
	for i in range(count):
		var pos := start + Vector2(float(i) * (sz.x + 3.0), 0.0)
		var filled := i < current
		draw_rect(Rect2(pos, sz), color if filled else Color(1, 1, 1, 0.11))
		draw_rect(Rect2(pos, sz), Color(1, 1, 1, 0.22), false, 1.0)
