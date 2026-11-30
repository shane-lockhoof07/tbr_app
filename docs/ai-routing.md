# AI routing

Every model call goes through one router (`api/app/services/ai/router.py`). Call sites name a
**route**, meaning a task such as `extract_books`, and never a model. Which provider and
model answers is configuration, changed in **Administration › AI** with no redeploy.

## Routes, tiers and policies

Each route has two **tiers**:

| Tier | Meant for | Default for `extract_books` |
|---|---|---|
| fast | the immediate answer | `claude-haiku-5-5`, effort low |
| strong | the careful answer | `claude-sonnet-5-5`, effort high |

…and a **policy**:

| Policy | What happens |
|---|---|
| `fast_then_refine` (default) | Fast tier now; a job re-runs the strong tier in the overnight window. |
| `strong_only` | Strong tier now, nothing overnight. |
| `fast_only` | Fast tier now, nothing overnight. |

For each tier you choose a provider, a model, an effort level and (Anthropic only) a refusal
fallback.

### Where the settings come from
Database (set in the UI) › environment (`ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`) › built-in
defaults. The admin page shows which source each tier is using. A fresh install with only an
environment key works without any setup.

## Providers

| Kind | Covers |
|---|---|
| `anthropic` | The official Anthropic SDK. Structured output via tool use; effort and refusal fallbacks are passed through. |
| `openai_compatible` | Anything speaking the OpenAI chat-completions dialect with JSON-schema output: OpenAI, OpenRouter, Gemini's OpenAI endpoint, or a local Ollama, vLLM, llama.cpp or LM Studio server. The key is optional. |

Provider keys are stored encrypted (AES-256-GCM, see the [threat model](threat-model.md)),
are write-only in the UI (only the last four characters come back), and can be tested
before use.

### Refusal fallbacks (Anthropic)
When a model declines a request, the API can retry it on another model in the same call.
Per tier:
- **Automatic:** Anthropic chooses by refusal category.
- **A specific model:** pairs the API wouldn't accept are refused when saved, with the
  reason.
- **Off.**

### Local models
A local server is just an `openai_compatible` provider whose base URL is on your network.
Two deploy-time settings must allow it, by design not from the UI:
1. `OUTBOUND_ALLOW_HOSTS` must list the host, or the outbound guard refuses private
   addresses.
2. In Kubernetes, the NetworkPolicy needs an egress rule for it. See
   [deploy/README.md](../deploy/README.md).

## Fast, then refine

1. A screenshot arrives. The fast tier reads it, and the books are added straight away and
   flagged for review if the match is weak or the confidence is low.
2. A job is queued with a deadline of 48 hours by default. The worker runs it **inside the
   overnight window** (default 01:00–06:00, time zone set in the UI), or as soon as the
   deadline passes if the window never comes.
3. The strong tier reads the same screenshot. `api/app/services/refine.py` reconciles the
   two readings:

| Strong reading vs fast reading | Result |
|---|---|
| Same book | Kept; confidence updated. |
| Similar title (≥ 0.6 similar, same position) | Treated as a misread. The book is corrected and flagged *refined*, unless a person already locked it, in which case only a suggestion is attached. |
| Only in the strong reading | Added, flagged *found on refine*. |
| Only in the fast reading | Kept but flagged *refine missed*, never silently deleted. |

Every reading is stored as a versioned **extraction** with its model, prompt version and
cost, so nothing is overwritten and readings can be compared later.

## Labels

Reviewing a book records a label: *confirmed*, *corrected*, *false positive* (not in the
screenshot) or *false negative* (a book the model missed). `scripts/export_labels.py`
exports them with their screenshots as a dataset, for evaluating models or fine-tuning a
small local one.

## Cost and limits

- Every call is recorded in `ai_calls`: route, tier, provider, model, tokens, latency,
  success and estimated cost.
- Prices live in `api/app/services/ai/pricing.py`. A model that isn't listed there is charged
  at the highest known rate, so a limit never underestimates.
- Each user has a monthly limit (default $5, adjustable per user). When it's reached, new
  reads are refused and overnight jobs are retried the next day without using up their retry
  attempts.
