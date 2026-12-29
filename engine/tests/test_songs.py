import asyncio
import base64
import json
import sqlite3

import pytest

from projector.songs.importers import (guess_format, import_easyworship, import_openlp, parse_chordpro, parse_openlyrics,
                                       parse_pro6, parse_text, parse_usr, rtf_to_text)
from projector.songs.library import SongLibrary, save
from projector.songs.model import Section, Song, section_type, slugify, validate

TEXT = """Title: Test Hymn
Author: A. Writer; B. Composer
Year: 1880
License: public-domain

Verse 1
First line here
Second line here

[Chorus]
Sing it loud
Sing it proud

Verse 2
Third line here
Fourth line here

Chorus
"""

SONGSELECT_TXT = """Modern Song

Verse 1
Line one of verse
Line two of verse

Chorus 1
The chorus line

Verse 2
Another verse line

Chorus 1
The chorus line

CCLI Song # 1234567
Jane Writer | John Writer
© 2015 Some Music Publishing
For use solely with the SongSelect® Terms of Use. All rights reserved. www.ccli.com
CCLI License # 999999
"""


def test_section_labels():
    assert section_type("Verse 2") == ("verse", "v2")
    assert section_type("[Chorus]") == ("chorus", "c")
    assert section_type("Pre-Chorus") == ("pre-chorus", "p")
    assert section_type("Bridge:") == ("bridge", "b")
    assert section_type("V1") == ("verse", "v1")
    assert section_type("Amazing grace how sweet")[0] == "other"
    assert slugify("Holy, Holy, Holy! Lord God") == "holy-holy-holy-lord-god"


def test_plain_text_with_repeated_chorus():
    s = parse_text(TEXT)
    assert s.title == "Test Hymn" and s.authors == ["A. Writer", "B. Composer"] and s.year == 1880
    assert [x.id for x in s.sections] == ["v1", "c", "v2"] and s.order == ["v1", "c", "v2", "c"]
    assert s.license_type == "public-domain" and not validate(s)
    assert [n for n, _, _ in s.numbered_lines()] == [1, 2, 3, 4, 5, 6]


def test_songselect_txt_footer():
    s = parse_text(SONGSELECT_TXT)
    assert s.title == "Modern Song" and s.ccli_number == "1234567" and s.license_type == "ccli"
    assert s.authors == ["Jane Writer", "John Writer"] and s.copyright.startswith("2015 Some Music")
    assert s.order == ["v1", "c1", "v2", "c1"]  # the chorus written out twice is one section
    assert "CCLI Song # 1234567" in s.credit("999999") and "CCLI Licence # 999999" in s.credit("999999")
    assert all("CCLI" not in line for sec in s.sections for line in sec.lines)


def test_chordpro():
    s = parse_chordpro("{title: Pro Song}\n{artist: Writer}\n{ccli: 42}\n\n{comment: Verse 1}\n[G]Hello [C]world\nsecond [D]line\n\n{soc}\nChorus [G]line\n{eoc}\n\n{c: Verse 2}\nmore words\n{chorus}\n")
    assert s.title == "Pro Song" and s.ccli_number == "42"
    assert s.sections[0].lines == ["Hello world", "second line"]
    assert [x.type for x in s.sections] == ["verse", "chorus", "verse"] and s.order[-1] == s.order[1]


def test_openlyrics():
    xml = """<?xml version='1.0' encoding='UTF-8'?>
<song xmlns="http://openlyrics.info/namespace/2009/song" version="0.8">
  <properties><titles><title>Open Song</title><title>Other Name</title></titles>
    <authors><author>Ann Author</author></authors><copyright>2001 Pub</copyright><ccliNo>777</ccliNo>
    <verseOrder>v1 c v2 c</verseOrder></properties>
  <lyrics>
    <verse name="v1"><lines>First <chord name="G"/>line<br/>Second line</lines></verse>
    <verse name="c"><lines>Chorus line</lines></verse>
    <verse name="v2"><lines>Third line<br/>Fourth line</lines></verse>
  </lyrics>
</song>"""
    s = parse_openlyrics(xml)
    assert s.title == "Open Song" and s.alternate_titles == ["Other Name"] and s.ccli_number == "777"
    assert s.sections[0].lines == ["First line", "Second line"] and s.order == ["v1", "c", "v2", "c"]


def test_openlp_database(tmp_path):
    db = tmp_path / "songs.sqlite"
    con = sqlite3.connect(db)
    con.executescript("""
      CREATE TABLE songs (id INTEGER PRIMARY KEY, title TEXT, alternate_title TEXT, lyrics TEXT, verse_order TEXT, copyright TEXT, ccli_number TEXT);
      CREATE TABLE authors (id INTEGER PRIMARY KEY, first_name TEXT, last_name TEXT, display_name TEXT);
      CREATE TABLE authors_songs (author_id INTEGER, song_id INTEGER);""")
    lyrics = "<?xml version='1.0' encoding='UTF-8'?><song version=\"1.0\"><lyrics><verse type=\"v\" label=\"1\"><![CDATA[Line {r}one{/r}\nLine two]]></verse><verse type=\"c\" label=\"1\"><![CDATA[Chorus]]></verse></lyrics></song>"
    con.execute("INSERT INTO songs VALUES (1, 'OpenLP Song', '', ?, 'v1 c1 v1 c1', '1999 X', '555')", (lyrics,))
    con.execute("INSERT INTO authors VALUES (1, 'A', 'B', 'A B')")
    con.execute("INSERT INTO authors_songs VALUES (1, 1)")
    con.commit()
    con.close()
    [s] = import_openlp(db)
    assert s.title == "OpenLP Song" and s.authors == ["A B"] and s.ccli_number == "555"
    assert s.sections[0].lines == ["Line one", "Line two"] and s.order == ["v1", "c1", "v1", "c1"]


def test_songselect_usr():
    usr = "[File]\nType=SongSelect Import File\nVersion=3.0\n[S A1234]\nTitle=Usr Song\nAuthor=One | Two\nCopyright=2010 Pub\nAdmin=Admin Co\nFields=Verse 1/tChorus/tVerse 2\nWords=a/nb/tc/nd/te/nf\n"
    s = parse_usr(usr)
    assert s.title == "Usr Song" and s.ccli_number == "1234" and s.authors == ["One", "Two"]
    assert [x.lines for x in s.sections] == [["a", "b"], ["c", "d"], ["e", "f"]] and s.license["holder"] == "Admin Co"


def test_rtf_to_text():
    rtf = r"{\rtf1\ansi{\fonttbl{\f0 Arial;}}{\colortbl;\red0\green0\blue0;}\f0 Verse 1\par Caf\'e9 line\par \u8217?tis grace\par}"
    assert rtf_to_text(rtf).split("\n")[:3] == ["Verse 1", "Café line", "’tis grace"]


def test_easyworship_database(tmp_path):
    s = sqlite3.connect(tmp_path / "Songs.db")
    s.execute("CREATE TABLE song (title TEXT, author TEXT, copyright TEXT, administrator TEXT, reference_number TEXT)")
    s.execute("INSERT INTO song VALUES ('EW Song', 'W One; W Two', '2005 Pub', 'Admin', '3141')")
    s.commit()
    w = sqlite3.connect(tmp_path / "SongWords.db")
    w.execute("CREATE TABLE word (song_id INTEGER, words TEXT)")
    w.execute("INSERT INTO word VALUES (1, ?)", (r"{\rtf1\ansi Verse 1\par First line\par Second line\par\par Chorus\par Chorus line\par}",))
    w.commit()
    [song] = import_easyworship(tmp_path)
    assert song.title == "EW Song" and song.authors == ["W One", "W Two"] and song.ccli_number == "3141"
    assert [(x.type, x.lines) for x in song.sections] == [("verse", ["First line", "Second line"]), ("chorus", ["Chorus line"])]
    assert guess_format(tmp_path) == "easyworship"


def test_propresenter6():
    b64 = lambda t: base64.b64encode(t.encode()).decode()
    xml = f"""<RVPresentationDocument CCLISongTitle="Pro6 Song" CCLIAuthor="P One, P Two" CCLISongNumber="2718" CCLICopyrightYear="2012" CCLIPublisher="Pub">
      <array><RVSlideGrouping name="Verse 1"><array><RVDisplaySlide><array>
        <RVTextElement><NSString rvXMLIvarName="PlainText">{b64('Line A\nLine B')}</NSString></RVTextElement>
      </array></RVDisplaySlide></array></RVSlideGrouping>
      <RVSlideGrouping name="Chorus"><array><RVDisplaySlide><array>
        <RVTextElement RTFData="{b64(r'{\rtf1\ansi Chorus A\par Chorus B}')}"/>
      </array></RVDisplaySlide></array></RVSlideGrouping></array></RVPresentationDocument>"""
    s = parse_pro6(xml)
    assert s.title == "Pro6 Song" and s.ccli_number == "2718" and s.authors == ["P One", "P Two"]
    assert [x.lines for x in s.sections] == [["Line A", "Line B"], ["Chorus A", "Chorus B"]]


def test_validation_and_licence_folders(tmp_path):
    open_dir, lic_dir = tmp_path / "songs", tmp_path / "licensed"
    pd = parse_text(TEXT)
    assert save(pd, open_dir, lic_dir).parent == open_dir
    ccli = parse_text(SONGSELECT_TXT)
    assert save(ccli, open_dir, lic_dir).parent == lic_dir
    pd.license["type"] = "ccli"
    pd.ccli_number = "1"
    save(pd, open_dir, lic_dir)  # re-licensed: moves, never stays in the shared folder
    assert not (open_dir / "test-hymn.song.json").exists() and (lic_dir / "test-hymn.song.json").exists()
    bad = Song("x", "X", [Section("v1", "verse", "Verse 1", [])], order=["v9"])
    errs = " ".join(validate(bad))
    assert "no lyrics" in errs and "isn't a section" in errs
    with pytest.raises(ValueError):
        save(bad, open_dir, lic_dir)


def test_shipped_hymns_and_search():
    lib = SongLibrary.load()
    assert len(lib.songs) >= 12 and not lib.problems
    assert all(s.license_type == "public-domain" and s.year and s.authors for s in lib.songs.values())
    assert lib.search("amazing grace")[0]["id"] == "amazing-grace"
    assert lib.search("story song")[0]["id"] == "blessed-assurance"  # lyric words
    assert lib.search("everlasting arms")[0]["id"] == "leaning-on-the-everlasting-arms"
    assert lib.search("xyzzy") == []
    # line numbers used by the worship test item
    ag = dict((n, t) for n, _, t in lib.get("amazing-grace").numbered_lines())
    assert ag[3].startswith("I once was lost") and ag[5].startswith("'Twas grace")


def test_console_song_commands_and_usage_report(tmp_path):
    from projector.bible.store import DEFAULT_ROOTS, BibleStore
    from projector.console.hub import ConsoleHub
    from projector.display.hub import DisplayHub
    from projector.report import analyse, load, write_ccli_csv

    lib = SongLibrary([parse_text(SONGSELECT_TXT), parse_text(TEXT)])

    async def go():
        hub = DisplayHub()
        c = ConsoleHub(hub, BibleStore.load(DEFAULT_ROOTS[0]), log_dir=tmp_path, songs=lib)
        await c.command({"cmd": "settings", "ccli_licence": "999999"})
        r = await c.command({"cmd": "search", "q": "modern song"})
        assert r["songs"][0]["id"] == "modern-song"
        await c.command({"cmd": "preview_song", "id": "modern-song"})
        assert hub.preview.kind == "song" and hub.live is None
        await c.command({"cmd": "go_live"})
        live = hub.live
        assert live.kind == "song" and [v["n"] for v in live.verses] == ["Verse 1", "Chorus 1", "Verse 2", "Chorus 1"]
        assert "CCLI Licence # 999999" in live.attribution and live.ccli == "1234567"
        await c.command({"cmd": "show_song", "id": "test-hymn", "page": 1})
        assert hub.page == 1
        await asyncio.sleep(0.01)

    asyncio.run(go())
    r = analyse(load(sorted(tmp_path.glob("service-*.jsonl"))))
    assert {u["title"]: u["ccli"] for u in r["songs"].values()} == {"Modern Song": "1234567", "Test Hymn": ""}
    write_ccli_csv(r, tmp_path / "ccli.csv")
    assert "Modern Song,1234567,1" in (tmp_path / "ccli.csv").read_text()
