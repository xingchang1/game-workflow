extends RefCounted
## 统一中文字体入口 · Source Han Sans CN（SIL OFL 1.1）
##
## 工程随包携带 res://assets/fonts/SourceHanSansCN-Regular.otf（调度在导出前放入
## 字体与许可证）。Control 主题与全部 CanvasItem 的 draw_string /
## draw_multiline_string 都必须经这里取字体，避免 Web 导出回退到不含 CJK 的
## 内置字体而出现十六进制缺字框。
##
## 重要：工程**不**在 project.godot 设 gui/theme/custom_font。ThemeDB 会在引擎
## 启动、首次资源导入之前加载该设置，干净的构建目录里字体的导入缓存还不存在，
## 会以 "No loader found for resource" 让 --import 失败。这里在游戏运行时
## 解析字体，并安装为 ThemeDB.fallback_font，覆盖所有默认文字路径。

const FONT_PATH := "res://assets/fonts/SourceHanSansCN-Regular.otf"

## 字体暂时不可用时，隔多久再尝试一次（例如导入/注入晚于首帧的场景）。
const RETRY_INTERVAL := 1.0

static var _font: Font = null
static var _tried := false
static var _last_try_at := -1000.0
static var _source := "none"


## 取随包中文字体；失败时返回引擎默认字体以便继续运行（此时 Web 会缺字）。
static func get_font() -> Font:
	if _font != null:
		return _font
	var now := float(Time.get_ticks_msec()) / 1000.0
	if _tried and now - _last_try_at < RETRY_INTERVAL:
		return ThemeDB.fallback_font
	_tried = true
	_last_try_at = now

	var loaded := _load_font()
	if loaded != null:
		_font = loaded
		# 引擎默认文字（主题缺省项、编辑器提示等）也走同一份中文字体。
		ThemeDB.fallback_font = _font
	return _font if _font != null else ThemeDB.fallback_font


static func _load_font() -> Font:
	# 1) 正常路径：字体已被 Godot 导入，res:// 路径经重映射指向 .fontdata。
	if ResourceLoader.exists(FONT_PATH):
		var res: Resource = ResourceLoader.load(FONT_PATH)
		if res is Font:
			_source = "import"
			return res as Font

	# 2) 兜底路径：直接读取包内的原始 otf 字节，绕开字体导入器。
	#    导出预设的 include_filter 会把这个文件按原样放进 PCK。
	if FileAccess.file_exists(FONT_PATH):
		var bytes: PackedByteArray = FileAccess.get_file_as_bytes(FONT_PATH)
		if bytes.size() > 1024:
			var ff := FontFile.new()
			ff.data = bytes
			_source = "raw"
			return ff as Font

	_source = "missing"
	return null


## 是否真的加载到随包字体（而不是回退到无 CJK 的引擎字体）。
static func has_bundled_font() -> bool:
	get_font()
	return _font != null


static func font_source() -> String:
	get_font()
	return _source


## 供 Control 使用的主题：默认字体与常用文字控件都绑定中文字体。
static func make_theme() -> Theme:
	var f := get_font()
	var theme := Theme.new()
	theme.default_font = f
	theme.default_font_size = 20
	for type_name in ["Label", "Button", "CheckBox", "OptionButton", "PopupMenu", "LineEdit"]:
		theme.set_font("font", type_name, f)
		theme.set_font_size("font_size", type_name, 20)
	# RichTextLabel 的字体项命名与普通 Control 不同。
	for font_key in ["normal_font", "bold_font", "italics_font", "bold_italics_font", "mono_font"]:
		theme.set_font(font_key, "RichTextLabel", f)
	theme.set_font_size("normal_font_size", "RichTextLabel", 20)
	return theme


## 安装为引擎兜底字体，覆盖任何直接使用默认主题字体的绘制路径。
## 由 Game._ready() 在创建 StageView / HUD 之前调用，保证首帧标题就有字形。
static func install() -> void:
	var f := get_font()
	if f != null:
		ThemeDB.fallback_font = f
		ThemeDB.fallback_font_size = 20


## 诊断用：发布到 document.documentElement.dataset.gameFont，便于实机确认真实
## 加载到的字体路径与来源（import / raw / missing），不参与玩法状态。
static func status_json() -> String:
	get_font()
	var loaded := _font != null
	var family := ""
	if _font != null and _font.has_method("get_font_name"):
		family = str(_font.call("get_font_name"))
	if family == "":
		family = "unknown"
	return '{"path":"%s","loaded":%s,"source":"%s","family":"%s"}' % [
		FONT_PATH, str(loaded).to_lower(), _source, family.replace("\"", "'")
	]
