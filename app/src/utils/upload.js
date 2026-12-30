/** Sending large files in pieces, kept apart so it can be tested. */

/** Lost connections in a row before giving up: about four minutes. */
const PATIENCE = 12

const pause = (ms) => new Promise((done) => setTimeout(done, ms))

/**
 * Send what the server doesn't have yet.
 *
 * @param {{size: number, slice: Function}[]} files
 * @param {{item_id: number, chunk: number, received: number[]}} state from the server
 * @param {(itemId, number, offset, piece) => Promise} put sends one piece
 * A phone drops its connection now and then, so a piece that failed on the way
 * is sent again; the server says so (409) when it did arrive.
 */
export async function sendFiles(files, state, put, { wait = pause, stopped = () => false } = {}) {
  let { received } = state
  for (let n = 0; n < files.length; n++) {
    let failures = 0
    while (received[n] < files[n].size) {
      if (stopped()) return false
      const from = received[n]
      try {
        const answer = await put(state.item_id, n, from, files[n].slice(from, from + state.chunk))
        if (answer.done) return true
        received = answer.received
        failures = 0
      } catch (e) {
        const theirs = e.status === 409 && e.body?.detail?.received
        if (theirs && theirs[n] !== from) {
          received = theirs
          continue
        }
        // No answer, or a proxy speaking for a server that is restarting.
        const passing = e.status === 0 || e.status === 502 || e.status === 503 || e.status === 504
        if (!passing || ++failures >= PATIENCE) throw e
        await wait(Math.min(1000 * 2 ** (failures - 1), 30000))
      }
    }
  }
  return true
}
