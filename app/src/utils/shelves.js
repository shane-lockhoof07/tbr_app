/**
 * Arranging books into a bookcase: which books share a labelled bay, and which
 * bays share a shelf. Pure functions, so the layout can be tested without a
 * browser.
 */

export const GROUPINGS = [
  { value: 'genre', label: 'By genre' },
  { value: 'series', label: 'By series' },
  { value: 'none', label: 'No grouping' },
]

// Timber between two bays, and the air either side of a cover within its bay.
export const STILE = 14
const COVER_PAD = 8
const COVER_MAX = 190

/** Column count and cover size for a bookcase this many pixels wide. */
export function shelfGeometry(width) {
  const columns = Math.max(2, Math.min(9, Math.floor(width / 196)))
  // Sized for the tightest case, a shelf where every book has a bay (and so a
  // stile) to itself, so covers are the same size on every shelf.
  const room = width - (columns - 1) * STILE - columns * COVER_PAD * 2
  const coverWidth = Math.max(60, Math.min(COVER_MAX, Math.floor(room / columns)))
  return { columns, coverWidth, coverHeight: Math.round(coverWidth * 1.5) }
}

function collect(books, labelOf) {
  const groups = new Map()
  const rest = []
  for (const book of books) {
    const label = labelOf(book)?.trim()
    if (!label) {
      rest.push(book)
      continue
    }
    // Sources disagree on capitals ("Science fiction"); one bay either way.
    const key = label.toLowerCase()
    if (!groups.has(key)) groups.set(key, { label, books: [] })
    groups.get(key).books.push(book)
  }
  return { groups: [...groups.values()], rest }
}

/**
 * Split books into labelled groups, keeping the order they arrive in (the
 * server's sort) within each one.
 */
export function groupBooks(books, grouping) {
  if (!books.length) return []

  if (grouping === 'genre') {
    const { groups, rest } = collect(books, (b) => b.genre)
    groups.sort((a, b) => b.books.length - a.books.length || a.label.localeCompare(b.label))
    if (rest.length) groups.push({ label: 'No genre yet', books: rest })
    return groups
  }

  if (grouping === 'series') {
    const { groups, rest } = collect(books, (b) => b.series_name)
    for (const g of groups) {
      // Reading order; unnumbered entries follow the numbered ones.
      g.books.sort((a, b) => (a.series_position ?? Infinity) - (b.series_position ?? Infinity) || 0)
    }
    if (rest.length) groups.push({ label: 'Standalones', books: rest })
    return groups
  }

  return [{ label: null, books }]
}

/**
 * Lay groups out on shelves `columns` books wide.
 *
 * A group that needs more than one shelf starts on its own and is labelled on
 * each. Smaller ones move into the first shelf with room, so a run of one- and
 * two-book genres does not leave a column of nearly empty shelves.
 *
 * Returns rows of { id, bays: [{ label, count, books }], spare }, where `spare`
 * is how many books' worth of space is left over.
 */
export function packRows(groups, columns) {
  const rows = []
  for (const { label, books } of groups) {
    const only = { label, count: books.length }
    if (books.length <= columns) {
      const open = rows.find((r) => r.spare >= books.length)
      if (open) {
        open.bays.push({ ...only, books })
        open.spare -= books.length
        continue
      }
    }
    for (let i = 0; i < books.length; i += columns) {
      const slice = books.slice(i, i + columns)
      rows.push({
        id: slice[0].id,
        bays: [{ label, count: i === 0 ? books.length : null, books: slice }],
        spare: columns - slice.length,
      })
    }
  }
  return rows
}
