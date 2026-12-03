"""Local provider profiles for Claude roles and asset generators."""
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from common import AUTH, Failure, ID, ROOT, SECRET_VALUE, read_json

ROLES = {
    "design": ("game-planner", "game-design"),
    "art": ("asset-artist", "asset-sourcing"),
    "code": ("code-researcher", "code-reference"),
    "develop": ("godot-developer", "godot-build"),
    "repair": ("godot-developer", "godot-build"),
    "qa": ("game-qa", "playtest-release"),
}
EXAMPLE = ROOT / "workflow/models.example.json"
LOCAL = ROOT / "workflow/models.local.json"
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]*")
MESSAGES = "/v1/messages"
OPUS_PROFILE = "claude"


def messages_url(base):
    if MESSAGES in urlsplit(base).path:
        raise Failure("invalid_models", "anthropic_url 必须是 Claude Code Base URL")
    return base + MESSAGES


def model_id(value):
    return isinstance(value, str) and MODEL_ID.fullmatch(value) and not SECRET_VALUE.search(value)


def https_url(value):
    if not isinstance(value, str) or re.search(r"\s|[\"']", value) or SECRET_VALUE.search(value):
        raise Failure("invalid_models", "模型地址须是 HTTPS URL")
    try:
        url = urlsplit(value.rstrip("/"))
        if (url.scheme != "https" or not url.hostname or url.username or url.password
                or url.query or url.fragment or url.port not in {None, 443}):
            raise ValueError()
    except ValueError as error:
        raise Failure("invalid_models", "模型地址须是没有凭据、查询或片段的 HTTPS URL") from error
    return url.geturl()


class Models:
    def __init__(self, value, path, opus_planning=False):
        self.path = path
        self.opus_planning = opus_planning
        if not isinstance(value, dict) or value.get("schema_version") != 1:
            raise Failure("invalid_models", "模型配置 schema_version 必须是 1")
        self.profiles = value.get("profiles")
        self.agents = value.get("agents")
        self.skills = value.get("skills")
        self.default = value.get("default_agent_profile")
        self.trace_profile = value.get("trace_profile", "default")
        if not all(isinstance(section, dict) for section in (self.profiles, self.agents, self.skills)):
            raise Failure("invalid_models", "模型配置须包含 profiles、agents 和 skills 对象")
        for name, profile in self.profiles.items():
            if not ID.fullmatch(name) or SECRET_VALUE.search(name) or not isinstance(profile, dict):
                raise Failure("invalid_models", "模型配置含无效的 profile")
            endpoint = profile.get("endpoint_id")
            aliases = profile.get("response_models", [])
            key = profile.get("key", "")
            key_env = profile.get("key_env", "")
            if (profile.get("type") not in {"anthropic", "ark_images"} or not model_id(profile.get("model"))
                    or not isinstance(key, str) or "\r" in key or "\n" in key
                    or (key_env and (not isinstance(key_env, str) or not ENV_NAME.fullmatch(key_env)))
                    or (endpoint and (not model_id(endpoint) or not endpoint.startswith("ep-")))
                    or not isinstance(aliases, list) or any(not model_id(alias) for alias in aliases)):
                raise Failure("invalid_models", f"模型配置 {name} 的类型、模型、接入点或 Key 字段无效")
            try:
                profile["url"] = https_url(profile.get("url"))
                if profile["type"] == "anthropic":
                    profile["anthropic_url"] = https_url(profile.get("anthropic_url", profile["url"]))
                    endpoint_url = messages_url(profile["anthropic_url"])
                    if name == OPUS_PROFILE and profile["url"] != endpoint_url:
                        raise Failure("invalid_models", "url 必须与 Base URL 拼接得到的 Messages 端点一致")
            except Failure as error:
                raise Failure(error.code, f"Profile {name}：{error}") from error
            if profile["type"] == "ark_images":
                profile["size"] = profile.get("size", "1280x1280")
                if not isinstance(profile["size"], str) or not re.fullmatch(r"[1-9]\d{2,3}x[1-9]\d{2,3}", profile["size"]):
                    raise Failure("invalid_models", f"模型配置 {name} 的 size 须是宽x高")
        self.profile(self.default, "anthropic", allow_default=False)
        for agent, skill in set(ROLES.values()):
            if agent not in self.agents or not isinstance(self.skills.get(skill), dict):
                raise Failure("invalid_models", f"缺少角色 {agent} 或 Skill {skill} 的配置")
        for phase in (*ROLES, "trace"):
            self.text(phase)
        if opus_planning:
            opus = self.text("design")
            if (self.text_name("design") != OPUS_PROFILE or request_model(opus) != "claude-opus-5-5"
                    or opus.get("key_env") != "OPUS_GATEWAY_API_KEY"):
                raise Failure("invalid_models", "阶段 design 须绑定 Profile claude、claude-opus-5-5 和 OPUS_GATEWAY_API_KEY")
            if any(self.text_name(phase) == OPUS_PROFILE for phase in (*ROLES, "trace") if phase != "design"):
                raise Failure("invalid_models", "Profile claude 仅供研发策划阶段使用")
        self.image()

    def profile(self, name, kind, allow_default=True):
        if name == "default" and allow_default:
            name = self.default
        profile = self.profiles.get(name) if isinstance(name, str) else None
        if not profile or profile.get("type") != kind:
            raise Failure("invalid_models", f"缺少类型为 {kind} 的有效模型配置")
        return profile

    def text_name(self, phase):
        if phase == "trace":
            name = self.trace_profile
        else:
            agent, skill = ROLES[phase]
            choice = self.skills[skill].get("profile", "inherit")
            if phase == "design" and self.opus_planning:
                choice = self.skills[skill].get("opus_profile")
            name = self.agents[agent] if choice == "inherit" else choice
        return self.default if name == "default" else name

    def text(self, phase):
        name = self.text_name(phase)
        try:
            return self.profile(name, "anthropic", allow_default=False)
        except Failure as error:
            raise Failure(error.code, f"阶段 {phase} 的模型 Profile 无效") from error

    def require_key(self, phase, session=None):
        profile = self.text(phase)
        if token := api_key(profile):
            return token
        raise Failure("environment_blocked",
                      f"阶段 {session or phase} · Profile {self.text_name(phase)} 缺少模型凭据"
                      f"（设置 {profile.get('key_env') or '对应的环境变量'} 后重试）")

    def image(self):
        choice = self.skills["asset-sourcing"].get("image_profile")
        return self.profile(choice, "ark_images") if choice else None

    def routes(self, phases):
        profiles = {phase: self.text(phase) for phase in phases}
        return {
            phase: {
                "profile": self.text_name(phase), "url": profile["anthropic_url"],
                "path": urlsplit(messages_url(profile["anthropic_url"])).path, "model": request_model(profile),
                "response_models": [profile["model"], *profile.get("response_models", [])],
            }
            for phase, profile in profiles.items()
        }

    def secrets(self):
        return tuple(key for profile in self.profiles.values() if (key := api_key(profile)))


def request_model(profile):
    return profile.get("endpoint_id") or profile["model"]


def api_key(profile):
    entered = profile.get("key", "").strip()
    env_name = profile.get("key_env")
    if entered and entered not in {"ark-", "sk-"}:
        return entered
    names = AUTH if env_name == AUTH[0] else (env_name,) if env_name else ()
    return next((value for name in names if (value := os.environ.get(name, "").strip())), "")


def load_models(path=None, *, opus_planning=False):
    path = Path(path or os.environ.get("GAME_WORKFLOW_MODELS_CONFIG") or (LOCAL if LOCAL.is_file() else EXAMPLE))
    try:
        return Models(read_json(path), path.resolve(), opus_planning=opus_planning)
    except (Failure, OSError, ValueError) as error:
        reason = str(error) if isinstance(error, Failure) else "模型 JSON 不存在或格式无效，请检查 models.local.json"
        prefix = "阶段 design · Profile claude · " if opus_planning else ""
        raise Failure("invalid_models", prefix + reason) from error


def configured_models(config):
    return config["models"] if "models" in config else load_models(EXAMPLE)
