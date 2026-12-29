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

Place a MusicXML file or compressed MXL archive at `score.mxl` on your site.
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

The position callback supplies the time in seconds and the highlighted SVG
elements. A repeated note seeks to its first occurrence. The player relinks
notes after OSMD redraws the score. For diagnostics, `performanceFor(score)`
returns the MIDI builder and the timed note frames without starting audio.

Playback targets folk melodies and simple chords. Ornament pitches use the
first staff's key. Grace notes borrow time from the following note. Slurs
connect successive attacks and ties sustain the pitch. Complex polyphony and
independent parts have limited support.

## Test and package

```sh
python -m pip install pytest-playwright
python -m playwright install chromium
python -m pytest -q
npm pack
```

Tests run the installer in a temporary directory and serve the result on
localhost. The npm archive includes the browser files, installer, README
and licenses. Extract the archive and run `package/install.py` with the same
arguments as above.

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
