"""Exercise the installed package with a browser and an empty web page."""

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from zipfile import ZIP_DEFLATED, ZipFile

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
    install(root / "site/player", root / "licenses")
    (root / "site/index.html").write_text("<!doctype html><body>", encoding="utf-8")
    example = (ROOT / "README.md").read_text(encoding="utf-8").split("```html", 1)[1].split("```", 1)[0]
    (root / "site/example.html").write_text(example, encoding="utf-8")
    with ZipFile(root / "site/score.mxl", "w", ZIP_DEFLATED) as archive:
        archive.writestr(
            "META-INF/container.xml",
            '<container><rootfiles><rootfile full-path="score.xml"/></rootfiles></container>',
        )
        archive.writestr("score.xml", SCORE)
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


def test_readme_example(page, site):
    """Run the published example unchanged against a compressed score."""
    page.goto(site + "example.html")
    play = page.get_by_role("button", name="Play")
    play.click(timeout=5000)
    expect(page.locator(".note.playing")).to_be_visible()
    page.get_by_role("button", name="Pause").click(timeout=5000)
    expect(play).to_be_enabled()


def start_player(page, score=SCORE, soundfont=None):
    """Render a real score and record the callbacks a host UI would receive."""
    page.evaluate(
        """async ([xml, url]) => {
            const { OSMD, OsmdPlayer } = await import("./player/osmd_player.js")
            const paper = document.body.appendChild(document.createElement("div"))
            window.osmd = new OSMD.OpenSheetMusicDisplay(paper, { autoResize: false })
            await osmd.load(xml)
            osmd.render()
            window.previousRender = () => {}
            osmd.OnRender = previousRender
            window.states = []
            window.errors = []
            window.positions = []
            window.player = new OsmdPlayer(osmd, {
                soundFontUrl: url,
                onPositionChange(time) { positions.push(time) },
                onPlayingChange(playing) { states.push(playing) },
                onError(error) { errors.push(error.message) }
            })
        }""",
        [score.decode(), soundfont],
    )


def test_seek_redraw_and_dispose(player_page):
    page = player_page
    start_player(page)
    assert page.evaluate("player.duration") == pytest.approx(2)
    page.evaluate("player.seek(1); osmd.render()")
    note = page.locator(".note.playing")
    expect(note).to_have_count(1)
    note.dispatch_event("click")
    assert page.evaluate("positions.at(-1)") == 0
    note.evaluate(
        """element => {
            player.seek(1)
            player.dispose()
            player.dispose()
            element.dispatchEvent(new MouseEvent("click"))
        }"""
    )
    expect(note).to_have_count(0)
    assert page.evaluate("positions.at(-1)") == 1
    assert page.evaluate("osmd.OnRender === previousRender")
    page.evaluate("player.toggle()")
    assert not page.evaluate("player.playing")


def test_pause_restart_and_end(player_page):
    page = player_page
    start_player(page)
    page.evaluate("player.toggle()")
    page.wait_for_function("positions.at(-1) > 0", timeout=5000)
    expect(page.locator(".note.playing")).to_have_count(1)
    page.evaluate("player.toggle()")
    assert page.evaluate("states") == [True, False]
    assert not page.evaluate("player.playing")
    page.evaluate("player.seek(0)")
    assert page.evaluate("positions.at(-1)") == 0
    page.evaluate("player.seek(1.5); player.toggle()")
    page.wait_for_function("states.length === 4", timeout=5000)
    assert page.evaluate("states") == [True, False, True, False]
    assert page.evaluate("positions.at(-1)") == 0
    assert not page.evaluate("errors")


def test_speed_loop_and_metronome(player_page):
    page = player_page
    # Observe percussion at the synth boundary without relying on the audio device volume.
    page.evaluate(
        """async () => {
            const { WorkletSynthesizer } = await import("./player/synth/spessasynth.js")
            const noteOn = WorkletSynthesizer.prototype.noteOn
            window.clicks = []
            WorkletSynthesizer.prototype.noteOn = function(channel, key, velocity) {
                if (channel === 9)
                    clicks.push(key)
                return noteOn.call(this, channel, key, velocity)
            }
        }"""
    )
    start_player(page)
    page.evaluate("player.speed = 2; player.loop = true; player.metronome = true; player.toggle()")
    # Measure a full pass between two wraps to exclude startup and audio loading.
    page.wait_for_function(
        """() => {
            if (positions.at(-1) > 1.5)
                window.nearEnd = true
            if (window.nearEnd && positions.at(-1) < 0.5) {
                window.nearEnd = false
                if (window.firstWrap) {
                    window.elapsed = performance.now() - firstWrap
                    return true
                }
                window.firstWrap = performance.now()
            }
        }""",
        timeout=6000,
    )
    assert page.evaluate("elapsed") == pytest.approx(1000, abs=350)
    assert page.evaluate("player.playing")
    assert page.evaluate("clicks.slice(0, 4)") == [37] * 4
    before = page.evaluate("player.metronome = false; player.loop = false; clicks.length")
    page.wait_for_function("!player.playing", timeout=5000)
    assert page.evaluate("clicks.length") == before
    assert page.evaluate("states") == [True, False]


def test_soundfont_failure_and_retry(player_page):
    page = player_page
    page.route("**/sonivox.sf3", lambda route: route.fulfill(status=503))
    start_player(page)
    page.wait_for_function("errors.length > 0", timeout=5000)
    assert page.evaluate("errors") == ["Cannot load the soundfont"]
    assert not page.evaluate("player.playing")
    expect(page.locator("svg").first).to_be_visible()
    page.unroute("**/sonivox.sf3")
    page.evaluate("player.toggle()")
    page.wait_for_function("positions.at(-1) > 0", timeout=5000)
    assert page.evaluate("states") == [True]
    assert page.evaluate("errors.length") == 1
    page.evaluate("player.dispose()")
    assert not page.evaluate("player.playing")


def test_custom_soundfont(player_page):
    page = player_page
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.route("**/custom.sf3", lambda route: route.fulfill(path=ROOT / "browser/synth/sonivox.sf3"))
    start_player(page, soundfont="/custom.sf3")
    page.evaluate("player.toggle()")
    assert page.evaluate("player.playing")
    assert [url for url in requests if url.endswith(".sf3")] == [page.url + "custom.sf3"]
    page.evaluate("player.dispose()")


def test_chord_and_rests(player_page):
    score = SCORE.replace(
        b"<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>",
        b"""
        <note><rest/><duration>1</duration><type>quarter</type></note>
        <note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
        <note><chord/><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
        <note><rest/><duration>1</duration><type>quarter</type></note>""",
    )
    page = player_page
    result = render_performance(page, score)
    assert result["pitches"] == [60, 64]
    assert result["on"] == [1, 1]  # Both pitches start after one quarter rest.
    start_player(page, score)
    assert page.evaluate("player.duration") == pytest.approx(2)
    # OSMD draws both pitches in one SVG group. Neither rest should be highlighted.
    for time, count in [(0, 0), (0.5, 1), (1.5, 0)]:
        page.evaluate("time => player.seek(time)", time)
        expect(page.locator(".note.playing")).to_have_count(count)


def test_chained_ties(player_page):
    """One sustained pitch maps to three written notes and three cursor stops."""
    notes = []
    for ties in [("start",), ("stop", "start"), ("stop",)]:
        sound = "".join(f'<tie type="{tie}"/>' for tie in ties)
        notation = "".join(f'<tied type="{tie}"/>' for tie in ties)
        notes.append(
            f"<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration>{sound}"
            f"<type>quarter</type><notations>{notation}</notations></note>"
        )
    score = SCORE[: SCORE.index(b"<note>")] + "".join(notes).encode() + SCORE[SCORE.index(b"</measure>") :]
    result = render_performance(player_page, score)
    assert result["starts"] == [0, 0.5, 1]
    assert result["pitches"] == [60]
    assert 2 < result["off"][0] <= 3


def test_tempo_change(player_page):
    """Quarter notes take half a second at 120 BPM and one second at 60 BPM."""
    score = SCORE.replace(
        b"</part>",
        b"""
        <measure number="2">
          <direction><direction-type><words>Slower</words></direction-type><sound tempo="60"/></direction>
          <note><pitch><step>D</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
          <note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
        </measure></part>""",
    )
    result = render_performance(player_page, score)
    assert result["on"] == [0, 4, 6]
    assert result["starts"] == [0, 2, 4]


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

    # The second pass highlights the original drawing. A click seeks to the first pass.
    start_player(player_page, score)
    player_page.evaluate("player.seek(4)")
    player_page.locator(".note.playing").dispatch_event("click", timeout=3000)
    assert player_page.evaluate("positions.at(-1)") == 0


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
    """Return MIDI attacks and releases in quarter notes and cursor times in seconds."""
    return page.evaluate(
        """async xml => {
            const { OSMD, performanceFor } = await import("./player/osmd_player.js")
            const paper = document.body.appendChild(document.createElement("div"))
            const osmd = new OSMD.OpenSheetMusicDisplay(paper)
            await osmd.load(xml)
            osmd.render()
            const { midi, frames } = performanceFor(osmd)
            const events = midi.tracks[0].events
            const notes = events.filter(event => event.statusByte === 144)
            return {
                pitches: notes.map(event => event.data[0]),
                on: notes.map(event => event.ticks / midi.timeDivision),
                off: events.filter(event => event.statusByte === 128).map(event => event.ticks / midi.timeDivision),
                starts: frames.map(frame => frame.time),
                slurs: paper.querySelectorAll(".osmd-slur").length,
                endings: paper.querySelectorAll(".vf-volta").length,
            }
        }""",
        score.decode(),
    )
