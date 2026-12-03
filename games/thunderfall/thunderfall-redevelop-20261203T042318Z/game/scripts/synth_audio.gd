extends Node
class_name SynthAudio

## Tiny real-time synthesiser.  Every event is a short envelope-shaped voice
## pushed into an AudioStreamGenerator, matching the GDD's "no audio files" rule.

const MIX_RATE := 22050.0

var _player: AudioStreamPlayer
var _playback: AudioStreamGeneratorPlayback
var _voices: Array = []
var _rng := RandomNumberGenerator.new()


func _ready() -> void:
	_rng.randomize()
	var generator := AudioStreamGenerator.new()
	generator.mix_rate = MIX_RATE
	generator.buffer_length = 0.22
	_player = AudioStreamPlayer.new()
	_player.stream = generator
	_player.volume_db = -7.0
	add_child(_player)
	_player.play()
	_playback = _player.get_stream_playback() as AudioStreamGeneratorPlayback


func _process(_delta: float) -> void:
	if _playback == null and _player != null and _player.playing:
		_playback = _player.get_stream_playback() as AudioStreamGeneratorPlayback
	if _playback == null:
		return
	var available := _playback.get_frames_available()
	if available <= 0:
		return
	var inv := 1.0 / MIX_RATE
	for _i in range(available):
		var sample := 0.0
		for v in _voices:
			if float(v["age"]) >= float(v["dur"]):
				continue
			var age: float = float(v["age"])
			var dur: float = float(v["dur"])
			var env: float = 1.0 - age / dur
			var attack: float = float(v.get("attack", 0.004))
			if attack > 0.0 and age < attack:
				env *= age / attack
			var freq: float = float(v["freq"]) + float(v.get("sweep", 0.0)) * age
			var phase: float = float(v["phase"]) + freq * inv
			v["phase"] = phase
			v["age"] = age + inv
			var wave := int(v.get("wave", 1))
			var w := 0.0
			if wave == 0:
				w = 1.0 if fmod(phase, 1.0) < 0.5 else -1.0
			elif wave == 2:
				w = _rng.randf_range(-1.0, 1.0)
			else:
				w = sin(phase * TAU)
			sample += w * env * float(v.get("amp", 0.08))
		sample = clampf(sample, -0.9, 0.9)
		_playback.push_frame(Vector2(sample, sample))
	var alive: Array = []
	for v in _voices:
		if float(v["age"]) < float(v["dur"]):
			alive.append(v)
	_voices = alive


func _voice(freq: float, dur: float, amp: float, wave: int, sweep: float = 0.0) -> void:
	if _voices.size() > 22:
		_voices.pop_front()
	_voices.append({
		"freq": freq,
		"dur": dur,
		"amp": amp,
		"wave": wave,
		"sweep": sweep,
		"attack": 0.004,
		"phase": 0.0,
		"age": 0.0,
	})


func play(kind: String) -> void:
	match kind:
		"shot":
			_voice(860.0, 0.045, 0.045, 0, -400.0)
		"laser":
			_voice(1240.0, 0.06, 0.038, 1, -900.0)
		"missile":
			_voice(420.0, 0.07, 0.032, 0, 700.0)
		"nova":
			_voice(180.0, 0.16, 0.06, 1, 420.0)
		"hit":
			_voice(90.0, 0.18, 0.17, 2, 0.0)
		"warn":
			_voice(320.0, 0.30, 0.06, 1, 1800.0)
			_voice(640.0, 0.22, 0.02, 0, 1400.0)
		"bomb":
			_voice(55.0, 0.55, 0.22, 2, 0.0)
			_voice(70.0, 0.50, 0.14, 1, -40.0)
		"pickup":
			_voice(620.0, 0.10, 0.08, 1, 400.0)
			_voice(930.0, 0.13, 0.06, 1, 500.0)
			_voice(1320.0, 0.16, 0.045, 0, 300.0)
		"overdrive":
			_voice(220.0, 0.45, 0.09, 1, 1800.0)
			_voice(440.0, 0.40, 0.05, 0, 2200.0)
		"clear":
			_voice(523.0, 0.28, 0.075, 1, 0.0)
			_voice(659.0, 0.36, 0.06, 1, 0.0)
			_voice(784.0, 0.46, 0.055, 1, 180.0)
			_voice(1046.0, 0.55, 0.04, 0, 0.0)
		"victory":
			_voice(523.0, 0.30, 0.07, 1, 0.0)
			_voice(659.0, 0.38, 0.06, 1, 0.0)
			_voice(784.0, 0.46, 0.055, 1, 0.0)
			_voice(1046.0, 0.70, 0.05, 1, 0.0)
			_voice(1318.0, 0.90, 0.035, 0, 0.0)
		"defeat":
			_voice(320.0, 0.55, 0.07, 1, -260.0)
			_voice(160.0, 0.75, 0.06, 0, -90.0)
