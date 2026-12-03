extends Control
## 研发测试画面和浏览器状态使用同一个 Godot 状态来源。

@onready var label: Label = $Text


func _ready() -> void:
	show_state("WEB OK")


func _input(event: InputEvent) -> void:
	if event is InputEventKey and event.pressed and not event.echo and event.keycode == KEY_SPACE:
		show_state("SPACE OK")


func show_state(state: String) -> void:
	label.text = state
	if OS.has_feature("web"):
		var document = JavaScriptBridge.get_interface("document")
		document.documentElement.setAttribute("data-game-state", state)
