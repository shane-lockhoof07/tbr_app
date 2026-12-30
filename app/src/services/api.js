// HTTP client for the TBR API.
//
// Replaces the old localStorage db layer (src/db/). Sorting and filtering
// happen server-side; arranging books onto shelves does not (utils/shelves.js).

const BASE = import.meta.env.VITE_API_BASE || '/api'

class ApiError extends Error {
  constructor(message, status, body) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.body = body
  }
}

// Called on any 401 from a signed-in request, so the app can send the user
// to the login screen. Set by the auth store.
let onUnauthorized = null
export function setUnauthorizedHandler(fn) {
  onUnauthorized = fn
}

async function request(path, options = {}) {
  let response
  try {
    response = await fetch(`${BASE}${path}`, {
      ...options,
      // The session cookie rides along automatically (same origin). The
      // custom header is the API's CSRF check: a cross-site form cannot set it.
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'X-Requested-With': 'tbr',
        ...(options.headers || {}),
      },
    })
  } catch (cause) {
    // fetch only rejects on network-level failures, which is the case worth
    // distinguishing in the UI: the server is unreachable, not unhappy.
    throw new ApiError('Cannot reach the server', 0, null)
  }

  if (response.status === 204) return null

  const isJson = response.headers.get('content-type')?.includes('application/json')
  const body = isJson ? await response.json() : await response.text()

  if (response.status === 401 && !options.quiet401 && onUnauthorized) {
    onUnauthorized()
  }

  if (!response.ok) {
    const detail = isJson ? body?.detail : body
    const message =
      typeof detail === 'string'
        ? detail
        : detail?.message || `Request failed (${response.status})`
    throw new ApiError(message, response.status, body)
  }

  return body
}

function toQuery(params) {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    // Omit null/undefined/'' so the server's own defaults apply, but keep
    // `false` — it is meaningful for needs_review.
    if (value === null || value === undefined || value === '') continue
    search.set(key, String(value))
  }
  const qs = search.toString()
  return qs ? `?${qs}` : ''
}

export const api = {
  /**
   * List books.
   * @returns {Promise<{books, total, counts}>}
   */
  listBooks({ filter, sort, needsReview, q, owner } = {}) {
    return request(
      `/books${toQuery({
        filter,
        sort,
        needs_review: needsReview,
        q,
        owner,
      })}`
    )
  },

  getBook(id) {
    return request(`/books/${id}`)
  },

  createBook(book) {
    return request('/books', { method: 'POST', body: JSON.stringify(book) })
  },

  updateBook(id, updates) {
    return request(`/books/${id}`, { method: 'PATCH', body: JSON.stringify(updates) })
  },

  /** Move an unfinished book: 'reading', 'next' (end of Up next) or 'shelf'. */
  placeBook(id, place) {
    return request(`/books/${id}/place`, { method: 'PUT', body: JSON.stringify({ place }) })
  },

  /** Put Up next in this order. */
  reorderQueue(ids) {
    return request('/books/queue', { method: 'PUT', body: JSON.stringify({ ids }) })
  },

  /** `reason: 'not_in_image'` also records that the model invented it. */
  deleteBook(id, { reason } = {}) {
    return request(`/books/${id}${toQuery({ reason })}`, { method: 'DELETE' })
  },

  resolveSuggestion(id, action) {
    return request(`/books/${id}/suggestion${toQuery({ action })}`, { method: 'POST' })
  },

  addMissedBook(assetId, title, author) {
    return request(`/immich/assets/${assetId}/missed`, {
      method: 'POST',
      body: JSON.stringify({ title, author }),
    })
  },

  adminJobs() {
    return request('/admin/jobs')
  },
  setJobSchedule(window, timezone) {
    return request('/admin/jobs/schedule', {
      method: 'PUT',
      body: JSON.stringify({ window, timezone }),
    })
  },
  runJobsNow() {
    return request('/admin/jobs/run-now', { method: 'POST' })
  },

  markReviewed(id) {
    return request(`/books/${id}/review`, { method: 'POST' })
  },

  /** What the model made of the screenshot a book came from. */
  assetExtraction(assetId) {
    return request(`/immich/assets/${assetId}/extraction`)
  },

  /** URL of the source screenshot. Proxied, so the Immich key stays server-side. */
  assetThumbnailUrl(assetId, size = 'preview') {
    return `${BASE}/immich/assets/${assetId}/thumbnail?size=${size}`
  },

  /**
   * Send a photo, to have the books in it added. Answers once it is saved; the
   * server reads it in its own time, and listPhotos() says how that is going.
   * @returns {Promise<{status: 'waiting'|'duplicate', books}>}
   */
  uploadPhoto(file) {
    return request('/uploads', {
      method: 'POST',
      body: file,
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
    })
  },

  /** Your photos still to be read, from any device, and those just read. */
  listPhotos() {
    return request('/uploads')
  },

  /** Search the metadata provider for books to add. */
  searchBooks(q, { limit = 20 } = {}) {
    return request(`/search${toQuery({ q, limit })}`)
  },

  health() {
    return request('/health')
  },

  /** Public: is this the demo, and if so which accounts can sign in. */
  demoInfo() {
    return request('/demo', { quiet401: true })
  },

  // --- Account ---
  login(username, password) {
    return request('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
      quiet401: true,
    })
  },
  logout() {
    return request('/auth/logout', { method: 'POST', quiet401: true })
  },
  logoutEverywhere() {
    return request('/auth/logout-everywhere', { method: 'POST' })
  },
  /** The signed-in user, or a 401 if nobody is. */
  me() {
    return request('/auth/me', { quiet401: true })
  },
  changePassword(currentPassword, newPassword) {
    return request('/auth/password', {
      method: 'POST',
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    })
  },

  // --- Sharing ---
  listShares() {
    return request('/shares')
  },
  shareWith(username) {
    return request('/shares', { method: 'POST', body: JSON.stringify({ username }) })
  },
  unshare(viewerId) {
    return request(`/shares/${viewerId}`, { method: 'DELETE' })
  },
  leaveShare(ownerId) {
    return request(`/shares/received/${ownerId}`, { method: 'DELETE' })
  },

  // --- Admin ---
  listUsers() {
    return request('/admin/users')
  },
  createUser(user) {
    return request('/admin/users', { method: 'POST', body: JSON.stringify(user) })
  },
  updateUser(id, changes) {
    return request(`/admin/users/${id}`, { method: 'PATCH', body: JSON.stringify(changes) })
  },
  resetPassword(id, newPassword) {
    return request(`/admin/users/${id}/password`, {
      method: 'POST',
      body: JSON.stringify({ new_password: newPassword }),
    })
  },
  auditLog({ before, limit = 50 } = {}) {
    return request(`/admin/audit${toQuery({ before, limit })}`)
  },

  updateStatus() {
    return request('/admin/update')
  },
  startUpdate(to) {
    return request('/admin/update', { method: 'POST', body: JSON.stringify({ to }) })
  },

  // --- Admin: AI ---
  aiProviders() {
    return request('/admin/ai/providers')
  },
  createAiProvider(p) {
    return request('/admin/ai/providers', { method: 'POST', body: JSON.stringify(p) })
  },
  updateAiProvider(id, changes) {
    return request(`/admin/ai/providers/${id}`, { method: 'PATCH', body: JSON.stringify(changes) })
  },
  deleteAiProvider(id) {
    return request(`/admin/ai/providers/${id}`, { method: 'DELETE' })
  },
  testAiProvider(id, model) {
    return request(`/admin/ai/providers/${id}/test`, { method: 'POST', body: JSON.stringify({ model }) })
  },
  aiRoutes() {
    return request('/admin/ai/routes')
  },
  updateAiRoute(route, config) {
    return request(`/admin/ai/routes/${route}`, { method: 'PUT', body: JSON.stringify(config) })
  },
  aiUsage() {
    return request('/admin/ai/usage')
  },
  setDefaultLimit(usd) {
    return request('/admin/ai/limits/default', { method: 'PUT', body: JSON.stringify({ usd }) })
  },
  setUserLimit(userId, usd) {
    return request(`/admin/ai/limits/${userId}`, { method: 'PUT', body: JSON.stringify({ usd }) })
  },

  // --- My settings ---
  myImmich() {
    return request('/me/immich')
  },
  saveMyImmich(settings) {
    return request('/me/immich', { method: 'PUT', body: JSON.stringify(settings) })
  },
  deleteMyImmich() {
    return request('/me/immich', { method: 'DELETE' })
  },
  testMyImmich() {
    return request('/me/immich/test', { method: 'POST' })
  },
  /** Your keys for the apps books are read in. Write-only, like Immich's. */
  myReaders() {
    return request('/me/readers')
  },
  saveReader(app, apiKey) {
    return request(`/me/readers/${app}`, { method: 'PUT', body: JSON.stringify({ api_key: apiKey }) })
  },
  deleteReader(app) {
    return request(`/me/readers/${app}`, { method: 'DELETE' })
  },

  /** The private link for an old e-reader. Its secret is only in the answer to making it. */
  ereaderLink() {
    return request('/me/ereader-link')
  },
  makeEreaderLink() {
    return request('/me/ereader-link', { method: 'POST' })
  },
  deleteEreaderLink() {
    return request('/me/ereader-link', { method: 'DELETE' })
  },

  // --- Digital library ---
  /** Which books have, or could have, a download; and which to ask about. */
  library() {
    return request('/library')
  },
  downloads() {
    return request('/library/items')
  },
  bookLibrary(bookId) {
    return request(`/library/books/${bookId}`)
  },
  getDownload(bookId, kind, sourceId) {
    return request(`/library/books/${bookId}/items`, {
      method: 'POST',
      body: JSON.stringify({ kind, source_id: sourceId }),
    })
  },
  /** Announce files you own; the same ones again continue where they stopped. */
  startUpload(bookId, kind, files) {
    return request(`/library/books/${bookId}/upload`, {
      method: 'POST',
      body: JSON.stringify({ kind, files: files.map((f) => ({ name: f.name, size: f.size })) }),
    })
  },
  sendPiece(itemId, number, offset, piece) {
    return request(`/library/uploads/${itemId}/${number}${toQuery({ offset })}`, {
      method: 'PUT',
      body: piece,
      headers: { 'Content-Type': 'application/octet-stream' },
    })
  },
  answerMatch(bookId, kind, sourceId, same) {
    return request(`/library/books/${bookId}/match`, {
      method: 'POST',
      body: JSON.stringify({ kind, source_id: sourceId, same }),
    })
  },
  keepDownload(bookId) {
    return request(`/library/books/${bookId}/keep`, { method: 'POST' })
  },
  /** Answers 409 when somebody else is partway through it. */
  removeDownload(itemId, { anyway } = {}) {
    return request(`/library/items/${itemId}${toQuery({ anyway })}`, { method: 'DELETE' })
  },
  sampleEbook(bookId, sourceId) {
    return request(`/library/books/${bookId}/sample/ebook/${sourceId}`)
  },
  sampleAudioUrl(bookId, sourceId) {
    return `${BASE}/library/books/${bookId}/sample/audiobook/${sourceId}`
  },
  downloadUrl(bookId, itemId) {
    return `${BASE}/library/books/${bookId}/items/${itemId}/file`
  },

  myAiUsage() {
    return request('/me/ai-usage')
  },
}

export { ApiError }
export default api
