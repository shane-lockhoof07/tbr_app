# The digital library

Off unless `LIBRARY_DIR` is set, and always off in the demo.

## How it works

| Step | Where it comes from |
|---|---|
| Find e-books | Project Gutenberg's weekly catalogue file, kept in the database. No searches leave the server. |
| Find audiobooks | LibriVox's API, once per book and again every 30 days. Stars come from the Internet Archive. |
| Sample | The opening pages as plain text; the first chapter, passed through the API |
| Download an e-book | Gutenberg's rsync mirror (their website asks robots to stay away). EPUB 2, which old e-readers open too. |
| Download an audiobook | The Internet Archive over https, each file checked against its checksum. A cut-off download continues. |
| Read | Kavita and Audiobookshelf, which mount the folder read-only |

Each person connects their own Kavita and Audiobookshelf account under **Account**, with an API
key. Every five minutes the app asks how far they are:

- Starting a book moves it to **Reading now**; finishing it marks it read or listened.
- Only a change counts. A book you put back or unmark by hand stays that way.
- After you finish, the app asks whether to keep the download. Nothing is removed unasked.
  Removing deletes the files for everyone, and warns when somebody else is partway through; the
  book, rating and notes stay.

Books match on title and author. A match that isn't certain is shown as a question.

## Books you already own

**Add my own e-book** and **Add my own audiobook**, in the open book, put your own files in the
library: an EPUB; MP3, M4B or M4A files; or a ZIP of either. They are then read, followed and
removed like any other, and show on the same book of everybody here.

- Files go up in pieces of 8 MB. A lost connection continues by itself; after closing the page,
  choose the same files again within 7 days and it goes on where it stopped.
- **Keep the original.** The app can't fetch these again, and the library folder isn't part of
  its backups.
- Copy-protected files (Audible's `.aax`, Adobe's `.acsm`, Kindle's) are recognised and refused.
  The app doesn't remove protection.

## An old e-reader

An old e-reader's browser (a 2011 Nook, say) can't sign in here or open today's https. Under
**Account › E-reader link** each person can make a private link that opens a plain page of the
household's e-books, each with a Download button. It works without a session, shows no reading
progress, and changes nothing. It is shown once; making a new one or turning it off closes the
old one at once, and so does disabling the account. The e-reader can't report back, so mark
those books read yourself.

The e-reader reaches it over plain http at `EREADER_URL`, for example the web container's port.
Keep that address on your home network: anyone who can watch its traffic can read the link.

## The folder

```
ebooks/Jane Austen/Emma [own-3f9c01ab52de]/Emma.epub          (somebody's own file)
ebooks/Jane Austen/Pride and Prejudice [pg1342]/Pride and Prejudice.epub
audiobooks/Jane Austen/Pride and Prejudice [some_archive_id]/001 Chapter 1.mp3 ...
.staging/        downloads and uploads in progress; samples, for a day
```

Only this app writes here. A book appears in its folder complete, by a rename, so the reading
apps never see half of one. Reading progress is matched by folder name, so don't rename them.

An e-book is usually under 1 MB, or up to about 25 MB with many pictures; an audiobook is about
58 MB an hour at 128 kbps. Downloads stop when less than `LIBRARY_MIN_FREE_GB` (10) would be left.

## Settings

| | |
|---|---|
| `LIBRARY_DIR` | the folder, writable by uid 10001 |
| `LIBRARY_AUDIO_KBPS` | 128 or 64 |
| `LIBRARY_MIN_FREE_GB` | space to leave free |
| `KAVITA_URL`, `AUDIOBOOKSHELF_URL` | how the API reaches them. Keys are only ever sent here. |
| `KAVITA_PUBLIC_URL`, `AUDIOBOOKSHELF_PUBLIC_URL` | how a phone reaches them, for the links |
| `EREADER_URL` | plain-http address of the app for the e-reader link, e.g. `http://192.168.1.10:8090/tbr`. Empty: the address the app is open at. |

In Kubernetes the API also needs egress to those two, and to public addresses on port 873
(rsync), which the base NetworkPolicy doesn't allow.

## Security

- Only editions that were found for one of your own books can be sampled or downloaded; the
  server fetches from Gutenberg's mirror and `archive.org` hosts only, also after a redirect.
- A downloaded e-book is checked before it is offered: size, damage, scripts, and links to
  unexpected sites, which are shown in the book.
- An upload is written only by the person who started it, no further than the size announced for
  it, and is checked before it reaches the reading apps. A ZIP is unpacked by position, never by
  the names inside it, and no further than its own list says.
- Samples are sent as text, never as the book's own HTML.
- The folder to delete is always worked out inside the library, two levels down.
