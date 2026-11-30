<script setup>
import { ref } from 'vue'

import BookCard from './BookCard.vue'

defineProps({
  series: { type: Array, required: true },
  standalone: { type: Array, required: true },
})

const emit = defineEmits(['select', 'toggle-read', 'toggle-listened', 'remove'])

// Collapsed series are kept by name rather than index so the state survives a
// re-sort that reorders the groups.
const collapsed = ref(new Set())

function toggle(name) {
  const next = new Set(collapsed.value)
  next.has(name) ? next.delete(name) : next.add(name)
  collapsed.value = next
}
</script>

<template>
  <!-- Not virtualized: grouping is a browsing mode over a few dozen series, and
       the sticky headers and collapse state matter more here than raw scroll
       throughput. The flat grid and list views handle the large-library case. -->
  <div class="flex-1 min-h-0 overflow-y-auto shelf-scroller">
    <section v-for="group in series" :key="group.name" class="mb-6">
      <button
        type="button"
        class="case-interior w-full flex items-center justify-between gap-2 sticky top-0 py-2 z-[3] text-left"
        @click="toggle(group.name)"
      >
        <h2 class="font-semibold" style="color: var(--ink)">
          {{ group.name }}
          <span class="ml-1 text-sm font-normal" style="color: var(--ink-soft)">
            {{ group.books.length }}
          </span>
        </h2>
        <span class="text-sm" style="color: var(--ink-soft)">
          {{ collapsed.has(group.name) ? '▸' : '▾' }}
        </span>
      </button>

      <div
        v-if="!collapsed.has(group.name)"
        class="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-x-5 gap-y-0 mt-2 shelf-grid"
      >
        <BookCard
          v-for="book in group.books"
          :key="book.id"
          :book="book"
          @select="emit('select', $event)"
          @toggle-read="emit('toggle-read', book)"
          @toggle-listened="emit('toggle-listened', book)"
          @remove="emit('remove', book)"
        />
      </div>
    </section>

    <section v-if="standalone.length" class="mb-6">
      <h2
        class="case-interior font-semibold sticky top-0 py-2 z-[3]"
        style="color: var(--ink)"
      >
        Standalones
        <span class="ml-1 text-sm font-normal" style="color: var(--ink-soft)">
          {{ standalone.length }}
        </span>
      </h2>
      <div
        class="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-x-5 gap-y-0 mt-2 shelf-grid"
      >
        <BookCard
          v-for="book in standalone"
          :key="book.id"
          :book="book"
          @select="emit('select', $event)"
          @toggle-read="emit('toggle-read', book)"
          @toggle-listened="emit('toggle-listened', book)"
          @remove="emit('remove', book)"
        />
      </div>
    </section>
  </div>
</template>
