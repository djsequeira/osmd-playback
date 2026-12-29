# OSMD Playback

A browser module that plays a rendered OpenSheetMusicDisplay score through
SpessaSynth. It highlights notes as they sound and lets listeners click a
note to seek. Your application supplies the score, controls and styles.

## Install

From your application root, run the installer from an unpacked release or
a local checkout. It requires Python 3.8 or newer and uses only the standard
library.

```sh
python ../osmd-playback/install.py public/player --licenses licenses
```

Serve `public/` over HTTPS or localhost. The command copies five files:

- `player/osmd_player.js` exports the player and its matching OSMD renderer.
- `player/osmd/osmd.js` renders the score.
- `player/synth/spessasynth.js` and `player/synth/spessasynth_processor.min.js` provide audio.
- `player/synth/sonivox.sf3` contains the instrument samples.

The installer creates both destination directories as needed. Reinstalling
overwrites matching files and preserves unrelated files. Keep the notices
with your distribution. You can also copy the contents of `browser/` directly
and include `LICENSE` and `licenses/` with your application.

The files resolve imports and audio assets relative to the module URL.
Keep the directory layout intact. No bundler, package registry, or external
audio service is required. The module uses a browser AudioWorklet.

## Play a score

Place a compressed MusicXML archive at `score.mxl` on your site.
Serve the page below from the same directory. The module also works with an
existing rendered OSMD instance using the SVG backend and an enabled cursor.

```html
<style>
  .note { cursor: pointer }
  .note.playing { color: teal; fill: currentColor; stroke: currentColor }
</style>
<button id="play" disabled>Play</button>
<input id="position" type="range" min="0" step="0.01" value="0" aria-label="Position">
<div id="paper"></div>
<script type="module">
  import { OSMD, OsmdPlayer } from "./player/osmd_player.js"

  const button = document.querySelector("#play")
  const slider = document.querySelector("#position")
  const score = new OSMD.OpenSheetMusicDisplay(document.querySelector("#paper"))
  const response = await fetch("./score.mxl")
  if (!response.ok)
      throw new Error("Cannot load score")
  await score.load(await response.blob())
  score.render()

  const player = new OsmdPlayer(score, {
      onPositionChange(seconds, notes) {
          slider.value = seconds
      },
      onPlayingChange(playing) {
          button.textContent = playing ? "Pause" : "Play"
      },
      onError: console.warn
  })
  slider.max = player.duration
  slider.oninput = () => player.seek(slider.valueAsNumber)
  button.onclick = () => player.toggle()
  button.disabled = false
</script>
```

## API

Construct one `OsmdPlayer(score, options)` per rendered score. Construction
starts loading audio. Call `toggle()` from a user gesture to start or pause.
If audio setup fails, `onError(error)` runs and the next toggle retries.
Set `options.soundFontUrl` to supply a different instrument bank.

| Member | Meaning |
| --- | --- |
| `duration`, `playing` | Read the written duration in seconds and the current playback state. |
| `seek(seconds)` | Move to a position at the written tempo. Use `seek(0)` to restart. |
| `speed` | Set a multiplier, for example `0.75` for 75%. |
| `loop`, `metronome` | Set either to `true` or `false`. The metronome clicks on quarter notes. |
| `dispose()` | Release audio and listeners. Call before replacing or disposing the OSMD instance. |

### Callbacks and lifecycle

The three callbacks are optional. The player starts preparing audio when
constructed and never starts playback until you call `toggle()`.

| Callback | When it runs |
| --- | --- |
| `onPositionChange(seconds, notes)` | While playing, after a seek and when the current highlight is restored after a redraw. A rest has no highlighted elements. |
| `onPlayingChange(playing)` | When playback starts, pauses or ends. At the end of a non-looping score the player pauses and seeks to zero. |
| `onError(error)` | When audio preparation or playback fails. The score stays visible. A subsequent toggle retries audio setup. |

Use the position callback for the time display, slider and scrolling.
A repeated note seeks to its first occurrence when clicked. After a resize
OSMD replaces the SVG nodes, so use the elements supplied with each callback.
The player restores the previous `score.OnRender` handler on disposal.

Catch exceptions from `score.load()`, `score.render()` and `new OsmdPlayer(...)`
in the caller. These steps can fail before an audio callback is available.
When changing scores, call `player.dispose()` before `score.dispose()`.
Disposing twice is safe. Create a fresh player for the next score.

### Timing and musical interpretation

A two-second score played at `speed = 2` takes one second of wall time.
The slider range and `duration` remain two seconds. Pass the slider value
straight to `seek()` and use the callback time without rescaling it.

For diagnostics, `performanceFor(score)` returns `{ midi, frames }` without
starting audio. Each frame has a `start` in MIDI ticks, a `time` in seconds
and the written `notes` at that cursor position. Compare these with
`midi.tracks[0].events` when investigating a wrong note or highlight.
Repeats revisit the same printed note at later times. An ornament can have
several MIDI attacks in one frame. A continuing tie has no new attack.

Playback targets folk melodies and simple chords. Ornament pitches use the
first staff's key. Grace notes borrow time from the following note. Slurs
connect successive attacks and ties sustain the pitch. Complex polyphony and
independent parts have limited support.

## Running the tests

Run from the library source checkout or source ZIP. The tests use pytest
and Playwright. They install the library into a temporary site served on
localhost. No application server, database or npm installation is needed.

```sh
python -m pip install pytest-playwright
python -m playwright install chromium
python -m pytest -q
```

For a release, run all three browser engines.

```sh
python -m playwright install chromium firefox webkit
python -m pytest -q --browser chromium --browser firefox --browser webkit
```

| Area | What the suite checks |
| --- | --- |
| Installation | Files and notices survive a second installation. Unrelated files are preserved. |
| Example | The HTML example above loads a compressed score, highlights a note and responds to Play and Pause. |
| Interpretation | MIDI pitches, attacks, releases and timing for tempo changes, chords, rests, chained ties, repeats, alternate endings, slurs, grace notes, mordents and trills. |
| Playback | Pause, restart, automatic reset, speed, looping, metronome events, custom soundfonts and retry after a failed download. |
| Display and cleanup | Seeking, repeat clicks, redraws, rest highlights, event handler removal and disposal. |

The suite checks MIDI and browser state. Listen to a representative score
when changing the soundfont or synthesizer to check audible quality.
Applications using the library can limit their own tests to score loading,
control wiring, error presentation, switching scores and application features.

### Troubleshooting

- If highlighting works but audio fails, check HTTPS or localhost, the
  worklet and soundfont requests, and the error passed to `onError`. Call
  `toggle()` directly from a click so the browser can resume audio.
- If WebKit on Linux reports `Failed to start the audio device`, check
  GStreamer. The `autoaudiosink` element is in Ubuntu's
  `gstreamer1.0-plugins-good` package.
- For a timing failure, run `python -m pytest -q -k tempo` or
  `python -m pytest -q -k endings` to isolate the MIDI and cursor tests.

## Packaging

Run `npm pack` to create a distribution archive with the browser files,
installer, README and licenses. Extract it and run `package/install.py` with
the same arguments as above. The source ZIP also includes the test suite.

## Third-party components

The player code is distributed under the MIT license inherited from ECDDB.
See `licenses/` for notices covering the included dependencies.

### Updating the MusicXML renderer

In a temporary directory, unpack [OSMD 3.0.0](https://registry.npmjs.org/opensheetmusicdisplay/-/opensheetmusicdisplay-3.0.0.tgz)
and wrap its browser build as an ES module. From the package's `build/` directory run

```sh
npx esbuild@0.28.2 opensheetmusicdisplay.min.js --bundle --minify --format=esm --outfile=osmd.js
```

Copy `osmd.js` into `browser/osmd/`. Put the build notice
`opensheetmusicdisplay.min.js.LICENSE.txt` and the BSD-3-Clause
license (as `osmd-LICENSE.txt`) in `licenses/`.

### Updating MusicXML audio

The files in `browser/synth/` are served directly.
Rebuild the browser module in a temporary directory when updating
[SpessaSynth](https://github.com/spessasus/spessasynth_lib). Use the matching
worklet from the same release. The synth includes fflate internally.

```sh
npm install --ignore-scripts spessasynth_lib@4.4.13 spessasynth_core@4.4.16 stb-vorbis@0.0.8 fflate@0.8.3
echo 'export { WorkletSynthesizer, Sequencer } from "spessasynth_lib"' > entry.js
echo 'export { MIDIBuilder } from "spessasynth_core"' >> entry.js
npx esbuild@0.28.2 entry.js --bundle --minify --format=esm --outfile=spessasynth.js
```

Copy `spessasynth.js` and `node_modules/spessasynth_lib/dist/spessasynth_processor.min.js`
into `browser/synth/`. Keep the Apache 2.0 license for SpessaSynth and stb-vorbis
and the MIT license for fflate. The SONiVOX soundfont and its license come
from `dist/soundfont/sonivox.sf3` and `dist/soundfont/LICENSE` in
[@coderline/alphatab 1.9.0](https://registry.npmjs.org/@coderline/alphatab/-/alphatab-1.9.0.tgz).
Only the soundfont is used.
