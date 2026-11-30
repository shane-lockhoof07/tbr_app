<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  // null means unrated, which is distinct from a rating of 0.
  modelValue: { type: Number, default: null },
  readonly: { type: Boolean, default: false },
})

const emit = defineEmits(['update:modelValue'])

// Five stars at half-step granularity gives the 0–10 scale in a control that
// still fits the dialog. Each star is two hit targets: left half, right half.
const STARS = 5

const hover = ref(null)

// What the stars should show right now — the hovered value while pointing,
// otherwise the committed one.
const shown = computed(() => hover.value ?? props.modelValue ?? 0)

function fillFor(star) {
  // `star` is 1-based. Each star covers 2 points of the 10-point scale.
  const filled = shown.value - (star - 1) * 2
  if (filled >= 2) return 'full'
  if (filled >= 1) return 'half'
  return 'empty'
}

function set(value) {
  if (props.readonly) return
  // Clicking the current rating clears it, which is the only way back to
  // unrated once a book has been scored.
  emit('update:modelValue', value === props.modelValue ? null : value)
}
</script>

<template>
  <div class="flex items-center gap-2">
    <div
      class="flex items-center"
      :class="readonly ? '' : 'cursor-pointer'"
      role="group"
      :aria-label="`Rating: ${modelValue ?? 'not rated'} out of 10`"
      @mouseleave="hover = null"
    >
      <span
        v-for="star in STARS"
        :key="star"
        class="relative text-xl leading-none select-none"
        :style="{ color: shown ? 'var(--star-on)' : 'var(--star-off)' }"
      >
        <!-- Two halves per star, so the whole 0–10 scale is reachable. -->
        <button
          v-if="!readonly"
          type="button"
          class="absolute inset-y-0 left-0 w-1/2 z-[1] focus:outline-none focus-visible:ring-1 focus-visible:ring-amber-300 rounded-l"
          :aria-label="`Rate ${star * 2 - 1} out of 10`"
          @mouseenter="hover = star * 2 - 1"
          @click.stop="set(star * 2 - 1)"
        />
        <button
          v-if="!readonly"
          type="button"
          class="absolute inset-y-0 right-0 w-1/2 z-[1] focus:outline-none focus-visible:ring-1 focus-visible:ring-amber-300 rounded-r"
          :aria-label="`Rate ${star * 2} out of 10`"
          @mouseenter="hover = star * 2"
          @click.stop="set(star * 2)"
        />

        <template v-if="fillFor(star) === 'full'">★</template>
        <template v-else-if="fillFor(star) === 'half'">
          <!-- A filled star clipped to its left half over an empty one. -->
          <span class="relative inline-block">
            <span style="color: var(--star-off)">★</span>
            <span
              class="absolute inset-0 overflow-hidden"
              style="width: 50%; color: var(--star-on)"
              >★</span
            >
          </span>
        </template>
        <template v-else>
          <span style="color: var(--star-off)">★</span>
        </template>
      </span>
    </div>

    <span class="text-sm tabular-nums" style="color: var(--ink-soft)">
      <template v-if="shown">{{ shown }}/10</template>
      <template v-else>Not rated</template>
    </span>

    <button
      v-if="!readonly && modelValue !== null"
      type="button"
      class="text-xs underline"
      style="color: var(--ink-soft)"
      @click.stop="set(modelValue)"
    >
      clear
    </button>
  </div>
</template>
