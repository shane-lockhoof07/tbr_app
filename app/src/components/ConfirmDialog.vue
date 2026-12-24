<script setup>
/**
 * The app's own "are you sure?", asked through askConfirm in utils/confirm.js.
 *
 * A native <dialog>, because showModal() puts it above the book dialog, keeps
 * focus inside it and gives focus back to the button that asked.
 */
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { answer, question } from '../utils/confirm'

const route = useRoute()
const dialogEl = ref(null)

watch(
  question,
  (asked) => {
    const dialog = dialogEl.value
    if (!asked) dialog?.close()
    else if (!dialog.open) dialog.showModal()
  },
  { flush: 'post' }
)

// The back button, or being signed out, leaves what the question was about.
watch(() => route.fullPath, () => answer(false))

// Escape closes a <dialog> by itself. The event arrives a moment late, so
// check that it is not about a question that has already been replaced.
function onClose() {
  if (!dialogEl.value?.open) answer(false)
}
</script>

<template>
  <!-- open:flex, not flex: a plain display would show the dialog while closed. -->
  <dialog
    ref="dialogEl"
    role="alertdialog"
    aria-labelledby="confirm-title"
    aria-describedby="confirm-detail"
    class="fixed inset-0 w-full h-full max-w-none max-h-none p-4 overflow-y-auto bg-black/60 backdrop:bg-transparent open:flex"
    @click.self="answer(false)"
    @close="onClose"
  >
    <div v-if="question" class="open-book m-auto w-full max-w-sm p-5 rounded-r-lg rounded-l-sm">
      <h2 id="confirm-title" class="text-lg font-bold leading-tight break-words">
        {{ question.title }}
      </h2>
      <p id="confirm-detail" class="mt-2 text-sm" style="color: var(--ink-soft)">
        {{ question.detail }}
      </p>
      <div class="mt-5 flex justify-end gap-2">
        <!-- Focused first, so a stray Enter does nothing. -->
        <button
          type="button"
          autofocus
          class="px-4 py-2 rounded-lg text-sm border"
          style="border-color: var(--edge)"
          @click="answer(false)"
        >
          Cancel
        </button>
        <button
          type="button"
          class="action-remove px-4 py-2 rounded-lg text-sm font-medium border hover:brightness-95"
          @click="answer(true)"
        >
          {{ question.action }}
        </button>
      </div>
    </div>
  </dialog>
</template>
