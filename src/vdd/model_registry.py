"""Model registry with metadata for cost/quality weight-based selection."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ModelEntry:
    """Metadata for a single OpenRouter model."""

    model_id: str
    context_window: int
    quality_tier: int       # 1=best, 2=good, 3=fast
    latency_class: str      # "fast", "medium", "slow"
    cost_input: float | None = None   # $/1M input tokens, None if unknown
    cost_output: float | None = None  # $/1M output tokens, None if unknown


# Builtin registry — context windows are conservative (leaves ~20% headroom).
# Pricing left None; fill via ~/.config/vdd/models.toml or future API fetch.
_BUILTIN_MODELS: dict[str, ModelEntry] = {
    # Gemini
    "google/gemini-2.0-flash": ModelEntry(
        "google/gemini-2.0-flash", 800_000, 3, "fast",
    ),
    "google/gemini-2.0-flash-exp": ModelEntry(
        "google/gemini-2.0-flash-exp", 800_000, 3, "fast",
    ),
    "google/gemini-1.5-pro": ModelEntry(
        "google/gemini-1.5-pro", 800_000, 2, "medium",
    ),
    "google/gemini-1.5-flash": ModelEntry(
        "google/gemini-1.5-flash", 800_000, 3, "fast",
    ),
    "google/gemini-3.1-flash-lite-preview": ModelEntry(
        "google/gemini-3.1-flash-lite-preview", 800_000, 3, "fast",
    ),
    # Moonshot
    "moonshotai/kimi-k2.5": ModelEntry(
        "moonshotai/kimi-k2.5", 128_000, 1, "medium",
        cost_input=0.45, cost_output=2.20,
    ),
    # Claude
    "anthropic/claude-opus-4-6": ModelEntry(
        "anthropic/claude-opus-4-6", 160_000, 1, "slow",
    ),
    "anthropic/claude-sonnet-4-6": ModelEntry(
        "anthropic/claude-sonnet-4-6", 160_000, 1, "medium",
    ),
    "anthropic/claude-haiku-4-5": ModelEntry(
        "anthropic/claude-haiku-4-5", 160_000, 2, "fast",
    ),
    "anthropic/claude-3.5-sonnet": ModelEntry(
        "anthropic/claude-3.5-sonnet", 160_000, 2, "medium",
    ),
    "anthropic/claude-3-opus": ModelEntry(
        "anthropic/claude-3-opus", 160_000, 1, "slow",
    ),
    # OpenAI
    "openai/gpt-4o": ModelEntry(
        "openai/gpt-4o", 100_000, 2, "medium",
    ),
    "openai/gpt-4-turbo": ModelEntry(
        "openai/gpt-4-turbo", 100_000, 2, "medium",
    ),
    "openai/o1": ModelEntry(
        "openai/o1", 100_000, 1, "slow",
    ),
    "openai/o3-mini": ModelEntry(
        "openai/o3-mini", 160_000, 2, "medium",
    ),
}

DEFAULT_CONTEXT_WINDOW = 100_000


class ModelRegistry:
    """Registry of model metadata with weight-based selection.

    Ships with builtin entries. Optionally loads user overrides from
    ``~/.config/vdd/models.toml``.

    TOML format::

        [models.\"google/gemini-2.0-flash\"]
        context_window = 800000
        quality_tier = 3
        latency_class = \"fast\"
        cost_input = 0.15
        cost_output = 0.60
    """

    def __init__(self, user_overrides_path: Path | None = None) -> None:
        self._entries: dict[str, ModelEntry] = dict(_BUILTIN_MODELS)
        path = user_overrides_path or Path.home() / ".config" / "vdd" / "models.toml"
        self._load_overrides(path)

    def _load_overrides(self, path: Path) -> None:
        """Load user TOML overlay if it exists."""
        try:
            with path.open("rb") as f:
                data = tomllib.load(f)
        except (FileNotFoundError, OSError):
            return

        models = data.get("models", {})
        for model_id, attrs in models.items():
            if not isinstance(attrs, dict):
                continue
            base = self._entries.get(model_id)
            try:
                self._entries[model_id] = ModelEntry(
                    model_id=model_id,
                    context_window=int(attrs.get(
                        "context_window",
                        base.context_window if base else DEFAULT_CONTEXT_WINDOW,
                    )),
                    quality_tier=int(attrs.get(
                        "quality_tier", base.quality_tier if base else 2,
                    )),
                    latency_class=str(attrs.get(
                        "latency_class", base.latency_class if base else "medium",
                    )),
                    cost_input=float(v) if (v := attrs.get(
                        "cost_input", base.cost_input if base else None,
                    )) is not None else None,
                    cost_output=float(v) if (v := attrs.get(
                        "cost_output", base.cost_output if base else None,
                    )) is not None else None,
                )
            except (ValueError, TypeError):
                # Skip malformed entries rather than crashing
                continue

    def get(self, model_id: str) -> ModelEntry | None:
        """Look up a model by its OpenRouter ID."""
        return self._entries.get(model_id)

    def context_window(self, model_id: str) -> int:
        """Return context window for a model, or the default for unknowns.

        Tries exact match first, then prefix match for versioned variants
        (e.g. ``google/gemini-2.0-flash:some-variant``).
        """
        entry = self._entries.get(model_id)
        if entry:
            return entry.context_window
        # Prefix match for versioned variants
        for known_id, known_entry in self._entries.items():
            if model_id.startswith(known_id):
                return known_entry.context_window
        return DEFAULT_CONTEXT_WINDOW

    def select_by_weight(self, weight: str) -> str:
        """Select best model by weight strategy.

        Args:
            weight: ``"quality"`` (lowest tier number) or ``"cost"``
                    (lowest cost_input among models with pricing).

        Returns:
            Model ID of the selected model.

        Raises:
            ValueError: If weight is not ``"quality"`` or ``"cost"``, or
                        if no models have pricing data for cost selection.
        """
        if weight == "quality":
            # Lowest tier number wins; break ties by latency (fast > medium > slow)
            latency_order = {"fast": 0, "medium": 1, "slow": 2}
            best = min(
                self._entries.values(),
                key=lambda e: (e.quality_tier, latency_order.get(e.latency_class, 9)),
            )
            return best.model_id

        if weight == "cost":
            priced = [e for e in self._entries.values() if e.cost_input is not None]
            if not priced:
                raise ValueError(
                    "No models have pricing data. Add cost_input to "
                    "~/.config/vdd/models.toml or use --model directly."
                )
            cheapest = min(priced, key=lambda e: e.cost_input)  # type: ignore[arg-type]
            return cheapest.model_id

        raise ValueError(f"Unknown weight strategy: {weight!r} (use 'quality' or 'cost')")

    def all_models(self) -> dict[str, ModelEntry]:
        """Return a copy of all registered models."""
        return dict(self._entries)
