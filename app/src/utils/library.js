/** Wording and sorting for the digital library, kept apart so it can be tested. */

export function formatBytes(bytes) {
  if (!bytes) return ''
  const units = ['KB', 'MB', 'GB', 'TB']
  let value = bytes / 1000
  let i = 0
  while (value >= 999.5 && i < units.length - 1) {
    value /= 1000
    i++
  }
  return `${value < 10 && i > 0 ? value.toFixed(1) : Math.round(value)} ${units[i]}`
}

export function formatLength(seconds) {
  const minutes = Math.round((seconds || 0) / 60)
  const h = Math.floor(minutes / 60)
  const m = minutes % 60
  return h ? `${h} h${m ? ` ${m} min` : ''}` : `${m} min`
}

/** What a recording will take up, before the Archive has been asked. */
export function audioSize(seconds, kbps) {
  return (seconds * kbps * 1000) / 8
}

/**
 * Sort what was found into the one to offer, the alternatives, and the ones
 * to ask about ("is this the same book?"). The server sends the best first.
 */
export function arrange(found) {
  const same = found.filter((f) => f.same)
  return { best: same[0] ?? null, others: same.slice(1), unsure: found.filter((f) => !f.same) }
}

/**
 * The marker on a book, or null. "Free" is only of interest on books still to
 * be read; a download is worth knowing about on any.
 */
export function badge(entry, book) {
  if (!entry) return null
  const kinds = (state) =>
    [entry.ebook === state && 'e-book', entry.audiobook === state && 'audiobook'].filter(Boolean).join(' and ')
  const have = kinds('have')
  if (have) return { tone: 'have', short: '✓', text: 'In library', title: `In your library: ${have}` }
  const coming = kinds('coming')
  if (coming) return { tone: 'coming', short: '…', text: 'Downloading', title: `Downloading: ${coming}` }
  const free = kinds('free')
  if (free && !book?.is_read && !book?.is_listened) {
    return { tone: 'free', short: 'Free', text: 'Free', title: `Free ${free}` }
  }
  return null
}

export const isBusy = (item) => ['uploading', 'queued', 'downloading'].includes(item.status)

export function percent(item) {
  if (!['uploading', 'downloading'].includes(item.status) || !item.size_bytes || !item.done_bytes) return null
  return Math.min(99, Math.floor((item.done_bytes / item.size_bytes) * 100))
}
