<script setup>
import { onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import BookCover from '../components/BookCover.vue'
import PhotoUpload from '../components/PhotoUpload.vue'
import api from '../services/api'
import { displayTitle } from '../utils/title'

const router = useRouter()

const query = ref('')
const results = ref([])
const loading = ref(false)
const error = ref(null)
const searched = ref(false)
// Tracked per row so each result shows its own progress. `added` maps a row to
// how it was added ('tbr' | 'read' | 'listened') so the row can say which.
const adding = ref(new Set())
const added = ref(new Map())

let timer = null
// Guards against out-of-order responses while typing.
let requestId = 0

function onInput(event) {
  query.value = event.target.value
  clearTimeout(timer)
  if (!query.value.trim()) {
    results.value = []
    searched.value = false
    return
  }
  // 300ms debounce, per the spec's search-as-you-type guidance.
  timer = setTimeout(run, 300)
}

async function run() {
  const q = query.value.trim()
  if (!q) return
  const mine = ++requestId
  loading.value = true
  error.value = null
  try {
    const data = await api.searchBooks(q)
    if (mine !== requestId) return
    results.value = data.results
    searched.value = true
    // The response carries fresh existing_id flags, so anything added earlier
    // is now reported by the server. Clearing avoids showing a stale "Added"
    // on a row the server already calls "In library".
    added.value = new Map()
  } catch (e) {
    if (mine !== requestId) return
    error.value = e.message
    results.value = []
  } finally {
    if (mine === requestId) loading.value = false
  }
}

function keyFor(result, index) {
  return result.source_id || `${result.title}-${index}`
}

function stateFor(result, index) {
  const key = keyFor(result, index)
  if (adding.value.has(key)) return 'adding'
  if (added.value.has(key)) return added.value.get(key)
  if (result.existing_id) return 'existing'
  return 'idle'
}

const ADDED_LABEL = {
  tbr: '✓ On your list',
  read: '✓ Marked read',
  listened: '✓ Marked listened',
  existing: '✓ In library',
}

/**
 * Add a search result.
 *
 * `as` decides which shelf it lands on: 'tbr' leaves it unfinished, while
 * 'read' and 'listened' mark it done — the server stamps the matching
 * completion date on create.
 */
async function add(result, index, as = 'tbr') {
  const key = keyFor(result, index)
  if (stateFor(result, index) !== 'idle') return

  adding.value = new Set(adding.value).add(key)
  error.value = null
  try {
    await api.createBook({
      title: result.title,
      authors: result.authors,
      isbn13: result.isbn13,
      isbn10: result.isbn10,
      cover_url: result.cover_url,
      cover_url_thumb: result.cover_url_thumb,
      page_count: result.page_count,
      published_year: result.published_year,
      publisher: result.publisher,
      genre: result.genre,
      source: 'search',
      is_read: as === 'read',
      is_listened: as === 'listened',
    })
    added.value = new Map(added.value).set(key, as)
  } catch (e) {
    // A 409 means it slipped in between the search and the add. That is the
    // outcome the user wanted anyway, so show it as present rather than as an
    // error they have to reason about.
    if (e.status === 409) {
      added.value = new Map(added.value).set(key, 'existing')
    } else {
      error.value = e.message
    }
  } finally {
    const next = new Set(adding.value)
    next.delete(key)
    adding.value = next
  }
}

onUnmounted(() => clearTimeout(timer))
</script>

<template>
  <div class="h-full overflow-y-auto case-interior">
    <div class="max-w-3xl mx-auto px-4 py-6">
      <button
        class="hover:underline text-sm mb-4 inline-flex items-center gap-1"
        style="color: var(--ink-soft)"
        @click="router.push('/')"
      >
        ← Back to shelves
      </button>

      <h1 class="text-2xl font-bold mb-1" style="color: var(--ink)">Add a book</h1>
      <p class="text-sm mb-4" style="color: var(--ink-soft)">
        Search by title, author, or ISBN, or add books from a photo.
      </p>

      <div class="relative">
        <input
          :value="query"
          type="search"
          placeholder="e.g. Project Hail Mary"
          class="w-full pl-3 pr-10 py-2.5 rounded-lg border focus:outline-none focus:ring-2 focus:ring-amber-300/40 placeholder:text-[var(--ink-soft)]"
          style="background: var(--panel); border-color: var(--edge); color: var(--ink)"
          @input="onInput"
          @keyup.enter="run"
        />
        <span
          v-if="loading"
          class="absolute right-3 top-1/2 -translate-y-1/2 text-xs"
          style="color: var(--ink-soft)"
        >
          searching…
        </span>
      </div>

      <!-- Out of the way while searching, but never lost: it lists its photos. -->
      <PhotoUpload v-show="!query.trim()" class="mt-6" />

      <p v-if="error" class="mt-3 text-sm text-red-300">{{ error }}</p>

      <p
        v-else-if="searched && !loading && !results.length"
        class="mt-6 text-sm"
        style="color: var(--ink-soft)"
      >
        No books found for “{{ query }}”.
      </p>

      <ul v-if="results.length" class="mt-5 space-y-2">
        <li
          v-for="(result, index) in results"
          :key="keyFor(result, index)"
          class="flex items-start gap-3 rounded-lg p-3 border"
          style="background: var(--panel); border-color: var(--edge)"
        >
          <div class="book-cover w-12 aspect-[2/3] flex-shrink-0">
            <BookCover :book="result" />
          </div>

          <div class="flex-1 min-w-0">
            <h2 class="font-semibold leading-snug" style="color: var(--ink)">
              {{ displayTitle(result) }}
            </h2>
            <p class="text-xs mt-0.5 truncate" style="color: var(--ink-soft)">
              {{ result.authors.length ? result.authors.join(', ') : 'Unknown author' }}
            </p>
            <div
              class="flex flex-wrap gap-2 mt-1.5 text-xs"
              style="color: var(--ink-soft)"
            >
              <span v-if="result.genre">{{ result.genre }}</span>
              <span v-if="result.published_year">{{ result.published_year }}</span>
              <span v-if="result.page_count">{{ result.page_count }} pages</span>
            </div>
          </div>

          <!-- Three ways in: onto the reading list, or straight onto the
               library shelf as already read or listened. -->
          <div
            v-if="stateFor(result, index) === 'idle'"
            class="flex flex-col gap-1 flex-shrink-0 w-[8.5rem]"
          >
            <button
              type="button"
              class="px-2.5 py-1.5 rounded-lg text-xs font-medium border transition-colors hover:bg-white/10"
              style="background: var(--panel-strong); border-color: var(--edge); color: var(--ink)"
              title="Add to your reading list"
              @click="add(result, index, 'tbr')"
            >
              + To be read
            </button>
            <button
              type="button"
              class="px-2.5 py-1.5 rounded-lg text-xs font-medium border transition-colors hover:bg-green-400/25"
              style="background: rgba(74, 222, 128, 0.14); border-color: var(--edge); color: #bbf7d0"
              title="Add straight to your library as read"
              @click="add(result, index, 'read')"
            >
              📖 Mark read
            </button>
            <button
              type="button"
              class="px-2.5 py-1.5 rounded-lg text-xs font-medium border transition-colors hover:bg-indigo-400/25"
              style="background: rgba(129, 140, 248, 0.18); border-color: var(--edge); color: #c7d2fe"
              title="Add straight to your library as listened"
              @click="add(result, index, 'listened')"
            >
              🎧 Mark listened
            </button>
          </div>

          <div
            v-else
            class="flex-shrink-0 w-[8.5rem] flex items-center justify-center px-2.5 py-1.5 rounded-lg text-xs font-medium border"
            style="background: rgba(74, 222, 128, 0.2); border-color: var(--edge); color: #bbf7d0"
          >
            <template v-if="stateFor(result, index) === 'adding'">Adding…</template>
            <template v-else>{{ ADDED_LABEL[stateFor(result, index)] }}</template>
          </div>
        </li>
      </ul>
    </div>
  </div>
</template>
