import { test } from 'node:test'
import assert from 'node:assert/strict'

import { answer, askConfirm, question } from '../confirm.js'

const remove = { title: 'Remove “Dune”?', detail: 'This cannot be undone.', action: 'Remove' }

test('the question is shown until it is answered', async () => {
  const asked = askConfirm(remove)
  assert.deepEqual(question.value, remove)
  answer(true)
  assert.equal(question.value, null)
  assert.equal(await asked, true)
})

test('cancelling is a no', async () => {
  const asked = askConfirm(remove)
  answer(false)
  assert.equal(await asked, false)
})

test('a second question answers the first with no, and keeps its own answer', async () => {
  const first = askConfirm(remove)
  const second = askConfirm({ title: 'Remove “Emma”?', action: 'Remove' })
  assert.equal(await first, false)
  assert.equal(question.value.title, 'Remove “Emma”?')
  answer(true)
  assert.equal(await second, true)
})

test('an answer with nothing asked does not carry over to the next question', async () => {
  answer(true)
  const asked = askConfirm(remove)
  assert.notEqual(question.value, null)
  answer(false)
  assert.equal(await asked, false)
})
