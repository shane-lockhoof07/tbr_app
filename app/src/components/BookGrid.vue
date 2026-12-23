<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { RecycleScroller } from 'vue-virtual-scroller'

import BookActions from './BookActions.vue'
import { liftedBookId, preloadCover } from '../utils/shelf'
import { displayTitle } from '../utils/title'
import BookCover from './BookCover.vue'

const props = defineProps({
  books: { type: Array, required: true },
  // Width available to the grid, so the column count reacts to the sidebar
  // collapsing rather than only to the window resizing.
  containerWidth: { type: Number, default: 0 },
})

const emit = defineEmits(['select', 'toggle-read', 'toggle-listened', 'remove'])

const scroller = ref(null)
const fallbackWidth = ref(typeof window !== 'undefined' ? window.innerWidth : 1024)

const width = computed(() => props.containerWidth || fallbackWidth.value)

const columns = computed(() => {
  const w = width.value
  if (w >= 1400) return 7
  if (w >= 1150) return 6
  if (w >= 900) return 5
  if (w >= 640) return 4
  if (w >= 420) return 3
  return 2
})

// Row geometry. The grid keeps its column tracks at full width so the spacing
// between columns is unchanged; the covers are inset within their cells
// instead. Each book is smaller and the padding around it grows to match.
const GAP = 20
// The caption band has to fit its tallest case: a two-line title plus the
// author, genre and series lines. Measured at 13px/11px with tight leading that
// is 33 + 14 + 14 + 14 = 75px, plus the 6px gap above the cover. Sizing this too
// small does not scroll or wrap — the covers simply paint over the overflow, so
// the series line silently disappears.
const TITLE_TWO_LINES = 33
const META_LINE = 14
const CAPTION_GAP = 6
const CAPTION = TITLE_TWO_LINES + META_LINE * 3 + CAPTION_GAP
// Fraction of the cell a cover occupies; the remainder becomes side padding.
const COVER_SCALE = 0.78
const BOARD = 26

const cellWidth = computed(
  () => (width.value - GAP * (columns.value - 1)) / columns.value
)
const coverWidth = computed(() => Math.round(cellWidth.value * COVER_SCALE))
const coverHeight = computed(() => Math.round(coverWidth.value * 1.5))

const itemSize = computed(() => CAPTION + coverHeight.value + BOARD + GAP)

function onResize() {
  fallbackWidth.value = window.innerWidth
}

// Rows animate when they actually enter the viewport, not when the scroller
// mounts them. The scroller keeps a 400px buffer, so mount happens well before
// the row is on screen — animating there meant the effect had already played
// out by the time you could see it.
let observer = null

// Rows that come into view together (first paint, a fast fling) cascade top to
// bottom as well as left to right, instead of every shelf starting at once.
const ROW_STAGGER_MS = 140

function ensureObserver() {
  if (observer || typeof IntersectionObserver === 'undefined') return observer
  const root = scroller.value?.$el
  // The first rows render before the scroller's element is available; they are
  // picked up again on the next render, once there is a root to observe in.
  if (!root) return null
  observer = new IntersectionObserver(
    (entries) => {
      const arriving = entries
        .filter((e) => e.isIntersecting)
        .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)
      arriving.forEach((entry, i) => {
        const el = entry.target
        el.style.setProperty('--row-delay', `${i * ROW_STAGGER_MS}ms`)
        el.classList.add('row-visible')
        arrived.add(el.dataset.rowId)
        // One-shot: a row that has arrived should not replay on every
        // scroll past it.
        observer.unobserve(el)
      })
    },
    // A small negative margin means the row is genuinely on screen, not just
    // touching the edge, before it starts.
    { root, rootMargin: '0px 0px -40px 0px', threshold: 0.01 }
  )
  return observer
}

// Rows that have already made their entrance, by row id. A :ref callback runs
// on every re-render, and the scroller recycles nodes constantly while
// scrolling, so without this a row would replay its animation each time its
// node was reused — every row animating on every scroll rather than only the
// ones newly arriving.
const arrived = new Set()

function observeRow(el, rowId) {
  if (!el) return
  if (!ensureObserver()) {
    // No IntersectionObserver at all: show the books rather than leave them
    // waiting on an entrance that can never fire.
    if (typeof IntersectionObserver === 'undefined') el.classList.add('row-visible', 'row-settled')
    return
  }

  // Always restamp: the scroller reuses one node for many rows, so a node
  // carrying a previous row's id would be credited with that row's arrival.
  el.dataset.rowId = rowId

  if (arrived.has(rowId)) {
    // Seen before — render it settled, with no animation. Scrolling back over
    // a shelf you have already passed should not replay its entrance.
    observer.unobserve(el)
    el.classList.add('row-visible', 'row-settled')
    return
  }

  el.classList.remove('row-visible', 'row-settled')
  el.style.removeProperty('--row-delay')
  observer.observe(el)
}

onMounted(() => {
  window.addEventListener('resize', onResize, { passive: true })
})

// Warm the covers a few shelves beyond what is mounted, in both directions, so
// they are already in the cache when the scroller reaches them. Covers come
// from Open Library through two redirects, so starting early matters.
const PRELOAD_ROWS_AHEAD = 4
const PRELOAD_ROWS_BEHIND = 1

function onScrollerUpdate(startIndex, endIndex) {
  const list = rows.value
  const from = Math.max(0, startIndex - PRELOAD_ROWS_BEHIND)
  const to = Math.min(list.length, endIndex + PRELOAD_ROWS_AHEAD)
  for (let i = from; i < to; i++) {
    for (const book of list[i].books) preloadCover(book.cover_url_thumb || book.cover_url)
  }
}

onUnmounted(() => {
  window.removeEventListener('resize', onResize)
  observer?.disconnect()
})

// The scroller takes a flat list, so books are chunked into rows and
// virtualization happens per row rather than per cell.
// A new result set is a fresh shelf: let its rows make an entrance again.
watch(
  () => props.books,
  () => arrived.clear()
)

const rows = computed(() => {
  const out = []
  for (let i = 0; i < props.books.length; i += columns.value) {
    const slice = props.books.slice(i, i + columns.value)
    out.push({ id: slice[0].id, books: slice })
  }
  return out
})

defineExpose({
  scrollToTop: () => scroller.value?.scrollToPosition(0),
})
</script>

<template>
  <RecycleScroller
    ref="scroller"
    class="flex-1 min-h-0 shelf-scroller"
    :items="rows"
    :item-size="itemSize"
    key-field="id"
    :buffer="400"
    emit-update
    v-slot="{ item }"
    @update="onScrollerUpdate"
  >
    <div
      :key="item.id"
      :ref="(el) => observeRow(el, item.id)"
      class="shelf-row-wrap"
      :style="{ marginBottom: `${GAP}px` }"
    >
      <!-- Metadata sits above the books, in the air below the shelf overhead —
           the way a shelf label reads before you look down at the spines. -->
      <div
        class="grid items-start relative z-[1]"
        :style="{
          gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`,
          columnGap: `${GAP}px`,
          height: `${CAPTION}px`,
        }"
      >
        <button
          v-for="(book, i) in item.books"
          :key="`c-${item.id}-${book.id}`"
          type="button"
          :style="{ '--i': i }"
          class="caption-arrive text-left min-w-0 h-full focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-300/60 rounded"
          @click="emit('select', book.id)"
        >
          <div class="mx-auto space-y-0.5" :style="{ width: `${coverWidth}px` }">
            <h3
              class="text-[13px] font-semibold leading-tight line-clamp-2"
              style="color: var(--ink)"
            >
              {{ displayTitle(book) }}
            </h3>
            <!-- Author, genre and series each get their own line. Placeholders
                 keep the rows aligned when a book is missing one. -->
            <p class="text-[11px] leading-tight truncate" style="color: var(--ink-soft)">
              {{ book.authors?.length ? book.authors.join(', ') : '—' }}
            </p>
            <p class="text-[11px] leading-tight truncate" style="color: var(--ink-soft)">
              {{ book.genre || '—' }}
            </p>
            <p
              class="text-[11px] leading-tight truncate italic"
              style="color: var(--ink-soft)"
            >
              <template v-if="book.series_name">
                {{ book.series_name
                }}<template v-if="book.series_position">
                  #{{ book.series_position }}</template
                >
              </template>
              <template v-else>&nbsp;</template>
            </p>
          </div>
        </button>
      </div>

      <!-- Covers stand on the board: the row is bottom-aligned so every book
           rests on the same line, and the plank is drawn behind them. -->
      <div
        class="shelf-row"
        :style="{
          gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`,
          columnGap: `${GAP}px`,
          height: `${coverHeight + BOARD}px`,
          '--shelf-board': `${BOARD}px`,
        }"
      >
        <div
          v-for="(book, i) in item.books"
          :key="`${item.id}-${book.id}`"
          :style="{ '--i': i }"
          class="shelf-book book-arrive group flex justify-center items-end cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-300/60 rounded"
          role="button"
          tabindex="0"
          :aria-label="`Open ${displayTitle(book)}`"
          @click="emit('select', book.id)"
          @keydown.enter.self="emit('select', book.id)"
          @keydown.space.prevent.self="emit('select', book.id)"
        >
          <div
            class="book-cover book-standing transition-transform duration-200 group-hover:-translate-y-1.5"
            :class="{ 'is-lifted': liftedBookId === book.id }"
            :data-cover-id="book.id"
            :style="{ width: `${coverWidth}px`, height: `${coverHeight}px` }"
          >
            <BookCover :book="book" />

            <!-- Format markers, so finished books are identifiable at a glance
                 without opening them. -->
            <span
              v-if="book.rating !== null && book.rating !== undefined"
              class="absolute top-1.5 left-1.5 z-[3] bg-amber-400/90 text-amber-950 text-[10px] font-bold px-1.5 py-0.5 rounded shadow"
              :title="`Rated ${book.rating} out of 10`"
            >
              ★ {{ book.rating }}
            </span>

            <div class="absolute bottom-1.5 left-1.5 z-[3] flex gap-1">
              <span
                v-if="book.is_read"
                class="bg-green-500/85 text-[10px] px-1.5 py-0.5 rounded shadow"
                title="Read"
              >
                📖
              </span>
              <span
                v-if="book.is_listened"
                class="bg-indigo-400/85 text-[10px] px-1.5 py-0.5 rounded shadow"
                title="Listened"
              >
                🎧
              </span>
            </div>

            <span
              v-if="book.needs_review"
              class="absolute top-1.5 right-1.5 z-[3] bg-amber-400 text-amber-950 text-[10px] font-bold px-1.5 py-0.5 rounded shadow"
              title="Added automatically — worth a check"
            >
              NEW
            </span>

            <!-- Actions on hover. Kept out of the hit-testing until visible so
                 it never blocks a click on the cover itself. -->
            <!-- Centred over the cover. The backdrop keeps pointer-events
                 none at all times so a click on the dimmed area falls through
                 to the card and opens the dialog; only the buttons inside
                 re-enable them, so they still work. -->
            <div
              class="absolute inset-0 z-[4] flex items-center justify-center bg-black/70 opacity-0 pointer-events-none transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100"
            >
              <BookActions
                :book="book"
                variant="overlay"
                @toggle-read="emit('toggle-read', book)"
                @toggle-listened="emit('toggle-listened', book)"
                @remove="emit('remove', book)"
              />
            </div>
          </div>
        </div>
      </div>
    </div>
  </RecycleScroller>
</template>
