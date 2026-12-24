<script setup>
/**
 * Review a book that was read from a screenshot.
 *
 * Shows why it was flagged, what each model pass read, and the screenshot
 * itself. Every action here is also a training label for the future local
 * vision model: "looks right", a correction (via edit), "not in this
 * screenshot", "add a book it missed", and accepting or dismissing an
 * overnight suggestion.
 */
import { computed, ref, watch } from 'vue'

import api from '../services/api'
import { useAuthStore } from '../stores/auth'
import { askConfirm } from '../utils/confirm'

const auth = useAuthStore()

const props = defineProps({
  book: { type: Object, required: true },
})

const emit = defineEmits(['confirmed', 'updated', 'removed'])

const extraction = ref(null)
const showImage = ref(false)
const imageFailed = ref(false)
const busy = ref(false)
const error = ref(null)
const notice = ref(null)
const missing = ref({ open: false, title: '', author: '' })

const REASONS = {
  low_confidence: 'The model wasn’t sure it read this correctly.',
  weak_match: 'No confident match was found in the book catalogue.',
  refined: 'The overnight model read this differently and corrected it. Check it’s right now.',
  found_on_refine: 'The overnight model found this book; the first pass missed it.',
  refine_missed: 'The overnight model didn’t see this book in the screenshot. It may not be there.',
}

const thumbnailUrl = computed(() =>
  props.book.immich_asset_id ? api.assetThumbnailUrl(props.book.immich_asset_id) : null
)
const isMine = computed(() => auth.canEdit)

// What each pass read for this exact book: linked by reading and position,
// so it no longer depends on guessing from the title.
const readings = computed(() => {
  const versions = extraction.value?.versions ?? []
  const idx = props.book.candidate_index
  const linked = versions.find((v) => v.id === props.book.extraction_id)
  const fallbackTitle = props.book.title.toLowerCase()
  return versions
    .map((v) => {
      let b = idx != null && v.id === linked?.id ? v.books[idx] : null
      if (!b) b = v.books.find((x) => (x.title || '').toLowerCase() === fallbackTitle) ?? null
      if (!b && idx != null) b = v.books[idx] ?? null
      return b ? { tier: v.tier, model: v.model, ...b } : null
    })
    .filter(Boolean)
})

const TIER = { fast: 'First read', strong: 'Overnight read', legacy: 'Read as' }

const confidencePercent = computed(() =>
  props.book.extraction_confidence != null
    ? Math.round(props.book.extraction_confidence * 100)
    : null
)

async function load() {
  extraction.value = null
  if (!props.book.immich_asset_id) return
  try {
    extraction.value = await api.assetExtraction(props.book.immich_asset_id)
  } catch {
    // The asset record may have been cleaned up, or this book predates it.
    // The panel still works without it.
    extraction.value = null
  }
}

watch(
  () => props.book.immich_asset_id,
  () => {
    imageFailed.value = false
    load()
  },
  { immediate: true }
)

async function act(fn) {
  busy.value = true
  error.value = notice.value = null
  try {
    await fn()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

const confirmBook = () => act(async () => emit('confirmed', await api.markReviewed(props.book.id)))

// Asked before act(), which disables the button: focus could not return to it.
async function notInImage() {
  const { id, title } = props.book
  const sure = await askConfirm({
    title: `Remove “${title}”?`,
    detail: 'It will be noted that this book isn’t in the screenshot.',
    action: 'Remove',
  })
  if (!sure) return
  act(async () => {
    await api.deleteBook(id, { reason: 'not_in_image' })
    emit('removed')
  })
}

const suggestion = (action) =>
  act(async () => emit('updated', await api.resolveSuggestion(props.book.id, action)))

const addMissing = () =>
  act(async () => {
    try {
      await api.addMissedBook(props.book.immich_asset_id, missing.value.title, missing.value.author)
      notice.value = `Added “${missing.value.title}”.`
    } catch (e) {
      if (e.status !== 409) throw e
      notice.value = 'Already in your library; noted as missed anyway.'
    }
    missing.value = { open: false, title: '', author: '' }
    emit('updated', {})
  })
</script>

<template>
  <div
    class="mb-4 rounded-lg border overflow-hidden"
    style="background: rgba(180, 120, 20, 0.1); border-color: rgba(180, 120, 20, 0.35)"
  >
    <div class="px-4 py-3">
      <!-- An overnight reading that disagrees with a book you already confirmed. -->
      <div v-if="book.suggestion" class="mb-3 pb-3 border-b" style="border-color: var(--edge)">
        <p class="text-sm">
          <span class="font-semibold">The overnight model suggests</span>
          “{{ book.suggestion.title }}”<template v-if="book.suggestion.authors?.length"> by {{ book.suggestion.authors.join(', ') }}</template>.
        </p>
        <div v-if="isMine" class="mt-2 flex gap-2">
          <button type="button" :disabled="busy" class="px-3 py-1.5 rounded-lg text-sm font-medium border disabled:opacity-50" style="background: var(--ok-bg); border-color: var(--edge); color: var(--ok-ink)" @click="suggestion('accept')">Use this</button>
          <button type="button" :disabled="busy" class="px-3 py-1.5 rounded-lg text-sm border disabled:opacity-50" style="border-color: var(--edge)" @click="suggestion('dismiss')">Keep mine</button>
        </div>
      </div>

      <div v-if="book.needs_review" class="flex flex-wrap items-start justify-between gap-3">
        <div class="text-sm min-w-0">
          <span class="font-semibold">Added automatically</span>
          <span v-if="confidencePercent !== null" style="color: var(--ink-soft)">
            · {{ confidencePercent }}% confidence
          </span>
          <p class="mt-0.5" style="color: var(--ink-soft)">
            {{ REASONS[book.review_reason] ?? 'Worth checking the title and author are right.' }}
          </p>
        </div>

        <button
          v-if="isMine"
          type="button"
          :disabled="busy"
          class="flex-shrink-0 px-3 py-1.5 rounded-lg text-sm font-medium border disabled:opacity-50"
          style="background: var(--ok-bg); border-color: var(--edge); color: var(--ok-ink)"
          @click="confirmBook"
        >
          {{ busy ? 'Saving…' : '✓ Looks right' }}
        </button>
      </div>

      <!-- What each pass saw. Without this a wrong title is just a wrong title,
           with no way to tell whether the image or the lookup went wrong. -->
      <dl v-if="extraction" class="mt-3 text-xs space-y-1">
        <div v-if="extraction.context?.theme" class="flex gap-2">
          <dt class="flex-shrink-0" style="color: var(--ink-soft)">Screenshot:</dt>
          <dd>{{ extraction.context.theme }}</dd>
        </div>
        <div v-for="(r, i) in readings" :key="i" class="flex gap-2">
          <dt class="flex-shrink-0" style="color: var(--ink-soft)">{{ TIER[r.tier] ?? 'Read as' }}:</dt>
          <dd>
            “{{ r.title }}”<template v-if="r.author"> by {{ r.author }}</template>
            <span style="color: var(--ink-soft)">
              <template v-if="r.evidence"> — {{ r.evidence }}</template>
              <template v-if="r.tier !== 'legacy'"> · {{ r.model }}</template>
            </span>
          </dd>
        </div>
        <div v-if="extraction.context?.notes" class="flex gap-2">
          <dt class="flex-shrink-0" style="color: var(--ink-soft)">Notes:</dt>
          <dd style="color: var(--ink-soft)">{{ extraction.context.notes }}</dd>
        </div>
      </dl>

      <div class="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
        <button v-if="thumbnailUrl" type="button" class="underline" style="color: var(--ink-soft)" @click="showImage = !showImage">
          {{ showImage ? 'Hide' : 'Show' }} the screenshot this came from
        </button>
        <template v-if="isMine && book.immich_asset_id">
          <button type="button" class="underline" style="color: var(--ink-soft)" :disabled="busy" @click="notInImage">
            Not in this screenshot
          </button>
          <button type="button" class="underline" style="color: var(--ink-soft)" @click="missing.open = !missing.open">
            Add a book it missed
          </button>
        </template>
      </div>

      <form v-if="missing.open" class="mt-2 flex flex-wrap gap-2" @submit.prevent="addMissing">
        <input v-model="missing.title" placeholder="Title" required class="flex-1 min-w-[140px] px-2 py-1 rounded border bg-transparent text-sm" style="border-color: var(--edge)" />
        <input v-model="missing.author" placeholder="Author (optional)" class="flex-1 min-w-[120px] px-2 py-1 rounded border bg-transparent text-sm" style="border-color: var(--edge)" />
        <button class="px-3 py-1 rounded border text-sm" style="border-color: var(--edge)" :disabled="busy || !missing.title.trim()">Add</button>
      </form>

      <p v-if="notice" class="mt-2 text-xs" style="color: var(--ok-ink)">{{ notice }}</p>
      <p v-if="error" class="mt-2 text-xs text-red-700">{{ error }}</p>
    </div>

    <!-- Kept out of the DOM until asked for, so a dialog full of books does not
         fetch a full-size image per book. -->
    <div v-if="showImage && thumbnailUrl" class="border-t" style="border-color: var(--edge)">
      <!-- The screenshot may be gone: deleted from Immich, lost with a restore, or from a book that
           predates the asset record. A message beats a broken image icon. -->
      <p v-if="imageFailed" class="px-4 py-3 text-xs" style="color: var(--ink-soft)">
        That image is no longer available.
      </p>
      <img
        v-else
        :src="thumbnailUrl"
        alt="The screenshot this book was found in"
        class="w-full max-h-80 object-contain"
        style="background: rgba(0, 0, 0, 0.15)"
        loading="lazy"
        @error="imageFailed = true"
      />
    </div>
  </div>
</template>
