<script setup>
import { computed, ref, watch } from 'vue'

const props = defineProps({
  book: { type: Object, required: true },
  // 'thumb' for grid cells, 'full' for the detail screen. Requesting the right
  // size matters more than it looks: a 128px thumbnail decodes far faster than
  // a 512px cover, and the grid renders dozens at once.
  size: { type: String, default: 'thumb' },
})

const failed = ref(false)

const src = computed(() =>
  props.size === 'full'
    ? props.book.cover_url || props.book.cover_url_thumb
    : props.book.cover_url_thumb || props.book.cover_url
)

// Reset when the component is recycled onto a different book — the virtual
// scroller reuses DOM nodes, so a stale failure would blank an unrelated cover.
watch(src, () => {
  failed.value = false
})
</script>

<template>
  <img
    v-if="src && !failed"
    :src="src"
    :alt="`Cover of ${book.title}`"
    loading="lazy"
    decoding="async"
    class="w-full h-full object-cover"
    @error="failed = true"
  />
  <div
    v-else
    class="w-full h-full flex items-center justify-center bg-gradient-to-br from-slate-600 to-slate-800 p-3"
  >
    <p class="text-white text-xs font-semibold text-center line-clamp-5 leading-snug">
      {{ book.title }}
    </p>
  </div>
</template>
