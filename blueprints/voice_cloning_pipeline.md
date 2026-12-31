# Voice creation and cloning, end to end

> Character presets (ffmpeg) vs XTTS zero-shot cloning;
> see also `blueprints/perception.md` for mic auto-detect. The packaged app
> ships Piper only: cloning and natural voices need a source install with the neural extra.

How ELI turns a short audio/video clip of *any* voice — a character, an actor, a
friend — into a usable ELI voice. Covers the full path from a dropped-in file to
spoken output, the two technologies involved, what they need, and the traps already met.

## The two voice technologies (don't confuse them)

ELI actually has **two** different ways to get a "character" voice (the packaged app ships the
first; the second needs a source install with the neural extra), and they trade off very
differently:

| | Character presets (`voice_fx.py`) | Voice cloning (`tts_xtts.py`) |
|---|---|---|
| Built-in styles | calm, robotic, energetic, synthetic, refined (and your own, from `DESIGN_VOICE`: a base voice + pitch/speed) | none — always from *your* clip |
| How it works | base Piper voice + an ffmpeg `-af` effect chain (pitch/speed/filters) | Coqui XTTS-v2 zero-shot cloning from a ~6–20s reference clip |
| Fidelity | an approximation / vibe | reproduces the actual voice characteristics |
| Cost | free, instant, always available | opt-in ~1.8GB neural model (source install), on CUDA when the installed torch has it |
| Covers characters with no preset (Cartman, Vader, …) | no | yes |

Cloning a reference clip **you have rights to use** will sound closer than a
built-in ffmpeg preset — presets exist so *something* is available with zero
extra install; cloning is the accurate path for a specific timbre.

## End-to-end flow

```
 user: "create a voice called vader from vader_clip.mp4"
   │        (or Settings ▸ Runtime ▸ "VOICE / TTS" ▸ drop-zone)
   ▼
 router_enhanced.py  (voice.create pattern)
   regex: (voice|clone) + (creat|make|build|clone|generat|record)
        + a media extension OR "from/using/out of/with … recording/audio/clip/sample/file/voice"
          OR "my/this/the recording/audio/clip/sample/voice"
   extracts (_voice_clip_args): file = a .wav/.mp3/.mp4/.m4a/.ogg/.flac/.aac/.webm path, quoted, or from
     a path root (~, /, ./, a drive) to its extension, spaces and all, or one word; name = what follows
     called/named/call it/name it (or "as"), up to the next joining word (from, using, and …)
   ──► {action: CREATE_VOICE, args: {name, file}}
   ▼
 executor_enhanced.py  CREATE_VOICE handler
   resolves ~ in the path, checks the file exists; no name → the file's own name
   ──► tts_xtts.add_clone(name, path)
   ▼
 tts_xtts.add_clone()                                    (offline, no TTS needed)
   ffmpeg -i <clip> -ac 1 -ar 22050 <ref.wav>   (mono/22.05kHz — any container, audio-only too;
                                                 without ffmpeg only a .wav is taken, as it is)
   registry write: <config dir>/voices/clones.json   { name: {ref_wav, language, desc} }
   reference clip stored:                             <models dir>/voice_profiles/<name>.wav
   ──► {ok: true, name, id: "clone:<name>", ref_wav, synth_ready: xtts_available()}
   ▼
 executor sets it active: tts_router.set_active_voice("clone:<name>")
   replies: "Created the voice '<name>' … set it active."
            (+ a note if the neural extra isn't installed yet)

 ── later, any time ELI speaks ──

 tts_router.synthesize_wav(text, voice)
   voice startswith "clone:" ──► tts_xtts.synthesize_wav(text, name)
       _patch_transformers_compat()            (see "Traps" below)
       os.environ["COQUI_TOS_AGREED"] = "1"    (see "Traps" below)
       _get_model()  lazy-loads XTTS-v2 once (~1.8GB, one-time download; cuda when this torch
                     build has CUDA, else cpu; ELI_XTTS_DEVICE=cpu keeps it on the processor)
       model.tts_to_file(text, speaker_wav=ref.wav, language, file_path=tmp.wav)
       ──► WAV bytes
   None returned at ANY step ──► caller falls back to the Piper default voice (en_US-amy-medium),
       logged once and shown in Settings ▸ Audio (never goes silent; CREATE_VOICE's own
       confirmation message says so up front)
```

## Files involved

| File | Role |
|---|---|
| `eli/execution/router_enhanced.py` | `voice.create` pattern → `CREATE_VOICE`, `_voice_clip_args` reads the file and the name |
| `eli/execution/executor_enhanced.py` | `CREATE_VOICE` handler → `add_clone` → sets active voice |
| `eli/perception/tts_xtts.py` | registry (`add_clone`/`get_clone`/`list_clones`/`delete_clone`), synthesis (`synthesize_wav`, `synthesize_natural_wav`), availability (`xtts_available`, `natural_available`) |
| `eli/perception/tts_router.py` | `synthesize_wav()` dispatches `clone:`/`natural:`/`char:`/plain Piper by prefix |
| `eli/perception/voice_fx.py` | the *other* path — ffmpeg character presets, unrelated dependency-wise |
| `<config dir>/voices/clones.json` | clone registry (name → reference wav path, language, description) |
| `<models dir>/voice_profiles/<name>.wav` | the normalised 22.05kHz mono reference clip per clone |

`<config dir>` and `<models dir>` are `config/` and `models/` in a source checkout
(`core/paths.py`: `config_dir()`, `models_dir()`).

## Dependency stack

The optional extra is declared three ways in `pyproject.toml` (`clone`, `natural`,
`voice` — all aliases for the same thing, worded for whichever the user searches):

```
clone   = ["torch>=2.0", "torchaudio", "torchcodec", "coqui-tts>=0.24", "transformers>=4.40,<5"]
natural = ["torch>=2.0", "torchaudio", "torchcodec", "coqui-tts>=0.24", "transformers>=4.40,<5"]
voice   = ["torch>=2.0", "torchaudio", "torchcodec", "coqui-tts>=0.24", "transformers>=4.40,<5"]
```

The torch trio is declared explicitly: `coqui-tts` does **not** declare
torch/torchaudio/torchcodec itself, but imports all three at load time. `transformers` is held
below 5 because `import TTS` must work unaided where no runtime shim applies (a build's
isolated submodule collection; see *Traps* below). The rest of the stack is on transformers
5.x (`requirements.txt` pins 5.6.2, `requirements.lock.txt` 5.8.1), so the two cannot both be
satisfied in one environment.

Installed from the repo root as `pip install -e ".[natural]"` (**not**
`pip install "eli-v2.0[natural]"` — that string only resolves once the project
itself is installed; it isn't published to PyPI under that name). On a box that
already has `torch`+CUDA for the main model, only the delta installs.

### Not in the shipped app

The XTTS-v2 engine is in no release build: the packaged app's voice engine is Piper, and
`OPTIONAL_EXTRAS` in `.github/workflows/release.yml` is `image` alone. A bundle has to carry a
CPU-only PyTorch (a CUDA one is over GitHub's 2 GiB limit for one file), and on the processor XTTS is
far too slow to speak with. The weights (about 1.8 GB) are never bundled either: they download on
first use, which needs the network switch on.

When the engine is absent the voice still registers, but synthesis falls back to
Piper — and that fallback is now **visible** rather than silent: `tts_router`
records what was requested and why it failed, logs it once per change, and the
Settings ▸ Audio panel shows a `NOT IN USE` line naming the voice that is
actually speaking. See `neural_fallback_state()`.

## Traps

1. **Install it into the checkout, with `-e`.** `pip install ".[natural]"` without `-e` puts a frozen copy
   of ELI into site-packages, and that copy is what then starts.
2. **`coqui-tts` imports a function `transformers` 5 removed** (`isin_mps_friendly`).
   `tts_xtts._patch_transformers_compat()` puts it back as plain `torch.isin()` before the model is
   loaded and before availability is asked. The extras ask for `transformers` below 5; the shim serves
   an environment that keeps 5.x.
3. **`torchaudio` and `torchcodec` must match the installed PyTorch.** Take them from the same PyTorch
   index as `torch` itself.
4. **The first download asks a question on a terminal** that ELI's window does not have
   (`ModelManager` asks for the licence). ELI answers it with the non-commercial licence, by setting
   `COQUI_TOS_AGREED=1` before `TTS` is imported.
5. **Check the clone, not the sound.** The router falls back to Piper when XTTS fails, so a broken
   clone still speaks. `tts_xtts.synthesize_wav` returns nothing on a failure, and
   Settings ▸ Audio says `NOT IN USE`.

## Licensing note

XTTS-v2 is Coqui's model under the **CPML (Coqui Public Model License)** —
non-commercial personal use, which is exactly what this feature is for (a local,
personal voice, never redistributed by ELI). ELI answers the model's licence prompt with the
non-commercial CPML on the user's behalf when it first downloads the weights
(`COQUI_TOS_AGREED=1`, see *Traps* above). ELI's own code is under the GNU AGPL 3.0 from
v2.5.43; that does not extend to the model, whose terms stay the CPML's. A commercial deployment
would need a paid licence from Coqui directly; that is a deployment decision, not something
this pipeline enforces.

## Known limitations

- First clone/natural use on a fresh install downloads ~1.8GB — no progress UI
  wired into the GUI yet beyond the console `tqdm` bar; a user driving this from
  chat/voice sees no feedback during the download.
- `synthesize_wav`/`synthesize_natural_wav` load the model once into the *same*
  process as the main GGUF model (on its GPU when torch has CUDA) and keep it there —
  no VRAM budget coordination between the two the way vision hot-swap has
  (`gguf_inference._LLM_CALL_LOCK`), and the load planner sets nothing aside for it:
  XTTS takes whatever the language model's plan left free. Worth revisiting for 8GB
  targets if natural/clone voices see real usage there.
- No per-clone quality/duration validation on the reference clip — a 1-second or
  very noisy clip is accepted and will simply clone poorly rather than being
  rejected up front.
