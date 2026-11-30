// Plain node test — `node src/utils/__tests__/title.test.mjs`. The rules here
// are display-only, so a regression is cosmetic rather than destructive, but
// they are fiddly enough to be worth pinning down.
import { displayTitle } from '../title.js'
const cases = [
  // [title, series, expected]
  ['Discworld Book 2: Bitter Machine of Ash', 'Discworld', 'Bitter Machine of Ash'],
  ['The Expanse Book 7: Hollow Empire and Bone', 'The Expanse', 'Hollow Empire and Bone'],
  ['Mistborn #1: Silent Signal at Dusk', 'Mistborn', 'Silent Signal at Dusk'],
  ['The Expanse, Book 3 - Abaddon’s Gate', 'The Expanse', 'Abaddon’s Gate'],
  ['Murderbot Diaries Book 5: First Empire of Glass', 'Murderbot Diaries', 'First Empire of Glass'],
  ['Book Two: The Subtle Knife', 'His Dark Materials', 'The Subtle Knife'],
  // Subtitles
  ['Project Hail Mary: A Novel', null, 'Project Hail Mary'],
  ['The Midnight Library: A Novel', null, 'The Midnight Library'],
  // MUST NOT strip
  ['Salt: A World History', null, 'Salt: A World History'],
  ['Dune', null, 'Dune'],
  ['The Name of the Wind', 'The Kingkiller Chronicle', 'The Name of the Wind'],
  ['Book of Salt', null, 'Book of Salt'],
  ['1984', null, '1984'],
  // Series name mismatch: do not strip
  ['Atlas Book 2: Something', 'Discworld', 'Atlas Book 2: Something'],
]
let fail = 0
for (const [t, s, want] of cases) {
  const got = displayTitle({ title: t, series_name: s })
  const ok = got === want
  if (!ok) fail++
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${JSON.stringify(t)}${s ? ` [${s}]` : ''}\n      -> ${JSON.stringify(got)}${ok ? '' : `   want ${JSON.stringify(want)}`}`)
}
console.log(fail ? `\n${fail} FAILING` : '\nall pass')
if (fail) process.exit(1)
