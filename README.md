# Loomtone

Describe a song and Loomtone composes it. Give it a blog post and it becomes a two-presenter podcast episode, with theme music Loomtone wrote for it.

It composes, synthesises, and (on a Mac) speaks on your own computer, so it needs no API keys. Two online services can be switched on if you want them.

## Songs

- **Reads your description.** Style, mood, key, tempo, length and parts to leave out: `slow lofi in D minor, 40 seconds, no bass`.
- **Shows the arrangement.** Melody, chords, bass and drums run across the sections. Click a cell to switch a part on or off, or change how many bars a section lasts.
- **Rewrites one part at a time.** "New take" gives you a different melody, bassline or beat and leaves the rest alone.
- **Keeps every version.** Tracks are saved in a local library you can star, rename and reopen.
- **Exports properly.** WAV audio, MIDI for any music software, and separate WAV files for each part.

Styles: lofi, synthwave, house, ambient, cinematic, chiptune.

## Podcasts

1. Paste a blog link, or the article text if the site blocks automatic reading.
2. Loomtone writes a script for two presenters. Without an OpenAI key it picks out the key sentences; with one, it writes a conversation.
3. Edit any line, switch who says it, and choose the voices and music style.
4. Record. The episode has a theme at each end, quiet music under the voices, and a transcript you can click to jump around.

Free voices need a Mac. On other systems, add an OpenAI key. Episodes can be about 13 minutes long. Only publish episodes made from posts you wrote or have permission to use.

## Run it

Needs Python 3.11 or newer.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m loomtone
```

Then open http://127.0.0.1:8765.

## Optional online services

Copy `.env.example` to `.env` and add either key, then restart.

| Key | What it adds |
| --- | --- |
| `OPENAI_API_KEY` | A language model arranges songs and writes podcast scripts, and OpenAI voices become available. If arranging or writing fails, the built-in version takes over. |
| `MODELSLAB_API_KEY` | A "Cloud render" button that sends your description to ModelsLab and saves the audio it returns. |

Both services charge for use. ModelsLab receives your song description; OpenAI receives descriptions, articles and scripts.

## How it works

```
description -> plan.py -> TrackPlan -> compose.py -> notes -> synth.py -> audio
               (or ai.py)                                  -> midi.py  -> MIDI
```

A `TrackPlan` holds a seed, so the same plan always produces the same track. That is why the library can rebuild MIDI and separate parts on demand instead of storing them.

```
article.py -> script.py -> your edits -> voice.py -> episode.py (mixes in music from synth.py) -> MP3
```

## Tests

```bash
.venv/bin/python -m pytest
```

## Credits

The idea started from the ModelsLab music generator tutorial in [awesome-llm-apps](https://github.com/Shubhamsaboo/awesome-llm-apps). Loomtone is a separate implementation with its own composer, synthesiser, server and interface.
