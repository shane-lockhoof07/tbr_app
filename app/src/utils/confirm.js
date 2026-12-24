import { shallowRef } from 'vue'

/**
 * Asking "are you sure?" inside the app instead of with the browser's own
 * confirm(). ConfirmDialog, mounted once in App.vue, shows the question.
 */

// The question on screen, or null: { title, detail, action }.
export const question = shallowRef(null)

let settle = null

/**
 * Ask, and wait for the answer: true only if they pressed the `action` button.
 *
 * Unlike the browser's confirm() this does not stop the world, so read what
 * you need (a book's id, say) before asking, not after.
 */
export function askConfirm({ title, detail = '', action }) {
  // Only one question fits on screen; one that is pushed aside is a no.
  answer(false)
  return new Promise((resolve) => {
    settle = resolve
    question.value = { title, detail, action }
  })
}

export function answer(yes) {
  const resolve = settle
  settle = null
  question.value = null
  resolve?.(yes)
}
