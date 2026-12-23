<script setup>
import { computed, nextTick, ref, watch } from 'vue'

const props = defineProps({
  book: { type: Object, required: true },
  // 'thumb' for grid cells, 'full' for the detail screen. Requesting the right
  // size matters more than it looks: a 128px thumbnail decodes far faster than
  // a 512px cover, and the grid renders dozens at once.
  size: { type: String, default: 'thumb' },
  // The virtual scroller only mounts rows near the viewport already, so native
  // lazy loading there just adds a second wait before the request starts.
  lazy: { type: Boolean, default: false },
})

const thumb = computed(() => props.book.cover_url_thumb || props.book.cover_url)
const src = computed(() =>
  props.size === 'full' ? props.book.cover_url || thumb.value : thumb.value
)
// On the detail screen the thumbnail is almost always cached from the shelf,
// so it shows at once underneath while the large cover loads over it.
const underlay = computed(() =>
  props.size === 'full' && thumb.value !== src.value ? thumb.value : null
)

const failed = ref(false)
const loaded = ref(false)
// Cached images skip the fade, so scrolling back over a shelf does not make
// every cover flicker in again.
const instant = ref(false)
const img = ref(null)

watch(
  src,
  async () => {
    failed.value = false
    loaded.value = false
    instant.value = false
    await nextTick()
    if (img.value?.complete && img.value.naturalWidth > 0) {
      instant.value = true
      loaded.value = true
    }
  },
  { immediate: true }
)
</script>

<template>
  <div class="cover-frame">
    <!-- The title card doubles as the loading placeholder, so a slow cover
         shows which book it is instead of an empty block. -->
    <div
      v-if="!loaded || failed"
      class="absolute inset-0 flex items-center justify-center bg-gradient-to-br from-slate-600 to-slate-800 p-3"
      :class="{ 'cover-pending': src && !failed }"
    >
      <p class="text-white text-xs font-semibold text-center line-clamp-5 leading-snug">
        {{ book.title }}
      </p>
    </div>
    <img
      v-if="underlay && !loaded"
      :src="underlay"
      alt=""
      crossorigin="anonymous"
      decoding="async"
      class="absolute inset-0 w-full h-full object-cover"
    />
    <!-- Keyed by src: the scroller recycles nodes, and reusing the element
         would keep painting the previous book's cover until the new one
         arrives. crossorigin makes the response cacheable by the service
         worker without the huge quota cost of opaque responses. -->
    <img
      v-if="src && !failed"
      ref="img"
      :key="src"
      :src="src"
      :alt="`Cover of ${book.title}`"
      :loading="lazy ? 'lazy' : 'eager'"
      crossorigin="anonymous"
      decoding="async"
      class="cover-img relative w-full h-full object-cover"
      :class="{ 'is-loaded': loaded, 'is-instant': instant }"
      @load="loaded = true"
      @error="failed = true"
    />
  </div>
</template>
