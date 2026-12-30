import assert from 'node:assert/strict'
import { test } from 'node:test'

import { sendFiles } from '../upload.js'

const file = (text) => ({ size: text.length, slice: (a, b) => text.slice(a, b) })
const failure = (status, received) => Object.assign(new Error('x'), { status, body: { detail: { received } } })

/** A server that keeps what it is sent. `mishap(call)` may throw. */
function server(texts, { chunk = 4, have = texts.map(() => ''), mishap = () => {} } = {}) {
  const got = [...have]
  let calls = 0
  const sizes = () => got.map((g) => g.length)
  return {
    got,
    state: { item_id: 7, chunk, received: sizes() },
    calls: () => calls,
    async put(id, n, offset, piece) {
      assert.equal(id, 7)
      mishap(++calls, 'before')
      if (offset !== got[n].length) throw failure(409, sizes())
      got[n] += piece
      mishap(calls, 'after')
      return { received: sizes(), done: got.every((g, i) => g.length === texts[i].length) }
    },
  }
}
const quick = { wait: async () => {} }

test('sends every file in pieces', async () => {
  const texts = ['abcdefghij', 'xyz']
  const s = server(texts)
  assert.equal(await sendFiles(texts.map(file), s.state, s.put, quick), true)
  assert.deepEqual(s.got, texts)
  assert.equal(s.calls(), 4)
})

test('continues from what is there', async () => {
  const s = server(['abcdefghij'], { have: ['abcdef'] })
  await sendFiles([file('abcdefghij')], s.state, s.put, quick)
  assert.deepEqual(s.got, ['abcdefghij'])
  assert.equal(s.calls(), 1)
})

test('sends a lost piece again, whether or not it had arrived', async () => {
  for (const when of ['before', 'after']) {
    const s = server(['abcdefghij'], {
      mishap: (call, at) => {
        if (call === 2 && at === when) throw failure(0)
      },
    })
    assert.equal(await sendFiles([file('abcdefghij')], s.state, s.put, quick), true)
    assert.deepEqual(s.got, ['abcdefghij'], when)
  }
})

test('gives up on a server that stays away, and at once on a refusal', async () => {
  for (const [status, calls] of [[0, 12], [507, 1], [404, 1], [401, 1]]) {
    const s = server(['abc'], {
      mishap: () => {
        throw failure(status)
      },
    })
    await assert.rejects(sendFiles([file('abc')], s.state, s.put, quick), { status })
    assert.equal(s.calls(), calls)
  }
})

test('a 409 that brings no news is not asked for ever', async () => {
  const put = async () => {
    throw failure(409, [0])
  }
  await assert.rejects(sendFiles([file('abc')], { item_id: 7, chunk: 4, received: [0] }, put, quick), { status: 409 })
})

test('stops when told to', async () => {
  const s = server(['abcdefghij'])
  assert.equal(await sendFiles([file('abcdefghij')], s.state, s.put, { ...quick, stopped: () => s.calls() === 1 }), false)
  assert.equal(s.calls(), 1)
})
