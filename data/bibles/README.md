# Bible translation packs

One folder per translation: `pack.json` (metadata and license) and `verses.tsv.gz` (`book<TAB>chapter<TAB>verse<TAB>text`). Format details are in `engine/projector/bible/pack.py`.

## Shipped (free) translations

Listed in `sources.json` with where they come from and their license. To download and import them:

```bash
cd engine
python -m projector.bible fetch            # all of them, or e.g. `fetch KJV BSB`
python -m projector.bible list
python -m projector.bible show JHN.3.16 -t BSB
python -m projector.bible compare BSB --against KJV   # verses one has and the other doesn't
python -m projector.bible bench                       # lookup speed
```

Only packs whose license is confirmed `public-domain` are written here and committed. Anything else goes to `data/bibles-licensed/`, which git ignores.

## Licensed translations (NIV, NLT, NKJV, TPT, ...)

Once the church has a license and the publisher's files (USFM is the most common, and what API.Bible serves), import them with a metadata file that sets `"redistributable": false`:

```bash
python -m projector.bible import usfm path/to/niv_usfm.zip --meta niv.meta.json
```

The importer refuses to put a non-redistributable pack into this folder. Put any on-screen credit line the license requires in `attribution`.

## Numbering differences

The engine numbers verses the English (KJV-tradition) way. A pack that numbers differently (e.g. Hebrew-style Malachi 3:19–24 for English 4:1–6) declares `"versification": "hebrew"` and lookups convert automatically. Verses a translation leaves out (e.g. Matthew 17:21 in some modern texts) are reported as missing rather than failing.
