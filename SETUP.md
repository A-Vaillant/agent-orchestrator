# VDD Setup Guide

## OpenRouter API Configuration

VDD now uses OpenRouter to support multiple LLM backends (Claude, GPT-4, Gemini, Llama, etc.).

### 1. Get an OpenRouter API Key

1. Visit https://openrouter.ai/keys
2. Create an account or sign in
3. Generate a new API key (starts with `sk-or-`)

### 2. Configure VDD

**Option A: Environment Variable (Quick Start)**

```bash
export OPENROUTER_API_KEY="sk-or-v1-..."
```

Add this to your `~/.zshrc` or `~/.bashrc` to persist across sessions.

**Option B: Config File (Recommended)**

1. Copy the example config:
   ```bash
   mkdir -p ~/.config/vdd
   cp config.toml.example ~/.config/vdd/config.toml
   ```

2. Edit `~/.config/vdd/config.toml`:
   ```toml
   [openrouter]
   api_key = "sk-or-v1-..."
   default_model = "anthropic/claude-3.5-sonnet"
   timeout = 120
   ```

### 3. Choose a Model

Browse available models at: https://openrouter.ai/models

**Popular choices:**
- `anthropic/claude-3.5-sonnet` - Best for code review (recommended)
- `anthropic/claude-3-opus` - Most capable, slower/pricier
- `google/gemini-flash-1.5` - Fast and cheap
- `meta-llama/llama-3.1-70b-instruct` - Open source alternative

**Model selection priority:**
1. `--model` CLI flag (if provided)
2. `default_model` in config file
3. Error if neither specified

### 4. Test Your Setup

```bash
# Create a test file
echo 'def add(x, y): return x + y' > test.py

# Run a critique (will use config default model)
uv run vdd-critique test.py

# Or specify a model explicitly
uv run vdd-critique --model anthropic/claude-3.5-sonnet test.py
```

## Migration from Gemini CLI

VDD v0.2.0 removes the `gemini` CLI dependency. If you previously used VDD:

1. Uninstall the `gemini` CLI (optional, no longer needed)
2. Set up OpenRouter as described above
3. To use Gemini models, specify `--model google/gemini-flash-1.5` or similar

## Troubleshooting

**"No OpenRouter API key found"**
- Set `OPENROUTER_API_KEY` environment variable, or
- Add `api_key` to `~/.config/vdd/config.toml`

**"No model specified"**
- Pass `--model <model-name>` flag, or
- Set `default_model` in `~/.config/vdd/config.toml`

**"Invalid API key format"**
- OpenRouter keys should start with `sk-or-`
- Check for typos or extra whitespace

**"Authentication failed"**
- Verify your API key is valid at https://openrouter.ai/keys
- Check you have credits/payment method configured

**"Model not found"**
- Verify model name at https://openrouter.ai/models
- Format: `provider/model-name` (e.g., `anthropic/claude-3.5-sonnet`)
