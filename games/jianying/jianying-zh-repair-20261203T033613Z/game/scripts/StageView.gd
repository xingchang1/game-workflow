extends Node2D
## 舞台与角色绘制。负责本轮 Seedream 贴图的加载、去底、裁切与摆放，
## 以及其余程序绘制的皮影、红线、金印、粒子与提示牌。
## 同时把主角实际绘制边界写入 data-game-bounds（供 framing 验收）。

const STAGE_X := 40.0
const FLOOR_Y := 560.0
const HERO_ART_H := 300.0
const HERO_ART_MAX_W := 340.0

const BG_STAGE_PATH := "res://assets/seedream/bg-stage.png"
const BG_ENDING_PATH := "res://assets/seedream/bg-ending.png"
const HERO_PATH := "res://assets/seedream/hero-azhao.png"
const FOE_PATH := "res://assets/seedream/foe-set.png"

const UiFont := preload("res://scripts/UiFont.gd")

const INK := Color(0.10, 0.08, 0.10)
const BONE := Color(0.94, 0.87, 0.75)
const VERMILION := Color(0.64, 0.18, 0.13)
const GOLD := Color(1.0, 0.85, 0.53)
const RED_THREAD := Color(0.72, 0.11, 0.10)

# 与 Game.gd 折次表一致的只读副本（用于绘制与贴图定位）
const ACT_SEAL := [563.0, 713.0, 798.0]
const ACT_THREAD := [750.0, 900.0, 985.0]
const ACT_ENEMY_X := [0.0, 1010.0, 1060.0]
const WIND_BASE := {"sweep": 0.97, "thrust": 0.83, "heavy": 1.12}
const MOVE_LABEL := {"sweep": "横扫", "thrust": "直刺", "heavy": "重砸"}

var game = null

var bg_stage: Texture2D = null
var bg_ending: Texture2D = null

var hero_tex: Texture2D = null
var blade_tex: Texture2D = null
var general_tex: Texture2D = null
var foe_loaded := false

var hero_sprite: Sprite2D
var blade_sprite: Sprite2D
var general_sprite: Sprite2D
var overlay: Node2D

var hero_rect := Rect2(0.0, 0.0, 0.0, 0.0)
var shake := 0.0
var clock := 0.0

var hero_crop := Rect2i()
var blade_crop := Rect2i()
var general_crop := Rect2i()

var hero_src_ready := false
var hero_attempted := false


class Overlay extends Node2D:
	var stage_view = null

	func _draw() -> void:
		if stage_view != null:
			stage_view.draw_overlay(self)


func _ready() -> void:
	bg_stage = _try_tex(BG_STAGE_PATH)
	bg_ending = _try_tex(BG_ENDING_PATH)

	hero_sprite = Sprite2D.new()
	hero_sprite.name = "HeroSprite"
	hero_sprite.centered = false
	hero_sprite.z_index = 2
	add_child(hero_sprite)
	# 主角贴图的逐像素去底延迟到第一次上台时再做，标题首帧不被它阻塞。

	blade_sprite = Sprite2D.new()
	blade_sprite.name = "BladeSprite"
	blade_sprite.centered = false
	blade_sprite.z_index = 1
	blade_sprite.visible = false
	add_child(blade_sprite)

	general_sprite = Sprite2D.new()
	general_sprite.name = "GeneralSprite"
	general_sprite.centered = false
	general_sprite.z_index = 1
	general_sprite.visible = false
	add_child(general_sprite)

	overlay = Overlay.new()
	overlay.name = "Overlay"
	overlay.stage_view = self
	overlay.z_index = 10
	add_child(overlay)

	# 首帧之前先算一次主角边界，保证首帧发布的 data-game-bounds 不是零矩形。
	_update_sprites()
	set_process(true)


func _process(delta: float) -> void:
	clock += delta
	if shake > 0.0:
		shake = maxf(0.0, shake - delta * 26.0)
		position = Vector2(randf_range(-shake, shake), randf_range(-shake, shake))
	else:
		position = Vector2.ZERO
	_update_sprites()
	overlay.queue_redraw()


func _try_tex(path: String) -> Texture2D:
	if not ResourceLoader.exists(path):
		return null
	var res = load(path)
	if res is Texture2D:
		return res
	return null


# =========================================================
# 贴图去底、裁切
# =========================================================

func _corner_color(data: PackedByteArray, w: int, h: int) -> Array:
	# 用四角区域的平均色推定浅米色底，避免生成图的轻微色偏导致去底失败。
	var corners := [Vector2i(0, 0), Vector2i(w - 1, 0), Vector2i(0, h - 1), Vector2i(w - 1, h - 1)]
	var r := 0
	var g := 0
	var b := 0
	var n := 0
	for c in corners:
		var cx: int = c.x
		var cy: int = c.y
		for dy in range(-5, 6):
			var y: int = clampi(cy + dy, 0, h - 1)
			for dx in range(-5, 6):
				var x: int = clampi(cx + dx, 0, w - 1)
				var o: int = (y * w + x) * 4
				if data[o + 3] >= 32:
					r += int(data[o])
					g += int(data[o + 1])
					b += int(data[o + 2])
					n += 1
	if n <= 0:
		return [239, 230, 214]
	return [int(r / n), int(g / n), int(b / n)]


func _prep_char(tex: Texture2D, max_w: int = 640) -> Dictionary:
	if tex == null:
		return {}
	var src: Image = tex.get_image()
	if src == null:
		return {}
	var img: Image = src.duplicate() as Image
	if img == null:
		return {}
	if img.is_compressed():
		img.decompress()
	if img.get_format() != Image.FORMAT_RGBA8:
		img.convert(Image.FORMAT_RGBA8)

	var w := img.get_width()
	var h := img.get_height()
	if w < 16 or h < 16:
		return {}
	if w > max_w:
		var ratio := float(max_w) / float(w)
		w = max_w
		h = maxi(1, int(round(float(h) * ratio)))
		img.resize(w, h, Image.INTERPOLATE_BILINEAR)

	var data: PackedByteArray = img.get_data()
	var bg := _corner_color(data, w, h)
	var bg_r: int = bg[0]
	var bg_g: int = bg[1]
	var bg_b: int = bg[2]

	var cols := PackedInt32Array()
	cols.resize(w)
	cols.fill(0)
	var rows := PackedInt32Array()
	rows.resize(h)
	rows.fill(0)
	var opaque := 0

	for y in range(h):
		var row := y * w
		for x in range(w):
			var o: int = (row + x) * 4
			if data[o + 3] < 24:
				continue
			var dr: int = absi(int(data[o]) - bg_r)
			var dg: int = absi(int(data[o + 1]) - bg_g)
			var db: int = absi(int(data[o + 2]) - bg_b)
			# 只去掉接近底色的像素；骨白勾线与底色相近，靠逐通道上限保住。
			if dr + dg + db <= 40 and maxi(dr, maxi(dg, db)) <= 16:
				data[o + 3] = 0
				continue
			cols[x] += 1
			rows[y] += 1
			opaque += 1

	if opaque < 256:
		return {}

	# 用有像素密度的行列定裁边，避免残留噪点把裁切框撑到整张画布。
	var minx := 0
	while minx < w - 1 and cols[minx] < 2:
		minx += 1
	var maxx := w - 1
	while maxx > minx and cols[maxx] < 2:
		maxx -= 1
	var miny := 0
	while miny < h - 1 and rows[miny] < 2:
		miny += 1
	var maxy := h - 1
	while maxy > miny and rows[maxy] < 2:
		maxy -= 1

	var out_img := Image.create_from_data(w, h, false, Image.FORMAT_RGBA8, data)
	if out_img == null:
		return {}
	var crop := Rect2i(minx, miny, maxx - minx + 1, maxy - miny + 1)
	return {
		"tex": ImageTexture.create_from_image(out_img.get_region(crop)),
		"crop": crop,
		"cols": cols,
		"img": out_img,
		"w": w,
		"h": h,
		"opaque": opaque
	}


func _ensure_hero() -> void:
	if hero_attempted:
		return
	hero_attempted = true
	var src := _try_tex(HERO_PATH)
	if src == null:
		return
	var entry := _prep_char(src, 640)
	if entry.is_empty():
		return
	hero_tex = entry["tex"]
	hero_crop = entry["crop"]
	hero_sprite.texture = hero_tex
	hero_src_ready = true


func _ensure_foe() -> void:
	if foe_loaded:
		return
	foe_loaded = true
	var src := _try_tex(FOE_PATH)
	if src == null:
		return
	var entry := _prep_char(src, 640)
	if entry.is_empty():
		return
	var img: Image = entry["img"]
	var cols: PackedInt32Array = entry["cols"]
	var crop: Rect2i = entry["crop"]
	var w: int = entry["w"]
	var h: int = entry["h"]

	# 找两名角色之间的空列，切成两张贴图
	var split := int(w * 0.5)
	var best_len := 0
	var run_start := -1
	var run_len := 0
	for x in range(int(w * 0.28), int(w * 0.72)):
		if cols[x] <= 1:
			if run_start < 0:
				run_start = x
				run_len = 0
			run_len += 1
			if run_len > best_len:
				best_len = run_len
				split = run_start + run_len / 2
		else:
			run_start = -1
			run_len = 0

	var left_rect := Rect2i(crop.position.x, crop.position.y,
		maxi(1, split - crop.position.x), crop.size.y)
	var right_rect := Rect2i(split, crop.position.y,
		maxi(1, crop.position.x + crop.size.x - split), crop.size.y)

	var left_img := img.get_region(left_rect)
	var right_img := img.get_region(right_rect)
	blade_tex = ImageTexture.create_from_image(left_img)
	general_tex = ImageTexture.create_from_image(right_img)
	blade_sprite.texture = blade_tex
	general_sprite.texture = general_tex
	blade_crop = left_rect
	general_crop = right_rect
	# 记录各自实际不透明包围盒（近似：整段高度）
	blade_sprite.visible = false
	general_sprite.visible = false


func _update_sprites() -> void:
	if game == null:
		return
	var show_hero: bool = game.scene == "fight" or game.scene == "story"
	var sx: float = STAGE_X + game.hero_x

	if show_hero and not hero_src_ready:
		_ensure_hero()

	if show_hero and hero_src_ready:
		var tw := float(hero_tex.get_width())
		var th := float(hero_tex.get_height())
		var sc := HERO_ART_H / th
		if tw * sc > HERO_ART_MAX_W:
			sc = HERO_ART_MAX_W / tw
		hero_sprite.scale = Vector2(sc, sc)
		hero_sprite.position = Vector2(sx - tw * sc * 0.5, FLOOR_Y - th * sc)
		hero_sprite.visible = true
		hero_sprite.flip_h = game.facing < 0
		hero_sprite.modulate = Color(1.0, 0.62, 0.62) if game.invuln > 0.0 else Color.WHITE
		hero_rect = hero_sprite.get_global_transform() * hero_sprite.get_rect()
	else:
		hero_sprite.visible = false
		hero_rect = Rect2(sx - 120.0, FLOOR_Y - 310.0, 300.0, 310.0)

	var foe_visible: bool = game.scene == "fight" and int(game.act) > 0
	if foe_visible:
		_ensure_foe()
		if game.act == 1 and blade_tex != null:
			_place_foe(blade_sprite, blade_tex, 300.0)
		elif game.act == 2 and general_tex != null:
			_place_foe(general_sprite, general_tex, 320.0)
	blade_sprite.visible = foe_visible and game.act == 1 and blade_tex != null
	general_sprite.visible = foe_visible and game.act == 2 and general_tex != null


func _place_foe(sprite: Sprite2D, tex: Texture2D, target_h: float) -> void:
	var tw := float(tex.get_width())
	var th := float(tex.get_height())
	var sc := target_h / th
	var ex: float = STAGE_X + float(ACT_ENEMY_X[game.act])
	sprite.scale = Vector2(sc, sc)
	sprite.position = Vector2(ex - tw * sc * 0.5, FLOOR_Y - th * sc)
	sprite.modulate = Color.WHITE
	if game.enemy == "wind":
		sprite.modulate = Color(1.0, 0.86, 0.78)


# =========================================================
# 主绘制
# =========================================================

func _draw() -> void:
	if game == null:
		return
	var ending_bg: bool = game.scene == "ending"
	if ending_bg and bg_ending != null:
		draw_texture_rect(bg_ending, Rect2(0, 0, 1280, 720), false)
	elif bg_stage != null:
		draw_texture_rect(bg_stage, Rect2(0, 0, 1280, 720), false)
		draw_rect(Rect2(0, 0, 1280, 720), Color(0.04, 0.03, 0.05, 0.18))
	else:
		if ending_bg:
			_draw_ending_fallback()
		else:
			_draw_stage_fallback()

	# 舞台下缘与脚底线
	draw_line(Vector2(STAGE_X, FLOOR_Y), Vector2(STAGE_X + 1200.0, FLOOR_Y), Color(0.08, 0.05, 0.06, 0.55), 2.0)
	draw_line(Vector2(0, 640), Vector2(1280, 640), Color(0.08, 0.05, 0.06, 0.4), 1.0)

	if game.scene == "title" or ending_bg:
		return

	# 金印
	if int(game.act) < 3:
		_draw_seal()
	# 红线
	if int(game.act) < 3 and game.thread != "cut":
		_draw_thread()
	elif int(game.act) < 3 and game.thread == "cut":
		_draw_cut_thread()

	# 地面影
	_draw_ground_shadow(STAGE_X + game.hero_x, 1.0)
	if game.scene == "fight" and int(game.act) > 0:
		_draw_ground_shadow(STAGE_X + float(ACT_ENEMY_X[game.act]), 1.15)

	# 无贴图时程序绘制角色
	if game.scene == "fight":
		if int(game.act) == 1 and blade_tex == null:
			_draw_foe_proc(STAGE_X + 1010.0, false, game.enemy)
		elif int(game.act) == 2 and general_tex == null:
			_draw_foe_proc(STAGE_X + 1060.0, true, game.enemy)
	if not hero_src_ready:
		_draw_hero_proc(STAGE_X + game.hero_x)


func _draw_stage_fallback() -> void:
	# 夜色与后墙
	draw_rect(Rect2(0, 0, 1280, 720), Color(0.075, 0.065, 0.11))
	for i in range(18):
		var t := float(i) / 17.0
		var c := Color(0.09, 0.08, 0.14).lerp(Color(0.19, 0.12, 0.12), t)
		draw_rect(Rect2(0, 40.0 + i * 26.0, 1280, 26.0), c)
	# 纸窗
	draw_rect(Rect2(470, 150, 340, 190), Color(0.11, 0.12, 0.18))
	draw_rect(Rect2(484, 164, 312, 162), Color(0.47, 0.43, 0.38, 0.75))
	for i in range(5):
		draw_line(Vector2(484 + i * 78, 164), Vector2(484 + i * 78, 326), Color(0.16, 0.12, 0.12), 2.0)
	for i in range(3):
		draw_line(Vector2(484, 164 + i * 54), Vector2(796, 164 + i * 54), Color(0.16, 0.12, 0.12), 2.0)
	# 侧幕
	draw_colored_polygon(PackedVector2Array([
		Vector2(0, 0), Vector2(150, 0), Vector2(112, 700), Vector2(0, 700)
	]), Color(0.30, 0.11, 0.10))
	draw_colored_polygon(PackedVector2Array([
		Vector2(1280, 0), Vector2(1130, 0), Vector2(1168, 700), Vector2(1280, 700)
	]), Color(0.27, 0.10, 0.10))
	# 灯与光
	draw_circle(Vector2(920, 120), 22, Color(0.92, 0.62, 0.30))
	for i in range(7):
		draw_circle(Vector2(920, 120), 40.0 + i * 26.0, Color(1.0, 0.80, 0.45, 0.045))
	# 台板
	draw_rect(Rect2(0, FLOOR_Y, 1280, 160), Color(0.36, 0.22, 0.15))
	for i in range(6):
		draw_line(Vector2(0, FLOOR_Y + 14 + i * 26), Vector2(1280, FLOOR_Y + 14 + i * 26),
			Color(0.22, 0.12, 0.09, 0.6), 2.0)
	for i in range(11):
		draw_line(Vector2(40 + i * 120, FLOOR_Y), Vector2(20 + i * 120, 720), Color(0.24, 0.13, 0.10, 0.35), 1.0)
	# 上缘压暗
	draw_rect(Rect2(0, 0, 1280, 104), Color(0.03, 0.02, 0.04, 0.55))
	draw_rect(Rect2(0, 616, 1280, 104), Color(0.02, 0.02, 0.03, 0.62))


func _draw_ending_fallback() -> void:
	draw_rect(Rect2(0, 0, 1280, 720), Color(0.42, 0.47, 0.55))
	for i in range(22):
		var t := float(i) / 21.0
		var c := Color(0.50, 0.55, 0.64).lerp(Color(0.96, 0.71, 0.40), t)
		draw_rect(Rect2(0, i * 33.0, 1280, 33.0), c)
	# 左侧门框
	draw_rect(Rect2(0, 0, 330, 720), Color(0.23, 0.15, 0.12, 0.85))
	draw_rect(Rect2(250, 120, 300, 470), Color(0.10, 0.07, 0.07))
	draw_rect(Rect2(270, 140, 260, 430), Color(0.52, 0.43, 0.36))
	# 挂着的将军皮偶
	draw_line(Vector2(400, 140), Vector2(400, 260), Color(0.25, 0.18, 0.12), 3.0)
	draw_colored_polygon(PackedVector2Array([
		Vector2(400, 250), Vector2(450, 300), Vector2(470, 440),
		Vector2(410, 470), Vector2(355, 380), Vector2(370, 290)
	]), Color(0.55, 0.20, 0.16))
	draw_colored_polygon(PackedVector2Array([
		Vector2(385, 240), Vector2(430, 236), Vector2(422, 290), Vector2(378, 292)
	]), Color(0.32, 0.14, 0.13))
	# 右侧晨空与长凳
	draw_rect(Rect2(870, 470, 300, 16), Color(0.28, 0.20, 0.15))
	draw_rect(Rect2(900, 486, 14, 74), Color(0.24, 0.17, 0.13))
	draw_rect(Rect2(1126, 486, 14, 74), Color(0.24, 0.17, 0.13))


func _draw_seal() -> void:
	var seal_x: float = STAGE_X + float(ACT_SEAL[game.act])
	var lit := false
	if int(game.act) == 0:
		lit = game.shadow == "big" and absf(game.hero_x - 563.0) <= 20.0 and game.thread != "cut"
	else:
		lit = int(game.enemy_hp) <= 0 and game.thread != "cut"
	var base := Color(1.0, 0.84, 0.40, 0.90) if lit else Color(0.66, 0.55, 0.36, 0.55)
	draw_set_transform(Vector2(seal_x, FLOOR_Y - 2), 0.0, Vector2(1.0, 0.28))
	draw_circle(Vector2.ZERO, 52.0, Color(base.r, base.g, base.b, 0.18 if lit else 0.10))
	draw_arc(Vector2.ZERO, 52.0, 0.0, TAU, 48, base, 3.0, true)
	draw_arc(Vector2.ZERO, 40.0, 0.0, TAU, 40, Color(base.r, base.g, base.b, 0.7), 1.5, true)
	draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)

	var label := "已就位" if lit else "枪位"
	var f: Font = UiFont.get_font()
	var col := Color(1.0, 0.88, 0.55) if lit else Color(0.72, 0.64, 0.52)
	draw_string(f, Vector2(seal_x - 40.0, FLOOR_Y + 34.0), label, HORIZONTAL_ALIGNMENT_CENTER, 80.0, 18, col)
	if int(game.act) == 0 and game.shadow == "big" and absf(game.hero_x - 563.0) <= 20.0:
		draw_dashed_line(Vector2(seal_x + 90.0, FLOOR_Y - 180.0),
			Vector2(STAGE_X + float(ACT_THREAD[0]), 320.0),
			Color(1.0, 0.85, 0.5, 0.35), 2.0, 9.0)


func _draw_thread() -> void:
	var tx: float = STAGE_X + float(ACT_THREAD[game.act])
	var knot := Vector2(tx, 320.0)
	draw_line(Vector2(tx, 112.0), knot, RED_THREAD, 3.0, true)
	draw_line(Vector2(tx, 112.0), Vector2(tx + 10.0, 210.0), Color(0.55, 0.08, 0.08, 0.55), 2.0, true)
	draw_circle(knot, 8.0, RED_THREAD)
	draw_circle(knot, 13.0, Color(0.9, 0.2, 0.15, 0.18))
	var f: Font = UiFont.get_font()
	draw_string(f, Vector2(tx + 16.0, 300.0), "红线", HORIZONTAL_ALIGNMENT_LEFT, -1, 16, Color(0.98, 0.72, 0.64))


func _draw_cut_thread() -> void:
	var tx: float = STAGE_X + float(ACT_THREAD[game.act])
	draw_line(Vector2(tx, 112.0), Vector2(tx - 8.0, 236.0), Color(0.55, 0.10, 0.09), 3.0, true)
	draw_line(Vector2(tx + 4.0, 112.0), Vector2(tx + 18.0, 200.0), Color(0.55, 0.10, 0.09, 0.7), 2.0, true)
	draw_line(Vector2(tx - 12.0, 300.0), Vector2(tx + 12.0, 330.0), RED_THREAD, 3.0, true)
	draw_line(Vector2(tx + 12.0, 300.0), Vector2(tx - 10.0, 334.0), RED_THREAD, 3.0, true)
	var f: Font = UiFont.get_font()
	draw_string(f, Vector2(tx + 18.0, 300.0), "已断", HORIZONTAL_ALIGNMENT_LEFT, -1, 16, Color(0.92, 0.64, 0.58))


func _draw_ground_shadow(world_screen_x: float, scale_f: float) -> void:
	draw_set_transform(Vector2(world_screen_x, FLOOR_Y + 2.0), 0.0, Vector2(1.0, 0.26))
	draw_circle(Vector2.ZERO, 52.0 * scale_f, Color(0.02, 0.01, 0.02, 0.38))
	draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)


# =========================================================
# 程序绘制角色（无贴图时）
# =========================================================

func _draw_hero_proc(sx: float) -> void:
	var lean := 0.0
	if game.attack_kind == "thrust":
		lean = 10.0
	elif game.attack_kind == "up":
		lean = 4.0
	var bob := sin(clock * 3.0) * 2.0 if game.scene != "ending" else 0.0
	var x := sx + lean
	var y := FLOOR_Y + bob
	var body := Color(0.55, 0.23, 0.17)
	var edge := BONE
	# 腿
	draw_line(Vector2(x - 10, y - 110), Vector2(x - 26, y - 2), body, 11.0, true)
	draw_line(Vector2(x + 8, y - 108), Vector2(x + 28, y - 2), body, 11.0, true)
	draw_line(Vector2(x - 30, y), Vector2(x - 6, y), edge, 4.0, true)
	draw_line(Vector2(x + 22, y), Vector2(x + 40, y), edge, 4.0, true)
	# 躯干
	draw_colored_polygon(PackedVector2Array([
		Vector2(x - 18, y - 196), Vector2(x + 20, y - 196),
		Vector2(x + 26, y - 100), Vector2(x - 22, y - 100)
	]), body)
	draw_line(Vector2(x - 18, y - 196), Vector2(x - 22, y - 100), edge, 2.0, true)
	draw_line(Vector2(x + 20, y - 196), Vector2(x + 26, y - 100), edge, 2.0, true)
	# 头
	draw_circle(Vector2(x + 6, y - 218), 20.0, body)
	draw_arc(Vector2(x + 6, y - 218), 20.0, 0.0, TAU, 24, edge, 2.0, true)
	draw_circle(Vector2(x + 12, y - 220), 3.0, edge)
	# 手臂
	draw_line(Vector2(x + 8, y - 178), Vector2(x + 34, y - 158), body, 9.0, true)
	draw_line(Vector2(x + 4, y - 150), Vector2(x + 40, y - 140), body, 8.0, true)
	# 长枪
	var tip_len := 173.0 if game.shadow == "big" else 138.0
	var tip := Vector2(x + tip_len, y - 226.0)
	draw_line(Vector2(x + 26, y - 128), tip, Color(0.22, 0.15, 0.10), 4.0, true)
	draw_colored_polygon(PackedVector2Array([
		tip, tip + Vector2(18, -6), tip + Vector2(6, 10)
	]), Color(0.86, 0.80, 0.66))
	draw_line(Vector2(x - 20, y - 190), Vector2(x - 34, y - 150), body, 7.0, true)


func _draw_foe_proc(sx: float, is_general: bool, foe_state: String) -> void:
	var y := FLOOR_Y
	var body := Color(0.13, 0.10, 0.11) if is_general else Color(0.35, 0.29, 0.26)
	var accent := Color(0.79, 0.60, 0.31) if is_general else Color(0.55, 0.16, 0.14)
	var h := 250.0 if not is_general else 290.0
	var lean := 0.0
	if foe_state == "wind":
		lean = -10.0
	elif foe_state == "active":
		lean = 22.0
	var x := sx + lean
	# 腿与躯干
	draw_line(Vector2(x - 8, y - h * 0.42), Vector2(x - 24, y - 2), body, 13.0, true)
	draw_line(Vector2(x + 8, y - h * 0.42), Vector2(x + 22, y - 2), body, 13.0, true)
	draw_colored_polygon(PackedVector2Array([
		Vector2(x - 30, y - h), Vector2(x + 26, y - h),
		Vector2(x + 34, y - h * 0.40), Vector2(x - 34, y - h * 0.40)
	]), body)
	if is_general:
		# 肩甲与披风
		draw_colored_polygon(PackedVector2Array([
			Vector2(x - 34, y - h), Vector2(x - 66, y - h * 0.80),
			Vector2(x - 48, y - h * 0.35), Vector2(x - 26, y - h * 0.62)
		]), Color(0.45, 0.14, 0.12))
		draw_arc(Vector2(x - 26, y - h * 0.92), 24.0, -1.2, 1.4, 16, accent, 3.0, true)
		draw_arc(Vector2(x + 22, y - h * 0.92), 24.0, 1.7, 4.3, 16, accent, 3.0, true)
	else:
		draw_line(Vector2(x - 20, y - h * 0.86), Vector2(x - 34, y - h * 0.42), accent, 4.0, true)
	# 头盔
	draw_colored_polygon(PackedVector2Array([
		Vector2(x - 18, y - h - 20), Vector2(x + 22, y - h - 20),
		Vector2(x + 26, y - h + 14), Vector2(x - 22, y - h + 14)
	]), body)
	draw_line(Vector2(x - 18, y - h - 20), Vector2(x + 22, y - h - 20), accent, 3.0, true)
	# 兵器
	var wep_tip := Vector2(x - 150.0, y - h * 0.78)
	var wep_base := Vector2(x - 10.0, y - h * 0.55)
	draw_line(wep_base, wep_tip, Color(0.16, 0.12, 0.10), 5.0, true)
	if is_general:
		draw_colored_polygon(PackedVector2Array([
			wep_tip, wep_tip + Vector2(-18, -8), wep_tip + Vector2(10, -6)
		]), accent)
	else:
		draw_colored_polygon(PackedVector2Array([
			wep_tip, wep_tip + Vector2(26, -16), wep_tip + Vector2(14, 6)
		]), Color(0.72, 0.70, 0.64))


# =========================================================
# 前景叠加（Overlay 子节点绘制）
# =========================================================

func draw_overlay(cv: CanvasItem) -> void:
	if game == null:
		return
	var f: Font = UiFont.get_font()
	var hsx: float = STAGE_X + float(game.hero_x)

	# 敌方提示牌
	if game.scene == "fight" and int(game.act) > 0 and int(game.enemy_hp) > 0:
		var ex: float = STAGE_X + float(ACT_ENEMY_X[game.act])
		var label := ""
		var ratio := 0.0
		if game.enemy == "wind":
			label = MOVE_LABEL.get(game.enemy_move, "起手")
			var total: float = float(WIND_BASE[game.enemy_move]) + (0.28 if int(game.act) == 2 else 0.0)
			ratio = 1.0 - clampf(game.enemy_timer / total, 0.0, 1.0)
			_plate(cv, f, ex - 70.0, 190.0, 140.0, 54.0, label, ratio)
			if game.enemy_move == "heavy":
				cv.draw_set_transform(Vector2(hsx, FLOOR_Y - 2.0), 0.0, Vector2(1.0, 0.3))
				cv.draw_circle(Vector2.ZERO, 74.0, Color(0.85, 0.12, 0.10, 0.20 + 0.12 * sin(clock * 12.0)))
				cv.draw_arc(Vector2.ZERO, 74.0, 0.0, TAU, 40, Color(0.95, 0.28, 0.20, 0.9), 3.0, true)
				cv.draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
				cv.draw_string(f, Vector2(hsx - 60.0, FLOOR_Y - 86.0), "闪步！", HORIZONTAL_ALIGNMENT_CENTER, 120.0, 18, Color(1.0, 0.45, 0.35))
		elif game.enemy == "active":
			_plate(cv, f, ex - 70.0, 190.0, 140.0, 54.0, MOVE_LABEL.get(game.enemy_move, "出招"), 1.0)
		elif game.enemy == "recover" or game.enemy == "stun":
			_plate(cv, f, ex - 78.0, 190.0, 156.0, 54.0, "现在反击", 1.0, Color(0.38, 0.72, 0.44))

	# 学招标记
	if game.mimic_pending and game.scene == "fight":
		var ex2: float = STAGE_X + float(ACT_ENEMY_X[game.act])
		cv.draw_string(f, Vector2(ex2 - 90.0, 170.0), "学招·" + game.mimic_label,
			HORIZONTAL_ALIGNMENT_CENTER, 180.0, 20, Color(1.0, 0.5, 0.38))

	# 蓄力条与「挑」
	if game.scene == "fight" and game.state == "play":
		if game.charging:
			var bx := hsx + 28.0
			var by := FLOOR_Y - 42.0
			cv.draw_rect(Rect2(bx, by, 42.0, 8.0), Color(0.12, 0.09, 0.08, 0.85))
			var ratio2 := clampf(game.charge_t / 0.30, 0.0, 1.0)
			cv.draw_rect(Rect2(bx, by, 42.0 * ratio2, 8.0), GOLD)
			cv.draw_rect(Rect2(bx, by, 42.0, 8.0), Color(0.95, 0.85, 0.6, 0.6), false, 1.0)
			if ratio2 >= 1.0:
				cv.draw_string(f, Vector2(hsx - 40.0, FLOOR_Y - 300.0), "挑",
					HORIZONTAL_ALIGNMENT_CENTER, 80.0, 30, GOLD)

	# 架枪护弧
	if game.guard_held:
		var center := Vector2(hsx + 40.0, FLOOR_Y - 170.0)
		cv.draw_arc(center, 58.0, -1.25, 1.25, 24, Color(0.80, 0.88, 1.0, 0.75), 4.0, true)
	# 闪步残影
	if game.dodge_timer > 0.0:
		for i in range(3):
			cv.draw_circle(Vector2(hsx - float(i + 1) * float(game.dodge_dir) * 22.0, FLOOR_Y - 170.0),
				26.0 - i * 6.0, Color(0.85, 0.9, 1.0, 0.10))

	# 出枪枪线
	if game.attack_kind != "":
		var length := 210.0 if game.attack_kind == "up" else 190.0
		var tip := Vector2(hsx + length, FLOOR_Y - 260.0)
		if game.attack_kind == "up":
			tip = Vector2(hsx + 185.0, FLOOR_Y - 330.0)
		cv.draw_line(Vector2(hsx + 30.0, FLOOR_Y - 190.0), tip, Color(1.0, 0.93, 0.72, 0.55), 5.0, true)
		cv.draw_circle(tip, 7.0, Color(1.0, 0.95, 0.8, 0.8))

	# 粒子
	for p in game.particles:
		var life: float = float(p["life"]) / float(p["max"])
		var c: Color = p["color"]
		cv.draw_circle(p["pos"], float(p["size"]) * (0.4 + life), Color(c.r, c.g, c.b, life))

	# 尾声两处去处
	if game.scene == "story" and game.state == "choice":
		var lamp_x := 200.0
		var mouth_x := 1080.0
		var left_hot: bool = game.hero_x < 300.0
		var right_hot: bool = game.hero_x > 900.0
		# 左灯盏
		cv.draw_circle(Vector2(lamp_x, FLOOR_Y - 96.0), 26.0, Color(1.0, 0.83, 0.45, 0.85))
		for i in range(5):
			cv.draw_circle(Vector2(lamp_x, FLOOR_Y - 96.0), 40.0 + i * 22.0,
				Color(1.0, 0.8, 0.45, 0.045))
		cv.draw_rect(Rect2(lamp_x - 34.0, FLOOR_Y - 66.0, 68.0, 10.0), Color(0.30, 0.19, 0.12))
		cv.draw_string(f, Vector2(lamp_x - 70.0, FLOOR_Y + 40.0), "左灯盏 · 留灯",
			HORIZONTAL_ALIGNMENT_CENTER, 140.0, 17,
			Color(1.0, 0.88, 0.55) if left_hot else Color(0.78, 0.70, 0.56))
		# 右幕口
		cv.draw_colored_polygon(PackedVector2Array([
			Vector2(mouth_x - 70.0, 180.0), Vector2(mouth_x + 40.0, 150.0),
			Vector2(mouth_x + 30.0, FLOOR_Y), Vector2(mouth_x - 80.0, FLOOR_Y)
		]), Color(0.34, 0.12, 0.11, 0.9))
		cv.draw_line(Vector2(mouth_x - 70.0, 180.0), Vector2(mouth_x - 80.0, FLOOR_Y), Color(0.72, 0.30, 0.22), 3.0)
		cv.draw_string(f, Vector2(mouth_x - 90.0, FLOOR_Y + 40.0), "右幕口 · 开幕",
			HORIZONTAL_ALIGNMENT_CENTER, 180.0, 17,
			Color(1.0, 0.78, 0.55) if right_hot else Color(0.78, 0.70, 0.56))
		if left_hot or right_hot:
			cv.draw_string(f, Vector2(540.0, 500.0), "按 J 落款", HORIZONTAL_ALIGNMENT_CENTER, 200.0, 22, GOLD)


func _plate(cv: CanvasItem, f: Font, x: float, y: float, w: float, h: float,
		label: String, ratio: float, tint: Color = Color(0.30, 0.19, 0.14)) -> void:
	cv.draw_rect(Rect2(x, y, w, h), Color(tint.r, tint.g, tint.b, 0.92))
	cv.draw_rect(Rect2(x, y, w, h), Color(0.95, 0.82, 0.55, 0.55), false, 1.5)
	cv.draw_string(f, Vector2(x, y + 22.0), label, HORIZONTAL_ALIGNMENT_CENTER, w, 18, Color(0.98, 0.90, 0.70))
	cv.draw_rect(Rect2(x + 10.0, y + h - 16.0, w - 20.0, 7.0), Color(0.10, 0.07, 0.06, 0.9))
	cv.draw_rect(Rect2(x + 10.0, y + h - 16.0, (w - 20.0) * clampf(ratio, 0.0, 1.0), 7.0),
		Color(0.92, 0.62, 0.28))


# =========================================================
# 验收数据
# =========================================================

func get_bounds_json() -> String:
	var r := hero_rect
	return '{"hero":[%d,%d,%d,%d]}' % [
		int(round(r.position.x)), int(round(r.position.y)),
		int(round(r.size.x)), int(round(r.size.y))
	]


func get_sprites_json() -> String:
	var hero_loaded := hero_src_ready
	var crop_arr := [hero_crop.position.x, hero_crop.position.y, hero_crop.size.x, hero_crop.size.y]
	var hero_data := {
		"texture": HERO_PATH,
		"loaded": hero_loaded,
		"visible": hero_sprite != null and hero_sprite.visible,
		"crop": crop_arr,
		"bounds": [int(round(hero_rect.position.x)), int(round(hero_rect.position.y)),
			int(round(hero_rect.size.x)), int(round(hero_rect.size.y))]
	}
	var foe_visible: bool = game != null and game.scene == "fight" and int(game.act) > 0
	var foe_crop := blade_crop if (game != null and int(game.act) == 1) else general_crop
	var foe_data := {
		"texture": FOE_PATH,
		"loaded": blade_tex != null or general_tex != null,
		"visible": foe_visible,
		"crop": [foe_crop.position.x, foe_crop.position.y, foe_crop.size.x, foe_crop.size.y],
		"part": "blade" if (game != null and int(game.act) == 1) else ("general" if game != null and int(game.act) == 2 else "none")
	}
	return JSON.stringify({"hero": hero_data, "foe": foe_data})


func add_shake(amount: float) -> void:
	shake = maxf(shake, amount)
