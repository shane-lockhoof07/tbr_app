/**
 * Display-title cleanup.
 *
 * Stored titles keep whatever the source gave us. These helpers only affect
 * rendering, so a bad strip is never destructive and the rules can be retuned
 * without touching the database. The edit dialog always shows the stored title.
 */

// "Discworld Book 2: ", "The Expanse, Book 3 - ", "Mistborn #1: ", "Vol. 2: "
const SERIES_PREFIX =
  /^\s*(.{2,60}?)[,:]?\s*(?:book|bk\.?|volume|vol\.?|part|pt\.?|no\.?|#)\s*\d+(?:\.\d+)?\s*[:\-–—]\s*/i

// A bare "Book Two: ..." with no series name in front.
const NUMBER_WORD_PREFIX =
  /^\s*(?:book|volume|part)\s+(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*[:\-–—]\s*/i

/**
 * Strip a leading series designation, e.g. "Discworld Book 2: Foo" -> "Foo".
 *
 * When `seriesName` is known, only strip a prefix that actually names that
 * series — otherwise a legitimate title like "Salt: A History" could lose its
 * first half.
 */
export function stripSeriesPrefix(title, seriesName = null) {
  if (!title) return title

  const match = title.match(SERIES_PREFIX)
  if (match) {
    const [, leading] = match
    const rest = title.slice(match[0].length).trim()
    // Only strip when there is something left; "Book 1:" alone is the title.
    if (rest) {
      if (!seriesName) return rest
      const norm = (v) => v.toLowerCase().replace(/[^a-z0-9]+/g, '')
      const a = norm(leading)
      const b = norm(seriesName)
      // The leading text should be the series name (either may be a prefix of
      // the other: "The Expanse" vs "Expanse").
      if (a && b && (a === b || a.includes(b) || b.includes(a))) return rest
      // Leading text is empty — "Book 2: Foo" with a known series — also strip.
      if (!a) return rest
    }
  }

  const worded = title.match(NUMBER_WORD_PREFIX)
  if (worded) {
    const rest = title.slice(worded[0].length).trim()
    if (rest) return rest
  }

  return title
}

/**
 * Drop a trailing subtitle after a colon: "Foo: A Novel" -> "Foo".
 *
 * Deliberately conservative. A colon often carries the real title ("Salt: A
 * World History"), so this only fires when the part before the colon is
 * substantial enough to stand alone and the subtitle looks like an appendage.
 */
export function stripSubtitle(title) {
  if (!title) return title

  const idx = title.indexOf(':')
  if (idx === -1) return title

  const head = title.slice(0, idx).trim()
  const tail = title.slice(idx + 1).trim()
  if (!head || !tail) return title

  // Too short a head is more likely part of the real title than a heading.
  if (head.length < 4) return title
  // A head of one short word ("Salt: A World History") keeps its subtitle.
  if (!head.includes(' ') && head.length < 8) return title
  // A head that is itself a series designation ("Atlas Book 2: Something")
  // means the prefix stripper declined to act — usually because the series did
  // not match. Cutting here would drop the real title and keep the volume
  // number, which is worse than leaving it alone.
  if (/(?:book|bk\.?|volume|vol\.?|part|pt\.?|no\.?|#)\s*\d+(?:\.\d+)?$/i.test(head)) {
    return title
  }

  return head
}

/**
 * The title as shown on shelves and in the reading list.
 */
export function displayTitle(book) {
  if (!book?.title) return ''
  return stripSubtitle(stripSeriesPrefix(book.title, book.series_name)) || book.title
}
