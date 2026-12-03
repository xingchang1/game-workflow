extends RefCounted
class_name GameAssets

## Loads the three Seedream source images by their manifest paths and turns them
## into usable Godot textures.  Every accessor is defensive: the rest of the game
## has a procedural fallback, so a missing import never breaks the build.

const BG_PATH := "res://assets/seedream/bg-stage-sky.png"
const SHIP_PATH := "res://assets/seedream/ship-player-set.png"
const BOSS_PATH := "res://assets/seedream/boss-flagship.png"


static func load_texture(path: String) -> Texture2D:
	if not ResourceLoader.exists(path):
		return null
	var res = load(path)
	if res is Texture2D:
		return res
	return null


static func grab_image(tex: Texture2D) -> Image:
	if tex == null:
		return null
	var img := tex.get_image()
	if img == null or img.is_empty():
		return null
	if img.is_compressed():
		img.decompress()
	return img


static func alpha_bounds(img: Image, area: Rect2i) -> Rect2i:
	if img == null or area.size.x <= 4 or area.size.y <= 4:
		return Rect2i()
	var min_x := 1 << 30
	var min_y := 1 << 30
	var max_x := -1
	var max_y := -1
	var step := 4
	for y in range(area.position.y, area.position.y + area.size.y, step):
		for x in range(area.position.x, area.position.x + area.size.x, step):
			if img.get_pixel(x, y).a > 0.045:
				if x < min_x:
					min_x = x
				if x > max_x:
					max_x = x
				if y < min_y:
					min_y = y
				if y > max_y:
					max_y = y
	if max_x < min_x or max_y < min_y:
		return Rect2i()
	return Rect2i(min_x, min_y, max_x - min_x + 1, max_y - min_y + 1)


static func _clamp_region(region: Rect2i, tex_size: Vector2i) -> Rect2i:
	var x := clampi(region.position.x, 0, maxi(0, tex_size.x - 1))
	var y := clampi(region.position.y, 0, maxi(0, tex_size.y - 1))
	var w := clampi(region.size.x, 1, tex_size.x - x)
	var h := clampi(region.size.y, 1, tex_size.y - y)
	return Rect2i(x, y, w, h)


## Splits the 3-up ship sheet into one AtlasTexture per selectable fighter.
## Returns an array of dictionaries: {texture, region, source}.
static func ship_regions(tex: Texture2D) -> Array:
	var out: Array = []
	if tex == null:
		return out
	var img := grab_image(tex)
	var tw := int(tex.get_width())
	var th := int(tex.get_height())
	for i in range(3):
		var slice := Rect2i(int(tw * i / 3.0), 0, int(tw / 3.0), th)
		var box := Rect2i()
		if img != null:
			box = alpha_bounds(img, slice)
		if box.size.x <= 2 or box.size.y <= 2:
			# No usable alpha data: fall back to the centre of the slice.
			var side := int(min(slice.size.x, slice.size.y) * 0.42)
			box = Rect2i(slice.position.x + (slice.size.x - side) / 2, slice.position.y + (slice.size.y - side) / 2, side, side)
		if box.size.x > slice.size.x * 0.94 and box.size.y > slice.size.y * 0.94:
			var side2 := int(min(slice.size.x, slice.size.y) * 0.46)
			box = Rect2i(slice.position.x + (slice.size.x - side2) / 2, slice.position.y + (slice.size.y - side2) / 2, side2, side2)
		box = _clamp_region(box, Vector2i(tw, th))
		# 8px breathing room, like the brief's safe area.
		var pad := 8
		box = _clamp_region(Rect2i(box.position.x - pad, box.position.y - pad, box.size.x + pad * 2, box.size.y + pad * 2), Vector2i(tw, th))
		var atlas := AtlasTexture.new()
		atlas.atlas = tex
		atlas.region = Rect2(box)
		atlas.filter_clip = true
		out.append({"texture": atlas, "region": box, "source": SHIP_PATH})
	return out


static func boss_region(tex: Texture2D) -> Dictionary:
	if tex == null:
		return {}
	var img := grab_image(tex)
	var tw := int(tex.get_width())
	var th := int(tex.get_height())
	var box := Rect2i()
	if img != null:
		box = alpha_bounds(img, Rect2i(0, 0, tw, th))
	if box.size.x <= 2 or box.size.y <= 2:
		var side := int(min(tw, th) * 0.75)
		box = Rect2i((tw - side) / 2, (th - side) / 2, side, side)
	if box.size.x > tw * 0.96 and box.size.y > th * 0.96:
		var side2 := int(min(tw, th) * 0.80)
		box = Rect2i((tw - side2) / 2, (th - side2) / 2, side2, side2)
	var pad := 10
	box = _clamp_region(Rect2i(box.position.x - pad, box.position.y - pad, box.size.x + pad * 2, box.size.y + pad * 2), Vector2i(tw, th))
	var atlas := AtlasTexture.new()
	atlas.atlas = tex
	atlas.region = Rect2(box)
	atlas.filter_clip = true
	return {"texture": atlas, "region": box, "source": BOSS_PATH}
