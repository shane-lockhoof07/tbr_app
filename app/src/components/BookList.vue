<script setup>
import { ref } from 'vue'
import { DynamicScroller, DynamicScrollerItem } from 'vue-virtual-scroller'

import BookActions from './BookActions.vue'
import { liftedBookId } from '../utils/shelf'
import { badge } from '../utils/library'
import { displayTitle } from '../utils/title'
import { useLibraryStore } from '../stores/library'
import BookCover from './BookCover.vue'

defineProps({
  books: { type: Array, required: true },
})

const emit = defineEmits(['select', 'action'])

const library = useLibraryStore()
const scroller = ref(null)

// DynamicScroller rather than RecycleScroller: long titles wrap to two lines,
// so row heights vary and a fixed item size would misplace the scrollbar.
defineExpose({
  scrollToTop: () => scroller.value?.scrollToPosition(0),
})
</script>

<template>
  <DynamicScroller
    ref="scroller"
    class="flex-1 min-h-0 shelf-scroller"
    :items="books"
    :min-item-size="96"
    key-field="id"
  >
    <template #default="{ item, index, active }">
      <DynamicScrollerItem :item="item" :active="active" :data-index="index">
        <div
          class="group w-full text-left rounded-lg p-3 mb-2 border transition-colors cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-300/60"
          :style="{ background: 'var(--panel)', borderColor: 'var(--edge)' }"
          role="button"
          tabindex="0"
          :aria-label="`Open ${displayTitle(item)}`"
          @click="emit('select', item.id)"
          @keydown.enter.self="emit('select', item.id)"
          @keydown.space.prevent.self="emit('select', item.id)"
        >
          <div class="flex items-start gap-3">
            <div
              class="book-cover w-12 aspect-[2/3] flex-shrink-0"
              :class="{ 'is-lifted': liftedBookId === item.id }"
              :data-cover-id="item.id"
            >
              <BookCover :book="item" />
            </div>

            <div class="flex-1 min-w-0 space-y-0.5">
              <h3 class="font-semibold leading-snug" style="color: var(--ink)">
                {{ displayTitle(item) }}
              </h3>
              <!-- Author, genre and series each on their own line. -->
              <p class="text-xs truncate" style="color: var(--ink-soft)">
                {{ item.authors?.length ? item.authors.join(', ') : '—' }}
              </p>
              <p class="text-xs truncate" style="color: var(--ink-soft)">
                {{ item.genre || '—' }}
              </p>
              <p v-if="item.series_name" class="text-xs truncate italic" style="color: var(--ink-soft)">
                {{ item.series_name
                }}<template v-if="item.series_position"> #{{ item.series_position }}</template>
              </p>
              <p v-if="item.page_count" class="text-xs" style="color: var(--ink-soft)">
                {{ item.page_count }} pages
              </p>
            </div>

            <div class="flex-shrink-0 flex flex-col items-end gap-1">
              <span
                v-if="item.needs_review"
                class="px-2 py-0.5 rounded-full text-[11px] font-medium bg-amber-200 text-amber-900"
              >
                New
              </span>
              <span
                v-if="item.reading_since"
                class="px-2 py-0.5 rounded-full text-[11px] font-medium bg-red-800 text-red-50"
              >
                Reading now
              </span>
              <span
                v-else-if="item.queue_position !== null && item.queue_position !== undefined"
                class="px-2 py-0.5 rounded-full text-[11px] font-medium bg-amber-300/25 text-amber-100"
              >
                Up next
              </span>
              <span
                v-if="badge(library.books[item.id], item)"
                class="library-badge px-2 py-0.5 rounded-full text-[11px] font-medium"
                :title="badge(library.books[item.id], item).title"
              >
                {{ badge(library.books[item.id], item).text }}
              </span>
              <span
                v-if="item.is_read"
                class="px-2 py-0.5 rounded-full text-[11px] font-medium bg-green-400/20 text-green-200"
              >
                📖 Read
              </span>
              <span
                v-if="item.is_listened"
                class="px-2 py-0.5 rounded-full text-[11px] font-medium bg-indigo-400/25 text-indigo-200"
              >
                🎧 Listened
              </span>
            </div>
          </div>

          <!-- Actions appear on hover or keyboard focus within the row. -->
          <div
            class="mt-2 opacity-0 max-h-0 overflow-hidden transition-all duration-150 group-hover:opacity-100 group-hover:max-h-24 group-focus-within:opacity-100 group-focus-within:max-h-24"
          >
            <BookActions
              :book="item"
              @action="(name, value) => emit('action', item, name, value)"
            />
          </div>
        </div>
      </DynamicScrollerItem>
    </template>
  </DynamicScroller>
</template>
