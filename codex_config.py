#!/usr/bin/env python3
"""Configuration management for Codex Desktop."""

import json
import subprocess
import sys
import tomllib
from pathlib import Path

CODEX_HOME = Path.home() / ".codex"
CONFIG_PATH = CODEX_HOME / "config.toml"
AUTH_PATH = CODEX_HOME / "auth.json"


def read_config_toml() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    try:
        return tomllib.loads(CONFIG_PATH.read_text("utf-8"))
    except Exception:
        return {}


def write_config_toml(config: dict):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    # Top-level scalar keys first
    for k, v in config.items():
        if isinstance(v, dict):
            continue
        if isinstance(v, bool):
            lines.append(f"{k} = {str(v).lower()}")
        elif isinstance(v, (int, float)):
            lines.append(f"{k} = {v}")
        else:
            lines.append(f'{k} = "{v}"')
    # Sections
    for section, vals in config.items():
        if not isinstance(vals, dict):
            continue
        lines.append(f"\n[{section}]")
        for k, v in vals.items():
            if isinstance(v, bool):
                lines.append(f"{k} = {str(v).lower()}")
            elif isinstance(v, (int, float)):
                lines.append(f"{k} = {v}")
            elif isinstance(v, str):
                lines.append(f'{k} = "{v}"')
            elif isinstance(v, list):
                arr = ", ".join(f'"{i}"' for i in v)
                lines.append(f"{k} = [{arr}]")
    CONFIG_PATH.write_text("\n".join(lines) + "\n", "utf-8")


def read_auth() -> dict:
    if not AUTH_PATH.exists():
        return {}
    try:
        return json.loads(AUTH_PATH.read_text("utf-8"))
    except Exception:
        return {}


def get_model_providers() -> dict:
    cfg = read_config_toml()
    return cfg.get("model_providers", {})


def get_default_model() -> str:
    cfg = read_config_toml()
    return cfg.get("model", "")


def get_default_provider() -> str:
    cfg = read_config_toml()
    return cfg.get("model_provider", "")


def run_codex_cmd(args: list[str], timeout: int = 30) -> tuple[str, str, int]:
    try:
        r = subprocess.run(
            ["codex"] + args,
            capture_output=True, text=True, timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        return r.stdout, r.stderr, r.returncode
    except subprocess.TimeoutExpired:
        return "", "timeout", -1
    except FileNotFoundError:
        return "", "codex not found in PATH", -1
    except Exception as e:
        return "", str(e), -1


def get_features() -> list[dict]:
    out, err, rc = run_codex_cmd(["features", "list"])
    if rc != 0:
        return []
    features = []
    for line in out.strip().splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0] not in ("Name", "----", "---"):
            features.append({
                "name": parts[0],
                "stage": parts[1],
                "enabled": parts[2].lower() in ("true", "yes", "enabled", "✓"),
            })
    return features


def set_feature(name: str, enabled: bool):
    action = "enable" if enabled else "disable"
    run_codex_cmd(["features", action, name])


def get_mcp_servers() -> list[str]:
    out, _, rc = run_codex_cmd(["mcp", "list"])
    if rc != 0:
        return []
    return [l.strip() for l in out.strip().splitlines() if l.strip()]


def add_mcp_server(name: str, command: str, env: dict | None = None):
    args = ["mcp", "add", name, "--", "sh", "-c", command]
    if env:
        for k, v in env.items():
            args.extend(["--env", f"{k}={v}"])
    run_codex_cmd(args)


def remove_mcp_server(name: str):
    run_codex_cmd(["mcp", "remove", name])


def get_plugins() -> list[dict]:
    out, _, rc = run_codex_cmd(["plugin", "list"])
    if rc != 0:
        return []
    plugins = []
    for line in out.strip().splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0] not in ("Name", "----", "---"):
            plugins.append({
                "name": parts[0],
                "version": parts[1] if len(parts) > 1 else "",
                "description": parts[2] if len(parts) > 2 else "",
            })
    return plugins


def install_plugin(name: str) -> tuple[str, str, int]:
    return run_codex_cmd(["plugin", "install", name], timeout=120)


def uninstall_plugin(name: str) -> tuple[str, str, int]:
    return run_codex_cmd(["plugin", "uninstall", name])


def get_diff() -> tuple[str, str, int]:
    return run_codex_cmd(["diff"], timeout=30)


def get_version() -> str:
    out, _, rc = run_codex_cmd(["--version"])
    if rc == 0:
        return out.strip()
    return "unknown"
