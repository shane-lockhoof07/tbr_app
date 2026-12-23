<script setup>
/**
 * The top shelf: what is being read now, and what is up next.
 *
 * "Reading now" is as wide as the number of books on the go, and Up next takes
 * the rest. A long queue scrolls sideways within its bay.
 */
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'

import ShelfBook from './ShelfBook.vue'

const props = defineProps({
  reading: { type: Array, required: true },
  next: { type: Array, required: true },
  // From shelfGeometry, so this shelf lines up with the ones below it.
  geometry: { type: Object, required: true },
  canEdit: { type: Boolean, default: false },
})

const emit = defineEmits(['select', 'action'])

// Books on the go stand a little prouder than the rest.
const READING_SCALE = 1.1

const slots = computed(() => Math.max(1, props.reading.length))
const room = computed(() => props.geometry.columns - slots.value)
// Side by side only while Up next still has space for two books.
const stacked = computed(() => props.geometry.columns < 4 || room.value < 2)

const nextSize = computed(() => ({
  width: props.geometry.coverWidth,
  height: props.geometry.coverHeight,
}))
const readingSize = computed(() => {
  const scale = stacked.value ? 1 : READING_SCALE
  return {
    width: Math.round(props.geometry.coverWidth * scale),
    height: Math.round(props.geometry.coverHeight * scale),
  }
})

const nextFits = computed(
  () => props.next.length <= (stacked.value ? props.geometry.columns : room.value)
)

const emptyReading = computed(() =>
  props.next.length ? 'Start a book from Up next' : 'Start a book from the shelves below'
)

// --- Scrolling a long queue. The scrollbar is hidden, because it would sit
// between the books and the board they stand on; these buttons replace it.
const track = ref(null)
const canScrollLeft = ref(false)
const canScrollRight = ref(false)
let observer = null

function measure() {
  const el = track.value
  if (!el) return
  canScrollLeft.value = el.scrollLeft > 4
  canScrollRight.value = el.scrollLeft + el.clientWidth < el.scrollWidth - 4
}

function scrollQueue(direction) {
  const el = track.value
  if (!el) return
  const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  el.scrollBy({ left: direction * el.clientWidth * 0.8, behavior: still ? 'auto' : 'smooth' })
}

onMounted(() => {
  measure()
  if (track.value && typeof ResizeObserver !== 'undefined') {
    observer = new ResizeObserver(measure)
    observer.observe(track.value)
  }
})
onUnmounted(() => observer?.disconnect())
watch([() => props.next, () => props.geometry], () => nextTick(measure))
</script>

<template>
  <div class="row-visible flex gap-3.5 mb-3.5" :class="{ 'flex-col': stacked }">
    <section
      class="oak-bay"
      :style="stacked ? undefined : { flex: `${slots * READING_SCALE} 1 0%` }"
      aria-labelledby="reading-now"
    >
      <div class="oak-recess flex flex-wrap items-end justify-evenly gap-y-5 pt-8 flex-1">
        <ShelfBook
          v-for="(book, i) in reading"
          :key="book.id"
          :book="book"
          :index="i"
          v-bind="readingSize"
          @select="emit('select', $event)"
          @action="(...args) => emit('action', ...args)"
        />
        <div
          v-if="!reading.length"
          class="empty-slot"
          :style="{ width: `${readingSize.width}px`, height: `${readingSize.height}px` }"
        >
          {{ canEdit ? emptyReading : 'Nothing on the go' }}
        </div>
      </div>
      <div class="oak-rail">
        <h2 id="reading-now" class="brass-plate">
          Reading now
          <span v-if="reading.length > 1" class="font-normal">{{ reading.length }}</span>
        </h2>
      </div>
    </section>

    <section
      class="oak-bay"
      :style="stacked ? undefined : { flex: `${room} 1 0%` }"
      aria-labelledby="up-next"
    >
      <div class="oak-recess flex-1 flex flex-col justify-end">
        <div
          ref="track"
          class="queue-track flex items-end pt-8"
          :class="nextFits ? 'justify-evenly' : 'gap-4 px-3'"
          @scroll.passive="measure"
        >
          <ShelfBook
            v-for="(book, i) in next"
            :key="book.id"
            :book="book"
            :index="reading.length + i"
            v-bind="nextSize"
            @select="emit('select', $event)"
            @action="(...args) => emit('action', ...args)"
          />
          <div
            v-if="!next.length"
            class="empty-slot"
            :style="{ width: `${nextSize.width}px`, height: `${nextSize.height}px` }"
          >
            {{ canEdit ? 'Line up books from the shelves below' : 'Nothing lined up' }}
          </div>
        </div>
      </div>
      <div class="oak-rail gap-3">
        <button
          v-if="canScrollLeft || canScrollRight"
          type="button"
          class="rail-button"
          aria-label="Show earlier books in Up next"
          :disabled="!canScrollLeft"
          @click="scrollQueue(-1)"
        >
          ‹
        </button>
        <h2 id="up-next" class="brass-plate">
          Up next
          <span v-if="next.length" class="font-normal">{{ next.length }}</span>
        </h2>
        <button
          v-if="canScrollLeft || canScrollRight"
          type="button"
          class="rail-button"
          aria-label="Show later books in Up next"
          :disabled="!canScrollRight"
          @click="scrollQueue(1)"
        >
          ›
        </button>
      </div>
    </section>
  </div>
</template>
