/**
 * @file Plays a rendered OSMD score through SpessaSynth. The caller owns
 * the score, controls and scrolling. OsmdPlayer owns the audio context,
 * playback clock and links from musical time to the rendered SVG notes.
 */

import OSMD from "./osmd/osmd.js"
import { MIDIBuilder, Sequencer, WorkletSynthesizer } from "./synth/spessasynth.js"

export { OSMD }

/**
 * Expands a written ornament into the MIDI pitches to play in the time
 * allotted to one note. These are performance choices for folk melodies.
 * The extra sounds all belong to the same printed note.
 */
function ornamentPitches(note, key, length, quarter) {
    const main = note.halfTone + 12 // OSMD numbers middle C as 48, MIDI as 60.
    const ornament = note.ParentVoiceEntry.OrnamentContainer
    if (!ornament)
        return [main]

    // Move one letter name up or down the scale. Remove
    // the original accidental, account for crossing B/C, then use the
    // ornament's explicit accidental if present, otherwise the key signature.
    function neighbor(step, accidental) {
        const root = note.Pitch.FundamentalNote
        const [next, octave] = OSMD.Pitch.lineShiftFromNoteEnum(root, step)
        const natural = main - note.Pitch.AccidentalHalfTones - root + next + 12 * octave
        if (accidental !== OSMD.AccidentalEnum.NONE) {
            return natural + OSMD.Pitch.HalfTonesFromAccidental(accidental)
        }
        return natural + (key?.willAlterateNote(next) ? Math.sign(key.Key) : 0)
    }

    const up = neighbor(1, ornament.AccidentalAbove)
    const down = neighbor(-1, ornament.AccidentalBelow)
    const type = OSMD.OrnamentEnum
    switch (ornament.GetOrnament) {
        case type.Trill:
            const pairs = Math.max(1, Math.round(length * 2 / quarter))
            return Array.from({ length: pairs * 2 + 1 }, (_, i) => i % 2 ? up : main)
        case type.Mordent: return [main, down, main]
        case type.InvertedMordent: return [main, up, main]
        case type.Turn: return [up, main, down, main]
        case type.InvertedTurn: return [down, main, up, main]
        case type.DelayedTurn: return [main, up, main, down, main]
        case type.DelayedInvertedTurn: return [main, down, main, up, main]
        default: return [main]
    }
}

function playNote(midi, note, key, start, end, legato) {
    // All times here are absolute MIDI ticks or differences between ticks.
    // Delayed turns work backwards from release to leave the long note first.
    const pitches = ornamentPitches(note, key, end - start, midi.timeDivision)
    // Leave a small gap between articulated notes. Slurred notes connect.
    const release = legato ? end : end - Math.min(24, Math.floor((end - start) / 12))
    const type = note.ParentVoiceEntry.OrnamentContainer?.GetOrnament
    const delayed = type === OSMD.OrnamentEnum.DelayedTurn || type === OSMD.OrnamentEnum.DelayedInvertedTurn
    // Trills fill the note. Other ornaments leave the remaining time on the main pitch.
    const even = (release - start) / pitches.length
    const step = type === OSMD.OrnamentEnum.Trill ? even : Math.min(even, midi.timeDivision / 4)
    let onset = start
    for (const [i, value] of pitches.entries()) {
        const offset = delayed ? release - (pitches.length - 1 - i) * step : start + (i + 1) * step
        const stop = i === pitches.length - 1 ? release : Math.round(offset)
        // MIDI pairs a key press with a release. All melody notes use track 0,
        // channel 0 and a fixed attack velocity (strength) of 90 out of 127.
        midi.noteOn(onset, 0, 0, value, 90)
        midi.noteOff(stop, 0, 0, value)
        onset = stop
    }
}

/**
 * Walks the rendered score in playing order and builds two synchronized views.
 * Each frame is one cursor stop. It records the written notes, their start
 * tick and, after the tempo map is complete, their time in seconds.
 *
 * To diagnose a repeat, compare frames with midi.tracks[0].events. One
 * written note can appear in several frames, and a single frame can produce
 * several attacks (ornaments) or none (rests and continuing ties).
 * See test_endings_and_ornaments and test_slur_grace_and_trill in
 * test_player.py for examples of both timelines.
 */
export function performanceFor(osmd) {
    const midi = new MIDIBuilder({ initialTempo: osmd.Sheet.DefaultStartTempoInBpm || 120 })
    // OSMD measures lengths in whole notes. MIDI timeDivision is ticks per
    // quarter note. A quarter at 120 BPM lasts 0.5 seconds, but its tick
    // count stays the same at every tempo.
    const ticks = fraction => Math.round(fraction.RealValue * 4 * midi.timeDivision)
    const frames = []
    const slurs = new Set()
    const cursor = osmd.cursor
    cursor.hide()
    cursor.reset()
    let tempo = cursor.Iterator.CurrentBpm
    // Look up the written key even after jumping back across a key change.
    let key
    const keys = osmd.Sheet.SourceMeasures.map(measure => {
        key = measure.getKeyInstruction(0) || key
        return key
    })
    let end = 0
    while (!cursor.Iterator.EndReached) {
        const it = cursor.Iterator
        // CurrentSourceTimestamp jumps backwards at repeats. The enrolled
        // position keeps advancing through the selected ending on each pass.
        // CurrentMeasureIndex still refers to the written measure.
        const start = ticks(it.CurrentEnrolledTimestamp)
        if (it.CurrentBpm !== tempo) {
            tempo = it.CurrentBpm
            midi.setTempo(start, tempo)
        }
        const measureKey = keys[it.CurrentMeasureIndex]
        const notes = cursor.NotesUnderCursor()
        frames.push({ start, notes })
        const grace = notes.filter(n => n.IsGraceNote && n.Pitch)
        for (const note of notes) {
            if (note.IsGraceNote)
                continue
            const length = ticks(note.Length)
            end = Math.max(end, start + length)
            if (!note.Pitch || note.isRest())
                continue
            // A slur connects separate attacks. Its last note can release
            // normally, so remove the slur before computing that release.
            // This assumes a single melodic line with occasional chords.
            for (const slur of note.NoteSlurs) {
                if (slur.StartNote === note)
                    slurs.add(slur)
                if (slur.EndNote === note)
                    slurs.delete(slur)
            }
            // A tie sustains one pitch. Emit the whole chain at its first
            // note, retaining the later cursor stops for highlighting.
            const tie = note.NoteTie
            if (tie && tie.StartNote !== note)
                continue
            const duration = tie ? tie.Notes.reduce((sum, n) => sum + ticks(n.Length), 0) : length
            // Grace notes borrow at most a quarter of the main note.
            let onset = start
            for (const small of grace) {
                const step = Math.min(midi.timeDivision / 8, Math.floor(length / (4 * grace.length)))
                playNote(midi, small, measureKey, onset, onset + step, true)
                onset += step
            }
            playNote(midi, note, measureKey, onset, start + duration, slurs.size > 0)
        }
        cursor.next()
    }
    cursor.reset()
    midi.controllerChange(end, 0, 123, 0) // All notes off, including after trailing rests.
    // A long note's release may precede an earlier attack in the event list.
    // flush(true) sorts the events by tick and builds the tempo map used to
    // convert every frame to the sequencer's time in seconds.
    midi.flush(true)
    for (const frame of frames) frame.time = midi.midiTicksToSeconds(frame.start)
    return { midi, frames }
}

const assets = new URL("./synth/", import.meta.url)

// MIDI contains playing instructions. The SoundFont supplies the recorded
// instrument samples that the synthesizer uses to turn them into audio.
async function loadSoundfont(url) {
    const response = await fetch(url)
    if (!response.ok)
        throw new Error("Cannot load the soundfont")
    return response.arrayBuffer()
}

// Reuse the default samples across score changes. Discard a failed download
// so that pressing Play can retry it.
let defaultBank
function soundfont(url) {
    if (url)
        return loadSoundfont(url)
    defaultBank ??= loadSoundfont(new URL("sonivox.sf3", assets)).catch(error => {
        defaultBank = null
        throw error
    })
    return defaultBank
}

/**
 * Creates a sequencer for one preview. The sequencer schedules MIDI events
 * and the synthesizer produces audio in a browser AudioWorklet. The worklet
 * requires HTTPS or localhost. The caller owns and closes the AudioContext.
 *
 * For silent playback, check the worklet and sonivox.sf3 requests, then
 * synth.isReady, the songChange event and whether the context resumed.
 */
async function loadPlayer(context, midi, soundFontUrl, signal) {
    const worklet = new URL("spessasynth_processor.min.js", assets)
    const [bank] = await Promise.all([
        soundfont(soundFontUrl),
        context.audioWorklet.addModule(worklet)
    ])
    signal.throwIfAborted()
    const synth = new WorkletSynthesizer(context)
    synth.connect(context.destination)
    // SpessaSynth transfers ownership of the buffer to the worklet.
    await synth.soundBankManager.addSoundBank(bank.slice(0), "main")
    await synth.isReady
    signal.throwIfAborted()

    // Preserve leading rests so time zero matches the first score frame.
    const player = new Sequencer(synth, { skipToFirstNoteOn: false })
    // Loading is asynchronous. Register both outcomes before submitting
    // the MIDI bytes. "load" is our listener ID for each event type.
    await new Promise((resolve, reject) => {
        player.eventHandler.addEvent("songChange", "load", resolve)
        player.eventHandler.addEvent("midiError", "load", reject)
        player.loadNewSongList([{ binary: midi.writeMIDI() }])
    })
    return player
}

/**
 * Plays one rendered OSMD score. All positions are seconds at the written
 * tempo. Call toggle() from a user gesture and dispose() before replacing
 * the score. Playback requires HTTPS or localhost.
 *
 * Options:
 *   soundFontUrl: URL of the instrument bank. Defaults to SONiVOX.
 *   onPositionChange(time, elements): Current time and highlighted SVG notes.
 *   onPlayingChange(playing): Called on play, pause and end of score.
 *   onError(error): Audio setup failed. The next toggle retries setup.
 */
export class OsmdPlayer {
    #osmd
    #options
    #midi
    #frames
    #notes = new Map()
    #highlighted = []
    #position = 0
    #speed = 1
    #loop = false
    #previousBeat
    #context
    #sequencer
    #ready
    #timer
    #controller = new AbortController()
    #previousRender

    metronome = false

    constructor(osmd, options = {}) {
        const { midi, frames } = performanceFor(osmd)
        if (!midi.duration || !frames.length)
            throw new Error("No playable notes")
        this.#midi = midi
        this.#frames = frames
        this.#options = options
        this.#osmd = osmd
        this.#previousRender = osmd.OnRender
        this.#linkNotes()
        osmd.OnRender = event => {
            this.#previousRender?.call(osmd, event)
            this.#linkNotes()
            if (this.#highlighted.length)
                this.#show(this.#position)
        }
        this.#ready = this.#prepare()
    }

    get duration() {
        return this.#midi.duration
    }

    get playing() {
        return this.#timer !== undefined
    }

    set speed(rate) {
        this.#speed = rate
        if (this.#sequencer)
            this.#sequencer.playbackRate = rate
    }

    set loop(enabled) {
        this.#loop = enabled
        if (this.#sequencer)
            this.#sequencer.loopCount = enabled ? Infinity : 0
    }

    // OSMD replaces its SVG on resize. Repeats reuse the same drawing,
    // so a click takes us to the first occurrence of a written note.
    #linkNotes() {
        this.#unlinkNotes()
        for (const frame of this.#frames) {
            frame.elements = frame.notes.filter(n => !n.isRest()).map(n =>
                this.#osmd.rules.GNote(n)?.getSVGGElement()).filter(Boolean)
            for (const element of frame.elements) {
                if (this.#notes.has(element))
                    continue
                const click = () => this.seek(frame.time)
                this.#notes.set(element, click)
                element.classList.add("note")
                element.addEventListener("click", click)
            }
        }
    }

    #unlinkNotes() {
        for (const [element, click] of this.#notes) {
            element.removeEventListener("click", click)
            element.classList.remove("note", "playing")
        }
        this.#notes.clear()
    }

    #show(time) {
        this.#position = time
        const frame = this.#frames.findLast(step => step.time <= time) || this.#frames[0]
        if (frame.elements !== this.#highlighted) {
            for (const element of this.#highlighted)
                element.classList.remove("playing")
            for (const element of frame.elements)
                element.classList.add("playing")
            this.#highlighted = frame.elements
        }
        this.#options.onPositionChange?.(time, frame.elements)
    }

    seek(time) {
        this.#previousBeat = undefined
        if (this.#sequencer)
            this.#sequencer.currentTime = time
        this.#show(time)
    }

    // SpessaSynth schedules the music. Sample its clock for display and the
    // metronome. The sequencer already accounts for speed changes and loops.
    #follow() {
        const player = this.#sequencer
        const time = player.currentHighResolutionTime
        this.#show(time)
        if (!this.metronome)
            return
        // Click once per quarter note, following the written tempo changes.
        const midi = player.midiData
        const beat = Math.floor(midi.secondsToMIDITicks(time) / midi.timeDivision)
        if (beat === this.#previousBeat)
            return
        this.#previousBeat = beat
        // General MIDI percussion uses channel 10 (index 9). Key 37 is side stick.
        player.synth.noteOn(9, 37, 90)
        player.synth.noteOff(9, 37)
    }

    #pause() {
        clearInterval(this.#timer)
        this.#timer = undefined
        this.#sequencer.pause()
        this.#options.onPlayingChange?.(false)
    }

    async #prepare() {
        const { signal } = this.#controller
        try {
            this.#context = new AudioContext()
            const player = await loadPlayer(this.#context, this.#midi, this.#options.soundFontUrl, signal)
            signal.throwIfAborted()
            this.#sequencer = player
            player.eventHandler.addEvent("songEnded", "reset", () => {
                if (signal.aborted)
                    return
                this.#pause()
                this.seek(0)
            })
            // The user can adjust settings and seek while the bank loads.
            player.playbackRate = this.#speed
            player.loopCount = this.#loop ? Infinity : 0
            player.currentTime = this.#position
        } catch (error) {
            this.#fail(error)
        }
    }

    #fail(error) {
        if (this.#controller.signal.aborted)
            return
        this.#context?.close()
        this.#context = this.#sequencer = null
        this.#options.onError?.(error)
    }

    async toggle() {
        if (this.#controller.signal.aborted)
            return
        if (this.playing)
            return this.#pause()
        try {
            if (!this.#context)
                this.#ready = this.#prepare()
            // Resume during the user gesture, before waiting for the bank.
            await this.#context?.resume()
            await this.#ready
            if (!this.#sequencer || this.playing || this.#controller.signal.aborted)
                return
            if (this.#position >= this.duration)
                this.seek(0)
            this.#sequencer.play()
            this.#timer = setInterval(() => this.#follow(), 30)
            this.#options.onPlayingChange?.(true)
        } catch (error) {
            this.#fail(error)
        }
    }

    dispose() {
        if (this.#controller.signal.aborted)
            return
        this.#controller.abort()
        clearInterval(this.#timer)
        this.#timer = undefined
        this.#context?.close()
        this.#osmd.OnRender = this.#previousRender
        this.#unlinkNotes()
    }
}
