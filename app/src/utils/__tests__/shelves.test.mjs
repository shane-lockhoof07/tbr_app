import assert from 'node:assert/strict'
import { test } from 'node:test'

import { groupBooks, packRows, shelfGeometry, STILE } from '../shelves.js'

let n = 0
const book = (over = {}) => ({ id: `b${n++}`, ...over })
const many = (count, over) => Array.from({ length: count }, () => book(over))
const layout = (rows) => rows.map((r) => r.bays.map((b) => `${b.label}:${b.books.length}`))

test('genres run biggest first, with unsorted books last', () => {
  const books = [...many(3, { genre: null }), ...many(1, { genre: 'Horror' }), ...many(2, { genre: 'Fantasy' })]
  assert.deepEqual(
    groupBooks(books, 'genre').map((g) => g.label),
    ['Fantasy', 'Horror', 'No genre yet']
  )
})

test('a genre spelled with different capitals is one bay', () => {
  const groups = groupBooks([book({ genre: 'Science Fiction' }), book({ genre: 'science fiction ' })], 'genre')
  assert.equal(groups.length, 1)
  assert.equal(groups[0].label, 'Science Fiction')
})

test('books keep the sorted order they arrived in', () => {
  const books = many(4, { genre: 'Fantasy' })
  assert.deepEqual(groupBooks(books, 'genre')[0].books, books)
})

test('a series is in reading order, unnumbered books after', () => {
  const s = (p) => book({ series_name: 'S', series_position: p })
  const [none, two, one] = [s(null), s(2), s(1)]
  assert.deepEqual(groupBooks([none, two, one], 'series')[0].books, [one, two, none])
})

test('small groups share a shelf', () => {
  const groups = [
    { label: 'A', books: many(4) },
    { label: 'B', books: many(3) },
    { label: 'C', books: many(2) },
    { label: 'D', books: many(1) },
  ]
  assert.deepEqual(layout(packRows(groups, 6)), [['A:4', 'C:2'], ['B:3', 'D:1']])
})

test('a big group spans shelves, labelled on each and counted once', () => {
  const rows = packRows([{ label: 'A', books: many(14) }, { label: 'B', books: many(3) }], 6)
  assert.deepEqual(layout(rows), [['A:6'], ['A:6'], ['A:2', 'B:3']])
  assert.deepEqual(rows.map((r) => r.bays[0].count), [14, null, null])
})

test('no book is lost or repeated, and no shelf overfills', () => {
  const books = Array.from({ length: 97 }, (_, i) => book({ genre: i % 7 ? `G${(i * i) % 11}` : null }))
  for (const grouping of ['genre', 'series', 'none']) {
    for (const columns of [2, 3, 6, 9]) {
      const rows = packRows(groupBooks(books, grouping), columns)
      const placed = rows.flatMap((r) => r.bays.flatMap((b) => b.books.map((x) => x.id)))
      assert.equal(placed.length, books.length)
      assert.equal(new Set(placed).size, books.length)
      assert.equal(new Set(rows.map((r) => r.id)).size, rows.length)
      for (const r of rows) {
        const used = r.bays.reduce((sum, b) => sum + b.books.length, 0)
        assert.equal(used + r.spare, columns)
      }
    }
  }
})

test('an empty library has no shelves', () => {
  assert.deepEqual(packRows(groupBooks([], 'genre'), 6), [])
})

test('covers always fit, even with a bay per book', () => {
  for (let width = 260; width < 2600; width += 7) {
    const { columns, coverWidth } = shelfGeometry(width)
    assert.ok(columns * coverWidth + (columns - 1) * STILE <= width, `at ${width}`)
  }
})
