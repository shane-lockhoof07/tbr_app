import { ref } from 'vue'

// The book currently "off the shelf": open in the dialog. Its shelf slot hides
// its cover while the dialog shows it, so the book reads as having been lifted
// out and opened rather than copied. Shared state rather than a prop, because
// the dialog and the shelf views are siblings several components apart.
export const liftedBookId = ref(null)

// Every shelf cover carries data-cover-id, so the dialog can find where the
// clicked book sits on screen and open from (and close back to) that spot.
// Returns null when the book is not visible, so callers fall back to a plain
// centred animation instead of flying in from off screen.
export function coverRect(id) {
  if (!id || typeof document === 'undefined') return null
  const el = document.querySelector(`[data-cover-id="${CSS.escape(String(id))}"]`)
  if (!el) return null
  const r = el.getBoundingClientRect()
  if (!r.width || !r.height) return null
  const offscreen =
    r.bottom < 0 || r.top > window.innerHeight || r.right < 0 || r.left > window.innerWidth
  return offscreen ? null : r
}

// Covers seen once stay warm: preloading the rows just past the viewport means
// they are already decoded by the time the scroller mounts them.
const preloaded = new Set()

export function preloadCover(url) {
  if (!url || preloaded.has(url) || typeof Image === 'undefined') return
  preloaded.add(url)
  const img = new Image()
  // Must match the <img> elements' CORS mode, or the browser treats them as
  // different requests and the preload is wasted.
  img.crossOrigin = 'anonymous'
  img.decoding = 'async'
  img.src = url
}
