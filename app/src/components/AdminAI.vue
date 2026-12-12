<script setup>
/**
 * Administration › AI: providers (keys are write-only), how each AI task is
 * routed, and this month's estimated spend against per-user limits.
 */
import { computed, onMounted, ref } from 'vue'

import api from '../services/api'

const providers = ref([])
const routes = ref([])
const usage = ref(null)
const jobs = ref(null)
const error = ref(null)
const notice = ref(null)

const draft = ref({ name: '', kind: 'anthropic', base_url: '', api_key: '' })
const keyEdits = ref({})
const testModel = ref({})
const testResult = ref({})
const routeDrafts = ref({})
const limitDrafts = ref({})
const defaultLimit = ref(null)
const sched = ref({ start: '01:00', end: '06:00', timezone: 'UTC' })
// Every IANA zone the browser knows; the API validates whatever is sent.
const ZONES = (() => {
  try {
    return Intl.supportedValuesOf('timeZone')
  } catch {
    return ['UTC', 'America/Denver', 'America/Chicago', 'America/New_York', 'America/Los_Angeles']
  }
})()
const browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone

const POLICIES = [
  { value: 'fast_then_refine', label: 'Fast now, strong model overnight', help: 'Cheap and quick first; the strong model re-checks later. Confirmed books are never overwritten.' },
  { value: 'strong_only', label: 'Strong model only', help: 'Best quality immediately, highest cost.' },
  { value: 'fast_only', label: 'Fast model only', help: 'Cheapest. No overnight re-check.' },
]
const EFFORTS = ['', 'low', 'medium', 'high', 'xhigh', 'max']
const SUGGESTED = ['claude-haiku-5-5', 'claude-sonnet-5-5', 'claude-opus-5-5', 'gemma4:26b', 'qwen3.5:35b']
// What "Test connection" tries when no model is typed in.
const TEST_MODELS = { anthropic: 'claude-haiku-5-5', model_hub: 'gemma4:26b' }
const testDefault = (p) => TEST_MODELS[p.kind] ?? ''
const KIND_HINTS = {
  anthropic: { url: 'Base URL (optional)', key: 'API key' },
  openai_compatible: { url: 'Base URL, e.g. http://ollama:11434/v1', key: 'API key (optional)' },
  model_hub: { url: 'Base URL (blank: in-cluster model-hub)', key: 'App token (mh_…)' },
}

const ERRORS = {
  auth: 'key rejected',
  permission: 'key lacks permission',
  model_not_found: 'unknown model',
  rate_limited: 'rate limited, try again',
  network: 'cannot reach the provider',
  timeout: 'timed out',
  blocked_url: 'address not allowed',
  key_unreadable: 'stored key cannot be decrypted (master key changed?)',
  server_error: 'provider error, try again',
  queue_busy: 'model-hub is not taking work right now, try again',
}
const explain = (code) => ERRORS[code] ?? code

async function guard(fn, ok) {
  error.value = notice.value = null
  try {
    await fn()
    if (ok) notice.value = ok
  } catch (e) {
    error.value = e.message
  }
}

async function load() {
  const [p, r, u, j] = await Promise.all([
    api.aiProviders(),
    api.aiRoutes(),
    api.aiUsage(),
    api.adminJobs(),
  ])
  jobs.value = j
  const [start, end] = j.window.split('-')
  sched.value = { start, end, timezone: j.timezone }
  providers.value = p
  routes.value = r
  usage.value = u
  defaultLimit.value = u.default_limit_usd
  routeDrafts.value = Object.fromEntries(
    r.map((x) => [
      x.route,
      {
        policy: x.policy,
        fast_provider_id: x.fast.source === 'database' ? x.fast.provider_id : null,
        fast_model: x.fast.model,
        fast_effort: x.fast.effort ?? '',
        fast_fallback: x.fast.fallback ?? 'default',
        strong_provider_id: x.strong.source === 'database' ? x.strong.provider_id : null,
        strong_model: x.strong.model,
        strong_effort: x.strong.effort ?? '',
        strong_fallback: x.strong.fallback ?? 'default',
      },
    ])
  )
  limitDrafts.value = Object.fromEntries(
    u.users.map((x) => [x.user_id, x.limit_is_override ? x.limit_usd : ''])
  )
}

const addProvider = () =>
  guard(async () => {
    const body = { ...draft.value }
    if (!body.base_url) delete body.base_url
    if (!body.api_key) delete body.api_key
    await api.createAiProvider(body)
    draft.value = { name: '', kind: 'anthropic', base_url: '', api_key: '' }
    await load()
  }, 'Provider added. The key is stored encrypted and will not be shown again.')

const replaceKey = (p) =>
  guard(async () => {
    await api.updateAiProvider(p.id, { api_key: keyEdits.value[p.id] })
    keyEdits.value[p.id] = ''
    await load()
  }, `Key for ${p.name} replaced.`)

const removeProvider = (p) =>
  guard(async () => {
    if (!confirm(`Delete provider “${p.name}”? Routes using it fall back to the environment or defaults.`)) return
    await api.deleteAiProvider(p.id)
    await load()
  })

const test = (p) =>
  guard(async () => {
    testResult.value[p.id] = { pending: true }
    testResult.value[p.id] = await api.testAiProvider(p.id, testModel.value[p.id] || testDefault(p))
  })

const saveRoute = (route) =>
  guard(async () => {
    const d = { ...routeDrafts.value[route] }
    for (const k of ['fast_effort', 'strong_effort']) if (!d[k]) d[k] = null
    for (const k of ['fast_model', 'strong_model']) if (!d[k]) d[k] = null
    for (const k of ['fast_fallback', 'strong_fallback']) if (!d[k]?.trim()) d[k] = 'default'
    await api.updateAiRoute(route, d)
    await load()
  }, 'Saved. New work uses this immediately.')

const saveSchedule = () =>
  guard(async () => {
    const r = await api.setJobSchedule(`${sched.value.start}-${sched.value.end}`, sched.value.timezone)
    await load()
    notice.value = `Overnight window saved (${r.timezone}); it is ${r.window_open_now ? 'open' : 'closed'} right now.`
  })

// Whether the tier as currently chosen (saved or not) can retry on refusal:
// an Anthropic provider (or the server's Anthropic env key) and a model that
// supports server-side fallbacks.
function canFallback(r, tier) {
  const d = routeDrafts.value[r.route]
  const pid = d[`${tier}_provider_id`]
  const kind = pid == null ? 'anthropic' : providers.value.find((p) => p.id === pid)?.kind
  const model = d[`${tier}_model`] || r[`default_${tier}_model`]
  return kind === 'anthropic' && r.fallback_capable_models.includes(model)
}

// The fallback select offers the two fixed choices, plus "Specific model".
const fallbackMode = (route, tier) => {
  const v = routeDrafts.value[route][`${tier}_fallback`]
  return v === 'default' || v === 'off' ? v : 'model'
}
function setFallbackMode(route, tier, mode) {
  routeDrafts.value[route][`${tier}_fallback`] = mode === 'model' ? '' : mode
}

const runNow = () =>
  guard(async () => {
    const r = await api.runJobsNow()
    await load()
    notice.value = r.queued_now
      ? `${r.queued_now} queued job(s) will run within a minute.`
      : 'Nothing was queued.'
  })

const saveDefaultLimit = () =>
  guard(async () => {
    await api.setDefaultLimit(Number(defaultLimit.value))
    await load()
  }, 'Default limit saved.')

const saveUserLimit = (u) =>
  guard(async () => {
    const v = limitDrafts.value[u.user_id]
    await api.setUserLimit(u.user_id, v === '' || v === null ? null : Number(v))
    await load()
  }, `Limit for ${u.display_name} saved.`)

const totalSpend = computed(() => (usage.value?.users ?? []).reduce((a, u) => a + u.cost_usd, 0))
const money = (n) => `$${Number(n ?? 0).toFixed(n > 0 && n < 1 ? 4 : 2)}`
const sourceLabel = { database: 'set here', environment: 'from server env', default: 'default' }

onMounted(() => guard(load))

const field = 'px-3 py-2 rounded-lg border bg-transparent focus:outline-none focus:ring-2 text-sm'
const button = 'px-3 py-1.5 rounded-lg text-sm font-medium border disabled:opacity-50'
const card = 'rounded-xl p-5 border'
</script>

<template>
  <div class="space-y-5">
    <p v-if="error" role="alert" class="text-sm rounded-lg px-3 py-2 border" style="background: var(--danger-bg); border-color: var(--danger-edge); color: var(--danger-ink)">{{ error }}</p>
    <p v-if="notice" class="text-sm rounded-lg px-3 py-2 border" style="background: var(--ok-bg); border-color: var(--edge); color: var(--ok-ink)">{{ notice }}</p>

    <!-- Routes -->
    <section v-for="r in routes" :key="r.route" :class="card" style="background: var(--panel); border-color: var(--edge)">
      <div class="flex flex-wrap items-baseline justify-between gap-2 mb-3">
        <h2 class="font-semibold">Task: <code>{{ r.route }}</code></h2>
        <p class="text-sm" style="color: var(--ink-soft)">{{ r.description }}</p>
      </div>
      <label class="block text-xs mb-1" style="color: var(--ink-soft)">Policy</label>
      <select v-model="routeDrafts[r.route].policy" :class="field" class="w-full mb-1" style="border-color: var(--edge); color: var(--ink)">
        <option v-for="p in POLICIES" :key="p.value" :value="p.value" style="color: #000">{{ p.label }}</option>
      </select>
      <p class="text-xs mb-4" style="color: var(--ink-soft)">{{ POLICIES.find((p) => p.value === routeDrafts[r.route].policy)?.help }}</p>

      <div class="grid gap-4 sm:grid-cols-2">
        <div v-for="tier in ['fast', 'strong']" :key="tier" class="rounded-lg p-3 border" style="border-color: var(--edge)">
          <div class="flex items-center justify-between mb-2">
            <h3 class="font-medium capitalize">{{ tier }} model</h3>
            <span class="text-[11px] px-2 py-0.5 rounded-full border" style="border-color: var(--edge); color: var(--ink-soft)">
              {{ r[tier].source ? sourceLabel[r[tier].source] : 'not configured' }}
            </span>
          </div>
          <select v-model="routeDrafts[r.route][`${tier}_provider_id`]" :class="field" class="w-full mb-2" style="border-color: var(--edge); color: var(--ink)">
            <option :value="null" style="color: #000">Server environment key</option>
            <option v-for="p in providers" :key="p.id" :value="p.id" style="color: #000">{{ p.name }} ({{ p.kind }})</option>
          </select>
          <input v-model="routeDrafts[r.route][`${tier}_model`]" :list="`models-${tier}`" :placeholder="`Model id (default: ${r[`default_${tier}_model`]})`" :class="field" class="w-full mb-2" style="border-color: var(--edge); color: var(--ink)" />
          <datalist :id="`models-${tier}`"><option v-for="m in SUGGESTED" :key="m" :value="m" /></datalist>
          <select v-model="routeDrafts[r.route][`${tier}_effort`]" :class="field" class="w-full" style="border-color: var(--edge); color: var(--ink)">
            <option v-for="e in EFFORTS" :key="e" :value="e" style="color: #000">{{ e ? `Effort: ${e}` : 'Effort: model default' }}</option>
          </select>
          <template v-if="canFallback(r, tier)">
            <label class="block text-xs mt-2 mb-1" style="color: var(--ink-soft)">If the model declines a request</label>
            <select
              :value="fallbackMode(r.route, tier)"
              :class="field"
              class="w-full"
              style="border-color: var(--edge); color: var(--ink)"
              @change="setFallbackMode(r.route, tier, $event.target.value)"
            >
              <option value="default" style="color: #000">Retry on a fallback model, chosen automatically (recommended)</option>
              <option value="model" style="color: #000">Retry on a specific model…</option>
              <option value="off" style="color: #000">Don't retry</option>
            </select>
            <input
              v-if="fallbackMode(r.route, tier) === 'model'"
              v-model="routeDrafts[r.route][`${tier}_fallback`]"
              placeholder="Fallback model id, e.g. claude-opus-4-8"
              :class="field"
              class="w-full mt-2"
              style="border-color: var(--edge); color: var(--ink)"
            />
          </template>
          <p v-else class="text-[11px] mt-2" style="color: var(--ink-soft)">
            This model has no automatic retry on refusal.
          </p>
        </div>
      </div>
      <button :class="button" class="mt-4" style="background: var(--panel-strong); border-color: var(--edge)" @click="saveRoute(r.route)">Save routing</button>
    </section>

    <!-- Providers -->
    <section :class="card" style="background: var(--panel); border-color: var(--edge)">
      <h2 class="font-semibold mb-1">Providers</h2>
      <p class="text-sm mb-3" style="color: var(--ink-soft)">
        API keys are encrypted at rest and never shown again, only their last four characters.
      </p>
      <ul class="space-y-3 mb-4">
        <li v-for="p in providers" :key="p.id" class="rounded-lg p-3 border" style="border-color: var(--edge)">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div>
              <span class="font-medium">{{ p.name }}</span>
              <span class="text-xs ml-2" style="color: var(--ink-soft)">{{ p.kind }}{{ p.base_url ? ` · ${p.base_url}` : '' }}</span>
              <div class="text-xs mt-0.5" style="color: var(--ink-soft)">Key: {{ p.has_key ? `••••${p.key_last4 || ''}` : 'none' }}</div>
            </div>
            <button :class="button" style="border-color: var(--danger-edge); color: var(--danger-ink)" @click="removeProvider(p)">Delete</button>
          </div>
          <div class="mt-3 flex flex-wrap gap-2">
            <input v-model="keyEdits[p.id]" type="password" autocomplete="off" placeholder="New key" :class="field" class="flex-1 min-w-[160px]" style="border-color: var(--edge); color: var(--ink)" />
            <button :class="button" style="border-color: var(--edge)" :disabled="!keyEdits[p.id]" @click="replaceKey(p)">Replace key</button>
          </div>
          <div class="mt-2 flex flex-wrap items-center gap-2">
            <input v-model="testModel[p.id]" list="models-fast" :placeholder="testDefault(p) || 'Model id'" :class="field" class="flex-1 min-w-[160px]" style="border-color: var(--edge); color: var(--ink)" />
            <button :class="button" style="border-color: var(--edge)" :disabled="!testModel[p.id] && !testDefault(p)" @click="test(p)">Test connection</button>
            <span v-if="testResult[p.id]?.pending" class="text-sm" style="color: var(--ink-soft)">Testing…</span>
            <span v-else-if="testResult[p.id]" class="text-sm" :style="{ color: testResult[p.id].ok ? 'var(--ok-ink)' : 'var(--danger-ink)' }">
              {{ testResult[p.id].ok ? '✓ Works' : `✗ ${explain(testResult[p.id].error_class)}` }}
              <template v-if="testResult[p.id].ok && testResult[p.id].priced === false"> · unknown model: priced at the highest rate</template>
            </span>
          </div>
        </li>
        <li v-if="!providers.length" class="text-sm" style="color: var(--ink-soft)">None yet. Tasks use the server's environment key, if one is set.</li>
      </ul>
      <form class="grid gap-2 sm:grid-cols-2" @submit.prevent="addProvider">
        <input v-model="draft.name" placeholder="Name, e.g. Claude or Home Ollama" :class="field" style="border-color: var(--edge); color: var(--ink)" />
        <select v-model="draft.kind" :class="field" style="border-color: var(--edge); color: var(--ink)">
          <option value="anthropic" style="color: #000">Anthropic (Claude)</option>
          <option value="model_hub" style="color: #000">model-hub (home GPU queue)</option>
          <option value="openai_compatible" style="color: #000">OpenAI-compatible (Ollama, vLLM…)</option>
        </select>
        <input v-model="draft.base_url" :placeholder="KIND_HINTS[draft.kind].url" :class="field" style="border-color: var(--edge); color: var(--ink)" />
        <input v-model="draft.api_key" type="password" autocomplete="off" :placeholder="KIND_HINTS[draft.kind].key" :class="field" style="border-color: var(--edge); color: var(--ink)" />
        <p v-if="draft.kind === 'model_hub'" class="sm:col-span-2 text-xs" style="color: var(--ink-soft)">
          Make a token with <code>model-hub client-add tbr --role app</code>. Its models run one at a time on the home
          GPU and don't count towards spend limits.
        </p>
        <div class="sm:col-span-2">
          <button :class="button" style="background: var(--panel-strong); border-color: var(--edge)" :disabled="!draft.name">Add provider</button>
        </div>
      </form>
    </section>

    <!-- Background work -->
    <section v-if="jobs" :class="card" style="background: var(--panel); border-color: var(--edge)">
      <div class="flex flex-wrap items-baseline justify-between gap-2 mb-2">
        <h2 class="font-semibold">Overnight work</h2>
        <p class="text-xs" style="color: var(--ink-soft)">
          Window {{ jobs.window }} ({{ jobs.timezone }}) · {{ jobs.window_open_now ? 'open now' : 'closed now' }}
        </p>
      </div>
      <p class="text-sm mb-3" style="color: var(--ink-soft)">
        Queued:
        <template v-for="s in ['pending', 'running', 'done', 'failed']" :key="s">
          <span class="mr-3">{{ s }} <strong style="color: var(--ink)">{{ jobs.counts[s] ?? 0 }}</strong></span>
        </template>
      </p>
      <form class="flex flex-wrap items-end gap-2 mb-3" @submit.prevent="saveSchedule">
        <label class="text-xs" style="color: var(--ink-soft)">From
          <input v-model="sched.start" type="time" :class="field" class="block mt-1" style="border-color: var(--edge); color: var(--ink)" />
        </label>
        <label class="text-xs" style="color: var(--ink-soft)">Until
          <input v-model="sched.end" type="time" :class="field" class="block mt-1" style="border-color: var(--edge); color: var(--ink)" />
        </label>
        <label class="text-xs flex-1 min-w-[200px]" style="color: var(--ink-soft)">Time zone
          <select v-model="sched.timezone" :class="field" class="block w-full mt-1" style="border-color: var(--edge); color: var(--ink)">
            <option v-for="z in ZONES" :key="z" :value="z" style="color: #000">{{ z }}{{ z === browserZone ? ' (this device)' : '' }}</option>
          </select>
        </label>
        <button :class="button" style="border-color: var(--edge)">Save window</button>
      </form>
      <button :class="button" style="border-color: var(--edge)" :disabled="!jobs.counts.pending" @click="runNow">Run queued jobs now</button>
      <ul v-if="jobs.recent.length" class="mt-3 text-xs space-y-1" style="color: var(--ink-soft)">
        <li v-for="j in jobs.recent.slice(0, 10)" :key="j.id" class="flex flex-wrap justify-between gap-2">
          <span>#{{ j.id }} {{ j.kind }} · {{ j.user ?? '—' }} · {{ new Date(j.created_at).toLocaleString() }}</span>
          <span :style="{ color: j.status === 'failed' ? 'var(--danger-ink)' : 'inherit' }">
            {{ j.status }}<template v-if="j.attempts > 1"> ({{ j.attempts }} tries)</template><template v-if="j.last_error"> · {{ j.last_error }}</template>
          </span>
        </li>
      </ul>
    </section>

    <!-- Spend -->
    <section v-if="usage" :class="card" style="background: var(--panel); border-color: var(--edge)">
      <div class="flex flex-wrap items-baseline justify-between gap-2 mb-3">
        <h2 class="font-semibold">Spend this month · {{ money(totalSpend) }}</h2>
        <p class="text-xs" style="color: var(--ink-soft)">Estimated from list prices as of {{ usage.prices_as_of }}; your invoice is the source of truth.</p>
      </div>
      <form class="flex flex-wrap items-center gap-2 mb-4" @submit.prevent="saveDefaultLimit">
        <label class="text-sm" for="deflimit">Default monthly limit per person, $</label>
        <input id="deflimit" v-model="defaultLimit" type="number" min="0" step="0.5" :class="field" class="w-28" style="border-color: var(--edge); color: var(--ink)" />
        <button :class="button" style="border-color: var(--edge)">Save</button>
      </form>
      <div class="overflow-x-auto">
        <table class="w-full text-sm">
          <thead style="color: var(--ink-soft)"><tr class="text-left"><th class="p-2">Person</th><th class="p-2">Calls</th><th class="p-2">Spent</th><th class="p-2">Limit</th><th class="p-2">Own limit, $</th></tr></thead>
          <tbody>
            <tr v-for="u in usage.users" :key="u.user_id" class="border-t" style="border-color: var(--edge)">
              <td class="p-2">{{ u.display_name }}</td>
              <td class="p-2 tabular-nums">{{ u.calls }}</td>
              <td class="p-2 tabular-nums">{{ money(u.cost_usd) }}</td>
              <td class="p-2 tabular-nums">{{ money(u.limit_usd) }}{{ u.limit_is_override ? '' : ' (default)' }}</td>
              <td class="p-2">
                <form class="flex gap-1" @submit.prevent="saveUserLimit(u)">
                  <input v-model="limitDrafts[u.user_id]" type="number" min="0" step="0.5" placeholder="default" class="w-24 px-2 py-1 rounded border bg-transparent" style="border-color: var(--edge)" />
                  <button class="px-2 py-1 rounded border text-xs" style="border-color: var(--edge)">Set</button>
                </form>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="usage.models.length" class="overflow-x-auto mt-4">
        <table class="w-full text-sm">
          <thead style="color: var(--ink-soft)"><tr class="text-left"><th class="p-2">Task</th><th class="p-2">Tier</th><th class="p-2">Model</th><th class="p-2">Calls</th><th class="p-2">Failed</th><th class="p-2">Tokens in / out</th><th class="p-2">Cost</th></tr></thead>
          <tbody>
            <tr v-for="m in usage.models" :key="`${m.route}${m.tier}${m.model}`" class="border-t" style="border-color: var(--edge)">
              <td class="p-2">{{ m.route }}</td><td class="p-2">{{ m.tier }}</td><td class="p-2"><code>{{ m.model }}</code></td>
              <td class="p-2 tabular-nums">{{ m.calls }}</td><td class="p-2 tabular-nums">{{ m.failed }}</td>
              <td class="p-2 tabular-nums">{{ m.input_tokens.toLocaleString() }} / {{ m.output_tokens.toLocaleString() }}</td>
              <td class="p-2 tabular-nums">{{ money(m.cost_usd) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>
