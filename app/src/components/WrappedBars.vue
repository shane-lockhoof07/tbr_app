<script setup>
import { computed } from 'vue'

// A ranking: one labelled bar per row, longest for the biggest count.
const props = defineProps({
  // [{ label, count }]
  rows: { type: Array, required: true },
})

const max = computed(() => Math.max(1, ...props.rows.map((r) => r.count)))
</script>

<template>
  <ol class="space-y-2.5">
    <li v-for="row in rows" :key="row.label">
      <div class="flex items-baseline justify-between gap-3 text-sm">
        <span class="min-w-0 truncate" :title="row.label">{{ row.label }}</span>
        <span class="tabular-nums" style="color: var(--ink-soft)">{{ row.count }}</span>
      </div>
      <div
        v-if="row.count"
        class="wrapped-bar mt-1 h-2 rounded-r"
        :style="{ width: `${(row.count / max) * 100}%` }"
      ></div>
    </li>
  </ol>
</template>
