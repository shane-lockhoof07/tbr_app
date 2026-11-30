<script setup>
/**
 * The three actions available on a book: mark read, mark listened, remove.
 *
 * Shared by the hover overlay on the shelves and the detail page, so the two
 * cannot drift apart. `variant` only changes the styling — "overlay" sits on
 * top of a cover, "inline" sits in the page.
 */
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()

defineProps({
  book: { type: Object, required: true },
  variant: { type: String, default: 'inline' },
  busy: { type: Boolean, default: false },
})

const emit = defineEmits(['toggle-read', 'toggle-listened', 'remove'])

// Clicks must not bubble: on the shelves these buttons sit inside the card,
// whose own click opens the detail page.
function act(event, name) {
  event.stopPropagation()
  event.preventDefault()
  emit(name)
}
</script>

<template>
  <!-- Nothing to offer on a library shared read-only with you. -->
  <div
    v-if="auth.canEdit"
    :class="
      variant === 'overlay'
        ? 'flex flex-col gap-1 p-2 pointer-events-auto'
        : 'flex flex-wrap gap-2'
    "
  >
    <button
      type="button"
      :disabled="busy"
      :class="
        variant === 'overlay'
          ? 'w-full text-[11px] font-semibold px-2 py-1.5 rounded transition-colors disabled:opacity-50'
          : 'px-4 py-2 rounded-lg font-medium text-sm border transition-colors disabled:opacity-50'
      "
      :style="{
        background: book.is_read ? 'var(--ok-bg)' : 'var(--panel-strong)',
        borderColor: 'var(--edge)',
        color: book.is_read ? 'var(--ok-ink)' : 'var(--ink)',
      }"
      :title="book.is_read ? 'Mark as unread' : 'Mark as read'"
      @click="act($event, 'toggle-read')"
    >
      {{ book.is_read ? '✓ Read' : '📖 Mark read' }}
    </button>

    <button
      type="button"
      :disabled="busy"
      :class="
        variant === 'overlay'
          ? 'w-full text-[11px] font-semibold px-2 py-1.5 rounded transition-colors disabled:opacity-50'
          : 'px-4 py-2 rounded-lg font-medium text-sm border transition-colors disabled:opacity-50'
      "
      :style="{
        background: book.is_listened ? 'var(--alt-bg)' : 'var(--panel-strong)',
        borderColor: 'var(--edge)',
        color: book.is_listened ? 'var(--alt-ink)' : 'var(--ink)',
      }"
      :title="book.is_listened ? 'Mark as not listened' : 'Mark as listened'"
      @click="act($event, 'toggle-listened')"
    >
      {{ book.is_listened ? '✓ Listened' : '🎧 Mark listened' }}
    </button>

    <button
      type="button"
      :disabled="busy"
      :class="
        variant === 'overlay'
          ? 'w-full text-[11px] font-semibold px-2 py-1.5 rounded transition-colors disabled:opacity-50'
          : 'px-4 py-2 rounded-lg font-medium text-sm border transition-colors disabled:opacity-50'
      "
      class="action-remove hover:brightness-95"
      title="Remove from library"
      @click="act($event, 'remove')"
    >
      🗑 Remove
    </button>
  </div>
</template>
