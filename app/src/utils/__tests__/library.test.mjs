import assert from 'node:assert/strict'
import { test } from 'node:test'

import { arrange, audioSize, badge, formatBytes, formatLength, percent } from '../library.js'

test('sizes read like a file manager', () => {
  assert.equal(formatBytes(0), '')
  assert.equal(formatBytes(611_000), '611 KB')
  assert.equal(formatBytes(1_300_000), '1.3 MB')
  assert.equal(formatBytes(999_900), '1.0 MB')
  assert.equal(formatBytes(643_000_000), '643 MB')
  assert.equal(formatBytes(2_100_000_000_000), '2.1 TB')
})

test('lengths and the size of a recording', () => {
  assert.equal(formatLength(40200), '11 h 10 min')
  assert.equal(formatLength(7200), '2 h')
  assert.equal(formatLength(2000), '33 min')
  assert.equal(formatBytes(audioSize(40200, 128)), '643 MB')
})

test('the best match is offered, uncertain ones are asked about', () => {
  const a = { id: 'a', same: false }
  const b = { id: 'b', same: true }
  const c = { id: 'c', same: true }
  assert.deepEqual(arrange([b, c, a]), { best: b, others: [c], unsure: [a] })
  assert.deepEqual(arrange([]), { best: null, others: [], unsure: [] })
})

test('badges', () => {
  assert.equal(badge(undefined, {}), null)
  assert.equal(badge({ ebook: 'free', audiobook: 'free' }, {}).title, 'Free e-book and audiobook')
  assert.equal(badge({ ebook: 'free', audiobook: null }, { is_read: true }), null)
  assert.equal(badge({ ebook: 'have', audiobook: 'free' }, { is_read: true }).title, 'In your library: e-book')
  assert.equal(badge({ ebook: 'maybe', audiobook: null }, {}), null)
})

test('a download only claims to be done when it is', () => {
  assert.equal(percent({ status: 'downloading', size_bytes: 100, done_bytes: 100 }), 99)
  assert.equal(percent({ status: 'downloading', size_bytes: 0, done_bytes: 0 }), null)
  assert.equal(percent({ status: 'ready', size_bytes: 100, done_bytes: 100 }), null)
})
