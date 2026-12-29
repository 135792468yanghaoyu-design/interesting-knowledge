"""配置加载与 .env 解析模块（零第三方依赖）。"""

from __future__ import annotations

import os
from pathlib import Path
import tomllib
from typing import Any

from src.models import AIProviderConfig

ROOT_DIR = Path(__file__).resolve().parent.parent


def load_dotenv(env_path: Path | None = None) -> None:
    """加载本地 .env 文件到环境变量（不覆盖已存在的系统环境变量）。"""
    path = env_path or (ROOT_DIR / ".env")
    if not path.is_file():
        return
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        return

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def load_config(config_path: Path | None = None) -> dict[str, Any]:
    """读取 config.toml 并结合环境变量返回完整配置字典。"""
    load_dotenv()
    path = config_path or (ROOT_DIR / "config.toml")
    with path.open("rb") as fh:
        config = tomllib.load(fh)
    return config


def resolve_site_url(config: dict[str, Any]) -> str:
    """优先从环境变量 SITE_URL 或 config.toml 获取网址；在 GitHub Actions 中自动推导 Pages 地址。"""
    env_url = os.environ.get("SITE_URL", "").strip()
    if env_url:
        return env_url.rstrip("/") + "/"

    cfg_url = str(config.get("general", {}).get("site_url", "")).strip()
    if cfg_url:
        return cfg_url.rstrip("/") + "/"

    gh_repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if gh_repo and "/" in gh_repo:
        owner, repo = gh_repo.split("/", 1)
        if repo.lower() == f"{owner.lower()}.github.io":
            return f"https://{owner}.github.io/"
        return f"https://{owner}.github.io/{repo}/"

    return ""


def resolve_ai_providers(config: dict[str, Any]) -> list[AIProviderConfig]:
    """按优先级解析已配置密钥的免费 AI 服务商列表。"""
    ai_cfg = config.get("ai", {})
    priority = ai_cfg.get("provider_priority", ["zhipu", "siliconflow", "custom"])
    providers: list[AIProviderConfig] = []

    for key in priority:
        section = ai_cfg.get(key, {})
        if not isinstance(section, dict):
            continue

        api_key_env = str(section.get("api_key_env", "")).strip()
        api_key = os.environ.get(api_key_env, "").strip() if api_key_env else ""
        if api_key.lower().startswith("bearer "):
            api_key = api_key[7:].strip()
        api_key = api_key.strip("\"'")
        if not api_key:
            continue

        base_url_env = str(section.get("base_url_env", "")).strip()
        base_url = (
            os.environ.get(base_url_env, "").strip() if base_url_env else ""
        ) or str(section.get("base_url", "")).strip()

        model_env = str(section.get("model_env", "")).strip()
        model = (
            os.environ.get(model_env, "").strip() if model_env else ""
        ) or str(section.get("model", "")).strip()

        if not base_url or not model:
            continue

        providers.append(
            AIProviderConfig(
                key=key,
                name=str(section.get("name", key)),
                base_url=base_url.rstrip("/"),
                model=model,
                api_key=api_key,
            )
        )

    return providers
