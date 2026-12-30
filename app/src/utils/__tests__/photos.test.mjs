import assert from 'node:assert/strict'
import { test } from 'node:test'

import { anyFinished, isUnfinished, photoSummary } from '../photos.js'

const photo = (over = {}) => ({
  asset_id: 'a', status: 'done', books: [], books_found: 0, already_owned: 0, error: null, ...over,
})

test('waiting and reading are unfinished, nothing else is', () => {
  const unfinished = ['waiting', 'reading', 'done', 'failed'].filter((status) => isUnfinished({ status }))
  assert.deepEqual(unfinished, ['waiting', 'reading'])
})

test('notices a photo that was read, failed or left the list', () => {
  const before = [photo({ status: 'reading' })]
  assert.equal(anyFinished(before, [photo()]), true)
  assert.equal(anyFinished(before, [photo({ status: 'failed' })]), true)
  assert.equal(anyFinished(before, []), true)
})

test('starting to read, or a new photo, is not finishing', () => {
  assert.equal(anyFinished([photo({ status: 'waiting' })], [photo({ status: 'reading' })]), false)
  assert.equal(anyFinished([], [photo({ status: 'waiting' })]), false)
  assert.equal(anyFinished([photo()], [photo()]), false)
  assert.equal(anyFinished([photo()], []), false)
})

test('notices a photo that came and was read between two looks', () => {
  assert.equal(anyFinished([], [photo()]), true)
  assert.equal(anyFinished([photo()], [photo(), photo({ asset_id: 'b', status: 'failed' })]), true)
})

test('what was read before the page opened is not news', () => {
  assert.equal(anyFinished(null, [photo()]), false)
})

test('a read photo says what came of it', () => {
  assert.equal(photoSummary(photo()), 'No books found in this photo.')
  assert.equal(photoSummary(photo({ books_found: 2 })), 'Its books have since been removed.')
  assert.equal(photoSummary(photo({ already_owned: 1 })), '1 book was already in your library.')
  assert.equal(
    photoSummary(photo({ books: [{}], books_found: 1, already_owned: 2 })),
    'Added to your library. 2 books were already in your library.'
  )
})

test('a failed photo says why', () => {
  assert.equal(photoSummary(photo({ status: 'failed', error: 'Limit used up.' })), 'Limit used up.')
})
