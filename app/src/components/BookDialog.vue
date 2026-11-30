<script setup>
import { computed, nextTick, ref, watch } from 'vue'

import BookActions from './BookActions.vue'
import BookCover from './BookCover.vue'
import RatingInput from './RatingInput.vue'
import ReviewPanel from './ReviewPanel.vue'
import api from '../services/api'
import { displayTitle } from '../utils/title'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()

const props = defineProps({
  bookId: { type: String, default: null },
})

const emit = defineEmits(['close', 'changed'])

const book = ref(null)
const loading = ref(false)
const saving = ref(false)
const error = ref(null)
const editing = ref(false)
// Set while the book swings shut, so the animation can finish before unmount.
const closing = ref(false)
const dialogEl = ref(null)
const titleInput = ref(null)

// The working copy. Edits live here until Save, so dismissing the dialog
// discards them — which is what clicking outside must do.
const draft = ref({})

const shown = computed(() => (book.value ? displayTitle(book.value) : ''))
const titleWasTrimmed = computed(
  () => book.value && shown.value !== book.value.title
)

const dirty = computed(() => {
  if (!book.value) return false
  return FIELDS.some((f) => normalize(draft.value[f]) !== normalize(book.value[f]))
})

const FIELDS = [
  'title',
  'authors',
  'genre',
  'series_name',
  'series_position',
  'published_year',
  'page_count',
  'publisher',
  'user_notes',
]

function normalize(v) {
  if (Array.isArray(v)) return v.join(', ')
  return v === null || v === undefined ? '' : String(v)
}

function resetDraft() {
  if (!book.value) return
  draft.value = {
    title: book.value.title ?? '',
    authors: (book.value.authors ?? []).join(', '),
    genre: book.value.genre ?? '',
    series_name: book.value.series_name ?? '',
    series_position: book.value.series_position ?? '',
    published_year: book.value.published_year ?? '',
    page_count: book.value.page_count ?? '',
    publisher: book.value.publisher ?? '',
    user_notes: book.value.user_notes ?? '',
  }
}

async function load(id) {
  loading.value = true
  error.value = null
  editing.value = false
  try {
    book.value = await api.getBook(id)
    resetDraft()
  } catch (e) {
    error.value = e.status === 404 ? 'Book not found' : e.message
    book.value = null
  } finally {
    loading.value = false
  }
}

watch(
  () => props.bookId,
  (id) => {
    if (id) {
      closing.value = false
      load(id)
      // The dialog is modal, so focus moves into it and Escape closes it.
      nextTick(() => dialogEl.value?.focus())
    } else {
      book.value = null
      editing.value = false
    }
  },
  { immediate: true }
)

async function startEditing() {
  resetDraft()
  editing.value = true
  await nextTick()
  titleInput.value?.focus()
}

function cancelEditing() {
  resetDraft()
  editing.value = false
}

async function save() {
  if (!book.value) return
  saving.value = true
  error.value = null
  try {
    const updates = {
      title: draft.value.title.trim(),
      authors: draft.value.authors
        .split(',')
        .map((a) => a.trim())
        .filter(Boolean),
      genre: draft.value.genre.trim() || null,
      series_name: draft.value.series_name.trim() || null,
      series_position: numberOrNull(draft.value.series_position),
      published_year: numberOrNull(draft.value.published_year),
      page_count: numberOrNull(draft.value.page_count),
      publisher: draft.value.publisher.trim() || null,
      user_notes: draft.value.user_notes.trim() || null,
    }
    if (!updates.title) {
      error.value = 'Title cannot be empty'
      return
    }
    book.value = await api.updateBook(book.value.id, updates)
    resetDraft()
    editing.value = false
    emit('changed')
  } catch (e) {
    error.value = e.message
  } finally {
    saving.value = false
  }
}

function numberOrNull(v) {
  if (v === '' || v === null || v === undefined) return null
  const n = Number(v)
  return Number.isFinite(n) ? n : null
}

// Dismissing never saves. When there are unsaved edits, confirm first so a
// stray click outside cannot silently discard typing.
function requestClose() {
  if (closing.value) return
  if (editing.value && dirty.value) {
    if (!confirm('Discard your unsaved changes?')) return
  }
  // Let the book swing shut before unmounting. Matches .book-closing's
  // duration; the flag also guards against a second close mid-animation.
  closing.value = true
  setTimeout(() => {
    closing.value = false
    emit('close')
  }, 200)
}

function onBackdrop(event) {
  if (event.target === event.currentTarget) requestClose()
}

function onReviewed(updated) {
  book.value = { ...book.value, ...updated }
  // The needs-review count on the shelf changes, so the list refetches.
  emit('changed')
}

function onRemoved() {
  emit('changed')
  emit('close')
}

async function setRating(value) {
  if (!book.value) return
  const previous = book.value.rating
  // Optimistic, so the stars respond immediately; reverted if the write fails.
  book.value = { ...book.value, rating: value }
  try {
    book.value = { ...book.value, ...(await api.updateBook(book.value.id, { rating: value })) }
    emit('changed')
  } catch (e) {
    book.value = { ...book.value, rating: previous }
    error.value = e.message
  }
}

async function toggleFlag(updates) {
  saving.value = true
  try {
    book.value = { ...book.value, ...(await api.updateBook(book.value.id, updates)) }
    emit('changed')
  } catch (e) {
    error.value = e.message
  } finally {
    saving.value = false
  }
}

async function remove() {
  if (!confirm(`Remove “${shown.value}”? This cannot be undone.`)) return
  try {
    await api.deleteBook(book.value.id)
    emit('changed')
    emit('close')
  } catch (e) {
    error.value = e.message
  }
}

function formatDate(value) {
  return value ? new Date(value).toLocaleDateString() : null
}
</script>

<template>
  <Teleport to="body">
    <div
      v-if="bookId"
      class="dialog-stage backdrop-fade fixed inset-0 z-50 flex items-start sm:items-center justify-center p-4 overflow-y-auto bg-black/70"
      @click="onBackdrop"
    >
      <!-- The panel is an open book: cream pages with a gutter down the middle,
           swinging open around its left edge like a cover. -->
      <div
        ref="dialogEl"
        class="open-book relative w-full max-w-2xl my-auto rounded-r-lg rounded-l-sm focus:outline-none"
        :class="closing ? 'book-closing' : 'book-opening'"
        role="dialog"
        aria-modal="true"
        :aria-label="shown || 'Book details'"
        tabindex="-1"
        @keydown.esc="requestClose"
      >
        <div v-if="loading" class="p-10 text-center" style="color: var(--ink-soft)">
          Loading…
        </div>

        <div v-else-if="!book" class="p-10 text-center">
          <p style="color: var(--ink-soft)">{{ error || 'Book not found' }}</p>
          <button class="mt-4 underline" style="color: var(--ink)" @click="requestClose">
            Close
          </button>
        </div>

        <template v-else>
          <!-- Edit toggle, top right. z-10 is load-bearing: the content column
               below is a later sibling, so without it that column paints over
               this button and swallows the click. -->
          <div class="absolute top-3 right-3 z-10">
            <button
              v-if="!editing && auth.canEdit"
              type="button"
              class="w-9 h-9 rounded-lg flex items-center justify-center transition-colors hover:bg-black/10"
              style="color: var(--ink)"
              title="Edit book details"
              aria-label="Edit book details"
              @click="startEditing"
            >
              ✏️
            </button>
          </div>

          <div class="p-5 sm:p-6">
            <ReviewPanel
              v-if="book.needs_review || book.suggestion"
              :book="book"
              @confirmed="onReviewed"
              @updated="onReviewed"
              @removed="onRemoved"
            />

            <div class="flex flex-col sm:flex-row gap-5">
              <div class="flex-shrink-0 mx-auto sm:mx-0">
                <div class="book-cover book-standing w-32 aspect-[2/3]">
                  <BookCover :book="book" size="full" />
                </div>
              </div>

              <div class="flex-1 min-w-0 pr-12">
                <!-- Read-only -->
                <template v-if="!editing">
                  <h2
                    class="text-xl font-bold leading-tight"
                    style="color: var(--ink)"
                  >
                    {{ shown }}
                  </h2>
                  <!-- The stored title differs, so show it rather than hiding
                       what was trimmed. -->
                  <p
                    v-if="titleWasTrimmed"
                    class="text-[11px] mt-0.5"
                    style="color: var(--ink-soft)"
                    :title="book.title"
                  >
                    Full title: {{ book.title }}
                  </p>
                  <p class="mt-1" style="color: var(--ink-soft)">
                    {{ book.authors?.length ? book.authors.join(', ') : '—' }}
                  </p>
                  <p v-if="book.series_name" class="mt-2 text-sm">
                    <span
                      class="px-2 py-1 rounded"
                      style="background: rgba(129, 140, 248, 0.22); color: #c7d2fe"
                    >
                      {{ book.series_name
                      }}<template v-if="book.series_position">
                        #{{ book.series_position }}</template
                      >
                    </span>
                  </p>

                  <dl class="grid grid-cols-2 gap-3 mt-4 text-sm">
                    <div v-if="book.genre">
                      <dt style="color: var(--ink-soft)">Genre</dt>
                      <dd class="font-medium">{{ book.genre }}</dd>
                    </div>
                    <div v-if="book.published_year">
                      <dt style="color: var(--ink-soft)">Year</dt>
                      <dd class="font-medium">{{ book.published_year }}</dd>
                    </div>
                    <div v-if="book.page_count">
                      <dt style="color: var(--ink-soft)">Pages</dt>
                      <dd class="font-medium">{{ book.page_count }}</dd>
                    </div>
                    <div v-if="book.publisher">
                      <dt style="color: var(--ink-soft)">Publisher</dt>
                      <dd class="font-medium truncate">{{ book.publisher }}</dd>
                    </div>
                  </dl>

                  <div class="mt-4">
                    <p class="text-xs mb-1" style="color: var(--ink-soft)">
                      Your rating
                    </p>
                    <RatingInput
                      :model-value="book.rating"
                      :readonly="!auth.canEdit"
                      @update:model-value="setRating"
                    />
                  </div>

                  <div class="mt-4">
                    <BookActions
                      :book="book"
                      :busy="saving"
                      @toggle-read="toggleFlag({ is_read: !book.is_read })"
                      @toggle-listened="toggleFlag({ is_listened: !book.is_listened })"
                      @remove="remove"
                    />
                  </div>
                </template>

                <!-- Editing -->
                <form v-else class="space-y-3" @submit.prevent="save">
                  <label class="block">
                    <span class="text-xs" style="color: var(--ink-soft)">Title</span>
                    <input
                      ref="titleInput"
                      v-model="draft.title"
                      type="text"
                      class="w-full mt-0.5 px-2.5 py-1.5 rounded-lg text-sm border focus:outline-none focus:ring-2 focus:ring-amber-300/40"
                      style="background: var(--panel); border-color: var(--edge); color: var(--ink)"
                    />
                  </label>

                  <label class="block">
                    <span class="text-xs" style="color: var(--ink-soft)">
                      Authors <span class="opacity-70">(comma separated)</span>
                    </span>
                    <input
                      v-model="draft.authors"
                      type="text"
                      class="w-full mt-0.5 px-2.5 py-1.5 rounded-lg text-sm border focus:outline-none focus:ring-2 focus:ring-amber-300/40"
                      style="background: var(--panel); border-color: var(--edge); color: var(--ink)"
                    />
                  </label>

                  <div class="grid grid-cols-2 gap-3">
                    <label class="block">
                      <span class="text-xs" style="color: var(--ink-soft)">Genre</span>
                      <input
                        v-model="draft.genre"
                        type="text"
                        class="w-full mt-0.5 px-2.5 py-1.5 rounded-lg text-sm border focus:outline-none focus:ring-2 focus:ring-amber-300/40"
                        style="background: var(--panel); border-color: var(--edge); color: var(--ink)"
                      />
                    </label>
                    <label class="block">
                      <span class="text-xs" style="color: var(--ink-soft)">Publisher</span>
                      <input
                        v-model="draft.publisher"
                        type="text"
                        class="w-full mt-0.5 px-2.5 py-1.5 rounded-lg text-sm border focus:outline-none focus:ring-2 focus:ring-amber-300/40"
                        style="background: var(--panel); border-color: var(--edge); color: var(--ink)"
                      />
                    </label>
                  </div>

                  <div class="grid grid-cols-2 gap-3">
                    <label class="block">
                      <span class="text-xs" style="color: var(--ink-soft)">Series</span>
                      <input
                        v-model="draft.series_name"
                        type="text"
                        class="w-full mt-0.5 px-2.5 py-1.5 rounded-lg text-sm border focus:outline-none focus:ring-2 focus:ring-amber-300/40"
                        style="background: var(--panel); border-color: var(--edge); color: var(--ink)"
                      />
                    </label>
                    <label class="block">
                      <span class="text-xs" style="color: var(--ink-soft)">
                        Series number
                      </span>
                      <input
                        v-model="draft.series_position"
                        type="number"
                        step="0.5"
                        class="w-full mt-0.5 px-2.5 py-1.5 rounded-lg text-sm border focus:outline-none focus:ring-2 focus:ring-amber-300/40"
                        style="background: var(--panel); border-color: var(--edge); color: var(--ink)"
                      />
                    </label>
                  </div>

                  <div class="grid grid-cols-2 gap-3">
                    <label class="block">
                      <span class="text-xs" style="color: var(--ink-soft)">Year</span>
                      <input
                        v-model="draft.published_year"
                        type="number"
                        class="w-full mt-0.5 px-2.5 py-1.5 rounded-lg text-sm border focus:outline-none focus:ring-2 focus:ring-amber-300/40"
                        style="background: var(--panel); border-color: var(--edge); color: var(--ink)"
                      />
                    </label>
                    <label class="block">
                      <span class="text-xs" style="color: var(--ink-soft)">Pages</span>
                      <input
                        v-model="draft.page_count"
                        type="number"
                        class="w-full mt-0.5 px-2.5 py-1.5 rounded-lg text-sm border focus:outline-none focus:ring-2 focus:ring-amber-300/40"
                        style="background: var(--panel); border-color: var(--edge); color: var(--ink)"
                      />
                    </label>
                  </div>
                </form>
              </div>
            </div>


            <div class="mt-5 pt-4 border-t" style="border-color: var(--edge)">
              <h3 class="text-sm font-semibold mb-1.5">Notes</h3>
              <textarea
                v-model="draft.user_notes"
                :readonly="!editing"
                rows="3"
                :placeholder="auth.canEdit ? 'Add your notes here…' : 'No notes'"
                class="w-full px-3 py-2 border rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-amber-300/40 read-only:opacity-80"
                style="background: var(--panel); border-color: var(--edge); color: var(--ink)"
              ></textarea>
            </div>

            <p v-if="error" class="mt-3 text-sm text-red-300">{{ error }}</p>

            <div
              class="mt-4 pt-4 border-t flex items-center justify-between gap-3"
              style="border-color: var(--edge)"
            >
              <div class="text-xs space-y-0.5" style="color: var(--ink-soft)">
                <p>Added {{ formatDate(book.date_added) }}</p>
                <p v-if="book.date_read">Read {{ formatDate(book.date_read) }}</p>
                <p v-if="book.date_listened">
                  Listened {{ formatDate(book.date_listened) }}
                </p>
              </div>

              <div class="flex gap-2 flex-shrink-0">
                <button
                  v-if="editing"
                  type="button"
                  class="px-4 py-2 rounded-lg text-sm border"
                  style="border-color: var(--edge); color: var(--ink)"
                  @click="cancelEditing"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  :disabled="saving"
                  class="px-5 py-2 rounded-lg text-sm font-medium border disabled:opacity-50"
                  style="background: var(--panel-strong); border-color: var(--edge); color: var(--ink)"
                  @click="editing ? save() : requestClose()"
                >
                  {{ editing ? (saving ? 'Saving…' : 'Save') : 'Done' }}
                </button>
              </div>
            </div>
          </div>
        </template>
      </div>
    </div>
  </Teleport>
</template>
