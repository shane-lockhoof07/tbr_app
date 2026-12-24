import assert from 'node:assert/strict'
import { test } from 'node:test'

import { booksPerYear, undatedCount, yearInBooks } from '../wrapped.js'

// Behind UTC, so a New Year's Eve evening is already next year in the API's dates.
process.env.TZ = 'America/New_York'

const book = (over = {}) => ({ title: 'A Book', authors: [], rating: null, page_count: null, genre: null, ...over })
const read = (date, over) => book({ is_read: true, date_read: `${date}T12:00:00Z`, ...over })
const listened = (date, over) => book({ is_listened: true, date_listened: `${date}T12:00:00Z`, ...over })

test('books are counted per year, with empty years in between', () => {
  const books = [read('2025-03-01'), read('2022-05-01'), listened('2025-07-01')]
  assert.deepEqual(booksPerYear(books), [
    { year: 2022, count: 1 },
    { year: 2023, count: 0 },
    { year: 2024, count: 0 },
    { year: 2025, count: 2 },
  ])
  assert.deepEqual(booksPerYear([]), [])
})

test("the year turns at the reader's midnight, not UTC's", () => {
  const late = book({ is_read: true, date_read: '2026-01-01T03:30:00Z' })
  assert.deepEqual(booksPerYear([late]), [{ year: 2025, count: 1 }])
  assert.equal(yearInBooks([late], 2025).months[11], 1)
})

test('a finished book with no date is in no year', () => {
  const books = [book({ is_read: true, date_read: null }), read('2025-01-05'), book()]
  assert.equal(undatedCount(books), 1)
  assert.deepEqual(booksPerYear(books), [{ year: 2025, count: 1 }])
})

test('read and listened in one year is one book, in the month it was first finished', () => {
  const both = read('2025-06-10', { is_listened: true, date_listened: '2025-02-10T12:00:00Z' })
  const year = yearInBooks([both, read('2025-06-01'), listened('2025-06-02')], 2025)
  assert.equal(year.total, 3)
  assert.deepEqual(year.formats, { read: 1, listened: 1, both: 1 })
  assert.equal(year.months[1], 1)
  assert.equal(year.months[5], 2)
})

test('read one year and listened to the next counts in each, by how it was finished then', () => {
  const twice = read('2024-06-10', { is_listened: true, date_listened: '2025-02-10T12:00:00Z' })
  assert.deepEqual(yearInBooks([twice], 2024).formats, { read: 1, listened: 0, both: 0 })
  assert.deepEqual(yearInBooks([twice], 2025).formats, { read: 0, listened: 1, both: 0 })
})

test('genres rank by count, whatever their capitals, with unsorted books last', () => {
  const books = [
    read('2025-01-10'),
    read('2025-01-11'),
    read('2025-01-12'),
    read('2025-02-10', { genre: 'Horror' }),
    read('2025-03-10', { genre: 'Fantasy' }),
    read('2025-04-10', { genre: 'fantasy' }),
    read('2024-04-10', { genre: 'Horror' }),
  ]
  assert.deepEqual(yearInBooks(books, 2025).genres, [
    { label: 'Fantasy', count: 2 },
    { label: 'Horror', count: 1 },
    { label: 'No genre yet', count: 3 },
  ])
})

test('authors are ranked once they have more than one book', () => {
  const books = [
    read('2025-01-10', { authors: ['Ann Example', 'Ben Sample'] }),
    read('2025-02-10', { authors: ['Ben Sample'] }),
    read('2025-03-10', { authors: ['Cy Specimen'] }),
  ]
  assert.deepEqual(yearInBooks(books, 2025).authors, [{ label: 'Ben Sample', count: 2 }])
})

test('pages and ratings only cover the books that have them', () => {
  const books = [
    read('2025-01-10', { title: 'Short', page_count: 100, rating: 6 }),
    read('2025-02-10', { title: 'Long', page_count: 900, rating: 9 }),
    read('2025-03-10', { title: 'Unknown' }),
  ]
  const year = yearInBooks(books, 2025)
  assert.equal(year.pages, 1000)
  assert.equal(year.pagedCount, 2)
  assert.equal(year.longest.title, 'Long')
  assert.equal(year.averageRating, 7.5)
  assert.equal(year.ratedCount, 2)
  assert.deepEqual(year.favourites.map((b) => b.title), ['Long', 'Short'])
})

test('a year with nothing in it is empty rather than an error', () => {
  const year = yearInBooks([read('2025-01-10')], 2024)
  assert.equal(year.total, 0)
  assert.equal(year.longest, null)
  assert.equal(year.averageRating, null)
  assert.deepEqual(year.genres, [])
})
