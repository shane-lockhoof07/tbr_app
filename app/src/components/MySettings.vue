<script setup>
/**
 * Account › your Immich connection (key write-only) and your AI usage this
 * month against your limit.
 */
import { computed, onMounted, ref } from 'vue'

import api from '../services/api'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()

const immich = ref(null)
const form = ref({ base_url: '', api_key: '', albums: 'TBR Inbox', enabled: true })
const immichMsg = ref(null)
const immichErr = ref(null)
const testing = ref(false)
const usage = ref(null)

function fill(data) {
  immich.value = data
  form.value = {
    base_url: data.base_url ?? '',
    api_key: '',
    albums: (data.album_names?.length ? data.album_names : ['TBR Inbox']).join(', '),
    enabled: data.configured ? data.enabled : true,
  }
}

async function load() {
  const jobs = [api.myAiUsage().then((u) => (usage.value = u))]
  if (auth.canOwnBooks) jobs.push(api.myImmich().then(fill))
  await Promise.all(jobs)
}

async function save() {
  immichMsg.value = immichErr.value = null
  try {
    const body = {
      base_url: form.value.base_url.trim(),
      album_names: form.value.albums.split(',').map((a) => a.trim()).filter(Boolean),
      enabled: form.value.enabled,
    }
    if (form.value.api_key) body.api_key = form.value.api_key
    fill(await api.saveMyImmich(body))
    immichMsg.value = 'Saved. New screenshots in these albums will be picked up within a minute.'
  } catch (e) {
    immichErr.value = e.message
  }
}

async function test() {
  immichMsg.value = immichErr.value = null
  testing.value = true
  try {
    const r = await api.testMyImmich()
    if (!r.ok) immichErr.value = r.error
    else {
      const missing = r.albums.filter((a) => !a.found).map((a) => a.name)
      immichMsg.value = `Connected to Immich ${r.immich_version ?? ''}.` +
        (missing.length ? ` Not found yet: ${missing.join(', ')}.` : ' All albums found.')
    }
  } finally {
    testing.value = false
  }
}

async function disconnect() {
  if (!confirm('Disconnect Immich? Books already added stay; new screenshots stop being read.')) return
  await api.deleteMyImmich()
  fill(await api.myImmich())
  immichMsg.value = 'Disconnected.'
}

const pct = computed(() =>
  usage.value && usage.value.limit_usd > 0
    ? Math.min(100, (usage.value.spent_usd / usage.value.limit_usd) * 100)
    : 0
)
const money = (n) => `$${Number(n ?? 0).toFixed(2)}`

onMounted(load)

const field = 'w-full px-3 py-2 rounded-lg border bg-transparent focus:outline-none focus:ring-2'
const button = 'px-4 py-2 rounded-lg text-sm font-medium border disabled:opacity-50'
</script>

<template>
  <section v-if="auth.canOwnBooks && immich" class="rounded-xl p-5 border" style="background: var(--panel); border-color: var(--edge)">
    <h2 class="font-semibold mb-1">Immich</h2>
    <p class="text-sm mb-3" style="color: var(--ink-soft)">
      Screenshots you add to these albums are read automatically and their books added to your library.
    </p>
    <p v-if="immich.source === 'environment'" class="text-sm mb-3 rounded-lg px-3 py-2 border" style="border-color: var(--edge); color: var(--ink-soft)">
      Currently using the server's built-in connection ({{ immich.base_url }}). Save your own below to replace it.
    </p>
    <form class="space-y-3" @submit.prevent="save">
      <input v-model="form.base_url" placeholder="Immich address, e.g. https://photos.example.com" autocapitalize="none" :class="field" style="border-color: var(--edge); color: var(--ink)" />
      <input
        v-model="form.api_key"
        type="password"
        autocomplete="off"
        :placeholder="immich.key_last4 ? `API key ••••${immich.key_last4} (leave blank to keep)` : 'Immich API key (Account Settings › API Keys)'"
        :class="field"
        style="border-color: var(--edge); color: var(--ink)"
      />
      <input v-model="form.albums" placeholder="Album names, comma-separated" :class="field" style="border-color: var(--edge); color: var(--ink)" />
      <label class="flex items-center gap-2 text-sm"><input v-model="form.enabled" type="checkbox" /> Watch these albums</label>
      <div class="flex flex-wrap gap-2">
        <button :class="button" style="background: var(--panel-strong); border-color: var(--edge)" :disabled="!form.base_url">Save</button>
        <button v-if="immich.configured" type="button" :class="button" style="border-color: var(--edge)" :disabled="testing" @click="test">{{ testing ? 'Testing…' : 'Test connection' }}</button>
        <button v-if="immich.source === 'account'" type="button" :class="button" style="border-color: var(--danger-edge); color: var(--danger-ink)" @click="disconnect">Disconnect</button>
      </div>
      <p v-if="immichMsg" class="text-sm" style="color: var(--ok-ink)">{{ immichMsg }}</p>
      <p v-if="immichErr" class="text-sm" style="color: var(--danger-ink)">{{ immichErr }}</p>
    </form>
  </section>

  <section v-if="usage" class="rounded-xl p-5 border" style="background: var(--panel); border-color: var(--edge)">
    <h2 class="font-semibold mb-1">AI use this month</h2>
    <p class="text-sm mb-2" style="color: var(--ink-soft)">
      {{ money(usage.spent_usd) }} of your {{ money(usage.limit_usd) }} limit (estimated).
    </p>
    <div class="h-2 rounded-full overflow-hidden mb-3" style="background: rgba(0, 0, 0, 0.3)" role="progressbar" :aria-valuenow="Math.round(pct)" aria-valuemin="0" aria-valuemax="100">
      <div class="h-full" :style="{ width: `${pct}%`, background: pct >= 90 ? 'var(--danger-ink)' : 'var(--ok-ink)' }"></div>
    </div>
    <ul v-if="usage.recent.length" class="text-xs space-y-1" style="color: var(--ink-soft)">
      <li v-for="(c, i) in usage.recent.slice(0, 8)" :key="i" class="flex justify-between gap-2">
        <span>{{ new Date(c.at).toLocaleString() }} · {{ c.tier }} · <code>{{ c.model }}</code></span>
        <span :style="{ color: c.ok ? 'inherit' : 'var(--danger-ink)' }">{{ c.ok ? `$${c.cost_usd.toFixed(4)}` : c.error_class }}</span>
      </li>
    </ul>
    <p v-else class="text-xs" style="color: var(--ink-soft)">No AI calls yet this month.</p>
  </section>
</template>
