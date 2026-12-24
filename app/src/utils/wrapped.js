/**
 * Reading wrapped: a year of finished books, summed up. Worked out in the
 * browser from the library list, so a book finished late on New Year's Eve
 * counts in the year it was where the reader is, not in UTC.
 */

import { groupBooks } from './shelves.js'

/**
 * When a book was finished, one entry per format. A finished book with no date
 * (some imported ones) gives none, so it belongs to no year.
 */
function finishes(book) {
  return [
    ['read', book.is_read && book.date_read],
    ['listened', book.is_listened && book.date_listened],
  ]
    .filter(([, date]) => date)
    .map(([format, date]) => ({ format, date: new Date(date) }))
}

/** Finished books that have no date to count them by. */
export function undatedCount(books) {
  return books.filter((b) => (b.is_read || b.is_listened) && !finishes(b).length).length
}

/**
 * Books finished per year, oldest first. Years in between with none are
 * included as zero: leaving them out would hide the gap.
 */
export function booksPerYear(books) {
  const counts = new Map()
  for (const book of books) {
    // Read one year and listened to in another counts in both, once each.
    for (const year of new Set(finishes(book).map((f) => f.date.getFullYear()))) {
      counts.set(year, (counts.get(year) ?? 0) + 1)
    }
  }
  if (!counts.size) return []
  const first = Math.min(...counts.keys())
  const last = Math.max(...counts.keys())
  return Array.from({ length: last - first + 1 }, (_, i) => ({
    year: first + i,
    count: counts.get(first + i) ?? 0,
  }))
}

const byCount = (a, b) => b.count - a.count || a.label.localeCompare(b.label)

/** Everything the page shows about one year. */
export function yearInBooks(books, year) {
  const months = Array(12).fill(0)
  const formats = { read: 0, listened: 0, both: 0 }
  const finished = []
  const authors = new Map()

  for (const book of books) {
    const inYear = finishes(book).filter((f) => f.date.getFullYear() === year)
    if (!inYear.length) continue
    finished.push(book)
    // Finished both ways, it counts in the month it was first finished.
    months[Math.min(...inYear.map((f) => f.date.getMonth()))]++
    formats[inYear.length === 2 ? 'both' : inYear[0].format]++
    for (const author of new Set(book.authors ?? [])) {
      authors.set(author, (authors.get(author) ?? 0) + 1)
    }
  }

  const paged = finished.filter((b) => b.page_count > 0)
  const rated = finished
    .filter((b) => b.rating !== null && b.rating !== undefined)
    .sort((a, b) => b.rating - a.rating || a.title.localeCompare(b.title))

  return {
    total: finished.length,
    months,
    formats,
    pages: paged.reduce((sum, b) => sum + b.page_count, 0),
    // Not every book has a page count, so the page total says how many it covers.
    pagedCount: paged.length,
    longest: paged.reduce((a, b) => (a && a.page_count >= b.page_count ? a : b), null),
    averageRating: rated.length ? rated.reduce((sum, b) => sum + b.rating, 0) / rated.length : null,
    ratedCount: rated.length,
    favourites: rated.slice(0, 5),
    // The same genres, in the same order, as the shelves.
    genres: groupBooks(finished, 'genre').map((g) => ({ label: g.label, count: g.books.length })),
    // Only authors with more than one book: a list of ones is not a ranking.
    authors: [...authors]
      .map(([label, count]) => ({ label, count }))
      .filter((a) => a.count > 1)
      .sort(byCount)
      .slice(0, 5),
  }
}
