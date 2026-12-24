<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { RecycleScroller } from 'vue-virtual-scroller'

import ShelfBook from './ShelfBook.vue'
import { preloadCover } from '../utils/shelf'
import { groupBooks, packRows, shelfGeometry, STILE } from '../utils/shelves'

const props = defineProps({
  books: { type: Array, required: true },
  grouping: { type: String, default: 'genre' },
  // Width available to the grid, so the column count reacts to the sidebar
  // collapsing rather than only to the window resizing.
  containerWidth: { type: Number, default: 0 },
})

const emit = defineEmits(['select', 'action'])

const scroller = ref(null)
const fallbackWidth = ref(typeof window !== 'undefined' ? window.innerWidth : 1024)

const width = computed(() => props.containerWidth || fallbackWidth.value)

const geometry = computed(() => shelfGeometry(width.value))

// Every shelf is the same height, which is what lets the scroller place them
// without measuring: air above the books, the cover, the board it stands on,
// the rail that carries the nameplates, then the timber before the next shelf.
// BOARD and RAIL match .oak-recess and .oak-rail in style.css.
const AIR = 30
const BOARD = 14
const RAIL = 42
const rowHeight = computed(() => AIR + geometry.value.coverHeight + BOARD + RAIL)
const itemSize = computed(() => rowHeight.value + STILE)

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
        for (const id of el.dataset.books.split(' ')) arrived.add(id)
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

// Books that have already made their entrance. Tracked by book rather than by
// row, because starting or finishing one repacks the shelves around it, and
// books that only shuffled along should not arrive all over again. A :ref callback runs
// on every re-render, and the scroller recycles nodes constantly while
// scrolling, so without this a row would replay its animation each time its
// node was reused — every row animating on every scroll rather than only the
// ones newly arriving.
const arrived = new Set()

function observeRow(el, row) {
  if (!el) return
  if (!ensureObserver()) {
    // No IntersectionObserver at all: show the books rather than leave them
    // waiting on an entrance that can never fire.
    if (typeof IntersectionObserver === 'undefined') el.classList.add('row-visible', 'row-settled')
    return
  }

  // Always restamp: the scroller reuses one node for many rows, so a node
  // carrying a previous row's books would be credited with their arrival.
  const ids = row.bays.flatMap((bay) => bay.books.map((b) => b.id))
  el.dataset.books = ids.join(' ')

  if (ids.every((id) => arrived.has(id))) {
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
    for (const bay of list[i].bays) {
      for (const book of bay.books) preloadCover(book.cover_url_thumb || book.cover_url)
    }
  }
}

onUnmounted(() => {
  window.removeEventListener('resize', onResize)
  observer?.disconnect()
})

// The scroller takes a flat list, so books are packed into shelves here and
// virtualization happens per shelf rather than per cover.
const rows = computed(() =>
  packRows(groupBooks(props.books, props.grouping), geometry.value.columns)
)

// Position of a book along the whole shelf, for the left-to-right arrival.
function offset(row, bayIndex) {
  return row.bays.slice(0, bayIndex).reduce((sum, bay) => sum + bay.books.length, 0)
}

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
    @update="onScrollerUpdate"
  >
    <!-- The reading shelf, which scrolls away with the rest. -->
    <template #before>
      <slot name="top" :geometry="geometry" />
    </template>

    <template #default="{ item }">
      <div
        :key="item.id"
        :ref="(el) => observeRow(el, item)"
        class="flex"
        :style="{ height: `${rowHeight}px`, gap: `${STILE}px` }"
      >
        <!-- Each bay is as wide as its share of the shelf. Room for one book
             is shared out between the bays; more than that is left as an
             empty cubby, rather than stranding a book in a wide bay. -->
        <section
          v-for="(bay, b) in item.bays"
          :key="bay.label ?? 'all'"
          class="oak-bay"
          :style="{ flex: `${bay.books.length} 1 0%` }"
          :aria-label="bay.label ?? undefined"
        >
          <div class="oak-recess flex-1 flex items-end justify-evenly">
            <ShelfBook
              v-for="(book, i) in bay.books"
              :key="book.id"
              :book="book"
              :index="offset(item, b) + i"
              :width="geometry.coverWidth"
              :height="geometry.coverHeight"
              @select="emit('select', $event)"
              @action="(...args) => emit('action', ...args)"
            />
          </div>
          <div class="oak-rail">
            <h2 v-if="bay.label" class="brass-plate">
              <span class="truncate">{{ bay.label }}</span>
              <span v-if="bay.count" class="font-normal">{{ bay.count }}</span>
            </h2>
          </div>
        </section>
        <div
          v-if="item.spare > 1"
          class="oak-bay"
          :style="{ flex: `${item.spare} 1 0%` }"
          aria-hidden="true"
        >
          <div class="oak-recess flex-1"></div>
          <div class="oak-rail"></div>
        </div>
      </div>
    </template>
  </RecycleScroller>
</template>
