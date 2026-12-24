<script setup>
/**
 * What you can do with a book, given where it stands: start it, line it up
 * next, finish it, or remove it.
 *
 * Shared by the hover overlay on the shelves, the list and the dialog, so they
 * cannot drift apart. `variant` changes the styling, and "overlay" also keeps
 * to the actions that matter for a book in that place, since a cover has room
 * for only a few; the dialog offers them all.
 */
import { computed } from 'vue'

import { useAuthStore } from '../stores/auth'
import { useBooksStore } from '../stores/books'

const auth = useAuthStore()
const store = useBooksStore()

const props = defineProps({
  book: { type: Object, required: true },
  variant: { type: String, default: 'inline' },
  busy: { type: Boolean, default: false },
})

// (name, value): 'toggle-read', 'toggle-listened', 'remove',
// 'place' with 'reading' | 'next' | 'shelf', or 'move' with -1 | 1.
const emit = defineEmits(['action'])

const overlay = computed(() => props.variant === 'overlay')
const finished = computed(() => props.book.is_read || props.book.is_listened)
const reading = computed(() => !finished.value && Boolean(props.book.reading_since))
const queued = computed(
  () => !finished.value && !reading.value && props.book.queue_position !== null &&
    props.book.queue_position !== undefined
)
// Where it is in Up next. -1 when the queue is not all loaded (a search is
// on), in which case moving it would be guesswork, so it is not offered.
const spot = computed(() =>
  queued.value ? store.upNext.findIndex((b) => b.id === props.book.id) : -1
)

const showFormats = computed(() => !(overlay.value && queued.value))
const showRemove = computed(() => !(overlay.value && (queued.value || reading.value)))

const button = computed(() =>
  overlay.value
    ? 'w-full text-[11px] font-semibold px-2 py-1.5 rounded transition-colors disabled:opacity-40'
    : 'px-4 py-2 rounded-lg font-medium text-sm border transition-colors disabled:opacity-40'
)
const plain = {
  background: 'var(--panel-strong)',
  borderColor: 'var(--edge)',
  color: 'var(--ink)',
}

// Clicks must not bubble: on the shelves these buttons sit inside the book,
// whose own click opens the dialog.
function act(event, name, value) {
  event.stopPropagation()
  event.preventDefault()
  emit('action', name, value)
}
</script>

<template>
  <!-- Nothing to offer on a library shared read-only with you. -->
  <div
    v-if="auth.canEdit"
    :class="
      overlay ? 'flex flex-col gap-1 p-2 w-full max-w-36 pointer-events-auto' : 'flex flex-wrap gap-2'
    "
  >
    <button
      v-if="!finished && !reading"
      type="button"
      :disabled="busy"
      :class="button"
      class="brass-button"
      @click="act($event, 'place', 'reading')"
    >
      Start reading
    </button>

    <button
      v-if="!finished && !reading && !queued"
      type="button"
      :disabled="busy"
      :class="button"
      :style="plain"
      title="Add to Up next"
      @click="act($event, 'place', 'next')"
    >
      Up next
    </button>

    <div v-if="spot !== -1 && store.upNext.length > 1" class="flex gap-1">
      <button
        type="button"
        :disabled="busy || spot === 0"
        :class="button"
        :style="plain"
        title="Move earlier in Up next"
        aria-label="Move earlier in Up next"
        @click="act($event, 'move', -1)"
      >
        ←
      </button>
      <button
        type="button"
        :disabled="busy || spot === store.upNext.length - 1"
        :class="button"
        :style="plain"
        title="Move later in Up next"
        aria-label="Move later in Up next"
        @click="act($event, 'move', 1)"
      >
        →
      </button>
    </div>

    <template v-if="showFormats">
      <button
        type="button"
        :disabled="busy"
        :class="[button, { 'brass-button': reading }]"
        :style="
          reading
            ? undefined
            : {
                background: book.is_read ? 'var(--ok-bg)' : 'var(--panel-strong)',
                borderColor: 'var(--edge)',
                color: book.is_read ? 'var(--ok-ink)' : 'var(--ink)',
              }
        "
        :title="book.is_read ? 'Mark as unread' : 'Mark as read'"
        @click="act($event, 'toggle-read')"
      >
        {{ book.is_read ? '✓ Read' : reading ? 'Finished' : '📖 Mark read' }}
      </button>

      <button
        type="button"
        :disabled="busy"
        :class="button"
        :style="{
          background: book.is_listened ? 'var(--alt-bg)' : 'var(--panel-strong)',
          borderColor: 'var(--edge)',
          color: book.is_listened ? 'var(--alt-ink)' : 'var(--ink)',
        }"
        :title="book.is_listened ? 'Mark as not listened' : 'Mark as listened'"
        @click="act($event, 'toggle-listened')"
      >
        {{ book.is_listened ? '✓ Listened' : reading ? '🎧 Finished listening' : '🎧 Mark listened' }}
      </button>
    </template>

    <button
      v-if="reading || queued"
      type="button"
      :disabled="busy"
      :class="button"
      :style="plain"
      :title="reading ? 'Stop reading and put it back on its shelf' : 'Take it out of Up next'"
      @click="act($event, 'place', 'shelf')"
    >
      Put back
    </button>

    <button
      v-if="showRemove"
      type="button"
      :disabled="busy"
      :class="button"
      class="action-remove hover:brightness-95"
      title="Remove from library"
      @click="act($event, 'remove')"
    >
      🗑 Remove
    </button>
  </div>
</template>
