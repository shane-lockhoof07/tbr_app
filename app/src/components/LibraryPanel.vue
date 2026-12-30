<script setup>
/**
 * In the open book: the free e-books and audiobooks there are of it, and your
 * own files. Sample one, get it, open it in its reading app, and keep or
 * remove it afterwards.
 */
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'

import { useLibraryStore } from '../stores/library'
import api from '../services/api'
import { arrange, audioSize, formatBytes, formatLength, isBusy, percent } from '../utils/library'

const props = defineProps({
  bookId: { type: String, required: true },
  title: { type: String, required: true },
  // Changes when the book is marked read, which brings up the question.
  finished: { type: Boolean, default: false },
})

const library = useLibraryStore()
const data = ref(null)
const loading = ref(false)
const working = ref(false)
const error = ref(null)
const showOthers = ref({ ebook: false, audiobook: false })
// The sample on show: { kind, id, blocks, loading, error }
const sample = ref(null)
let timer = null
let ticket = 0
let closed = false

const KINDS = [
  { kind: 'ebook', name: 'E-book', icon: '📖', open: 'Read', get: 'Get e-book', own: 'Add my own e-book', files: 'EPUB, or a ZIP with one in it' },
  { kind: 'audiobook', name: 'Audiobook', icon: '🎧', open: 'Listen', get: 'Get audiobook', own: 'Add my own audiobook', files: 'MP3, M4B or M4A, or a ZIP of them' },
]

const sections = computed(() =>
  KINDS.map((k) => ({
    ...k,
    items: data.value.items.filter((i) => i.kind === k.kind),
    ...arrange(k.kind === 'ebook' ? data.value.ebooks : data.value.audiobooks),
  }))
)
const nothing = computed(() =>
  sections.value.every((s) => !s.items.length && !s.best && !s.unsure.length)
)
const ready = computed(() => data.value.items.filter((i) => i.status === 'ready'))

async function load({ quiet = false } = {}) {
  clearTimeout(timer)
  const mine = ++ticket
  if (!quiet) loading.value = true
  try {
    const fresh = await api.bookLibrary(props.bookId)
    if (mine !== ticket) return
    const wasBusy = data.value?.items.some(isBusy)
    data.value = fresh
    error.value = null
    if (wasBusy && !fresh.items.some(isBusy)) library.refresh()
  } catch (e) {
    if (mine !== ticket) return
    error.value = e.message
  } finally {
    if (mine === ticket) loading.value = false
  }
  // Watch a download, but not from a dialog that has been closed.
  if (data.value?.items.some(isBusy)) timer = setTimeout(() => load({ quiet: true }), 2500)
}

watch(
  () => props.bookId,
  () => {
    data.value = sample.value = null
    showOthers.value = { ebook: false, audiobook: false }
    load()
  },
  { immediate: true }
)
watch(() => props.finished, () => load({ quiet: true }))
onUnmounted(() => {
  closed = true
  ticket++
  clearTimeout(timer)
})

async function act(step) {
  working.value = true
  error.value = null
  try {
    await step()
  } catch (e) {
    error.value = e.message
  } finally {
    working.value = false
    // The button that was pressed is often gone, and the keyboard with it:
    // Escape would no longer close the book.
    await nextTick()
    if (!closed && document.activeElement === document.body) root.value?.focus({ preventScroll: true })
  }
}

const get = (kind, id) =>
  act(async () => {
    data.value = await api.getDownload(props.bookId, kind, id)
    sample.value = null
    library.refresh()
    load({ quiet: true })
  })

const answer = (kind, id, same) =>
  act(async () => {
    data.value = await api.answerMatch(props.bookId, kind, id, same)
    library.refresh()
  })

const root = ref(null)
const picker = ref(null)
let picking = null

function choose(kind) {
  picking = kind
  picker.value.value = ''
  picker.value.click()
}

function picked(event) {
  const files = [...event.target.files]
  if (!files.length) return
  const { bookId } = props
  act(async () => {
    const { finished } = await library.sendOwn(bookId, picking, files)
    // The rest goes on by itself, also after this book is closed.
    finished
      .catch((e) => {
        if (props.bookId === bookId && e.status !== 404) error.value = e.message
      })
      .finally(() => props.bookId === bookId && !closed && load({ quiet: true }))
    await load({ quiet: true })
  })
}

const keep = () =>
  act(async () => {
    await library.keep(props.bookId)
    await load({ quiet: true })
  })

const remove = (items) =>
  act(async () => {
    if (await library.remove(items, props.title)) await load({ quiet: true })
  })

async function toggleSample(kind, id) {
  if (sample.value?.kind === kind && sample.value.id === id) {
    sample.value = null
    return
  }
  const mine = { kind, id, blocks: null, loading: kind === 'ebook', error: null }
  sample.value = mine
  if (kind !== 'ebook') return
  try {
    const { blocks } = await api.sampleEbook(props.bookId, id)
    if (sample.value?.id === id) sample.value = { ...mine, blocks, loading: false }
  } catch (e) {
    if (sample.value?.id === id) sample.value = { ...mine, loading: false, error: e.message }
  }
}

function audioFailed() {
  if (sample.value) sample.value = { ...sample.value, error: "This sample can't be played right now." }
}

function about(kind, f) {
  if (kind === 'ebook') {
    return [f.title, f.language !== 'en' && `language: ${f.language}`, 'Project Gutenberg'].filter(Boolean).join(' · ')
  }
  return [
    formatLength(f.seconds),
    `about ${formatBytes(audioSize(f.seconds, library.kbps))}`,
    f.language !== 'English' && f.language,
    f.dramatic && 'full cast',
  ]
    .filter(Boolean)
    .join(' · ')
}

function more({ kind, others }) {
  const noun = kind === 'ebook' ? 'edition' : 'recording'
  return `${others.length} more ${noun}${others.length === 1 ? '' : 's'}`
}

function state(item) {
  if (item.status === 'uploading') {
    const p = percent(item) ?? 0
    return library.sending.has(item.id)
      ? `Sending… ${p}% of ${formatBytes(item.size_bytes)}. Keep the app open.`
      : `Stopped at ${p}% of ${formatBytes(item.size_bytes)}. Choose the same files to continue.`
  }
  if (item.own && isBusy(item)) return 'Checking the files…'
  if (item.status === 'queued') return 'Waiting to download…'
  if (item.status === 'downloading') {
    const p = percent(item)
    return p === null ? 'Downloading…' : `Downloading… ${p}% of ${formatBytes(item.size_bytes)}`
  }
  if (item.status === 'failed') return item.error
  const read = item.finished ? 'finished' : item.fraction > 0 ? `${Math.round(item.fraction * 100)}% in` : null
  return ['In your library', formatBytes(item.size_bytes), read].filter(Boolean).join(' · ')
}

const button = 'px-3 py-1.5 rounded-lg text-sm border disabled:opacity-50'
const strong = 'background: var(--panel-strong); border-color: var(--edge); color: var(--ink)'
const plain = 'border-color: var(--edge); color: var(--ink)'
</script>

<template>
  <section ref="root" tabindex="-1" class="mt-5 pt-4 border-t focus:outline-none" style="border-color: var(--edge)" aria-label="Digital library">
    <h3 class="text-sm font-semibold mb-1.5">Read or listen</h3>
    <input ref="picker" type="file" multiple class="hidden" aria-hidden="true" tabindex="-1" @change="picked" />

    <p v-if="loading && !data" class="text-sm" style="color: var(--ink-soft)">Looking for free copies…</p>

    <template v-else-if="data">
      <div
        v-if="data.ask_keep"
        class="mb-3 rounded-lg border p-3 text-sm"
        style="background: var(--ok-bg); border-color: var(--edge)"
      >
        <p>
          You finished it. Keep the files here, or remove them and free
          {{ formatBytes(ready.reduce((n, i) => n + i.size_bytes, 0)) }}?
        </p>
        <div class="mt-2 flex gap-2">
          <button type="button" :class="button" :style="strong" :disabled="working" @click="keep">Keep</button>
          <button type="button" :class="button" :style="plain" :disabled="working" @click="remove(ready)">
            Remove
          </button>
        </div>
      </div>

      <p v-if="nothing && !data.note" class="text-sm" style="color: var(--ink-soft)">
        No free copy found. Newer books are still under copyright.
      </p>

      <div class="space-y-3">
        <div v-for="s in sections" :key="s.kind">
          <!-- What is here already -->
          <div v-for="item in s.items" :key="item.id" class="text-sm mb-2">
            <p class="font-medium break-words">{{ s.icon }} {{ item.title }}</p>
            <p
              class="text-xs mt-0.5"
              role="status"
              :style="{ color: item.status === 'failed' ? 'var(--danger-ink)' : 'var(--ink-soft)' }"
            >
              {{ state(item) }}
            </p>
            <div
              v-if="percent(item) !== null"
              class="mt-1.5 h-1.5 rounded-full overflow-hidden"
              style="background: var(--panel-strong)"
            >
              <div class="h-full" :style="{ width: `${percent(item)}%`, background: 'var(--ink-soft)' }"></div>
            </div>
            <p v-if="item.warning" class="text-xs mt-1">ℹ️ {{ item.warning }}.</p>
            <div class="mt-2 flex flex-wrap gap-2">
              <a
                v-if="item.open_url"
                :href="item.open_url"
                target="_blank"
                rel="noopener"
                :class="button"
                :style="strong"
              >
                {{ s.open }} in {{ item.reader }}
              </a>
              <a
                v-if="item.kind === 'ebook' && item.status === 'ready'"
                :href="api.downloadUrl(bookId, item.id)"
                download
                :class="button"
                :style="plain"
                title="For an e-reader such as a Nook: copy it over with a cable"
              >
                Save EPUB
              </a>
              <button
                v-if="item.status === 'uploading' && !library.sending.has(item.id)"
                type="button"
                :class="button"
                :style="strong"
                :disabled="working"
                @click="choose(item.kind)"
              >
                Continue
              </button>
              <button
                v-if="item.status === 'failed'"
                type="button"
                :class="button"
                :style="strong"
                :disabled="working"
                @click="item.own ? choose(item.kind) : get(item.kind, item.source_id)"
              >
                {{ item.own ? 'Choose another file' : 'Try again' }}
              </button>
              <button type="button" :class="button" :style="plain" :disabled="working" @click="remove([item])">
                {{ isBusy(item) ? 'Cancel' : 'Remove' }}
              </button>
            </div>
          </div>

          <!-- What could be. Uncertain finds are asked about one at a time,
               and only while there is no certain one. -->
          <template v-if="!s.items.length">
            <template
              v-for="(f, i) in [...(s.best ? [s.best] : []), ...(showOthers[s.kind] ? s.others : []), ...(s.best ? [] : s.unsure.slice(0, 1))]"
              :key="f.id"
            >
              <div class="text-sm" :class="i ? 'mt-3' : ''">
                <p v-if="!f.same" class="text-xs font-semibold" style="color: var(--ink-soft)">
                  Is this the same book?
                </p>
                <p class="font-medium break-words">
                  {{ s.icon }} {{ f.same && s.kind === 'ebook' ? s.name : f.title }}
                  <span v-if="!f.same && f.authors.length" class="font-normal">by {{ f.authors.join('; ') }}</span>
                </p>
                <p class="text-xs mt-0.5" style="color: var(--ink-soft)">{{ about(s.kind, f) }}</p>
                <p v-if="s.kind === 'audiobook'" class="text-xs mt-0.5" style="color: var(--ink-soft)">
                  <template v-if="f.stars">
                    ★ {{ f.stars }} from {{ f.reviews }} {{ f.reviews === 1 ? 'review' : 'reviews' }}
                  </template>
                  <template v-else>No reviews yet</template>
                  <template v-if="f.same_text"> · reads the same text as the e-book</template>
                </p>
                <div class="mt-2 flex flex-wrap gap-2">
                  <template v-if="f.same">
                    <button type="button" :class="button" :style="strong" :disabled="working" @click="get(s.kind, f.id)">
                      {{ s.get }}
                    </button>
                  </template>
                  <template v-else>
                    <button type="button" :class="button" :style="strong" :disabled="working" @click="answer(s.kind, f.id, true)">
                      Yes
                    </button>
                    <button type="button" :class="button" :style="plain" :disabled="working" @click="answer(s.kind, f.id, false)">
                      No
                    </button>
                  </template>
                  <button
                    type="button"
                    :class="button"
                    :style="plain"
                    :aria-expanded="sample?.kind === s.kind && sample.id === f.id"
                    @click="toggleSample(s.kind, f.id)"
                  >
                    {{ sample?.kind === s.kind && sample.id === f.id ? 'Close sample' : 'Sample' }}
                  </button>
                </div>

                <div v-if="sample?.kind === s.kind && sample.id === f.id" class="mt-2">
                  <p v-if="sample.error" class="text-sm" style="color: var(--danger-ink)">{{ sample.error }}</p>
                  <p v-else-if="sample.loading" class="text-sm" style="color: var(--ink-soft)">
                    Fetching the opening pages…
                  </p>
                  <audio
                    v-else-if="s.kind === 'audiobook'"
                    class="w-full"
                    controls
                    autoplay
                    preload="metadata"
                    :src="api.sampleAudioUrl(bookId, f.id)"
                    @error="audioFailed"
                  ></audio>
                  <div
                    v-else
                    class="max-h-72 overflow-y-auto rounded-lg border p-3 space-y-2 font-display leading-relaxed"
                    style="background: var(--panel); border-color: var(--edge)"
                    tabindex="0"
                    aria-label="Sample"
                  >
                    <component
                      :is="b.heading ? 'h4' : 'p'"
                      v-for="(b, n) in sample.blocks"
                      :key="n"
                      :class="b.heading ? 'font-semibold text-center' : ''"
                    >
                      {{ b.text }}
                    </component>
                  </div>
                </div>
              </div>
            </template>
            <button
              v-if="s.others.length"
              type="button"
              class="mt-2 text-xs underline"
              style="color: var(--ink-soft)"
              @click="showOthers[s.kind] = !showOthers[s.kind]"
            >
              {{ showOthers[s.kind] ? 'Fewer' : more(s) }}
            </button>
            <p class="text-xs" :class="s.best || s.unsure.length ? 'mt-2' : ''" style="color: var(--ink-soft)">
              <button type="button" class="underline" :disabled="working" @click="choose(s.kind)">{{ s.own }}</button>
              ({{ s.files }})
            </p>
          </template>
        </div>
      </div>

      <p v-if="data.note" class="mt-2 text-xs" style="color: var(--ink-soft)">
        Audiobooks couldn't be looked up: {{ data.note }}. Open the book again later to retry.
      </p>
    </template>

    <p v-if="error" class="mt-2 text-sm" style="color: var(--danger-ink)">{{ error }}</p>
  </section>
</template>
