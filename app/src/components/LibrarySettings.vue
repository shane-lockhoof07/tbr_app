<script setup>
/** Account › the reading apps you use, and everything that is downloaded. */
import { computed, onMounted, ref } from 'vue'

import api from '../services/api'
import { useLibraryStore } from '../stores/library'
import { askConfirm } from '../utils/confirm'
import { formatBytes, isBusy } from '../utils/library'

const library = useLibraryStore()
const readers = ref([])
const keys = ref({})
const message = ref({})
const failed = ref({})
const saving = ref(null)
const downloads = ref(null)
const listError = ref(null)
const link = ref(null)
const linkAddress = ref(null) // only right after making it
const linkError = ref(null)

const HELP = {
  kavita: 'In Kavita: your name › Settings › Account › API Key.',
  audiobookshelf: 'In Audiobookshelf, an admin makes one under Settings › API Keys, for your account.',
}

const items = computed(() => downloads.value?.items ?? [])

async function load() {
  await library.refresh()
  if (!library.enabled) return
  ;[readers.value, downloads.value, link.value] = await Promise.all([
    api.myReaders(),
    api.downloads(),
    api.ereaderLink(),
  ])
}

async function save(r) {
  saving.value = r.app
  message.value[r.app] = failed.value[r.app] = null
  try {
    readers.value = await api.saveReader(r.app, keys.value[r.app].trim())
    keys.value[r.app] = ''
    message.value[r.app] = 'Connected. What you read there now moves your shelf here within a few minutes.'
  } catch (e) {
    failed.value[r.app] = e.message
  } finally {
    saving.value = null
  }
}

async function disconnect(r) {
  const sure = await askConfirm({
    title: `Disconnect ${r.name}?`,
    detail: 'Your shelf stays as it is; it just stops following what you read there.',
    action: 'Disconnect',
  })
  if (!sure) return
  await api.deleteReader(r.app)
  readers.value = await api.myReaders()
  message.value[r.app] = 'Disconnected.'
}

async function makeLink() {
  if (link.value.on) {
    const sure = await askConfirm({
      title: 'Make a new link?',
      detail: 'The old one stops working, so the e-reader needs the new one typed in.',
      action: 'Make a new link',
    })
    if (!sure) return
  }
  linkError.value = null
  try {
    const made = await api.makeEreaderLink()
    link.value = made
    linkAddress.value = (made.base ?? location.origin + import.meta.env.BASE_URL.replace(/\/$/, '')) + made.path
  } catch (e) {
    linkError.value = e.message
  }
}

async function removeLink() {
  const sure = await askConfirm({
    title: 'Turn off the e-reader link?',
    detail: 'Books already on the e-reader stay there.',
    action: 'Turn off',
  })
  if (!sure) return
  linkError.value = null
  try {
    await api.deleteEreaderLink()
    link.value = await api.ereaderLink()
    linkAddress.value = null
  } catch (e) {
    linkError.value = e.message
  }
}

const day = (when) => new Date(when).toLocaleDateString()

async function remove(item) {
  listError.value = null
  try {
    if (await library.remove([item], item.title)) downloads.value = await api.downloads()
  } catch (e) {
    listError.value = e.message
  }
}

onMounted(() => load().catch((e) => (listError.value = e.message)))

const field = 'w-full px-3 py-2 rounded-lg border bg-transparent focus:outline-none focus:ring-2'
const button = 'px-4 py-2 rounded-lg text-sm font-medium border disabled:opacity-50'
</script>

<template>
  <section v-if="library.enabled" class="rounded-xl p-5 border" style="background: var(--panel); border-color: var(--edge)">
    <h2 class="font-semibold mb-1">Digital library</h2>
    <p class="text-sm mb-4" style="color: var(--ink-soft)">
      Connect the apps you read and listen in, and starting or finishing a book there moves it on your shelf here.
    </p>

    <form v-for="r in readers" :key="r.app" class="mb-5 space-y-2" @submit.prevent="save(r)">
      <h3 class="text-sm font-semibold">
        {{ r.name }}
        <span class="font-normal" style="color: var(--ink-soft)">
          · {{ r.kind === 'ebook' ? 'e-books' : 'audiobooks' }} ·
          <a :href="r.url" target="_blank" rel="noopener" class="underline">open</a>
        </span>
      </h3>
      <input
        v-model="keys[r.app]"
        type="password"
        autocomplete="off"
        :aria-label="`${r.name} API key`"
        :placeholder="r.connected ? `Connected with ••••${r.key_last4}` : 'Your API key'"
        :class="field"
        style="border-color: var(--edge); color: var(--ink)"
      />
      <p class="text-xs" style="color: var(--ink-soft)">{{ HELP[r.app] }}</p>
      <div class="flex flex-wrap gap-2">
        <button :class="button" style="background: var(--panel-strong); border-color: var(--edge)" :disabled="!keys[r.app]?.trim() || saving === r.app">
          {{ saving === r.app ? 'Checking…' : 'Save' }}
        </button>
        <button v-if="r.connected" type="button" :class="button" style="border-color: var(--danger-edge); color: var(--danger-ink)" @click="disconnect(r)">
          Disconnect
        </button>
      </div>
      <p v-if="message[r.app]" class="text-sm" style="color: var(--ok-ink)">{{ message[r.app] }}</p>
      <p v-if="failed[r.app] || r.error" class="text-sm" style="color: var(--danger-ink)">{{ failed[r.app] || r.error }}</p>
    </form>

    <div v-if="link" class="mb-5 space-y-2">
      <h3 class="text-sm font-semibold">E-reader link</h3>
      <p class="text-xs" style="color: var(--ink-soft)">
        For an old e-reader, like a Nook, that can’t sign in here. It opens a plain page to download the e-books from.
        Anyone who has the link can do that, but nothing else.
      </p>
      <div v-if="linkAddress" class="rounded-lg border p-3" style="border-color: var(--edge)">
        <p class="font-mono text-sm break-all select-all">{{ linkAddress }}</p>
        <p class="text-xs mt-1" style="color: var(--ink-soft)">
          Shown only now. Type it into the e-reader’s browser and bookmark the page.
        </p>
      </div>
      <p v-else-if="link.on" class="text-sm">
        On since {{ day(link.created_at) }}, {{ link.last_used_at ? `last used ${day(link.last_used_at)}` : 'not used yet' }}.
      </p>
      <div class="flex flex-wrap gap-2">
        <button type="button" :class="button" style="background: var(--panel-strong); border-color: var(--edge)" @click="makeLink">
          {{ link.on ? 'Make a new link' : 'Make a link' }}
        </button>
        <button v-if="link.on" type="button" :class="button" style="border-color: var(--danger-edge); color: var(--danger-ink)" @click="removeLink">
          Turn off
        </button>
      </div>
      <p v-if="linkError" class="text-sm" style="color: var(--danger-ink)">{{ linkError }}</p>
    </div>

    <template v-if="downloads">
      <h3 class="text-sm font-semibold">Downloads</h3>
      <p class="text-xs mb-2" style="color: var(--ink-soft)">
        Shared by everyone here. {{ formatBytes(downloads.used_bytes) || 'Nothing' }} used,
        {{ formatBytes(downloads.free_bytes) }} free.
      </p>
      <ul>
        <li v-for="i in items" :key="i.id" class="flex items-center justify-between gap-3 py-1.5 text-sm">
          <span class="min-w-0 break-words">
            {{ i.kind === 'ebook' ? '📖' : '🎧' }} {{ i.title }}
            <span class="text-xs" style="color: var(--ink-soft)">
              {{ i.status === 'ready' ? formatBytes(i.size_bytes) : i.status === 'failed' ? 'failed' : i.status === 'uploading' ? 'upload not finished' : 'on its way' }}
            </span>
          </span>
          <button class="flex-shrink-0 text-sm underline" style="color: var(--danger-ink)" @click="remove(i)">
            {{ isBusy(i) ? 'Cancel' : 'Remove' }}
          </button>
        </li>
      </ul>
    </template>
    <p v-if="listError" class="text-sm mt-2" style="color: var(--danger-ink)">{{ listError }}</p>
  </section>
</template>
