"""Exercise the installed package with a browser and an empty web page."""

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from playwright.sync_api import expect

from install import ROOT, install

SCORE = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><key><fifths>0</fifths></key>
      <time><beats>4</beats><beat-type>4</beat-type></time>
      <clef><sign>G</sign><line>2</line></clef></attributes>
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>
  </measure></part>
</score-partwise>"""


def test_install(tmp_path):
    assets = tmp_path / "assets"
    notices = tmp_path / "licenses"
    install(assets, notices)
    (assets / "other.js").touch()
    install(assets, notices)
    assert (assets / "other.js").exists()
    assert (notices / "osmd-playback-LICENSE.txt").read_bytes() == (ROOT / "LICENSE").read_bytes()
    for source, target in [(ROOT / "browser", assets), (ROOT / "licenses", notices)]:
        for path in source.rglob("*"):
            if path.is_file():
                assert (target / path.relative_to(source)).read_bytes() == path.read_bytes()


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    root = tmp_path_factory.mktemp("playback")
    install(root / "site/assets", root / "licenses")
    (root / "site/index.html").write_text("<!doctype html><body>", encoding="utf-8")
    handler = partial(SimpleHTTPRequestHandler, directory=root / "site")
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def player_page(page, site):
    page.goto(site)
    return page


def test_standalone_player(player_page):
    page = player_page
    page.evaluate(
        """async xml => {
            const { OSMD, OsmdPlayer } = await import("./assets/osmd_player.js")
            const paper = document.body.appendChild(document.createElement("div"))
            window.osmd = new OSMD.OpenSheetMusicDisplay(paper, { autoResize: false })
            await osmd.load(xml)
            osmd.render()
            window.player = new OsmdPlayer(osmd, {
                onPositionChange(time) { window.position = time },
                onPlayingChange(playing) { window.playing = playing }
            })
            player.speed = 0.75
            player.loop = true
            player.seek(1)
            osmd.render()
        }""",
        SCORE.decode(),
    )
    assert page.evaluate("player.duration") == pytest.approx(2)
    assert page.evaluate("position") == 1
    note = page.locator(".note.playing")
    expect(note).to_have_count(1)
    note.evaluate("element => element.dispatchEvent(new MouseEvent('click'))")
    assert page.evaluate("position") == 0
    page.evaluate("player.toggle()")
    page.wait_for_function("window.playing && position > 0", timeout=5000)
    page.evaluate("player.toggle()")
    assert not page.evaluate("window.playing")
    page.evaluate("player.dispose()")
    expect(page.locator(".note.playing")).to_have_count(0)
    assert page.evaluate("osmd.OnRender === undefined")


def test_endings_and_ornaments(player_page):
    """Check actual MIDI notes and timing, including both passes of a repeat."""
    score = SCORE.replace(
        b"<note>",
        b'<barline location="left"><repeat direction="forward"/></barline><note>',
    ).replace(
        b"</part>",
        b"""
        <measure number="2">
          <barline location="left"><ending number="1" type="start"/></barline>
          <note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>
          <barline location="right"><ending number="1" type="stop"/><repeat direction="backward"/></barline>
        </measure>
        <measure number="3">
          <barline location="left"><ending number="2" type="start"/></barline>
          <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><type>whole</type>
            <notations><ornaments><mordent/></ornaments></notations>
          </note>
          <barline location="right"><ending number="2" type="stop"/></barline>
        </measure></part>""",
    )
    result = render_performance(player_page, score)
    assert result["endings"] == 2
    assert result["starts"] == [0, 2, 4, 6]
    assert result["pitches"] == [60, 62, 60, 64, 62, 64]
    assert result["off"][-1] - result["on"][-1] > result["on"][-1] - result["on"][-3]


def test_slur_grace_and_trill(player_page):
    score = (
        SCORE.replace(b"<fifths>0", b"<fifths>1")
        .replace(
            b"<note>",
            b"""<note><grace slash="yes"/><pitch><step>B</step><octave>3</octave></pitch><type>eighth</type></note>
        <note>""",
        )
        .replace(
            b"<duration>4</duration><type>whole</type></note>",
            b"""<duration>2</duration><type>half</type><notations><slur type="start"/></notations></note>
        <note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><type>half</type>
          <notations><slur type="stop"/><ornaments><trill-mark/></ornaments></notations>
        </note>""",
        )
    )
    result = render_performance(player_page, score)
    assert result["slurs"] == 1
    assert result["pitches"][:5] == [59, 60, 64, 66, 64]  # F sharp from the key signature.
    assert result["off"][1] == result["on"][2]  # Slurred notes connect with a fresh attack.


def render_performance(page, score):
    return page.evaluate(
        """async xml => {
            const { OSMD, performanceFor } = await import("./assets/osmd_player.js")
            const paper = document.body.appendChild(document.createElement("div"))
            const osmd = new OSMD.OpenSheetMusicDisplay(paper)
            await osmd.load(xml)
            osmd.render()
            const { midi, frames } = performanceFor(osmd)
            const events = midi.tracks[0].events
            const notes = events.filter(event => event.statusByte === 144)
            return {
                pitches: notes.map(event => event.data[0]),
                on: notes.map(event => event.ticks),
                off: events.filter(event => event.statusByte === 128).map(event => event.ticks),
                starts: frames.map(frame => frame.time),
                slurs: paper.querySelectorAll(".osmd-slur").length,
                endings: paper.querySelectorAll(".vf-volta").length,
            }
        }""",
        score.decode(),
    )
