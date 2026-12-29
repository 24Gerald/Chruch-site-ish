# Song library

Songs are one JSON file each (format: `engine/projector/songs/model.py`). Every song records its **licence**, and the licence decides where it's stored:

| Licence type | Meaning | Stored in |
|---|---|---|
| `public-domain` | free to use and share | `data/songs/` (committed) |
| `open` | an open licence that allows sharing (say which in `license.notes`) | `data/songs/` (committed) |
| `ccli` | covered by the church's CCLI licence; usage must be reported | `data/songs-licensed/` (never committed) |
| `church-owned` | written by / owned by the church | `data/songs-licensed/` |
| `permission` | used with the writer's permission | `data/songs-licensed/` |
| `unknown` | not checked yet | `data/songs-licensed/` |

Lyrics are never scraped from websites. The library grows from public-domain hymns, the church's own songs, songs the church is licensed for (CCLI), and imports from the software the church already uses.

![A song on the screen](images/display-song-amazing-grace.jpg)

## Shipped hymns

Twelve public-domain hymns are included (`python -m projector.songs list`). Amazing Grace, Holy Holy Holy, Blessed Assurance, It Is Well, What a Friend, To God Be the Glory, Nothing but the Blood, I Surrender All, Joy to the World, Rock of Ages, Leaning on the Everlasting Arms and the Doxology. All texts date from 1674–1896, and their authors died long ago.

**Hymnals differ in small words and in which verses they include. Check each against the hymnal your church sings from** and edit the file if needed. Well-loved hymns that are still under copyright in some countries ("How Great Thou Art", "Great Is Thy Faithfulness"…) are deliberately not included: add them through CCLI.

For more public-domain hymns, Hymnary.org, the Open Hymnal and CCEL are good sources. Check each site's terms before copying from it, and record the source in the song's `source` field.

## Importing

```bash
cd engine
python -m projector.songs import PATH [--format ...] [--license ccli] [--dry-run]
```

The format is guessed from the file or folder. `--license` sets the licence on every song in the import, e.g. `--license ccli` for a folder of SongSelect downloads, or `--license church-owned` for the church's own songs. Run with `--dry-run` first to see what would be imported.

| From | What to import | Format | Notes |
|---|---|---|---|
| **Typed by hand** | `.txt` files: `Title:`, `Author:`, `Year:`, `License:` lines, then blocks separated by blank lines, each headed `Verse 1`, `Chorus`, `Bridge`… A heading on its own (e.g. `Chorus`) repeats that section | `text` | see `data/songs/*.song.json` for the result |
| **CCLI SongSelect** | downloaded `.txt` or `.usr` files (with the church's SongSelect account) | `text`, `usr` | CCLI number, authors and copyright are read from the file; licence `ccli` |
| **OpenLP** | `songs.sqlite` (Windows: `%APPDATA%\openlp\data\songs\songs.sqlite`), or Tools → Export Song → OpenLyrics | `openlp`, `openlyrics` | |
| **EasyWorship 6/7** | the database folder that holds `Songs.db` and `SongWords.db` (usually under `C:\Users\Public\Documents\Softouch\EasyWorship\…\Databases\Data`) | `easyworship` | written from the commonly documented layout and **not yet tried on real EasyWorship files**: check the result |
| **ProPresenter 6** | the `.pro6` files (folder or single file) | `propresenter6` | **not yet tried on real files**: check the result |
| **ProPresenter 7** | its files are binary: in ProPresenter, export songs as text, then import those | `text` | |
| **ChordPro** | `.cho` / `.chopro` files; chords are removed | `chordpro` | |

A song marked CCLI without a CCLI song number is imported as `unknown`, with a note to check it. Then:

```bash
python -m projector.songs list [--license unknown]   # what still needs a licence check
python -m projector.songs show amazing-grace
python -m projector.songs search "how sweet the sound"
python -m projector.songs validate
```

To change a song (words, order, licence), edit its `.song.json`. `order` lists section ids in the order they're sung, e.g. `["v1", "c", "v2", "c", "b", "c"]`.

## In the service

In the console, search (`/`) finds songs by title, first line or any words, marked ♪. `Enter` previews, `Enter` again goes live. Each section is its own slide in the sung order. `→` / `←` move through it, and the section buttons under the live screen jump around: back to the chorus, or skip a verse. With **Follow songs** on (key `S`), the engine also recognises songs and moves the slides itself (next section).

Slides show the title and section, and the credit line the licence requires. For CCLI songs: authors, ©, "CCLI Song # …" and the church's "CCLI Licence # …". Set the church's number with `CCLI=` in `scripts/windows/settings.bat` (or `--ccli-licence`).

## Following the singing

![Console while a song is followed](images/console-worship.jpg)

With **Follow songs** on (`S` in the console), the engine listens to the singing as well:

1. **Recognising the song.** The transcript is matched against every line in the library. Matching allows for misheard words: in testing it named *Blessed Assurance* from "Bless the sureings, Jesus is mine". Rare words count for more than common ones ("Lord", "Jesus", "praise"). The song is offered **in the queue** (♪) once two of its lines have matched, or one long, distinctive line that no other song shares. Nothing goes up by itself: the operator presses `1`, then `Enter`.
2. **Moving the slides.** While the song is live, the slide follows the line being sung, in the sung order. Repeated lines (choruses often sing the same line twice) are resolved by where we are in the song. Jumps are followed when the words say so: back to the chorus, verse 1 again, a skipped verse.
3. **On time.** As the last line of a slide is nearly finished, the next slide goes up, as an operator would do it. If the worship leader goes somewhere else instead, the first words of the new part correct it (1–3 s).
4. **The operator always wins.** Pick any section button or press `→` / `←`, and following carries on from there. Put a song up by hand, and following starts on it. Taking a recognised song live jumps straight to the part being sung.

While a song is on screen, verse calls never go up by themselves (songs quote scripture). They wait in the queue.

Works best with the **vocal bus or the lead vocal** feeding the engine, not the full band mix. Keep **Listen for verses** off (`D`) during worship, and **Follow songs** on.

How well it does (synthetic material only so far):

* Hand transcripts with typical recognition mistakes, 2 songs including a repeated-lines chorus and an unscheduled extra chorus: both songs recognised, **13 of 13** slide changes right, 2 extra early moves where the leader did something unannounced.
* The same songs as robotic synthetic speech through Whisper: **21 of 26** slide changes. The misses come from lines Whisper misheard badly. Real singing, especially a choir, will be harder than this: Whisper is trained mostly on speech.

Recordings of the church's worship (vocal feed, with consent) will show how it does on real singing. Recognising songs from the melody, for when the words are hard to hear, is planned for later.

## CCLI reporting

Every song shown goes into the service log with its CCLI number. After a service, or across several:

```bash
python -m projector report data/logs/service-*.jsonl --ccli-csv song-usage.csv
```

This lists each song, its CCLI number and the number of services it was used in, ready for CCLI's reporting.

CCLI's **SongSelect API** (searching and downloading inside the app) needs a partnership agreement with CCLI. Apply early, as the plan said. Until then, songs come in through SongSelect downloads (`.txt` / `.usr`).
