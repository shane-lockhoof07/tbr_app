<script setup>
/** Above the shelves: a finished book whose download is still here. */
import { computed, ref } from 'vue'

import { useLibraryStore } from '../stores/library'
import { formatBytes } from '../utils/library'

const library = useLibraryStore()
const working = ref(false)
const error = ref(null)

// One at a time; the next appears once this one is answered.
const ask = computed(() => library.askKeep[0] ?? null)
const size = computed(() => formatBytes(ask.value.items.reduce((n, i) => n + i.size_bytes, 0)))

async function act(step) {
  working.value = true
  error.value = null
  try {
    await step()
  } catch (e) {
    error.value = e.message
  } finally {
    working.value = false
  }
}

const button = 'px-3 py-1.5 rounded-lg text-sm border disabled:opacity-50'
</script>

<template>
  <div
    v-if="ask"
    class="mt-3 rounded-lg border px-3 py-2 text-sm flex flex-wrap items-center gap-x-3 gap-y-2"
    style="background: var(--panel); border-color: var(--edge); color: var(--ink)"
  >
    <p class="min-w-0 flex-1 basis-52 break-words">
      You finished “{{ ask.title }}”. Keep the files here ({{ size }})?
      <span v-if="error" style="color: var(--danger-ink)">{{ error }}</span>
    </p>
    <div class="flex gap-2">
      <button
        type="button"
        :class="button"
        style="background: var(--panel-strong); border-color: var(--edge)"
        :disabled="working"
        @click="act(() => library.keep(ask.book_id))"
      >
        Keep
      </button>
      <button
        type="button"
        :class="button"
        style="border-color: var(--edge)"
        :disabled="working"
        @click="act(() => library.remove(ask.items, ask.title))"
      >
        Remove
      </button>
    </div>
  </div>
</template>
