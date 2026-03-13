"""Tests for the model registry."""

from pathlib import Path
from unittest.mock import patch

import pytest

from vdd.model_registry import (
    DEFAULT_CONTEXT_WINDOW,
    ModelEntry,
    ModelRegistry,
    _BUILTIN_MODELS,
)


class TestBuiltinRegistry:
    """Tests for the builtin model registry."""

    def test_has_all_expected_models(self) -> None:
        registry = ModelRegistry(user_overrides_path=Path("/nonexistent"))
        models = registry.all_models()
        expected = {
            "google/gemini-2.0-flash",
            "google/gemini-2.0-flash-exp",
            "google/gemini-1.5-pro",
            "google/gemini-1.5-flash",
            "google/gemini-3.1-flash-lite-preview",
            "moonshotai/kimi-k2.5",
            "anthropic/claude-opus-4-6",
            "anthropic/claude-sonnet-4-6",
            "anthropic/claude-haiku-4-5",
            "anthropic/claude-3.5-sonnet",
            "anthropic/claude-3-opus",
            "openai/gpt-4o",
            "openai/gpt-4-turbo",
            "openai/o1",
            "openai/o3-mini",
        }
        assert set(models.keys()) == expected

    def test_context_window_lookup(self) -> None:
        registry = ModelRegistry(user_overrides_path=Path("/nonexistent"))
        assert registry.context_window("google/gemini-2.0-flash") == 800_000
        assert registry.context_window("anthropic/claude-opus-4-6") == 160_000
        assert registry.context_window("openai/gpt-4o") == 100_000

    def test_unknown_model_returns_none(self) -> None:
        registry = ModelRegistry(user_overrides_path=Path("/nonexistent"))
        assert registry.get("fake/model-9000") is None

    def test_unknown_model_context_window_returns_default(self) -> None:
        registry = ModelRegistry(user_overrides_path=Path("/nonexistent"))
        assert registry.context_window("fake/model-9000") == DEFAULT_CONTEXT_WINDOW


class TestSelectByWeight:
    """Tests for weight-based model selection."""

    def test_select_by_quality_returns_tier_1(self) -> None:
        registry = ModelRegistry(user_overrides_path=Path("/nonexistent"))
        model_id = registry.select_by_weight("quality")
        entry = registry.get(model_id)
        assert entry is not None
        assert entry.quality_tier == 1

    def test_select_by_quality_prefers_fast_latency(self) -> None:
        registry = ModelRegistry(user_overrides_path=Path("/nonexistent"))
        model_id = registry.select_by_weight("quality")
        entry = registry.get(model_id)
        assert entry is not None
        # Among tier-1 models, should pick the fastest
        tier_1 = [e for e in registry.all_models().values() if e.quality_tier == 1]
        latency_order = {"fast": 0, "medium": 1, "slow": 2}
        fastest_tier_1 = min(tier_1, key=lambda e: latency_order.get(e.latency_class, 9))
        assert model_id == fastest_tier_1.model_id

    def test_select_by_cost_uses_priced_models(self) -> None:
        registry = ModelRegistry(user_overrides_path=Path("/nonexistent"))
        # Kimi K2.5 has builtin pricing, so cost selection should work
        model_id = registry.select_by_weight("cost")
        entry = registry.get(model_id)
        assert entry is not None
        assert entry.cost_input is not None

    def test_select_by_cost_picks_cheapest(self, tmp_path: Path) -> None:
        toml = tmp_path / "models.toml"
        toml.write_text(
            '[models."openai/gpt-4o"]\ncost_input = 2.50\n\n'
            '[models."google/gemini-2.0-flash"]\ncost_input = 0.15\n'
        )
        registry = ModelRegistry(user_overrides_path=toml)
        assert registry.select_by_weight("cost") == "google/gemini-2.0-flash"

    def test_invalid_weight_raises(self) -> None:
        registry = ModelRegistry(user_overrides_path=Path("/nonexistent"))
        with pytest.raises(ValueError, match="Unknown weight"):
            registry.select_by_weight("speed")


class TestUserOverlay:
    """Tests for TOML user overlay."""

    def test_overlay_adds_new_model(self, tmp_path: Path) -> None:
        toml = tmp_path / "models.toml"
        toml.write_text(
            '[models."custom/my-model"]\n'
            "context_window = 50000\n"
            "quality_tier = 2\n"
            'latency_class = "fast"\n'
            "cost_input = 1.0\n"
            "cost_output = 3.0\n"
        )
        registry = ModelRegistry(user_overrides_path=toml)
        entry = registry.get("custom/my-model")
        assert entry is not None
        assert entry.context_window == 50_000
        assert entry.quality_tier == 2
        assert entry.cost_input == 1.0

    def test_overlay_overrides_existing_model(self, tmp_path: Path) -> None:
        toml = tmp_path / "models.toml"
        toml.write_text(
            '[models."openai/gpt-4o"]\n'
            "cost_input = 2.50\n"
            "cost_output = 10.0\n"
        )
        registry = ModelRegistry(user_overrides_path=toml)
        entry = registry.get("openai/gpt-4o")
        assert entry is not None
        # Overridden fields
        assert entry.cost_input == 2.50
        assert entry.cost_output == 10.0
        # Inherited from builtin
        assert entry.context_window == 100_000
        assert entry.quality_tier == 2

    def test_overlay_malformed_entry_skipped(self, tmp_path: Path) -> None:
        toml = tmp_path / "models.toml"
        toml.write_text(
            '[models."bad/model"]\n'
            'quality_tier = "not_a_number"\n\n'
            '[models."good/model"]\n'
            "context_window = 50000\n"
            "quality_tier = 2\n"
            'latency_class = "fast"\n'
        )
        registry = ModelRegistry(user_overrides_path=toml)
        assert registry.get("bad/model") is None
        assert registry.get("good/model") is not None

    def test_overlay_non_dict_entry_skipped(self, tmp_path: Path) -> None:
        toml = tmp_path / "models.toml"
        toml.write_text('[models]\n"bad/model" = "just a string"\n')
        registry = ModelRegistry(user_overrides_path=toml)
        assert registry.get("bad/model") is None

    def test_missing_overlay_file_is_fine(self) -> None:
        registry = ModelRegistry(user_overrides_path=Path("/nonexistent/models.toml"))
        # Should still have all builtins
        assert len(registry.all_models()) == len(_BUILTIN_MODELS)


class TestModelEntry:
    """Tests for ModelEntry dataclass."""

    def test_frozen(self) -> None:
        entry = ModelEntry("test/model", 100_000, 2, "fast")
        with pytest.raises(AttributeError):
            entry.quality_tier = 1  # type: ignore[misc]

    def test_defaults(self) -> None:
        entry = ModelEntry("test/model", 100_000, 2, "fast")
        assert entry.cost_input is None
        assert entry.cost_output is None


@pytest.mark.integration
class TestModelRegistryIntegration:
    """Integration tests that use the real filesystem config."""

    def test_loads_real_user_config(self) -> None:
        """Load from the real ~/.config/vdd/models.toml if it exists."""
        registry = ModelRegistry()
        # Should at minimum have all builtins
        assert len(registry.all_models()) >= len(_BUILTIN_MODELS)
