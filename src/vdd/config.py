"""Configuration management for VDD."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path


class ConfigError(Exception):
    """Error loading or validating configuration."""


def get_config_path() -> Path:
    """Get the path to the VDD config file."""
    config_dir = Path.home() / ".config" / "vdd"
    return config_dir / "config.toml"


def load_config() -> dict:
    """Load configuration from file.

    Returns:
        Config dict, or empty dict if file doesn't exist.

    Raises:
        ConfigError: If config file exists but is invalid.
    """
    config_path = get_config_path()

    try:
        with config_path.open("rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        return {}
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(
            f"Invalid TOML in {config_path}: {e}"
        ) from e
    except OSError as e:
        raise ConfigError(
            f"Failed to read {config_path}: {e}"
        ) from e


def get_api_key() -> str:
    """Get OpenRouter API key from env var or config file.

    Precedence: OPENROUTER_API_KEY env var > config file.

    Returns:
        API key string (stripped of whitespace).

    Raises:
        ConfigError: If no API key found or key is invalid.
    """
    # Check environment variable first
    api_key = os.environ.get("OPENROUTER_API_KEY")

    # Fall back to config file
    if not api_key:
        config = load_config()
        api_key = config.get("openrouter", {}).get("api_key")

    if not api_key or not api_key.strip():
        raise ConfigError(
            "No OpenRouter API key found. Set OPENROUTER_API_KEY environment "
            "variable or add 'api_key' to ~/.config/vdd/config.toml.\n"
            "Get your key at: https://openrouter.ai/keys"
        )

    # Strip whitespace
    api_key = api_key.strip()

    # Validate format (don't leak key material in error messages)
    if not api_key.startswith("sk-or-"):
        raise ConfigError(
            "Invalid API key format. OpenRouter keys should start with 'sk-or-'"
        )

    return api_key


def get_default_model() -> str | None:
    """Get default model from config file.

    Returns:
        Model name, or None if not configured.
    """
    config = load_config()
    return config.get("openrouter", {}).get("default_model")


def get_referee_model() -> str | None:
    """Get referee model from config file.

    Returns:
        Model name, or None if not configured.
    """
    config = load_config()
    return config.get("openrouter", {}).get("referee_model")


def get_timeout() -> int:
    """Get timeout from config file, or use default.

    Returns:
        Timeout in seconds.
    """
    config = load_config()
    timeout = config.get("openrouter", {}).get("timeout")

    if timeout is None:
        return 120

    # Reject booleans explicitly (isinstance(True, int) is True in Python)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
        raise ConfigError(
            f"Invalid timeout value: {timeout}. Must be a positive integer."
        )

    return timeout
