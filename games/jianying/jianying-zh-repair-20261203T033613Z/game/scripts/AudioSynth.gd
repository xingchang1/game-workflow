extends Node
## 运行时合成音效：不依赖外部音频文件。
## 移灯 / 蓄满 / 断线 / 振刀 / 受伤 / 预警 / 胜利 / 失败均由正弦与包络合成。

const MIX_RATE := 22050.0

var player: AudioStreamPlayer
var playback: AudioStreamGeneratorPlayback = null
var voices: Array = []
var drone_amp := 0.010
var drone_hz := 110.0
var _retry := 0.0


func _ready() -> void:
	player = AudioStreamPlayer.new()
	var gen := AudioStreamGenerator.new()
	gen.mix_rate = MIX_RATE
	gen.buffer_length = 0.16
	player.stream = gen
	player.volume_db = -4.0
	add_child(player)
	player.play()
	playback = player.get_stream_playback() as AudioStreamGeneratorPlayback
	set_process(true)


func _process(delta: float) -> void:
	_retry -= delta
	if playback == null:
		if _retry <= 0.0:
			_retry = 1.0
			if not player.playing:
				player.play()
			var pb = player.get_stream_playback()
			if pb is AudioStreamGeneratorPlayback:
				playback = pb as AudioStreamGeneratorPlayback
		return

	var frames: int = playback.get_frames_available()
	if frames <= 0:
		return
	var inv := 1.0 / MIX_RATE
	for i in range(frames):
		var mix := 0.0
		for v in voices:
			v["t"] = float(v["t"]) + inv
			if v["t"] >= v["dur"]:
				continue
			var t: float = float(v["t"])
			var dur: float = float(v["dur"])
			var p: float = clampf(t / dur, 0.0, 1.0)
			var freq: float = lerpf(float(v["f0"]), float(v["f1"]), p)
			var env: float = minf(1.0, t / maxf(0.001, float(v["attack"]))) * pow(1.0 - p, float(v["decay"]))
			var s: float = sin(TAU * freq * t)
			if v["wave"] == 1:
				s = signf(s)
			elif v["wave"] == 2:
				s = 2.0 * absf(2.0 * (freq * t - floorf(freq * t + 0.5))) - 1.0
			mix += s * env * float(v["amp"])
		# 低音持续音（五声音阶底色）
		mix += sin(TAU * drone_hz * (Time.get_ticks_msec() / 1000.0)) * drone_amp
		mix = clampf(mix, -0.9, 0.9)
		playback.push_frame(Vector2(mix, mix))

	var alive: Array = []
	for v in voices:
		if float(v["t"]) < float(v["dur"]):
			alive.append(v)
	voices = alive


func play_sfx(name: String) -> void:
	match name:
		"move":
			_add(220.0, 330.0, 0.40, 0.10, 1.4, 1)
		"thrust":
			_add(560.0, 380.0, 0.09, 0.10, 2.5, 0)
		"guard":
			_add(320.0, 260.0, 0.12, 0.08, 2.0, 0)
		"parry":
			_add(1200.0, 1180.0, 0.20, 0.05, 1.2, 0)
			_add(1600.0, 1500.0, 0.14, 0.04, 1.5, 1)
		"hit":
			_add(240.0, 180.0, 0.14, 0.03, 1.6, 2)
		"hurt":
			_add(160.0, 96.0, 0.28, 0.02, 1.0, 2)
		"thread":
			_add(1500.0, 1480.0, 0.55, 0.01, 1.1, 0)
			_add(2200.0, 2100.0, 0.30, 0.01, 1.8, 0)
		"lamp":
			_add(660.0, 880.0, 0.26, 0.03, 1.0, 0)
		"warning":
			_add(90.0, 70.0, 0.16, 0.01, 1.2, 2)
		"clear":
			_add(220.0, 218.0, 1.20, 0.02, 2.2, 0)
			_add(330.0, 328.0, 1.00, 0.02, 2.6, 0)
		"fail":
			_add(180.0, 140.0, 1.50, 0.02, 2.0, 0)
			_add(120.0, 96.0, 1.40, 0.02, 1.8, 2)
	if voices.size() > 28:
		voices = voices.slice(voices.size() - 28)


func _add(f0: float, f1: float, dur: float, amp: float, decay: float, wave: int) -> void:
	voices.append({
		"f0": f0, "f1": f1, "dur": dur, "amp": amp,
		"decay": decay, "wave": wave, "attack": 0.008, "t": 0.0
	})


func set_mood(level: int) -> void:
	match level:
		0:
			drone_hz = 110.0
			drone_amp = 0.006
		1:
			drone_hz = 147.0
			drone_amp = 0.009
		2:
			drone_hz = 165.0
			drone_amp = 0.012
		_:
			drone_hz = 110.0
			drone_amp = 0.005
