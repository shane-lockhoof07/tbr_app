// What the page says about photos on their way to becoming books.

const SENDING = {
  queued: 'Waiting to be sent. Keep this page open.',
  sending: 'Sending… keep this page open.',
  duplicate: 'You’ve added this photo before. Its books:',
}

/** Still to be read, as far as the server knows. */
export const isUnfinished = (photo) => photo.status === 'waiting' || photo.status === 'reading'

/**
 * Whether a photo has been read since the last look. `before` is null on the
 * first look, when there is nothing to compare with.
 *
 * One sent from another device can come and go between two looks, so a finished
 * photo counts even if it was never seen waiting.
 */
export function anyFinished(before, after) {
  if (!before) return false
  const still = new Set(after.filter(isUnfinished).map((p) => p.asset_id))
  if (before.some((p) => isUnfinished(p) && !still.has(p.asset_id))) return true
  const known = new Set(before.map((p) => p.asset_id))
  return after.some((p) => !isUnfinished(p) && !known.has(p.asset_id))
}

/** One line on how a photo is doing. */
export function photoSummary(photo) {
  if (SENDING[photo.status]) return SENDING[photo.status]
  if (photo.status === 'waiting') return 'Waiting to be read.'
  if (photo.status === 'reading') return 'Reading… this can take a minute.'
  if (photo.status === 'failed') return photo.error
  const n = photo.already_owned
  const owned = n ? `${n} ${n === 1 ? 'book was' : 'books were'} already in your library.` : ''
  if (photo.books.length) return `Added to your library. ${owned}`.trim()
  if (photo.books_found) return 'Its books have since been removed.'
  return owned || 'No books found in this photo.'
}
