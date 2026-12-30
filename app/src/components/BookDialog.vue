<script setup>
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'

import BookActions from './BookActions.vue'
import BookCover from './BookCover.vue'
import LibraryPanel from './LibraryPanel.vue'
import RatingInput from './RatingInput.vue'
import ReviewPanel from './ReviewPanel.vue'
import api from '../services/api'
import { askConfirm } from '../utils/confirm'
import { coverRect, liftedBookId } from '../utils/shelf'
import { displayTitle } from '../utils/title'
import { useAuthStore } from '../stores/auth'
import { useBooksStore } from '../stores/books'
import { useLibraryStore } from '../stores/library'

const auth = useAuthStore()
const store = useBooksStore()
const library = useLibraryStore()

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
// The panel stays hidden until the book has loaded, because the opening
// animation needs the panel's final size to fly from the shelf to it.
const revealed = ref(false)
// 'book-opening' / 'book-closing' when there is no shelf book to fly from or
// to (opened from a link, or the book has since moved shelves).
const fallbackAnim = ref('')
// The front cover that swings open over the pages during the animation.
const showSwing = ref(false)
const stageEl = ref(null)
const wrapEl = ref(null)
const swingEl = ref(null)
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

// --- Opening and closing as a book --------------------------------------
//
// The closed book is the right-hand page of the spread: open, the front cover
// has swung over to the left around the spine in the middle. So the panel
// starts scaled down with its right half laid exactly over the book on the
// shelf, its left half clipped away and the cover drawn on top. It flies to
// the centre still closed, then the cover swings open across the gutter and
// the left page unfolds beneath it. Closing plays the same in reverse.

const FLY_MS = 340
const SWING_MS = 520
const CLOSE_SWING_MS = 320
const CLOSE_FLY_MS = 300
const EASE_FLY = 'cubic-bezier(0.22, 1, 0.36, 1)'
const EASE_SWING = 'cubic-bezier(0.45, 0, 0.2, 1)'
const SWING_PERSPECTIVE = 'perspective(1600px)'

let running = []

function prefersReducedMotion() {
  return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false
}

function stopAnimations() {
  for (const a of running) a.cancel()
  running = []
}

function play(el, keyframes, options) {
  if (!el?.animate) return null
  const a = el.animate(keyframes, { fill: 'both', ...options })
  running.push(a)
  return a
}

// The transform that maps the full-size wrapper onto the closed book: right
// half over the shelf cover, scaled from the top-left corner.
function closedTransform(panel, cover) {
  const sx = cover.width / (panel.width / 2)
  const sy = cover.height / panel.height
  const tx = cover.left - cover.width - panel.left
  const ty = cover.top - panel.top
  return `translate(${tx}px, ${ty}px) scale(${sx}, ${sy})`
}

// Swing the cover through the given angles. The two faces rotate separately,
// each hiding its own back, rather than as one preserve-3d group: any
// opacity on a shared parent flattens the group, and the front would then
// show through mirrored once it passed 90 degrees. `back` is the inside
// face's opacity at that stop, for fading it in or out.
function playSwing(swing, stops, options) {
  const front = swing.querySelector('.book-swing-front')
  const inside = swing.querySelector('.book-swing-back')
  // The inside face turns with the front, then is flipped in place about its
  // own centre: it faces the other way, and reads the right way round once
  // the cover lies open on the left.
  const frames = (inside, withOpacity) =>
    stops.map(({ deg, offset, easing, back = 1 }) => {
      const turn = `${SWING_PERSPECTIVE} rotateY(${deg}deg)`
      const f = {
        transform: inside ? `${turn} translateX(50%) rotateY(180deg) translateX(-50%)` : turn,
      }
      if (offset !== undefined) f.offset = offset
      if (easing) f.easing = easing
      if (withOpacity) f.opacity = back
      return f
    })
  play(front, frames(false, false), options)
  return play(inside, frames(true, true), options)
}

function contentChildren() {
  return [...(dialogEl.value?.children ?? [])]
}

async function reveal(id) {
  await nextTick()
  if (props.bookId !== id || !dialogEl.value) return
  const from = book.value && !prefersReducedMotion() ? coverRect(id) : null
  revealed.value = true
  // Focus can only move in once the panel is visible. The dialog is modal, so
  // focus moves into it and Escape closes it.
  nextTick(() => dialogEl.value?.focus({ preventScroll: true }))
  if (!from) {
    fallbackAnim.value = prefersReducedMotion() ? '' : 'book-opening'
    return
  }

  showSwing.value = true
  liftedBookId.value = id
  await nextTick()
  const wrap = wrapEl.value
  const panel = dialogEl.value
  const swing = swingEl.value
  if (!wrap || !panel || !swing) return
  const to = wrap.getBoundingClientRect()
  const total = FLY_MS + SWING_MS

  play(wrap, [{ transform: closedTransform(to, from) }, { transform: 'none' }], {
    duration: FLY_MS,
    easing: EASE_FLY,
  })
  play(
    panel,
    [
      { clipPath: 'inset(-12px -12px -12px 50%)' },
      { clipPath: 'inset(-12px -12px -12px 50%)', offset: (FLY_MS + SWING_MS * 0.3) / total },
      { clipPath: 'inset(-12px -12px -12px -12px)', offset: (FLY_MS + SWING_MS * 0.85) / total },
      { clipPath: 'inset(-12px -12px -12px -12px)' },
    ],
    { duration: total, fill: 'backwards' }
  )
  // Ink on the pages appears once they are mostly open; while the panel is
  // stretched it would only smear.
  for (const child of contentChildren()) {
    play(child, [{ opacity: 0 }, { opacity: 0, offset: 0.72 }, { opacity: 1 }], {
      duration: total,
      fill: 'backwards',
    })
  }
  // Held shut for the flight, then swung open with its own curve; the inside
  // of the cover fades at the end to leave the left page showing.
  const swingAnim = playSwing(
    swing,
    [
      { deg: 0 },
      { deg: 0, offset: FLY_MS / total, easing: EASE_SWING },
      { deg: -180, offset: 0.94 },
      { deg: -180, back: 0 },
    ],
    { duration: total }
  )
  try {
    await swingAnim?.finished
  } catch {
    return // cancelled: closed mid-open
  }
  stopAnimations()
  showSwing.value = false
}

async function animateClose() {
  stopAnimations()
  showSwing.value = false
  const id = props.bookId
  // Closed before it finished loading: nothing is showing yet to animate.
  if (!revealed.value) return
  const target = book.value && !prefersReducedMotion() ? coverRect(id) : null
  const stage = stageEl.value
  if (!target || !wrapEl.value) {
    fallbackAnim.value = prefersReducedMotion() ? '' : 'book-closing'
    if (fallbackAnim.value) await new Promise((r) => setTimeout(r, 220))
    return
  }

  showSwing.value = true
  liftedBookId.value = id
  await nextTick()
  const wrap = wrapEl.value
  const panel = dialogEl.value
  const swing = swingEl.value
  if (!wrap || !panel || !swing) return
  const from = wrap.getBoundingClientRect()
  const total = CLOSE_SWING_MS + CLOSE_FLY_MS

  for (const child of contentChildren()) {
    play(child, [{ opacity: 1 }, { opacity: 0, offset: 0.25 }, { opacity: 0 }], {
      duration: total,
    })
  }
  play(
    panel,
    [
      { clipPath: 'inset(-12px -12px -12px -12px)' },
      { clipPath: 'inset(-12px -12px -12px 50%)', offset: (CLOSE_SWING_MS * 0.7) / total },
      { clipPath: 'inset(-12px -12px -12px 50%)' },
    ],
    { duration: total }
  )
  playSwing(
    swing,
    [
      { deg: -180, back: 0 },
      { deg: -180, offset: 0.06, easing: EASE_SWING },
      { deg: 0, offset: CLOSE_SWING_MS / total },
      { deg: 0 },
    ],
    { duration: total }
  )
  if (stage) {
    play(stage, [{ backgroundColor: 'rgba(0, 0, 0, 0.7)' }, { backgroundColor: 'rgba(0, 0, 0, 0)' }], {
      duration: total,
      easing: 'ease-in',
    })
  }
  const fly = play(wrap, [{ transform: 'none' }, { transform: closedTransform(from, target) }], {
    duration: CLOSE_FLY_MS,
    delay: CLOSE_SWING_MS,
    easing: 'cubic-bezier(0.55, 0, 0.75, 0.3)',
  })
  try {
    await fly?.finished
  } catch {
    // Cancelled; close anyway.
  }
}

watch(
  () => props.bookId,
  async (id) => {
    stopAnimations()
    revealed.value = false
    fallbackAnim.value = ''
    showSwing.value = false
    if (id) {
      closing.value = false
      // A slow load should not leave only an empty backdrop: after a moment,
      // show the panel with its loading state and skip the flight.
      const slow = setTimeout(() => {
        if (props.bookId !== id || revealed.value) return
        revealed.value = true
        fallbackAnim.value = prefersReducedMotion() ? '' : 'book-opening'
        nextTick(() => dialogEl.value?.focus({ preventScroll: true }))
      }, 450)
      await load(id)
      clearTimeout(slow)
      if (props.bookId === id && !revealed.value) reveal(id)
    } else {
      book.value = null
      editing.value = false
      liftedBookId.value = null
    }
  },
  { immediate: true }
)

onUnmounted(() => {
  stopAnimations()
  liftedBookId.value = null
})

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
  // Let the book swing shut, back onto its shelf, before unmounting. The flag
  // also guards against a second close mid-animation.
  closing.value = true
  animateClose().finally(() => {
    closing.value = false
    emit('close')
  })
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

// See BookActions for the names.
async function onAction(name, value) {
  if (name === 'remove') return remove()
  const { id, is_read, is_listened } = book.value
  saving.value = true
  error.value = null
  try {
    if (name === 'move') {
      await store.moveInQueue(id, value)
      return
    }
    const updated =
      name === 'place'
        ? await api.placeBook(id, value)
        : await api.updateBook(
            id,
            name === 'toggle-read' ? { is_read: !is_read } : { is_listened: !is_listened }
          )
    book.value = { ...book.value, ...updated }
    emit('changed')
  } catch (e) {
    error.value = e.message
  } finally {
    saving.value = false
  }
}

async function remove() {
  const { id } = book.value
  const sure = await askConfirm({
    title: `Remove “${shown.value}”?`,
    detail: 'This cannot be undone.',
    action: 'Remove',
  })
  if (!sure) return
  try {
    await api.deleteBook(id)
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
      ref="stageEl"
      class="dialog-stage backdrop-fade fixed inset-0 z-50 flex items-start sm:items-center justify-center p-4 overflow-y-auto bg-black/70"
      @click="onBackdrop"
    >
      <!-- The wrapper is what flies between the shelf and the centre; the
           panel inside is clipped to one page while the book is closed, and
           the swinging cover sits beside it so the clip never cuts it off. -->
      <div
        ref="wrapEl"
        class="relative w-full max-w-2xl my-auto"
        :class="[fallbackAnim, { invisible: !revealed }]"
      >
      <!-- The panel is an open book: cream pages with a gutter down the middle. -->
      <div
        ref="dialogEl"
        class="open-book relative w-full rounded-r-lg rounded-l-sm focus:outline-none"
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
                      style="background: rgba(169, 120, 40, 0.2); color: var(--ink)"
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
                      @action="onAction"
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


            <LibraryPanel
              v-if="library.enabled && auth.canEdit && !editing"
              :book-id="book.id"
              :title="shown"
              :finished="book.is_read || book.is_listened"
            />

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
                <p v-if="book.reading_since">
                  Started {{ formatDate(book.reading_since) }}
                </p>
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

      <!-- The front cover, during the open and close animations only. Its
           front is the book's cover; its back is the inside of the cover,
           which lands on the left page once it has swung open. -->
      <div v-if="showSwing && book" ref="swingEl" class="book-swing" aria-hidden="true">
        <div class="book-swing-front book-cover">
          <BookCover :book="book" />
        </div>
        <div class="book-swing-back"></div>
      </div>
      </div>
    </div>
  </Teleport>
</template>
