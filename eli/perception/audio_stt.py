"""
ELI Audio STT — safer, dependency-aware version.

Exports:
- get_audio_stt()
- start_audio_listening(callback=None)
- stop_audio_listening()
- listen_for_command(timeout=5)

Key fixes:
- Bare wake word arms a guarded-command window instead of being emitted as chat
- Guarded commands (open/run/delete/etc.) require wake word unless wake is disabled
- Safe direct commands (pause/play/volume/etc.) work without wake word
- Short ambient garbage is ignored instead of being forwarded into the LLM
- Repeated phrase collapse for cases like: "open spotify open spotify open spotify"
- Single listener thread / single microphone context; no nested microphone reuse
- Clear diagnostics when SpeechRecognition / PyAudio are unavailable
"""
from __future__ import annotations

import os

# libpulse reads PULSE_SOURCE, not ELI_MIC_PULSE_SOURCE — map early so frozen
# builds and v2.3.30 docs that used the ELI_* name still work.
_ps = os.environ.get("ELI_MIC_PULSE_SOURCE", "").strip()
if _ps and not os.environ.get("PULSE_SOURCE", "").strip():
    os.environ["PULSE_SOURCE"] = _ps

import atexit
import queue
import re
import shutil
import subprocess
import threading
import time
from typing import Callable, Optional

# numpy is required by the acoustic wake-word scoring and tone classification
# paths; guarded so a missing numpy degrades those features instead of
# breaking STT entirely (their call sites already catch exceptions).
try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None


# When the wake word is heard, lower playback volume while the user speaks the command, restore
# it after dispatch, and suppress the assistant/media echo the mic hears afterwards. Doesn't
# change mic device selection, the STT backend (Whisper, Google, Vosk), sample rate or
# recognizer model.

import os as _eli_os
import re as _eli_re
import subprocess as _eli_subprocess
_ELI_ECHO_GATE_DEFAULT_S = float(_eli_os.environ.get("ELI_STT_POST_COMMAND_ECHO_GATE", "0.5"))
_ELI_DUCK_LEVEL = _eli_os.environ.get("ELI_WAKE_DUCK_LEVEL", "18%")
_ELI_DUCK_ENABLED = _eli_os.environ.get("ELI_WAKE_DUCK_ENABLED", "1") != "0"


def _eli_run_quiet(argv, timeout=1.5):
    try:
        cp = _eli_subprocess.run(
            argv,
            stdout=_eli_subprocess.PIPE,
            stderr=_eli_subprocess.PIPE,
            text=True,
            timeout=timeout,
            check=False,
        )
        return cp.returncode == 0, (cp.stdout or cp.stderr or "").strip()
    except Exception as exc:
        return False, str(exc)


def _eli_get_sink_volume_snapshot():
    # Prefer wpctl because your system is PipeWire.
    ok, out = _eli_run_quiet(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=1.0)
    if ok and out:
        return ("wpctl", out)

    ok, out = _eli_run_quiet(["pactl", "get-sink-volume", "@DEFAULT_SINK@"], timeout=1.0)
    if ok and out:
        return ("pactl", out)

    # Windows / macOS / Linux without wpctl+pactl — use platform_compat.
    try:
        from eli.utils import platform_compat as _pc
        vol = _pc.get_volume()
        if vol is not None:
            return ("platform", str(int(vol)))
    except Exception:
        log.debug("[AUDIO_DUCK] platform volume snapshot unavailable", exc_info=True)

    return None


def _eli_parse_wpctl_volume(snapshot):
    # Example: "Volume: 0.65" or "Volume: 0.65 [MUTED]"
    if not snapshot:
        return None
    m = _eli_re.search(r"Volume:\s*([0-9.]+)", str(snapshot))
    if not m:
        return None
    try:
        return float(m.group(1))
    except Exception:
        return None


def _eli_duck_output():
    if not _ELI_DUCK_ENABLED:
        return None

    snap = _eli_get_sink_volume_snapshot()

    if snap and snap[0] == "wpctl":
        _eli_run_quiet(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", _ELI_DUCK_LEVEL], timeout=1.0)
        log.debug(f"[AUDIO_DUCK] ducked output to {_ELI_DUCK_LEVEL}; snapshot={snap[1]!r}")
        return snap

    if snap and snap[0] == "pactl":
        _eli_run_quiet(["pactl", "set-sink-volume", "@DEFAULT_SINK@", _ELI_DUCK_LEVEL], timeout=1.0)
        log.debug(f"[AUDIO_DUCK] ducked output to {_ELI_DUCK_LEVEL}; snapshot=pactl")
        return snap

    if snap and snap[0] == "platform":
        try:
            from eli.utils import platform_compat as _pc
            # Match the ~18% spirit of _ELI_DUCK_LEVEL on a 0-100 scale.
            target = max(5, min(30, int(str(_ELI_DUCK_LEVEL).rstrip("%") or "18")))
            if _pc.set_volume(target):
                log.debug(f"[AUDIO_DUCK] platform volume ducked to {target}; snapshot={snap[1]!r}")
                return snap
        except Exception:
            log.debug("[AUDIO_DUCK] platform duck failed", exc_info=True)

    return None


def _eli_restore_output(snapshot):
    if not snapshot:
        return

    backend, raw = snapshot

    if backend == "wpctl":
        vol = _eli_parse_wpctl_volume(raw)
        if vol is not None:
            _eli_run_quiet(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", str(vol)], timeout=1.0)
            log.debug(f"[AUDIO_DUCK] restored output volume to {vol}")
        return

    if backend == "platform":
        try:
            from eli.utils import platform_compat as _pc
            _pc.set_volume(int(raw))
            log.debug(f"[AUDIO_DUCK] restored platform volume to {raw}")
        except Exception:
            log.debug("[AUDIO_DUCK] platform restore failed", exc_info=True)
        return

    # pactl output is messier. Avoid unsafe parsing. Best effort only.
    log.debug("[AUDIO_DUCK] pactl restore snapshot present; wpctl restore unavailable")


_MEDIA_DUCKED = False
_MEDIA_DUCK_LOCK = threading.Lock()


def _media_duck_enabled() -> bool:
    return os.environ.get("ELI_MEDIA_DUCK", "1").strip().lower() not in ("0", "false", "no", "off")


def media_player_duck_pause() -> None:
    """Pause the active MPRIS player while ELI listens (Linux desktop media)."""
    global _MEDIA_DUCKED
    if not _media_duck_enabled():
        return
    with _MEDIA_DUCK_LOCK:
        if _MEDIA_DUCKED:
            return
        try:
            from eli.integrations.mpris.playerctl_backend import get_player_status, pause
            st = get_player_status()
            if isinstance(st, dict) and st.get("ok") and str(st.get("status", "")).lower() == "playing":
                pause(st.get("player"))
                _MEDIA_DUCKED = True
                log.debug("[AUDIO_DUCK] paused active media player for wake-word listen")
        except Exception:
            log.debug("[AUDIO_DUCK] media player pause skipped", exc_info=True)


def media_player_duck_resume() -> None:
    """Resume media paused by media_player_duck_pause()."""
    global _MEDIA_DUCKED
    if not _media_duck_enabled():
        return
    with _MEDIA_DUCK_LOCK:
        if not _MEDIA_DUCKED:
            return
        try:
            from eli.integrations.mpris.playerctl_backend import play
            play(None)
            log.debug("[AUDIO_DUCK] resumed paused media player")
        except Exception:
            log.debug("[AUDIO_DUCK] media player resume skipped", exc_info=True)
        finally:
            _MEDIA_DUCKED = False


def _eli_restore_duck(snapshot) -> None:
    """Restore system volume and any paused media after a wake-word listen window."""
    media_player_duck_resume()
    if snapshot:
        _eli_restore_output(snapshot)


def _eli_echo_like_assistant_output(text):
    t = _eli_re.sub(r"\s+", " ", str(text or "").lower()).strip(" .,!?:;")
    if not t:
        return False

    # These are not normal user commands. They are typical assistant/TTS echo.
    echo_prefixes = (
        "yes i can help",
        "i can help you",
        "to help you",
        "to help you out",
        "based on our recent conversation",
        "here's why",
        "heres why",
        "it seems that",
        "it seems you're",
        "it seems you are",
        "the user asked me",
        "the user is asking",
        "the user is referring",
        "let's start with",
        "lets start with",
        "as for spotify",
        "i hope this information",
        "if that doesn't help",
        "if that doesnt help",
        "open your web browser",
        "search for the artist",
        "once you've found",
        "once you found",
        "click the play button",
    )

    if any(t.startswith(x) for x in echo_prefixes):
        return True

    # Long instructional fragments captured from ELI output.
    if len(t.split()) >= 12 and any(x in t for x in (
        "open your web browser",
        "click the play button",
        "search for",
        "i hope this",
        "let me know",
        "recent conversation",
    )):
        return True

    return False


# Silence ALSA/Jack/PulseAudio stderr noise during microphone init
import ctypes
import ctypes.util

from eli.utils.log import get_logger
log = get_logger(__name__)

try:
    _libc = ctypes.CDLL(ctypes.util.find_library("c"))
    _devnull_fd = os.open(os.devnull, os.O_WRONLY)
    _saved_stderr = os.dup(2)
    def _suppress_alsa():
        os.dup2(_devnull_fd, 2)
    def _restore_stderr():
        os.dup2(_saved_stderr, 2)
except Exception:
    def _suppress_alsa(): pass
    def _restore_stderr(): pass

try:
    import speech_recognition as sr  # type: ignore
    _SR_IMPORT_ERROR: Optional[Exception] = None
except Exception as e:  # pragma: no cover
    sr = None
    _SR_IMPORT_ERROR = e

WAKE_WORDS = [
    "hey eli", "hey computer", "eli", "computer",
]


_ECHO_CANCEL_MODULE_ID: Optional[str] = None


def _unload_echo_cancel() -> None:
    """Unload module-echo-cancel, but only if WE loaded it."""
    from eli.utils import platform_compat as _pc
    if not _pc.LINUX:
        return
    global _ECHO_CANCEL_MODULE_ID
    mod = _ECHO_CANCEL_MODULE_ID
    if not mod:
        return
    _ECHO_CANCEL_MODULE_ID = None
    try:
        subprocess.run(["pactl", "unload-module", mod], capture_output=True, timeout=5)
        log.debug(f"[AUDIO_AEC] unloaded module-echo-cancel ({mod})")
    except Exception:
        log.debug("[AUDIO_AEC] unload failed", exc_info=True)


def ensure_echo_cancel() -> bool:
    """Load PulseAudio/PipeWire acoustic echo cancellation so speaker output is
    subtracted from the mic signal.

    This is the only real remedy for speaker bleed. Raising the energy threshold (see
    _adapt_threshold_to_noise) stops the drowning loop and keeps ELI diagnosable, but
    it cannot let you talk *over* loud music — AEC can, because it removes the known
    playback signal instead of trying to out-shout it.

    OFF by default, despite a long-standing comment in this file asserting it was
    "active via module-echo-cancel in the launcher" — no such launcher code has ever
    existed, so every threshold decision here was tuned against noise cancellation
    that was not running. It stays opt-in because loading the module rewires the
    system's default source and sink: getting that wrong costs the user all audio,
    which is a worse failure than the one being fixed. Set ELI_STT_ECHO_CANCEL=1.

    Idempotent, reversible (unloaded at exit if we loaded it), and a no-op wherever
    pactl is unavailable. Returns True when AEC is active.
    """
    global _ECHO_CANCEL_MODULE_ID
    from eli.utils import platform_compat as _pc
    if not _pc.LINUX:
        return False
    if os.environ.get("ELI_STT_ECHO_CANCEL", "0").lower() not in ("1", "true", "yes", "on"):
        return False
    if not shutil.which("pactl"):
        log.debug("[AUDIO_AEC] pactl unavailable — echo cancellation not possible")
        return False
    try:
        listed = subprocess.run(["pactl", "list", "short", "modules"],
                                capture_output=True, text=True, timeout=5)
        if "module-echo-cancel" in (listed.stdout or ""):
            log.debug("[AUDIO_AEC] echo cancellation already active — leaving it alone")
            return True
        loaded = subprocess.run(
            ["pactl", "load-module", "module-echo-cancel",
             "aec_method=webrtc",
             "source_name=eli_echo_cancelled",
             "use_master_format=1"],
            capture_output=True, text=True, timeout=10,
        )
        mod = (loaded.stdout or "").strip()
        if loaded.returncode != 0 or not mod.isdigit():
            log.warning(
                f"[AUDIO_AEC] could not load module-echo-cancel: "
                f"{(loaded.stderr or '').strip() or 'unknown error'}"
            )
            return False
        _ECHO_CANCEL_MODULE_ID = mod
        atexit.register(_unload_echo_cancel)
        log.info(f"[AUDIO_AEC] echo cancellation active (module {mod}) — speaker bleed "
                 f"is now subtracted from the mic")
        return True
    except Exception:
        log.debug("[AUDIO_AEC] echo-cancel setup failed", exc_info=True)
        return False


def _merge_custom_wake_words() -> None:
    """Fold any user-configured custom wake phrase(s) into WAKE_WORDS so the
    transcription matcher recognises them too (the acoustic model is trained on
    them separately). Safe/no-op if none configured."""
    try:
        from eli.perception import wakeword as _ww
        for p in _ww.get_wake_phrases():
            p = str(p).strip().lower()
            if p and p not in WAKE_WORDS:
                WAKE_WORDS.append(p)
    except Exception:
        log.debug("suppressed exception", exc_info=True)


def primary_wake_word() -> str:
    """The phrase to inject when the acoustic detector fires — the user's custom
    wake word if set, else the default."""
    try:
        from eli.perception import wakeword as _ww
        ph = _ww.get_wake_phrases()
        if ph:
            return ph[0]
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    return "computer"

SAFE_DIRECT_COMMANDS = {
    "play", "pause", "resume", "stop",
    "next", "previous", "skip", "back",
    "next song", "previous song", "next track", "previous track",
    "mute", "unmute",
    "volume up", "volume down",
    "turn volume up", "turn volume down",
    "increase volume", "decrease volume",
    "louder", "quieter",
}

GUARDED_PREFIXES = (
    "open ", "launch ", "start ", "run ", "execute ",
    "close ", "quit ", "kill ", "stop process ",
    "delete ", "remove ", "rm ", "move ", "copy ", "rename ",
    "mkdir ", "create folder", "create directory",
    "open folder", "open directory", "browse ",
    "go to ", "change directory", "cd ",
    "install ", "uninstall ", "sudo ",
    "shutdown", "reboot", "power off",
    "open browser", "open chrome", "open firefox",
    "open settings", "open spotify", "open terminal",
)

GUARDED_EXACT = {
    "settings", "spotify", "terminal", "browser", "chrome", "firefox",
}

DUCK_LEVEL = os.environ.get("ELI_STT_DUCK_LEVEL", "15%")
RESTORE_DELAY_S = float(os.environ.get("ELI_STT_RESTORE_DELAY", "0.20"))
MAIN_TIMEOUT = float(os.environ.get("ELI_STT_MAIN_TIMEOUT", "1.2"))
ARMED_MAIN_TIMEOUT = float(os.environ.get("ELI_STT_ARMED_MAIN_TIMEOUT", "4.0"))
PHRASE_TIME_LIMIT = float(os.environ.get("ELI_STT_PHRASE_TIME_LIMIT", "6.0"))
WAKE_ARM_TIMEOUT = float(os.environ.get("ELI_STT_WAKE_ARM_TIMEOUT", "18.0"))
# Shorter pause when unarmed — wake word is one word, safe-direct is 1-3 words.
# 0.20s of silence is enough to know a short command ended.
UNARMED_PAUSE_S = float(os.environ.get("ELI_STT_UNARMED_PAUSE", "0.20"))
WAKE_DEBOUNCE_S = float(os.environ.get("ELI_STT_WAKE_DEBOUNCE", "0.7"))
ELI_DISABLE_WAKE_WORD = os.environ.get("ELI_DISABLE_WAKE_WORD", "0").lower() in ("1", "true", "yes", "on")
def _allow_direct_chat() -> bool:
    """Runtime check so the GUI can flip ELI_STT_ALLOW_DIRECT_CHAT without a restart."""
    return os.environ.get("ELI_STT_ALLOW_DIRECT_CHAT", "0").lower() in ("1", "true", "yes", "on")

ALLOW_DIRECT_CHAT_WITHOUT_WAKE = _allow_direct_chat()  # kept for backwards compat
MIN_DIRECT_CHAT_WORDS = int(os.environ.get("ELI_STT_MIN_DIRECT_CHAT_WORDS", "2"))

# Most-recently-created STT instance, so a chat action (WAKE_ENROLL) can drive
# wake-word enrollment through the already-running mic loop (no second device).
_ACTIVE_STT = None


def get_active_stt():
    return _ACTIVE_STT


def _require_running_stt():
    stt = _ACTIVE_STT
    if stt is None or not getattr(stt, "is_listening", False):
        return None
    return stt


def begin_wake_enrollment(n: int = 5) -> dict:
    """Capture `n` real-mic samples of the user saying the WAKE WORD, then retrain the
    wake model on their voice. (Standalone re-tune; the full 'train my voice' flow
    below also does this.)"""
    stt = _require_running_stt()
    if stt is None:
        return {"ok": False, "error": "the microphone is not running — enable voice first, then try again"}
    from eli.perception import wakeword as _ww
    ph = (_ww.get_wake_phrases() or ["computer"])[0]
    _sink = lambda pcm, sr: _ww.save_enrollment_clip(pcm, sr=sr)

    def _done():
        try:
            r = _ww.train_model()
            stt._speak_prompt("Your wake word is trained and ready."
                              if r.get("ok") else "Wake-word training could not finish.")
        except Exception:
            log.debug("suppressed exception", exc_info=True)

    n = max(1, min(20, int(n)))
    steps = [{"prompt": (f"Say your wake word, {ph}." if i == 0 else f"{ph}, again."),
              "sink": _sink} for i in range(n)]
    stt.begin_capture_script(steps, _done,
                             prompt_start=f"Let's tune your wake word to your voice — {n} times, pausing between each.")
    return {"ok": True, "samples": n,
            "message": f"Listening — say \"{ph}\" {n} times (pause between each); I'll retrain automatically."}


# Emotion prompts: the user says the SAME neutral line in each feeling, so the
# classifier learns prosody (not words). Extend by adding to voice_profile.EMOTIONS
# + a line here. The first rep of each gives the full cue; reps say "again".
_EMOTION_CUES = {
    "neutral": "In your normal voice, say: the meeting is at noon.",
    "happy":   "Now happily, like good news: the meeting is at noon!",
    "angry":   "Now annoyed, irritated: the meeting is at noon.",
    "excited": "Now excited and energetic: the meeting is at noon!",
    "sad":     "Now sadly, low and flat: the meeting is at noon.",
}


def begin_voice_training(per_emotion: int = 2, wake_reps: int = 3) -> dict:
    """Unified setup: capture wake-word reps (→ wake model) AND labelled-emotion samples
    (→ the tone/emotion classifier + voice baseline), in one guided session. This is
    what 'train my voice' runs. Modules stay separate; the user does one flow."""
    stt = _require_running_stt()
    if stt is None:
        return {"ok": False, "error": "the microphone is not running — enable voice first, then try again"}
    from eli.perception import wakeword as _ww
    from eli.perception import voice_profile as _vp
    ph = (_ww.get_wake_phrases() or ["computer"])[0]

    steps = []
    _wake_sink = lambda pcm, sr: _ww.save_enrollment_clip(pcm, sr=sr)
    for i in range(max(0, int(wake_reps))):
        steps.append({"prompt": (f"First, your wake word — say {ph}." if i == 0 else f"{ph}, again."),
                      "sink": _wake_sink})

    def _emo_sink(emo):
        def _s(pcm, sr):
            _vp.add_labelled_sample(pcm, sr, emo)
            if emo == "neutral":
                _vp.add_sample(pcm, sr)          # neutral also seeds the voice baseline
        return _s

    for emo in _vp.EMOTIONS:
        for j in range(max(1, int(per_emotion))):
            steps.append({"prompt": (_EMOTION_CUES.get(emo, f"Say it {emo}.") if j == 0
                                     else "Again, same feeling."),
                          "sink": _emo_sink(emo)})

    def _done():
        try:
            _ww.train_model()
            r = _vp.build_profile()              # baseline + emotion classifier
            ok = bool(r.get("ok")) and bool((r.get("emotion_model") or {}).get("ok"))
            stt._speak_prompt("Done — I've learned your wake word, your voice, and your tone."
                              if ok else "Voice setup finished — wake word and baseline are set.")
        except Exception:
            log.debug("suppressed exception", exc_info=True)

    stt.begin_capture_script(steps, _done,
                             prompt_start=("Let's set up your voice. I'll cue you each time — "
                                           "speak right after each prompt."))
    return {"ok": True, "samples": len(steps), "emotions": list(_vp.EMOTIONS),
            "message": (f"Voice setup started ({len(steps)} short prompts): your wake word, then "
                        f"the same line said neutral / happy / angry / excited / sad so I learn "
                        f"your tone. Just follow the cues.")}

# Hard override: require wake word for ALL safe-direct commands regardless of media state.
# Default off — media-aware gating in classify() handles the speaker-bleed case dynamically.
# Set ELI_STT_REQUIRE_WAKE_FOR_SAFE_DIRECT=1 to force wake word even in silence.
REQUIRE_WAKE_FOR_SAFE_DIRECT = os.environ.get(
    "ELI_STT_REQUIRE_WAKE_FOR_SAFE_DIRECT", "0"
).lower() in ("1", "true", "yes", "on")

# Per-cycle ambient chatter ("Listening...", "Heard ...", "ignored — no wake word", echo/music
# drops) floods the CLI and buries real logs. Hidden unless ELI_STT_VERBOSE=1; real
# command-lifecycle events (wake word detected, Command, armed) always show.
_STT_VERBOSE = os.environ.get("ELI_STT_VERBOSE", "0").lower() in ("1", "true", "yes", "on")

# Runtime noise adaptation. Deliberately not gated on ELI_STT_CALIBRATE: that means "measure ambient
# at startup", and people turn it off because a noisy launch gave a wild reading. Coupling them
# disabled adaptation for exactly the setups that need it.
_STT_ADAPTIVE = os.environ.get("ELI_STT_ADAPTIVE", "1").lower() not in ("0", "false", "no", "off")
# Ceiling for the noise-driven lift. Separate from ELI_STT_CAL_CAP (2000): that caps a
# STARTUP ambient reading, whereas real speaker bleed measures ~8000 RMS, so a 2000 cap
# could never gate it out and the mic would stay drowned.
_STT_ADAPTIVE_CAP = float(os.environ.get("ELI_STT_ADAPTIVE_CAP", "12000"))
# Consecutive drowned cycles before lifting the gate — one long noise capture can just
# be a door slamming; three in a row is a room that is not going to get quiet by itself.
_STT_NOISE_STUCK_CYCLES = int(os.environ.get("ELI_STT_NOISE_STUCK_CYCLES", "3"))


def _vprint(*a, **k):
    if _STT_VERBOSE:
        print(*a, **k)



def _cleanup(text: str) -> str:
    t = (text or "").strip().lower()
    t = re.sub(r"[^\w\s'%-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    prefixes = ["comma", "please", "could you", "can you", "would you", "will you", "hey", "okay", "ok"]
    for p in prefixes:
        if t.startswith(p + " "):
            t = t[len(p) + 1:].strip()
    return re.sub(r"^[,\s\-:;.]+", "", t).strip()


def _normalize_transcript(text: str) -> str:
    """Whitespace + case normalisation for chat display; keeps . ? ! , ; :"""
    t = (text or "").strip().lower()
    return re.sub(r"\s+", " ", t).strip()


def _collapse_repeated_phrase(text: str, *, strip_punctuation: bool = True) -> str:
    t = _cleanup(text) if strip_punctuation else _normalize_transcript(text)
    words = t.split()
    n = len(words)
    if n < 2:
        return t

    # Whole-phrase repetition (e.g. "pause pause pause" → "pause")
    for size in range(1, min(5, n // 2) + 1):
        chunk = words[:size]
        i = 0
        reps = 0
        while i + size <= n and words[i:i + size] == chunk:
            reps += 1
            i += size
        if reps >= 2 and i == n:
            return " ".join(chunk)

    # Leading-loop bleed: "X X X Y" where X repeats 3+ times then a tail follows.
    # Almost always music/speaker bleed picking up a chorus + a different snippet.
    # Drop the repeated portion; keep the tail (it's most likely the real command).
    for size in range(1, min(4, n // 3) + 1):
        chunk = words[:size]
        i = 0
        reps = 0
        while i + size <= n and words[i:i + size] == chunk:
            reps += 1
            i += size
        if reps >= 3 and i < n:
            tail = words[i:]
            # If tail is also just the chunk word(s), the whole thing was a loop.
            if all(w in chunk for w in tail):
                return " ".join(chunk)
            return " ".join(tail)

    deduped = [words[0]]
    for w in words[1:]:
        if w != deduped[-1]:
            deduped.append(w)
    return " ".join(deduped)




# Fast command alias resolution. Whisper/base.en often mangles very short commands (almost no
# linguistic context). This layer is deliberately tiny and only rewrites observed short-command
# mishears before VoiceGate/router classification.
def _eli_fast_command_alias(text: str) -> str:
    raw = str(text or "")
    t = " ".join(raw.lower().replace("-", " ").replace("_", " ").split())

    exact = {
        "volume up": "volume up",
        "volume down": "volume down",
        "vol up": "volume up",
        "vol down": "volume down",
        "find him down": "volume down",
        "turn him down": "volume down",
        "fin him down": "volume down",
        "mute": "mute",
        "unmute": "unmute",
        "play": "play",
        "pause": "pause",
        "resume": "resume",
        "stop": "stop",
        "next": "next",
        "previous": "previous",
    }

    mapped = exact.get(t)
    if mapped:
        if mapped != t:
            log.debug(f"[STT_ALIAS] {raw!r} -> {mapped!r}")
        return mapped

    return t

def _word_count(text: str) -> int:
    return len(_cleanup(text).split())


# ── what the OS says is playing (Windows, macOS) ─────────────────────────────────────────
# Those systems have no playerctl: the OS's own media session says what plays
# (integrations.media.system_session.info), read by a program each time (PowerShell's WinRT bridge on
# Windows, osascript on macOS) that takes far longer than the listening path may wait. So it is read
# on a thread of its own and the listening path takes the answer last read. The next read starts no
# sooner than the last one took over _SESSION_READ_SHARE, so reading takes at most that share of the time.
_SESSION_READ_SHARE = 0.1           # at most a tenth of the time spent reading the media session


class _OsMediaSession:
    def __init__(self):
        self._lock = threading.Lock()
        self._playing = False
        self._due = 0.0                     # time.monotonic() from which the next read may start
        self._reader: Optional[threading.Thread] = None

    def playing(self) -> bool:
        """The answer last read. A read is started when none is running and the last is due again."""
        with self._lock:
            idle = self._reader is None or not self._reader.is_alive()
            if idle and time.monotonic() >= self._due:
                self._reader = threading.Thread(target=self._read, name="eli-media-session", daemon=True)
                self._reader.start()
            return self._playing

    def _read(self) -> None:
        from eli.integrations.media import system_session
        start = time.monotonic()
        try:
            now = system_session.info() or {}
        except Exception:
            log.warning("[AUDIO] the media session could not be read", exc_info=True)
            now = {}
        took = time.monotonic() - start
        playing = str(now.get("status") or "").lower() == "playing"
        with self._lock:
            changed, self._playing = playing != self._playing, playing
            self._due = start + took / _SESSION_READ_SHARE
        if changed:
            log.debug("[AUDIO] the OS media session: %s (read in %.2fs)",
                      "playing" if playing else "nothing playing", took)


_OS_MEDIA = _OsMediaSession()


# Safe-direct media wake-word guard
def _eli_media_probably_audible() -> bool:
    """
    Best-effort local check. If something is playing, bare media controls should require the wake
    window to avoid lyrics triggering commands: on Windows and macOS from the OS's media session
    (_OsMediaSession), elsewhere from the desktop's media players (playerctl).
    """
    if os.environ.get("ELI_STT_REQUIRE_WAKE_FOR_BARE_MEDIA", "1").lower() in {"0", "false", "no", "off"}:
        return False
    from eli.utils import platform_compat as _pc
    if _pc.WINDOWS or _pc.MACOS:
        return _OS_MEDIA.playing()
    try:
        cp = subprocess.run(
            ["playerctl", "-a", "status"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=0.35,
            check=False,
        )
        out = (cp.stdout or "").lower()
        return "playing" in out
    except Exception:
        return False

# Known-app fast-direct route
_SAFE_FAST_APP_TARGETS = {
    "spotify", "browser", "web browser", "firefox", "chrome", "chromium",
    "terminal", "settings", "files", "file manager", "calculator",
    "steam", "discord", "vlc", "text editor", "code", "vscode",
}

_SAFE_FAST_CLOSE_TARGETS = _SAFE_FAST_APP_TARGETS | {"tab", "window"}

_VOLUME_PERCENT_RE = re.compile(
    r"^(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})\s*%?$"
)


def _is_volume_percent_command(text: str) -> bool:
    t = _collapse_repeated_phrase(text)
    if not t:
        return False
    m = _VOLUME_PERCENT_RE.fullmatch(t.replace(" percent", "%").replace(" per cent", "%"))
    return bool(m and 0 <= int(m.group(1)) <= 100)


def _is_safe_direct(text: str) -> bool:
    t = _collapse_repeated_phrase(text)

    # Existing bare deterministic controls.
    if t in SAFE_DIRECT_COMMANDS:
        return True

    if _is_volume_percent_command(t):
        return True

    # Use media/app alias normalizer if later patches installed it.
    alias = globals().get("_eli_media_voice_alias")
    if callable(alias):
        try:
            t = alias(t)
        except Exception:
            log.debug("suppressed exception", exc_info=True)

    # Known local app opens may bypass wake.
    # Arbitrary "open X" stays guarded, because ambient media can say "open ...".
    m = re.fullmatch(r"(?:open|launch|start)\s+(.+)", t)
    if m and m.group(1).strip() in _SAFE_FAST_APP_TARGETS:
        return True

    m = re.fullmatch(r"(?:close|quit|kill)\s+(.+)", t)
    if m and m.group(1).strip() in _SAFE_FAST_CLOSE_TARGETS:
        return True

    # Bare known app names can be used as fast app-open shorthand.
    if t in _SAFE_FAST_APP_TARGETS:
        return True

    return False


def _is_guarded_command(text: str) -> bool:
    t = _collapse_repeated_phrase(text)
    if not t:
        return False
    if t in GUARDED_EXACT:
        return True
    return any(t.startswith(prefix) for prefix in GUARDED_PREFIXES)


_VOL_RE = re.compile(r"(\d+)%")


def _get_current_volume() -> Optional[str]:
    from eli.utils import platform_compat as _pc
    try:
        vol = _pc.get_volume()
        if vol is not None:
            return f"{int(vol)}%"
    except Exception:
        log.debug("[AUDIO] platform volume read failed", exc_info=True)
    if _pc.LINUX:
        try:
            out = subprocess.check_output(
                ["pactl", "get-sink-volume", "@DEFAULT_SINK@"],
                stderr=subprocess.DEVNULL,
                text=True,
            )
            m = _VOL_RE.search(out)
            if m:
                return f"{m.group(1)}%"
        except Exception:
            log.debug("[AUDIO] pactl volume read failed", exc_info=True)
    return None


def _set_volume(level: str) -> None:
    from eli.utils import platform_compat as _pc
    try:
        pct = str(level).strip().rstrip("%")
        if pct.isdigit() and _pc.set_volume(int(pct)):
            return
    except Exception:
        log.debug("[AUDIO] platform volume set failed", exc_info=True)
    if _pc.LINUX:
        try:
            subprocess.Popen(
                ["pactl", "set-sink-volume", "@DEFAULT_SINK@", str(level)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            log.debug("[AUDIO] pactl volume set failed", exc_info=True)


def _duck(prev_vol: Optional[str]) -> None:
    _set_volume(DUCK_LEVEL)


def _restore(prev_vol: Optional[str]) -> None:
    if prev_vol:
        _set_volume(prev_vol)


def _restore_later(prev_vol: Optional[str], delay_s: float = RESTORE_DELAY_S) -> None:
    threading.Timer(delay_s, _restore, args=(prev_vol,)).start()


def _mic_resolver_diagnostics() -> dict:
    """Resolver snapshot for diagnostics (never forces a probe, never raises)."""
    try:
        from eli.perception.mic_resolver import diagnostics
        return diagnostics()
    except Exception as e:
        return {"error": repr(e)}


def stt_diagnostics() -> dict:
    out = {
        "speech_recognition_imported": sr is not None,
        "speech_recognition_error": repr(_SR_IMPORT_ERROR) if _SR_IMPORT_ERROR else None,
        "mic_device_index_env": os.environ.get("ELI_MIC_DEVICE_INDEX"),
        "mic_resolver": _mic_resolver_diagnostics(),
        "wake_word_disabled": ELI_DISABLE_WAKE_WORD,
        "allow_direct_chat_without_wake": ALLOW_DIRECT_CHAT_WITHOUT_WAKE,
        "min_direct_chat_words": MIN_DIRECT_CHAT_WORDS,
        "wake_arm_timeout": WAKE_ARM_TIMEOUT,
        "wake_duck_enabled": _ELI_DUCK_ENABLED,
        "media_duck_enabled": _media_duck_enabled(),
    }
    try:
        from eli.perception.local_whisper_stt import whisper_status
        out["whisper"] = whisper_status()
    except Exception as exc:
        out["whisper"] = {"error": repr(exc)}
    try:
        from eli.perception.wakeword import get_wake_phrases, is_trained
        out["wake_model_trained"] = is_trained()
        out["wake_phrase"] = (get_wake_phrases() or [""])[0]
    except Exception as exc:
        out["wake_model_trained"] = False
        out["wake_phrase_error"] = repr(exc)
    return out


def process_transcript(text: str):
    try:
        from eli.execution.router_enhanced import route
        from eli.execution.executor_enhanced import execute
        intent = route(text)
        return execute(intent.get("action") or "CHAT", intent.get("args") or {"message": text})
    except Exception as e:
        return {
            "ok": False,
            "action": "VOICE_ROUTE",
            "error": str(e),
            "content": "Voice routing failed",
            "response": "Voice routing failed",
        }


# Bare command verbs that need a target — if heard alone, wait for more
_INCOMPLETE_COMMAND_VERBS = {
    "open", "launch", "start", "run", "execute",
    "close", "quit", "kill",
    "delete", "remove", "move", "copy", "rename",
    "install", "uninstall",
    "go to", "browse", "search",
}

def _is_incomplete_command(text: str) -> bool:
    """Return True if text is a bare command verb without a target."""
    t = _cleanup(text).strip()
    return t in _INCOMPLETE_COMMAND_VERBS


# "play … on <service>" — when the service is named, dispatch immediately (router handles it).
_MEDIA_PLAY_ON_SERVICE_RE = re.compile(
    r"\s+on\s+(?:"
    r"spotify|youtube|yt|mpv|soundcloud|"
    r"netflix|net\s*flix|"
    r"prime(?:\s+video)?|primevideo|amazon\s+prime|"
    r"disney(?:\+|\s*plus)?|disneyplus|"
    r"hulu|twitch|"
    r"max|hbo\s+max|paramount(?:\+|\s*plus)?|paramountplus|"
    r"peacock|apple\s+tv|appletv|plex|crunchyroll|discovery\+|discoveryplus|"
    r"tubi|pluto(?:\s+tv)?"
    r")\s*$",
    re.I,
)

_BARE_MEDIA_SERVICE_FRAGMENTS = {
    "spotify", "youtube", "yt", "mpv", "netflix",
    "on spotify", "on youtube", "on yt", "on mpv", "on netflix",
    "prime", "prime video", "on prime", "on prime video",
    "disney", "disney plus", "disney+", "on disney plus",
    "hulu", "on hulu", "twitch", "on twitch", "soundcloud", "on soundcloud",
}

_BARE_MEDIA_SERVICE_PLAY_FRAGMENTS = {
    "spotify play", "youtube play", "yt play", "mpv play", "netflix play",
    "on spotify play", "on youtube play", "on yt play", "on mpv play", "on netflix play",
    "prime play", "on prime play", "on prime video play",
}


# Media phrases often arrive split across STT chunks:
#   "play blood runs cold" + "by jedi mind tricks on spotify"
# Do not dispatch ambiguous play-search fragments immediately.
def _is_potentially_incomplete_media_play(text: str) -> bool:
    t = _eli_media_voice_alias(text or "")
    if not t:
        return False

    # Service-first fragments are incomplete without a query.
    if t in _BARE_MEDIA_SERVICE_FRAGMENTS:
        return True
    if t in _BARE_MEDIA_SERVICE_PLAY_FRAGMENTS:
        return True

    if not t.startswith("play "):
        return False

    # Explicit service means complete enough for router (incl. Netflix/Prime/etc.).
    if _MEDIA_PLAY_ON_SERVICE_RE.search(t):
        return False

    # Dangling connectors are definitely incomplete.
    if t.endswith((" by", " on", " from", " album by", " song by")):
        return True

    # If there is no explicit service, hold it briefly so the user can finish:
    # "by artist on spotify". This prevents accidental YouTube launches.
    return True



# Media voice alias and pending-command guard, before VoiceGate. Fixes short media-service fragments
# Whisper regularly mangles: "algezera on you" -> "al jazeera on youtube", "open alt-0 on youtube"
# -> "open al jazeera on youtube", "party ... on spot" -> "party ... on spotify".
def _media_voice_alias_legacy(text: str) -> str:
    t = _cleanup(text)
    if not t:
        return t

    # common command verb mishear
    t = re.sub(r"^pay\s+", "play ", t)
    t = re.sub(r"^played\s+", "play ", t)
    t = re.sub(r"^opens\s+", "open ", t)

    # "put" -> "play" when it looks like a media search (Whisper often hears "play" as "put" / "put
    # our" / "put a"). Only when followed by a filler article that signals the original was "play";
    # a bare "put X" may be a real system command.
    t = re.sub(r"^put\s+(?:our|a|the)\s+", "play ", t)
    # Also rewrite "put X on spotify/youtube/yt/mpv" unconditionally.
    t = re.sub(
        r"^put\s+(.+?)\s+on\s+(spotify|youtube|yt|mpv)\b",
        lambda m: f"play {m.group(1)} on {m.group(2)}",
        t,
    )

    # Al Jazeera is a brutal one for Whisper/base.en.
    # Keep this intentionally narrow to command/media phrases.
    alj_patterns = [
        r"al\s*jazeera",
        r"al\s*jazerra",
        r"al\s*jazera",
        r"al\s*gezera",
        r"al\s*gezira",
        r"algezera",
        r"algezira",
        r"algazear",
        r"algazare",
        r"algazera",
        r"algazira",
        r"algazir",
        r"algiers\s+era",
        r"all\s+jizz\s*era",
        r"alt\s*[- ]?\s*0",
        r"alt\s+zero",
        r"hours\s+of\s+zero",
        r"i'll\s+just\s+air",
        r"and\s+i'll\s+just\s+air",
    ]
    for pat in alj_patterns:
        t = re.sub(rf"\b{pat}\b", "al jazeera", t)

    # Service aliases: strip junk after a clear service fragment at the end. Rewrite a trailing
    # "on you[tube]" / "on spot[ify]" only when the text is a media-play command, otherwise ordinary
    # talk ("checking up on you", "turned on your network") was corrupted into "...youtube".
    _looks_media_cmd = bool(re.match(
        r"^(play|pay|played|put|open|opens|listen|watch|stream|queue)\b", t
    )) or " play " in f" {t} "
    if _looks_media_cmd:
        t = re.sub(
            r"\bon\s+(?:you|your|youtub|youtube|you\s*tube|yt|your\s+ship)(?:\b.*)?$",
            "on youtube",
            t,
        )
        t = re.sub(
            r"\bon\s+(?:spot|spott|spot\s+of\s*f?|spot\s+if\s+i|spotify|spodify|spotif(?:y)?)(?:\b.*)?$",
            "on spotify",
            t,
        )

    # Standalone service fragment completion used after pending media command.
    # Only unambiguous service words — bare "you"/"your" are normal speech and
    # must never be auto-completed to YouTube.
    if t in {"youtub", "youtube", "you tube", "yt"}:
        return "on youtube"
    if t in {"spot", "spott", "spot of", "spot of f", "spot if i", "spotify", "spodify", "spotif"}:
        return "on spotify"
    if t in {"netflix", "net flix"}:
        return "on netflix"
    if t in {"prime", "prime video", "on prime", "on prime video", "amazon prime"}:
        return "on prime video"
    if t in {"disney", "disney plus", "disney+", "on disney plus"}:
        return "on disney plus"
    if t in {"hulu", "on hulu"}:
        return "on hulu"

    return re.sub(r"\s+", " ", t).strip()


def _eli_pending_media_can_complete(prefix: str, fragment: str) -> bool:
    p = _eli_media_voice_alias(prefix)
    f = _eli_media_voice_alias(fragment)

    # Media play fragments may only be completed by explicit service/artist/service text.
    if p.startswith("play "):
        if re.search(
            r"\bon\s+(?:spotify|youtube|yt|mpv|soundcloud|netflix|net\s*flix|"
            r"prime(?:\s+video)?|primevideo|amazon\s+prime|"
            r"disney(?:\+|\s*plus)?|disneyplus|hulu|twitch)\b",
            f,
        ):
            return True
        if f in _BARE_MEDIA_SERVICE_FRAGMENTS:
            return True
        if re.search(
            r"\bby\s+.+\s+on\s+(?:spotify|youtube|yt|mpv|soundcloud|netflix|"
            r"prime(?:\s+video)?|primevideo|disney(?:\+|\s*plus)?|disneyplus|hulu|twitch)\b",
            f,
        ):
            return True
        return False

    # Non-media incomplete commands like "open" can still take a target.
    return bool(f)


# Internal-prompt echo phrases. When ELI's TTS reads internal prompt content into the mic (or the
# LLM emits scaffolding), STT can capture phrases like "the situation brief and conversation
# history" and try to dispatch them. They're unlikely in real speech; drop them before routing.
_INTERNAL_PROMPT_ECHO_RE = re.compile(
    r"\b("
    r"situation\s+brief|"
    r"conversation\s+history|"
    r"grounding\s+package|"
    r"grounded\s+(?:facts|evidence)|"
    r"recent\s+dialogue|"
    r"final\s+instruction|"
    r"orchestrator\s+observations?|"
    r"intent\s+action|"
    r"user\s+prompt|"
    r"persona\s+handoff|"
    r"agent\s+bus\s+notes?|"
    r"reranked\s+hits"
    r")\b",
    re.IGNORECASE,
)


def is_internal_prompt_echo(text: str) -> bool:
    """True if `text` looks like a leak of ELI's own internal scaffolding."""
    return bool(_INTERNAL_PROMPT_ECHO_RE.search(str(text or "")))


def speaking_lock_held(path) -> bool:
    """Whether ELI's voice holds the speaking lock at `path`. It is held for as long as ELI speaks,
    however long the reply: taken as stale after 30 seconds, a minute-long reply was heard by the mic
    and transcribed half-way through. Stale only when the process that wrote it has ended."""
    from pathlib import Path
    from eli.system.process_guard import pid_alive
    lock = Path(path)
    try:
        owner = int(lock.read_text(encoding="utf-8").strip() or 0)
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True       # being written as it is read
    if owner and not pid_alive(owner):
        try:
            lock.unlink(missing_ok=True)
        except OSError:
            log.warning("[AUDIO] a speaking lock left by an ended process could not be removed: %s", lock, exc_info=True)
        return False
    return True


class VoiceGate:
    def __init__(self, wake_timeout_sec: float = WAKE_ARM_TIMEOUT):
        self.wake_timeout_sec = wake_timeout_sec
        self._guarded_until = 0.0
        self._last_wake_ts = 0.0
        self._pending_prefix = ""  # accumulated incomplete command prefix
        self._pending_started = 0.0

    def arm(self) -> None:
        self._guarded_until = time.monotonic() + self.wake_timeout_sec
        self._armed_at = time.monotonic()

    def clear(self) -> None:
        self._guarded_until = 0.0
        self._pending_prefix = ""

    def armed(self) -> bool:
        return time.monotonic() < self._guarded_until

    def touch_arm(self, extra_sec: float = 4.0) -> None:
        """Extend the armed window while the user is still in a ducked wake session."""
        if not self.armed():
            return
        cap = getattr(self, "_armed_at", 0.0) + (self.wake_timeout_sec * 1.5)
        self._guarded_until = min(time.monotonic() + max(1.0, float(extra_sec)), cap)

    def _strip_leading_wake(self, text: str) -> tuple[Optional[str], str]:
        t = _collapse_repeated_phrase(text)
        for wake in sorted(WAKE_WORDS, key=len, reverse=True):
            if t == wake:
                return wake, ""
            if t.startswith(wake + " "):
                return wake, _cleanup(t[len(wake):])
        return None, t

    def _strip_trailing_wake(self, text: str) -> tuple[str, Optional[str]]:
        """Detect wake word after a command — e.g. 'pause. computer.' while music is up."""
        t = _collapse_repeated_phrase(text)
        for wake in sorted(WAKE_WORDS, key=len, reverse=True):
            for sep in (" ", ". ", ", "):
                suffix = sep + wake
                if t.endswith(suffix) or t.rstrip(".,!?") == wake:
                    if t.rstrip(".,!?") == wake:
                        return "", wake
                    cmd = _cleanup(t[: -len(suffix)])
                    if cmd:
                        return cmd, wake
        return t, None

    def classify(self, raw_text: str) -> tuple[str, Optional[str], Optional[str]]:
        text = _eli_media_voice_alias(_collapse_repeated_phrase(raw_text))
        if not text:
            return "ignore", None, None

        # Drop internal-prompt echoes before any other gate decision.
        if is_internal_prompt_echo(text):
            return "ignore", None, None

        if ELI_DISABLE_WAKE_WORD:
            return "dispatch", text, None

        wake, remainder = self._strip_leading_wake(text)

        # Trailing wake with a safe-direct command ("pause. computer." over music).
        if not wake:
            _cmd, _trail_wake = self._strip_trailing_wake(text)
            if _trail_wake and _cmd and _is_safe_direct(_cmd):
                self.arm()
                return "dispatch", _cmd, _trail_wake

        # Bare wake word: arm guarded window; do not emit to callback.
        if wake and not remainder:
            now = time.time()
            if (now - self._last_wake_ts) < WAKE_DEBOUNCE_S:
                return "ignore", None, wake
            self._last_wake_ts = now
            self._pending_prefix = ""
            self._pending_started = 0.0
            self.arm()
            return "arm", None, wake

        # Wake word plus command in same utterance.
        if wake and remainder:
            # Check if remainder is incomplete (e.g., bare "open" without target)
            if _is_incomplete_command(remainder) or _is_potentially_incomplete_media_play(remainder):
                print(f"🔄 [AUDIO] Incomplete command '{remainder}' — waiting for target/service...")
                self._pending_prefix = remainder
                self._pending_started = time.monotonic()
                self.arm()  # re-arm to wait for the target/service
                return "arm_incomplete", None, wake
            self.clear()
            return "dispatch", remainder, wake

        # If armed from a prior bare wake word, prepend any pending prefix.
        if self.armed():
            if self._pending_prefix:
                if not _eli_pending_media_can_complete(self._pending_prefix, text):
                    print(f"🧯 [AUDIO] Dropped non-completing fragment for pending command: '{self._pending_prefix}' + '{text}'")
                    self._pending_prefix = ""
                    self.clear()
                    return "ignore_unarmed", None, None

                # If the user re-said the full command (text already self-contained and
                # complete), use text directly rather than prepending the pending prefix
                # — prevents duplication like "play veridian play veridian on spotify".
                _pref_verb = self._pending_prefix.split()[0] if self._pending_prefix else ""
                if _pref_verb and text.startswith(_pref_verb + " ") and not _is_potentially_incomplete_media_play(text):
                    combined = _eli_media_voice_alias(text)
                else:
                    combined = _eli_media_voice_alias(f"{self._pending_prefix} {text}")
                print(f"🔗 [AUDIO] Combined: '{self._pending_prefix}' + '{text}' → '{combined}'")
                self._pending_prefix = ""
                self.clear()
                return "dispatch", combined, None
            # Check if this utterance itself is an incomplete command
            if _is_incomplete_command(text) or _is_potentially_incomplete_media_play(text):
                print(f"🔄 [AUDIO] Incomplete command '{text}' — waiting for target/service...")
                self._pending_prefix = text
                self._pending_started = time.monotonic()
                # Stay armed, don't clear
                return "arm_incomplete", None, None
            self.clear()
            return "dispatch", text, None

        # Safe direct commands (play/pause/next/volume/etc.) dispatch without wake
        # when the room is quiet. When media is playing, speaker bleed from Netflix
        # / Spotify lyrics can trigger false pauses — require wake (or armed window).
        if _is_safe_direct(text):
            if REQUIRE_WAKE_FOR_SAFE_DIRECT:
                return "ignore_unarmed", None, None
            if _eli_media_probably_audible() and not self.armed():
                return "ignore_unarmed", None, None
            return "dispatch", text, None

        # Guarded commands without wake are ignored.
        if _is_guarded_command(text):
            return "guarded_without_wake", None, None

        # Free-form direct chat without wake is optional. Use a minimum word count
        # so ambient snippets like "mot" or single-noise blips do not trigger the LLM.
        if _allow_direct_chat():
            if _word_count(text) >= MIN_DIRECT_CHAT_WORDS:
                return "dispatch", text, None
            return "ignore_too_short", None, None

        return "ignore_unarmed", None, None


def _resolve_input_device_index() -> Optional[int]:
    """Resolve a capture device that actually delivers audio.

    Delegates to :mod:`eli.perception.mic_resolver`, which probes candidate
    devices (Bluetooth or wired, any platform) in isolated subprocesses and, on
    Linux, pins ELI's process to a working Pulse/PipeWire source via
    ``PULSE_SOURCE`` when the system default source is dead. Honours
    ``ELI_MIC_DEVICE_INDEX`` and ``ELI_MIC_AUTORESOLVE``.

    Returns the PortAudio device index (or None for the OS default) and applies
    any required ``PULSE_SOURCE`` pin as a side effect.
    """
    try:
        from eli.perception.mic_resolver import resolve_capture, live_device_index
    except Exception:
        # Resolver unavailable — fall back to OS default; the calibration
        # watchdog below still guarantees startup cannot hang.
        return None
    try:
        choice = resolve_capture()
    except Exception as e:  # never let mic resolution break STT construction
        log.debug(f"[AUDIO] mic resolver failed ({e}); using OS default device")
        return None
    pulse_override = os.environ.get("ELI_MIC_PULSE_SOURCE", "").strip()
    if pulse_override:
        os.environ["PULSE_SOURCE"] = pulse_override
        log.debug(f"[AUDIO] PULSE_SOURCE override → {pulse_override}")
    elif choice.pulse_source:
        # Pin this process (and the PortAudio stream it opens) to the chosen
        # source without touching the system-wide default.
        os.environ["PULSE_SOURCE"] = choice.pulse_source
        log.debug(f"[AUDIO] PULSE_SOURCE pinned → {choice.pulse_source}")
    # Re-resolve by name against the enumeration this process will open with: PortAudio indices
    # shift between PyAudio instances, so the probed index can be out of range here and silently
    # fall back to a different microphone. See mic_resolver.live_device_index.
    try:
        index = live_device_index(choice)
    except Exception:
        log.debug("[AUDIO] live device re-resolve failed; using probed index", exc_info=True)
        index = choice.device_index
    if index != choice.device_index:
        log.debug(f"[AUDIO] device index re-resolved {choice.device_index} → {index} "
                  f"(name={choice.device_name!r})")
    log.info(f"[AUDIO] capture resolved: {choice.reason}")
    return index


class ELIAudioSTT:
    def __init__(self):
        if sr is None:
            raise RuntimeError(
                "speech_recognition is not installed in this environment. "
                "Install with: pip install SpeechRecognition pyaudio"
            )

        self.recognizer = sr.Recognizer()

        # Wake-word enrollment state (capture the user's own voice through the
        # existing mic loop — no second microphone, no device conflict).
        self._enroll_remaining = 0
        self._enroll_target = 0
        # Generic mic-capture script (wake enrollment, voice training, labelled emotion: one
        # mechanism). Each step is {"prompt": spoken cue, "sink": callable(int16, sr)}; captured
        # clips advance through the script and a 'done' callback runs after the last.
        self._capture_steps: list = []
        self._capture_idx = 0
        self._capture_done = None
        global _ACTIVE_STT
        _ACTIVE_STT = self
        _merge_custom_wake_words()
        # Before any device is resolved: AEC publishes its own cleaned-up source, so it
        # has to exist first or the resolver would pin the raw, bleed-carrying one.
        ensure_echo_cancel()

        # Local Whisper needs a more sensitive capture front-end than Google STT.
        # These values control when SpeechRecognition decides speech has started/stopped.
        self.recognizer.energy_threshold = int(os.environ.get("ELI_STT_ENERGY_THRESHOLD", "1200"))
        self.recognizer.dynamic_energy_threshold = os.environ.get(
            "ELI_STT_DYNAMIC_ENERGY", "0"
        ).lower() in {"1", "true", "yes", "on"}
        self.recognizer.pause_threshold = float(os.environ.get("ELI_STT_PAUSE_THRESHOLD", "1.20"))
        self.recognizer.non_speaking_duration = float(
            os.environ.get("ELI_STT_NON_SPEAKING_DURATION", "0.35")
        )
        # Minimum sustained duration (seconds) of above-threshold audio before it
        # counts as a phrase. 0.2s is enough to distinguish a real word from a
        # brief transient; 0.5s was silently dropping short commands like "next".
        self.recognizer.phrase_threshold = float(os.environ.get("ELI_STT_PHRASE_THRESHOLD", "0.2"))
        log.debug(
            f"[STT_CONFIG] energy={self.recognizer.energy_threshold} "
            f"dynamic={self.recognizer.dynamic_energy_threshold} "
            f"pause={self.recognizer.pause_threshold} "
            f"non_speaking={self.recognizer.non_speaking_duration}",
        )

        device_index = _resolve_input_device_index()
        # Every sr.Microphone() builds its own PyAudio instance, and PortAudio prints
        # ~50 lines of ALSA/JACK probe noise each time — a healthy launch looked like a
        # wall of errors. Silence fd 2 for the construction only; always restored.
        _suppress_alsa()
        try:
            if device_index is not None:
                try:
                    self.microphone = sr.Microphone(device_index=device_index)
                    log.info(f"[AUDIO] Using microphone device index {device_index}")
                except Exception as e:
                    log.debug(f"[AUDIO] Failed to use device {device_index}: {e}. Falling back to default mic.")
                    self.microphone = sr.Microphone()
            else:
                self.microphone = sr.Microphone()
        finally:
            _restore_stderr()

        self.is_listening = False
        self.callback: Optional[Callable[[str], None]] = None
        self.audio_queue: queue.Queue[str] = queue.Queue()
        self.last_transcript = ""
        self._state_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._voice_gate = VoiceGate()
        self._ducked_vol = None  # stored during wake word duck
        self._eli_duck_snapshot = None
        self._eli_ignore_until = 0.0
        self._eli_ignore_reason = ""

        # Voice profile state: runtime statistics on the user's speech volume so the energy
        # threshold is biased toward how the local user sounds, not the SpeechRecognition library's
        # ambient estimate alone.
        self._voice_profile = self._load_voice_profile()

        # Ambient calibration sets the energy threshold above the room noise. With echo cancel on
        # (ELI_STT_ECHO_CANCEL=1) that's safe. Without it a raw mic next to speakers reads 800-8000 and
        # calibration spikes, so speech becomes undetectable. Off by default (ELI_STT_CALIBRATE=0) with
        # a fixed ELI_STT_ENERGY_THRESHOLD; drift is handled by the noise self-heal in _listen_loop.
        _do_calibrate = os.environ.get("ELI_STT_CALIBRATE", "0").lower() not in {"0", "false", "no", "off"}
        if _do_calibrate:
            log.debug("[AUDIO] Calibrating microphone for ambient noise...")
            cal_duration = float(os.environ.get("ELI_STT_AMBIENT_CAL_SEC", "1.5"))
            # Watchdog: a dead or misconfigured capture device (raw ALSA "default" through dead JACK PCMs,
            # a stale Bluetooth default source delivering no frames) makes adjust_for_ambient_noise block on
            # read forever. Run it in a daemon thread and abandon it on overrun so startup falls back to the
            # fixed threshold instead of hanging. Headroom = calibration duration + open/IO slack.
            _cal_timeout = float(os.environ.get("ELI_STT_CAL_TIMEOUT", "0")) or (cal_duration + 4.0)

            def _calibrate():
                with self.microphone as source:
                    self.recognizer.adjust_for_ambient_noise(source, duration=cal_duration)

            _suppress_alsa()
            try:
                _cal_thread = threading.Thread(target=_calibrate, name="eli-mic-calibrate", daemon=True)
                _cal_thread.start()
                _cal_thread.join(_cal_timeout)
            finally:
                _restore_stderr()

            if _cal_thread.is_alive():
                log.warning(
                    f"[AUDIO] Ambient calibration timed out after {_cal_timeout:.1f}s — the "
                    f"capture device is not delivering audio. Using fixed threshold "
                    f"{self.recognizer.energy_threshold:.0f}. Check the system default input "
                    f"source (e.g. a stale Bluetooth mic) or set ELI_MIC_DEVICE_INDEX to a "
                    f"working device.",
                )
            else:
                # Hard cap so loud startup noise can't push threshold into shouting range.
                _cal_cap = float(os.environ.get("ELI_STT_CAL_CAP", "2000"))
                if self.recognizer.energy_threshold > _cal_cap:
                    log.debug(
                        f"[AUDIO] Calibration capped {self.recognizer.energy_threshold:.0f}"
                        f" → {_cal_cap:.0f} (ELI_STT_CAL_CAP)",
                    )
                    self.recognizer.energy_threshold = _cal_cap
        else:
            log.debug(
                f"[AUDIO] Ambient calibration skipped (ELI_STT_CALIBRATE=0). "
                f"Fixed threshold={self.recognizer.energy_threshold:.0f}",
            )
            self._probe_startup_threshold()
        # Bias against picked-up profile, if any history exists.
        self._apply_voice_profile_bias()
        # Baseline the runtime noise adaptation returns to once a room goes quiet.
        # Captured AFTER calibration and the profile bias so it reflects the threshold
        # actually in force, not the raw configured value.
        self._threshold_base = float(self.recognizer.energy_threshold)
        self._noise_stuck_streak = 0
        log.debug(
            f"[AUDIO] Microphone ready "
            f"(energy={self.recognizer.energy_threshold:.0f}, "
            f"voice_profile_n={self._voice_profile.get('count', 0)})"
        )
        self._verify_mic_delivers_audio()

    def _verify_mic_delivers_audio(self) -> None:
        """One-chunk sanity check — catches pulse/speexrate devices that open but stay silent."""
        try:
            import audioop as _aop

            _suppress_alsa()
            try:
                with self.microphone as source:
                    if getattr(source, "stream", None) is None:
                        return
                    buf = source.stream.read(source.CHUNK)
            finally:
                _restore_stderr()
            rms = _aop.rms(buf, source.SAMPLE_WIDTH) if buf else 0
            log.info(
                f"[AUDIO] Mic verify: device_index={getattr(self.microphone, 'device_index', '?')} "
                f"rate={getattr(source, 'SAMPLE_RATE', '?')} peek_rms={rms} "
                f"threshold={self.recognizer.energy_threshold:.0f}",
            )
            if not buf or rms < 30:
                log.warning(
                    "[AUDIO] Microphone opened but delivered silence on the first read. "
                    "Run: python -m eli.tools.mic_diag — then set ELI_MIC_DEVICE_INDEX "
                    "to a live device, or on Linux: "
                    "export PULSE_SOURCE=\"$(pactl get-default-source)\"",
                )
        except Exception:
            log.debug("[AUDIO] Mic verify failed", exc_info=True)

    # ── Voice profile learning ───────────────────────────────────────────
    def _voice_profile_path(self):
        from pathlib import Path
        from eli.core.paths import get_paths
        return get_paths().artifacts_dir / "runtime" / "voice_profile.json"

    def _load_voice_profile(self) -> dict:
        import json
        p = self._voice_profile_path()
        try:
            if p.exists():
                return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            log.debug("suppressed exception", exc_info=True)
        return {"count": 0, "energy_mean": 0.0, "energy_min": 0.0,
                "energy_max": 0.0, "duration_mean_s": 0.0}

    def _save_voice_profile(self) -> None:
        import json
        p = self._voice_profile_path()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(self._voice_profile, indent=2), encoding="utf-8")
        except Exception:
            log.debug("suppressed exception", exc_info=True)

    def _apply_voice_profile_bias(self) -> None:
        """Bias energy_threshold toward the user's known speech volume range.
        The bias can only LOWER the threshold toward the user's voice level —
        it must never raise it above what was already set, so a polluted profile
        (built from shouting sessions) cannot make ELI deaf to normal speech."""
        if self._voice_profile.get("count", 0) < 5:
            return  # Not enough data yet.
        mean = float(self._voice_profile.get("energy_mean") or 0.0)
        if mean <= 0:
            return
        ambient_thr = float(self.recognizer.energy_threshold)
        # Target: 45% of mean energy (centre of expected voice range).
        # Hard cap at 2000 so a shout-polluted profile can't push this above
        # the point where normal speech becomes inaudible.
        target = min(max(60.0, mean * 0.45), 2000.0)
        # Only apply if it would LOWER the threshold, never raise it.
        if target < ambient_thr:
            self.recognizer.energy_threshold = float(target)

    def _probe_startup_threshold(self, duration: float = 0.4) -> None:
        """Brief ambient read when full calibration is off.

        A fixed ELI_STT_ENERGY_THRESHOLD (default 1200) is too high for many quiet
        mics — speech never crosses the gate and the listener spins silently on
        WaitTimeoutError. Full adjust_for_ambient_noise is off by default because
        without echo cancellation a raw mic next to speakers can read 800–8000 RMS
        and spike the threshold instead. This probe is capped like calibration so
        it helps quiet mics without the loud-room failure mode.
        """
        if os.environ.get("ELI_STT_STARTUP_PROBE", "1").lower() in {"0", "false", "no", "off"}:
            return
        try:
            import audioop as _audioop

            floor = int(os.environ.get("ELI_STT_ENERGY_FLOOR", "300"))
            cap = float(os.environ.get("ELI_STT_CAL_CAP", "2000"))
            _suppress_alsa()
            try:
                with self.microphone as source:
                    reads = max(1, int(duration * source.SAMPLE_RATE / source.CHUNK))
                    vals: list[int] = []
                    for _ in range(reads):
                        buf = source.stream.read(source.CHUNK)
                        if len(buf) == 0:
                            break
                        vals.append(_audioop.rms(buf, source.SAMPLE_WIDTH))
            finally:
                _restore_stderr()
            if not vals:
                log.warning(
                    "[AUDIO] Mic probe returned no audio frames — the capture device "
                    "may be silent or misconfigured. Check the system default input "
                    "(pactl get-default-source) or run eli/tools/mic_diag.py.",
                )
                return
            ambient_avg = sum(vals) // len(vals)
            ambient_max = max(vals)
            configured = float(self.recognizer.energy_threshold)
            target = max(float(floor), ambient_max * 1.5)
            target = min(target, cap, configured)  # never raise above configured default
            if target < configured - 1:
                log.info(
                    f"[AUDIO] Startup mic probe: ambient_avg={ambient_avg} "
                    f"ambient_max={ambient_max} → energy_threshold={target:.0f} "
                    f"(was {configured:.0f})",
                )
                self.recognizer.energy_threshold = target
            else:
                log.debug(
                    f"[AUDIO] Startup mic probe: ambient_avg={ambient_avg} "
                    f"ambient_max={ambient_max} — keeping threshold={configured:.0f}",
                )
        except Exception:
            log.debug("[AUDIO] Startup mic probe failed", exc_info=True)

    def _adapt_threshold_to_noise(self, cap_rms: int) -> bool:
        """Lift energy_threshold above a noise floor that has swallowed the mic.

        The failure this exists for: when the room's noise floor sits ABOVE
        energy_threshold, `_listen_adaptive_pause` can never observe the silence it
        needs to END a phrase. Every cycle runs to the phrase cap, captures seconds of
        noise, transcribes to nothing, and repeats — ELI is stone deaf and says nothing
        about it. Measured on this machine: speaker bleed from music lifts the mic from
        456 RMS to 7924, putting 85% of frames over the 1200 threshold.

        Raising the gate above the noise is the only remedy that restores service: the
        phrase then never STARTS on noise alone, and speech louder than the room (which
        it has to be anyway, to be intelligible) opens and closes a phrase normally.
        Returns True when the threshold was changed.
        """
        if not _STT_ADAPTIVE or cap_rms <= 0:
            return False
        target = min(float(_STT_ADAPTIVE_CAP), cap_rms * 1.2)
        # Only ever raise here, and only if it is a meaningful move — otherwise a
        # marginal noise reading would ratchet the gate up on every cycle.
        if target <= self.recognizer.energy_threshold * 1.1:
            return False
        prev = self.recognizer.energy_threshold
        self.recognizer.energy_threshold = target
        log.warning(
            f"[AUDIO_ADAPT] mic drowning (noise rms={cap_rms}, phrases never ending) — "
            f"energy threshold {prev:.0f} → {target:.0f}. Speak above the background, "
            f"or silence it, to be heard."
        )
        return True

    def _decay_threshold_toward_base(self) -> bool:
        """Walk the threshold back down once the room goes quiet again.

        Without this, one noisy episode would leave ELI permanently hard of hearing —
        a self-heal that only ever tightens is just a slower way to go deaf.
        """
        if not _STT_ADAPTIVE:
            return False
        base = float(getattr(self, "_threshold_base", 0.0) or 0.0)
        cur = float(self.recognizer.energy_threshold)
        if base <= 0 or cur <= base * 1.05:
            return False
        nxt = max(base, cur * 0.7)
        self.recognizer.energy_threshold = nxt
        log.debug(f"[AUDIO_ADAPT] room quiet again — threshold {cur:.0f} → {nxt:.0f} (base {base:.0f})")
        return True

    def _learn_voice(self, audio) -> None:
        """An utterance the gate took as the owner's (the wake word, a command it sent on) goes into
        the voice profile, unless what the mic heard was more than the voice: ELI's media playing, or
        a room loud enough that the noise self-heal holds the gate above its base. Its level then
        measures the music, which is what a profile learnt from every capture measured."""
        if audio is None:
            return
        base = float(getattr(self, "_threshold_base", 0.0) or 0.0)
        if base > 0 and float(self.recognizer.energy_threshold) > base * 1.05:
            log.debug("[AUDIO] voice profile not updated: the room is louder than the gate's base")
            return
        if _eli_media_probably_audible():
            log.debug("[AUDIO] voice profile not updated: media is playing")
            return
        self._record_voice_sample(audio)

    def _record_voice_sample(self, audio) -> None:
        """Update voice profile statistics from a confirmed user utterance (_learn_voice decides)."""
        try:
            import audioop
            raw = audio.get_raw_data()
            energy = audioop.rms(raw, audio.sample_width)
            duration = len(raw) / float(audio.sample_width * audio.sample_rate)
            n = int(self._voice_profile.get("count", 0)) + 1
            mean = float(self._voice_profile.get("energy_mean", 0.0))
            mn = float(self._voice_profile.get("energy_min", energy))
            mx = float(self._voice_profile.get("energy_max", energy))
            dmean = float(self._voice_profile.get("duration_mean_s", 0.0))
            new_mean = mean + (energy - mean) / n
            new_dmean = dmean + (duration - dmean) / n
            self._voice_profile = {
                "count": n,
                "energy_mean": new_mean,
                "energy_min": min(mn, energy) if n > 1 else energy,
                "energy_max": max(mx, energy) if n > 1 else energy,
                "duration_mean_s": new_dmean,
                "last_energy": energy,
                "last_duration_s": duration,
            }
            # Persist every 5 samples to keep IO low.
            if n % 5 == 0:
                self._save_voice_profile()
        except Exception:
            log.debug("suppressed exception", exc_info=True)

    def start_listening(self, callback=None):
        with self._state_lock:
            self.callback = callback
            if self._thread and self._thread.is_alive():
                self.is_listening = True
                log.debug("[AUDIO] Already listening")
                return
            self.is_listening = True
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._listen_loop, daemon=True, name="ELI-STT")
            self._thread.start()
        log.debug("[AUDIO] Started listening for voice commands")

    def stop_listening(self):
        with self._state_lock:
            self.is_listening = False
            self._stop_event.set()
            thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=max(2.0, MAIN_TIMEOUT + 0.5))
        with self._state_lock:
            if self._thread is thread and thread and not thread.is_alive():
                self._thread = None
        log.debug("[AUDIO] Stopped listening")

    def _listen_adaptive_pause(self, source, timeout, phrase_time_limit,
                               short_pause, long_pause, long_after):
        """speech_recognition's listen() with a DURATION-ADAPTIVE end-of-phrase pause.

        Faithful copy of sr.Recognizer._listen (sr 3.16) — same energy detection,
        non-speaking trimming, phrase cap, and WaitTimeoutError — with ONE change:
        the silence required to END a phrase grows once the utterance gets long.
          • a short command finalises after `short_pause`s of silence (snappy — no
            more 1.4 s wait between commands);
          • a long dictated prompt that has been speaking for `long_after`s needs
            `long_pause`s of silence before it ends, so a natural mid-sentence pause
            no longer cuts it off.
        Stock listen() can't do this because it reads pause_threshold once per phrase.
        """
        import audioop as _audioop, collections as _collections, math as _math
        import speech_recognition as _sr
        rec = self.recognizer
        seconds_per_buffer = float(source.CHUNK) / source.SAMPLE_RATE
        phrase_buffer_count = int(_math.ceil(rec.phrase_threshold / seconds_per_buffer))
        non_speaking_buffer_count = int(_math.ceil(rec.non_speaking_duration / seconds_per_buffer))
        short_count = int(_math.ceil(max(0.05, short_pause) / seconds_per_buffer))
        long_count = int(_math.ceil(max(short_pause, long_pause) / seconds_per_buffer))

        elapsed_time = 0
        buffer = b""
        while True:
            frames = _collections.deque()
            # store audio input until the phrase starts
            while True:
                elapsed_time += seconds_per_buffer
                if timeout and elapsed_time > timeout:
                    raise _sr.WaitTimeoutError("listening timed out while waiting for phrase to start")
                buffer = source.stream.read(source.CHUNK)
                if len(buffer) == 0:
                    break
                frames.append(buffer)
                if len(frames) > non_speaking_buffer_count:
                    frames.popleft()
                energy = _audioop.rms(buffer, source.SAMPLE_WIDTH)
                if energy > rec.energy_threshold:
                    break
                if rec.dynamic_energy_threshold:
                    damping = rec.dynamic_energy_adjustment_damping ** seconds_per_buffer
                    target_energy = energy * rec.dynamic_energy_ratio
                    rec.energy_threshold = rec.energy_threshold * damping + target_energy * (1 - damping)

            # read audio input until the phrase ends
            pause_count, phrase_count = 0, 0
            phrase_start_time = elapsed_time
            while True:
                elapsed_time += seconds_per_buffer
                if phrase_time_limit and elapsed_time - phrase_start_time > phrase_time_limit:
                    break
                buffer = source.stream.read(source.CHUNK)
                if len(buffer) == 0:
                    break
                frames.append(buffer)
                phrase_count += 1
                energy = _audioop.rms(buffer, source.SAMPLE_WIDTH)
                if energy > rec.energy_threshold:
                    pause_count = 0
                else:
                    pause_count += 1
                # ── the only behavioural change vs sr: the pause needed to END the
                # phrase depends on how long the user has been speaking.
                speech_elapsed = elapsed_time - phrase_start_time
                cur_pause_count = long_count if speech_elapsed >= long_after else short_count
                if pause_count > cur_pause_count:
                    break
                if rec.dynamic_energy_threshold:
                    damping = rec.dynamic_energy_adjustment_damping ** seconds_per_buffer
                    target_energy = energy * rec.dynamic_energy_ratio
                    rec.energy_threshold = rec.energy_threshold * damping + target_energy * (1 - damping)

            phrase_count -= pause_count
            if phrase_count >= phrase_buffer_count or len(buffer) == 0:
                break

        for _ in range(max(0, pause_count - non_speaking_buffer_count)):
            if frames:
                frames.pop()
        return _sr.AudioData(b"".join(frames), source.SAMPLE_RATE, source.SAMPLE_WIDTH)

    def _speak_prompt(self, text: str):
        try:
            from eli.perception import tts_router
            tts_router.speak(text)
        except Exception:
            log.debug("suppressed exception", exc_info=True)

    def begin_capture_script(self, steps: list, done=None, *, prompt_start: str = "") -> dict:
        """Run a capture SCRIPT through the running mic loop: each captured clean clip
        goes to steps[i]['sink'](int16, sr) and the next cue is spoken; done() runs
        once after the last step. Shared by wake enrollment, voice training, and
        labelled-emotion capture — one mechanism, no second microphone."""
        steps = [s for s in (steps or []) if callable(s.get("sink"))]
        if not steps:
            return {"ok": False, "error": "empty capture script"}
        self._capture_steps = steps
        self._capture_idx = 0
        self._capture_done = done
        if prompt_start:
            self._speak_prompt(prompt_start)
        self._speak_prompt(steps[0].get("prompt", "Speak now."))
        return {"ok": True, "samples": len(steps)}

    def listen_once(self, timeout=5) -> str:
        try:
            with self.microphone as source:
                audio = self.recognizer.listen(source, timeout=timeout, phrase_time_limit=PHRASE_TIME_LIMIT)
            from eli.perception.local_whisper_stt import transcribe_speech_recognition_audio as _eli_local_stt
            text = _eli_local_stt(audio).strip()
            text = _collapse_repeated_phrase(text, strip_punctuation=False)
            text = _eli_fast_command_alias(text)
            self.last_transcript = text
            return text
        except Exception:
            return ""

    def _recognize(self, audio) -> str:
        try:
            from eli.perception.local_whisper_stt import transcribe_speech_recognition_audio as _eli_local_stt
            raw = (_eli_local_stt(audio) or "").strip()
            return _collapse_repeated_phrase(raw, strip_punctuation=False)
        except Exception as _stt_err:
            log.debug(f"[STT][ERROR] transcription failed: {type(_stt_err).__name__}: {_stt_err}")
            return ""

    def _emit(self, cmd: str):
        cmd = _collapse_repeated_phrase(cmd)
        cmd = _eli_fast_command_alias(cmd)
        if not cmd:
            return

        print(f"🎤 [AUDIO] Command: '{cmd}'")
        self.last_transcript = cmd

        if self.callback:
            print("   ↳ CALLBACK IS SET, invoking now")
            try:
                self.callback(cmd)
            except Exception as e:
                log.debug(f"[AUDIO] Callback error: {e}")
        else:
            print("   ↳ NO CALLBACK SET")

        # Restore output after command dispatch.
        try:
            snap = getattr(self, "_eli_duck_snapshot", None)
            if snap is not None:
                _eli_restore_duck(snap)
                self._eli_duck_snapshot = None
        except Exception as e:
            log.debug(f"[AUDIO_DUCK][RESTORE_ERROR] {e}")

        # Short post-command gate so ELI/media output does not immediately get
        # re-transcribed as the next user command.
        try:
            gate_s = float(__import__("os").environ.get("ELI_STT_POST_COMMAND_ECHO_GATE", "0.5"))
        except Exception:
            gate_s = 0.5
        self._eli_ignore_until = __import__("time").monotonic() + gate_s
        self._eli_ignore_reason = "post_command_echo_gate"
        log.debug(f"[AUDIO_ECHO_GATE] ignoring mic for {gate_s:.1f}s after command dispatch")

    def _listen_loop(self):
        try:
            _suppress_alsa()
            with self.microphone as source:
                _restore_stderr()
                log.debug("[AUDIO] Microphone ready")
                # Adaptive recalibration: every ELI_STT_RECALIBRATE_EVERY cycles
                # of silence, redo ambient_noise to follow drifting fan/HVAC noise.
                _recal_every = int(os.environ.get("ELI_STT_RECALIBRATE_EVERY", "60"))
                _silent_streak = 0
                # Consecutive listen() timeouts mean no phrase even started, the only clean evidence
                # the room is quiet. (_silent_streak can't serve: it also counts the drowning case,
                # where captures keep arriving and transcribe to nothing.)
                _quiet_streak = 0
                _decay_after = int(os.environ.get("ELI_STT_NOISE_DECAY_CYCLES", "10"))

                from eli.core.paths import temp_path as _temp_path
                # Must match tts_router's lock default (same process writes it there,
                # reads it here) — this version's own name in the portable temp dir.
                _speaking_lock_path = os.environ.get("ELI_TTS_SPEAKING_LOCK") or str(
                    _temp_path("tts_speaking.lock")
                )

                def _eli_is_speaking() -> bool:
                    return speaking_lock_held(_speaking_lock_path)

                # Background TTS monitor. listen() blocks up to phrase_time_limit so the _eli_is_speaking()
                # guard never runs and TTS audio comes back as a transcript. A daemon thread polls the speaking
                # lock every 0.1s, so after listen() returns we can tell if TTS overlapped and drop the echo.
                import threading as _threading
                _tts_mon_last: list[float] = [0.0]   # shared: last seen active (monotonic)
                _tts_mon_stop = _threading.Event()
                _post_tts_drain_s = float(
                    os.environ.get("ELI_STT_POST_TTS_DRAIN_SEC", "1.5")
                )

                def _tts_monitor_fn():
                    while not _tts_mon_stop.is_set():
                        try:
                            if _eli_is_speaking():
                                _tts_mon_last[0] = time.monotonic()
                        except Exception:
                            log.debug("suppressed exception", exc_info=True)
                        time.sleep(0.1)

                _tts_mon_thread = _threading.Thread(
                    target=_tts_monitor_fn, daemon=True, name="eli-tts-monitor"
                )
                _tts_mon_thread.start()

                while self.is_listening and not self._stop_event.is_set():
                    try:
                        # Hard-pause mic capture while ELI's TTS is actively
                        # speaking. Without this, the mic transcribes ELI's
                        # own voice and triggers a chain of repeat commands.
                        if _eli_is_speaking():
                            _tts_mon_last[0] = time.monotonic()
                            time.sleep(0.15)
                            continue

                        # Post-TTS drain cooldown: if TTS ended less than _post_tts_drain_s ago,
                        # skip listen() and let PyAudio's ring buffer cycle out stale TTS frames
                        # before accepting mic input. Override: ELI_STT_POST_TTS_DRAIN_SEC.
                        if _tts_mon_last[0] > 0:
                            _drain_elapsed = time.monotonic() - _tts_mon_last[0]
                            if _drain_elapsed < _post_tts_drain_s:
                                time.sleep(0.15)
                                continue

                        self._listen_count = getattr(self, '_listen_count', 0) + 1
                        if self._listen_count <= 1 or self._listen_count % 20 == 0:
                            _vprint(f"👂 [AUDIO] Listening... (cycle {self._listen_count})")
                        # Wider pause window while armed (multi-word command): the default
                        # pause_threshold (1.20s) is set in __init__ and only adjusted when the gate
                        # is armed so natural pauses don't cut commands short.
                        if self._voice_gate.armed():
                            # Wider pause window while armed — user is mid-command
                            # and natural pauses (e.g. "play ... on spotify") must
                            # not cut the phrase short.
                            self.recognizer.pause_threshold = float(
                                os.environ.get("ELI_STT_ARMED_PAUSE", "1.4")
                            )
                            self.recognizer.non_speaking_duration = float(
                                os.environ.get("ELI_STT_NON_SPEAKING_DURATION", "0.35")
                            )
                            _active_phrase_limit = PHRASE_TIME_LIMIT
                        elif _allow_direct_chat():
                            # Direct listen mode: the user may speak long sentences. 1.5s of silence ends the phrase (short
                            # enough that "pause" or "next" dispatch promptly in mild noise, long enough not to cut natural
                            # pauses); a 20s cap guarantees a submit if noise prevents silence detection.
                            self.recognizer.pause_threshold = float(
                                os.environ.get("ELI_STT_DIRECT_PAUSE", "1.5")
                            )
                            self.recognizer.non_speaking_duration = float(
                                os.environ.get("ELI_STT_NON_SPEAKING_DURATION", "0.35")
                            )
                            _active_phrase_limit = float(
                                os.environ.get("ELI_STT_DIRECT_PHRASE_LIMIT", "20.0")
                            )
                        else:
                            # Tight pause when unarmed: we only listen for the wake word (1-3 words). 0.30s of silence is
                            # enough, and a shorter non_speaking_duration and phrase_time_limit shrink the whisper input for
                            # faster wake detection.
                            self.recognizer.pause_threshold = UNARMED_PAUSE_S
                            self.recognizer.non_speaking_duration = float(
                                os.environ.get("ELI_STT_UNARMED_NON_SPEAKING", "0.15")
                            )
                            _active_phrase_limit = float(
                                os.environ.get("ELI_STT_UNARMED_PHRASE_LIMIT", "3.0")
                            )

                        # Periodic recalibration during quiet periods so the
                        # energy threshold tracks ambient noise drift.
                        _do_recal = os.environ.get("ELI_STT_CALIBRATE", "0").lower() not in {"0", "false", "no", "off"}
                        if _do_recal and _silent_streak >= _recal_every and _recal_every > 0:
                            try:
                                _pre_recal = self.recognizer.energy_threshold
                                self.recognizer.adjust_for_ambient_noise(source, duration=0.5)
                                _recal_cap = float(os.environ.get("ELI_STT_CAL_CAP", "2000"))
                                if self.recognizer.energy_threshold > _recal_cap:
                                    self.recognizer.energy_threshold = _recal_cap
                                self._apply_voice_profile_bias()
                                print(
                                    f"🎚️ [AUDIO] Recalibrated ambient: "
                                    f"energy={self.recognizer.energy_threshold:.0f}",
                                    flush=True,
                                )
                            except Exception as _recal_err:
                                log.debug(f"[AUDIO] Recal failed: {_recal_err}")
                            _silent_streak = 0
                        elif not _do_recal and _silent_streak >= _recal_every and _recal_every > 0:
                            _silent_streak = 0  # reset counter even when calibration is off

                        _listen_start = time.monotonic()
                        _active_main_timeout = (
                            ARMED_MAIN_TIMEOUT if self._voice_gate.armed() else MAIN_TIMEOUT
                        )
                        # Duration-adaptive end-of-phrase pause for command/dictation states. Short commands finish
                        # after ELI_STT_SHORT_PAUSE (0.5s) of silence; past ELI_STT_LONG_AFTER (12s) it waits
                        # ELI_STT_LONG_PAUSE (2s) so a mid-sentence pause doesn't cut you off. Falls back to stock
                        # listen() on error.
                        _adaptive = os.environ.get("ELI_STT_ADAPTIVE_PAUSE", "1").lower() not in {"0", "false", "no", "off"}
                        _adaptive_state = self._voice_gate.armed() or _allow_direct_chat()
                        _used_limit = _active_phrase_limit   # cap the capture ran under
                        if _adaptive and _adaptive_state:
                            _ad_limit = max(_active_phrase_limit, float(os.environ.get("ELI_STT_ADAPTIVE_PHRASE_LIMIT", "45.0")))
                            try:
                                audio = self._listen_adaptive_pause(
                                    source, timeout=_active_main_timeout, phrase_time_limit=_ad_limit,
                                    short_pause=float(os.environ.get("ELI_STT_SHORT_PAUSE", "0.5")),
                                    long_pause=float(os.environ.get("ELI_STT_LONG_PAUSE", "2.0")),
                                    long_after=float(os.environ.get("ELI_STT_LONG_AFTER", "12.0")),
                                )
                                _used_limit = _ad_limit
                            except sr.WaitTimeoutError:
                                raise
                            except Exception as _ad_err:
                                log.debug(f"[AUDIO] adaptive listen failed, using stock listen(): {_ad_err}")
                                audio = self.recognizer.listen(
                                    source, timeout=_active_main_timeout,
                                    phrase_time_limit=_active_phrase_limit,
                                )
                        else:
                            audio = self.recognizer.listen(
                                source, timeout=_active_main_timeout,
                                phrase_time_limit=_active_phrase_limit,
                            )
                    except sr.WaitTimeoutError:
                        if self._voice_gate.armed() and self._eli_duck_snapshot is not None:
                            self._voice_gate.touch_arm()
                        # Restore duck if the gate expired while we were waiting
                        # for the user to speak (covers arm_incomplete → silence → timeout).
                        if self._eli_duck_snapshot is not None and not self._voice_gate.armed():
                            try:
                                _eli_restore_duck(self._eli_duck_snapshot)
                                self._eli_duck_snapshot = None
                                log.debug("[AUDIO_DUCK] Gate expired (no speech) — volume restored")
                            except Exception as _re:
                                log.debug(f"[AUDIO_DUCK][RESTORE_ERROR] {_re}")
                        if _STT_VERBOSE and getattr(source, "stream", None) is not None:
                            try:
                                import audioop as _aop
                                _peek = source.stream.read(source.CHUNK)
                                _prms = _aop.rms(_peek, source.SAMPLE_WIDTH) if _peek else 0
                                if self._listen_count % 10 == 0:
                                    print(
                                        f"🔇 [AUDIO] listen timeout — peek RMS={_prms} "
                                        f"threshold={self.recognizer.energy_threshold:.0f}",
                                        flush=True,
                                    )
                                if not _peek or _prms == 0:
                                    self._dead_stream_streak = getattr(self, "_dead_stream_streak", 0) + 1
                                else:
                                    self._dead_stream_streak = 0
                                if self._dead_stream_streak >= 5:
                                    print(
                                        "⚠️ [AUDIO] Mic stream is silent — re-opening capture. "
                                        "Try: export ELI_MIC_PULSE_SOURCE=\"$(pactl get-default-source)\"",
                                        flush=True,
                                    )
                                    try:
                                        source.__exit__(None, None, None)
                                        source.__enter__()
                                        self._dead_stream_streak = 0
                                    except Exception as _reopen_err:
                                        log.debug(f"[AUDIO] mic re-open failed: {_reopen_err}")
                            except Exception:
                                log.debug("suppressed exception", exc_info=True)
                        # Nothing crossed the gate: the room is quiet. If an earlier noise episode
                        # lifted the threshold, walk it back down so the mic recovers its
                        # sensitivity instead of staying deafened after the music stops.
                        _quiet_streak += 1
                        if _decay_after > 0 and _quiet_streak >= _decay_after:
                            self._decay_threshold_toward_base()
                            _quiet_streak = 0
                        continue
                    except Exception as e:
                        if not self.is_listening or self._stop_event.is_set():
                            break
                        # Shared-microphone recovery. listen_once() and calibration `with self.microphone` on the same
                        # object, and __exit__ sets stream = None under this loop. Every later listen() then raised
                        # "Audio source must be entered" at full speed and pinned a core. Re-enter the source instead.
                        if getattr(source, "stream", None) is None:
                            try:
                                source.__enter__()
                                log.debug("[AUDIO] mic stream was closed by another "
                                          "capture path — re-entered")
                                continue
                            except Exception as _reenter_err:
                                log.debug(f"[AUDIO] mic re-enter failed: {_reenter_err}")
                                time.sleep(0.5)
                                continue
                        # Rate-limit the generic error so a persistent fault can
                        # never bury the log (or the disk) again.
                        _now_err = time.monotonic()
                        self._listen_err_count = getattr(self, "_listen_err_count", 0) + 1
                        if _now_err - getattr(self, "_listen_err_last_log", 0.0) >= 5.0:
                            _n = self._listen_err_count
                            log.debug(f"[AUDIO] Listen error: {e}"
                                      + (f" (×{_n} in the last 5s)" if _n > 1 else ""))
                            self._listen_err_last_log = _now_err
                            self._listen_err_count = 0
                        time.sleep(0.1)
                        continue

                    _quiet_streak = 0          # a phrase started; room is not quiet
                    transcript = self._recognize(audio)

                    # Noise self-heal. A capture that ran to the phrase cap never saw silence, so the noise floor
                    # sits above energy_threshold and the phrase can't finalise. With an empty transcript that isn't
                    # someone talking for six seconds, the mic is drowning. Left alone it spins forever
                    # transcribing noise into nothing, and the only sign is ELI going quiet.
                    try:
                        import audioop as _aop
                        _raw = audio.get_raw_data()
                        _cap_dur = len(_raw) / float(audio.sample_width * audio.sample_rate)
                        _ran_to_cap = _used_limit and _cap_dur >= float(_used_limit) * 0.95
                        if _ran_to_cap and not (transcript or "").strip():
                            self._noise_stuck_streak += 1
                            if self._noise_stuck_streak >= _STT_NOISE_STUCK_CYCLES:
                                if self._adapt_threshold_to_noise(_aop.rms(_raw, audio.sample_width)):
                                    self._noise_stuck_streak = 0
                        elif (transcript or "").strip():
                            # Real speech got through — the gate is where it should be.
                            self._noise_stuck_streak = 0
                    except Exception:
                        log.debug("[AUDIO_ADAPT] noise check failed", exc_info=True)

                    # Acoustic wake-word detector (self-trained, robust over music). When unarmed and a local model
                    # is trained, score the captured audio directly: it catches "computer" even when whisper
                    # transcribed the music instead. Inject the wake word so VoiceGate arms naturally. No model is a
                    # no-op, errors are ignored. ELI_WAKE_ACOUSTIC=0 disables it.
                    if (os.environ.get("ELI_WAKE_ACOUSTIC", "1").lower() not in {"0", "false", "no", "off"}
                            and not self._voice_gate.armed()):
                        try:
                            from eli.perception import wakeword as _ww
                            _wd = _ww.get_detector()
                            if _wd is not None:
                                _raw = audio.get_raw_data()
                                _sw = int(getattr(audio, "sample_width", 2) or 2)
                                _asr = int(getattr(audio, "sample_rate", 16000) or 16000)
                                if _sw == 2 and _raw:
                                    _pcm = np.frombuffer(_raw, dtype=np.int16)
                                    if _asr != 16000 and len(_pcm) > 1:
                                        _pcm = (_ww._resample(_pcm.astype("float32") / 32768.0, _asr, 16000) * 32767).astype("int16")
                                    if _wd.is_wake(_pcm):
                                        _low = (transcript or "").lower()
                                        if not any(_low.startswith(_w) for _w in WAKE_WORDS):
                                            transcript = (primary_wake_word() + " " + (transcript or "")).strip()
                                            _vprint("🔊 [AUDIO] acoustic wake-word detected (over noise/music)", flush=True)
                        except Exception:
                            log.debug("suppressed exception", exc_info=True)

                    if not transcript:
                        _silent_streak += 1
                        continue
                    _silent_streak = 0

                    # TTS window overlap check. The background monitor stamps _tts_mon_last[0] whenever TTS is
                    # active; if that stamp is at or after _listen_start (0.2s pre-roll tolerance), TTS was playing
                    # with the mic open and the transcript is ELI's own voice. Drop it and restart the drain
                    # cooldown so the next listen() waits for fresh frames.
                    if _tts_mon_last[0] >= _listen_start - 0.2:
                        _tts_mon_last[0] = time.monotonic()   # restart drain timer
                        _vprint(
                            f"🔇 [AUDIO_ECHO_GATE] TTS active during listen window — dropped: "
                            f"{transcript!r}",
                            flush=True,
                        )
                        continue

                    # If the lock appeared during the listen() call (TTS
                    # started while we were still capturing), drop the
                    # transcript — it is almost certainly ELI's own voice.
                    if _eli_is_speaking():
                        _vprint(
                            f"🔇 [AUDIO_ECHO_GATE] dropped transcript captured during TTS: {transcript!r}",
                            flush=True,
                        )
                        continue
                    # Mic-capture script (wake enrollment, voice training, emotion). Past the TTS-echo guards this
                    # is clean user speech: each clip feeds the current step's sink, then the next cue is spoken;
                    # after the last step the 'done' callback runs in the background (retrain the wake model, build
                    # the voice/emotion profile). Skips command routing.
                    if getattr(self, "_capture_steps", None) and self._capture_idx < len(self._capture_steps):
                        try:
                            _raw = audio.get_raw_data()
                            _asr = int(getattr(audio, "sample_rate", 16000) or 16000)
                            if int(getattr(audio, "sample_width", 2) or 2) == 2 and _raw:
                                _pcm = np.frombuffer(_raw, dtype=np.int16)
                                _step = self._capture_steps[self._capture_idx]
                                try:
                                    _step["sink"](_pcm, _asr)
                                except Exception as _sk:
                                    log.debug(f"[CAPTURE] sink failed: {_sk}")
                                self._capture_idx += 1
                                if self._capture_idx < len(self._capture_steps):
                                    self._speak_prompt(self._capture_steps[self._capture_idx].get("prompt", "Again."))
                                else:
                                    _done = self._capture_done
                                    self._capture_steps = []
                                    self._capture_done = None
                                    self._speak_prompt("Thanks. Working on it now.")
                                    if _done:
                                        import threading as _th_cap
                                        _th_cap.Thread(target=_done, daemon=True,
                                                       name="eli-capture-done").start()
                        except Exception as _cap_err:
                            log.debug(f"[CAPTURE] capture failed: {_cap_err}")
                        continue

                    # Publish the user's vocal tone for cognition in real time: on a genuine command, read
                    # prosody/emotion from this audio and publish it on a side channel the engine reads to adapt its
                    # reply (no callback change). Cheap (numpy), best effort.
                    if os.environ.get("ELI_VOICE_TONE", "1").lower() not in {"0", "false", "no", "off"}:
                        try:
                            _raw = audio.get_raw_data()
                            _asr = int(getattr(audio, "sample_rate", 16000) or 16000)
                            if int(getattr(audio, "sample_width", 2) or 2) == 2 and _raw and len(_raw) > 4000:
                                from eli.perception import voice_profile as _vp
                                _tone = _vp.classify_tone(np.frombuffer(_raw, dtype=np.int16), sr=_asr)
                                if _tone.get("ok"):
                                    _vp.set_last_tone(_tone)
                        except Exception:
                            log.debug("suppressed exception", exc_info=True)

                    # The voice profile learns from what the gate takes as the owner's (_learn_voice, at the
                    # wake word and a command sent on), not from every capture: here, it learnt the songs
                    # the mic transcribed.
                    transcript_display = _eli_fast_command_alias(transcript)
                    transcript_route = _collapse_repeated_phrase(transcript_display, strip_punctuation=True)
                    # Speaker-bleed filter: when media is audible and the transcript
                    # looks like a song-loop capture (high token-repetition density),
                    # drop it. Real commands rarely have >60% repetition.
                    try:
                        _words = transcript_route.split()
                        if len(_words) >= 4 and _eli_media_probably_audible():
                            _unique = len(set(_words))
                            _rep_ratio = 1.0 - (_unique / len(_words))
                            if _rep_ratio >= 0.5:
                                _vprint(
                                    f"🎵 [AUDIO_BLEED_FILTER] dropped likely-music transcript "
                                    f"(rep_ratio={_rep_ratio:.2f}): {transcript_display!r}",
                                    flush=True,
                                )
                                continue
                    except Exception:
                        log.debug("suppressed exception", exc_info=True)
                    _heard_preview = (
                        transcript_display if len(transcript_display) <= 80
                        else (transcript_display[:77] + "...")
                    )
                    _vprint(f"👂 [AUDIO] Heard ({len(transcript_display)} chars): '{_heard_preview}'", flush=True)

                    # Drop mic input during short post-command cooldown.
                    try:
                        now_mono = __import__("time").monotonic()
                        if now_mono < getattr(self, "_eli_ignore_until", 0.0):
                            left = getattr(self, "_eli_ignore_until", 0.0) - now_mono
                            _vprint(
                                f"🛡️ [AUDIO_ECHO_GATE] ignored during cooldown "
                                f"({left:.1f}s left): {transcript_display!r}",
                                flush=True,
                            )
                            continue
                    except Exception:
                        log.debug("suppressed exception", exc_info=True)

                    # Drop obvious assistant/TTS echo.
                    try:
                        if _eli_echo_like_assistant_output(transcript_route):
                            _vprint(f"🛡️ [AUDIO_ECHO_GATE] ignored assistant echo: {transcript_display!r}", flush=True)
                            continue
                    except Exception:
                        log.debug("suppressed exception", exc_info=True)

                    self.audio_queue.put(transcript_display)

                    # Restore volume if we took a duck snapshot but the gate
                    # expired without ever dispatching a command (e.g. arm →
                    # arm_incomplete → user went silent → gate timed out).
                    if self._eli_duck_snapshot is not None and not self._voice_gate.armed():
                        try:
                            _eli_restore_duck(self._eli_duck_snapshot)
                            self._eli_duck_snapshot = None
                            log.debug("[AUDIO_DUCK] Gate expired without dispatch — volume restored")
                        except Exception as _re:
                            log.debug(f"[AUDIO_DUCK][RESTORE_ERROR] {_re}")

                    action, payload, wake = self._voice_gate.classify(transcript_route)

                    if action == "arm":
                        print(f"🔊 [AUDIO] Wake word detected: '{wake}'")
                        print("🎧 [AUDIO] Guarded command window armed")
                        self._learn_voice(audio)
                        try:
                            # Only snapshot+duck if not already ducked.
                            # Re-arm (user says wake word twice) must NOT overwrite
                            # the original pre-duck volume with the ducked level.
                            if self._eli_duck_snapshot is None:
                                self._eli_duck_snapshot = _eli_duck_output()
                                media_player_duck_pause()
                            else:
                                log.debug("[AUDIO_DUCK] Already ducked — keeping existing snapshot")
                        except Exception as e:
                            log.debug(f"[AUDIO_DUCK][ERROR] {e}")
                        continue

                    if action == "arm_incomplete":
                        print(f"🔄 [AUDIO] Waiting for command target...")
                        # Keep listening — volume already ducked, window already armed
                        continue

                    if action == "guarded_without_wake":
                        print("⚠️ [AUDIO] guarded — wake word required", flush=True)
                        continue

                    if action == "ignore_unarmed":
                        _vprint("🫥 [AUDIO] ignored — no wake word", flush=True)
                        # _vprint is stdout-only and off unless ELI_STT_VERBOSE=1, so a correctly heard command dropped
                        # for lack of a wake word left no trace, indistinguishable from a dead microphone (which is how
                        # a working mic got reported broken).
                        _now_hint = time.monotonic()
                        if _now_hint - getattr(self, "_last_wake_hint_ts", 0.0) >= 45.0:
                            _pw = primary_wake_word()
                            print(
                                f"💡 [AUDIO] Heard speech but no wake word — say "
                                f"{_pw!r} first (e.g. \"{_pw}, pause music\"). "
                                f"Set ELI_DISABLE_WAKE_WORD=1 to disable.",
                                flush=True,
                            )
                            self._last_wake_hint_ts = _now_hint
                        log.debug(
                            f"[AUDIO] dropped (no wake word; say {primary_wake_word()!r} first, "
                            f"or enable direct chat): {transcript_display!r}"
                        )
                        continue

                    if action == "ignore_too_short":
                        _vprint(
                            f"🫥 [AUDIO] ignored — too short "
                            f"({_word_count(transcript_route)} words, need {MIN_DIRECT_CHAT_WORDS})",
                            flush=True,
                        )
                        continue

                    if action == "ignore":
                        continue

                    if action == "dispatch" and payload:
                        # A command the decoder was not sure of is not carried out or chatted about: the
                        # window opens again so it can just be said again.
                        from eli.perception.local_whisper_stt import heard_clearly
                        if not heard_clearly(transcript_display):
                            print(f"❓ [AUDIO] not sure of what was said: {transcript_display!r}; say it again",
                                  flush=True)
                            self._voice_gate.arm()
                            _unclear = getattr(self, "on_unclear", None)
                            if callable(_unclear):
                                try:
                                    _unclear(transcript_display)
                                except RuntimeError:      # the window it reports to has closed
                                    log.warning("[AUDIO] the unclear-command notice had nowhere to go", exc_info=True)
                            continue
                        self._learn_voice(audio)
                        self._emit(transcript_display)
                        continue
        finally:
            try:
                _tts_mon_stop.set()
            except Exception:
                log.debug("suppressed exception", exc_info=True)
            with self._state_lock:
                self.is_listening = False
                self._thread = None


_AUDIO_STT: Optional[ELIAudioSTT] = None


def get_audio_stt():
    global _AUDIO_STT
    if _AUDIO_STT is None:
        _AUDIO_STT = ELIAudioSTT()
    return _AUDIO_STT


def _get_recognizer():
    """Return the active sr.Recognizer if STT is running, else None."""
    if _AUDIO_STT is not None:
        return _AUDIO_STT.recognizer
    return None


def start_audio_listening(callback=None):
    try:
        get_audio_stt().start_listening(callback)
        return True
    except Exception as e:
        log.debug(f"[STT] start failed: {e}")
        return False


def stop_audio_listening():
    global _AUDIO_STT
    if _AUDIO_STT is not None:
        _AUDIO_STT.stop_listening()
    return True


def listen_for_command(timeout=5):
    try:
        return get_audio_stt().listen_once(timeout)
    except Exception:
        return ""

# Noise-alias hardening: keep useful normalisation but block dangerous garbage aliases ("valium up"
# / "value mode" / "follow him up" -> "volume up"). They are common TV/music false positives and
# must not become commands.

_LEGACY_MEDIA_VOICE_ALIAS = globals().get("_media_voice_alias_legacy")

def _audio_compact(text):
    return " ".join(str(text or "").lower().replace("-", " ").replace("_", " ").split())

def _audio_noise_alias(text):
    c = _audio_compact(text)
    exact = {
        "valium up", "valium op", "valium mop", "valiumo", "valiumoth",
        "value up", "value op", "value more", "value mode",
        "volume mode",
        "follow him up", "follow him down", "follow mo", "follow more",
        "vanya mok", "violin up",
        "i'll find you more", "i'll tell you more", "i'll use more",
        "fire them up", "firemup", "for you more",
        "the volume up",
    }
    if c in exact:
        return True
    return any(frag in c for frag in (
        "valium", "follow him", "vanya mok", "violin up"
    ))

def _eli_media_voice_alias(text: str) -> str:
    raw = str(text or "")
    compact = _audio_compact(raw)

    canonical = {
        "volume up": "volume up",
        "volume down": "volume down",
        "vol up": "volume up",
        "vol down": "volume down",
        "mute": "mute",
        "unmute": "unmute",
        "play": "play",
        "pause": "pause",
        "resume": "resume",
        "stop": "stop",
        "next": "next",
        "previous": "previous",
    }

    if compact in canonical:
        mapped = canonical[compact]
        if mapped != raw.strip().lower():
            log.debug(f"[STT_ALIAS] {raw!r} -> {mapped!r}")
        return mapped

    if _audio_noise_alias(raw):
        log.debug(f"[STT_ALIAS_BLOCKED_FINAL] {raw!r} not converted")
        return raw

    if callable(_LEGACY_MEDIA_VOICE_ALIAS):
        try:
            mapped = str(_LEGACY_MEDIA_VOICE_ALIAS(raw) or raw)
            mapped_compact = _audio_compact(mapped)

            if _audio_noise_alias(raw) and mapped_compact in {
                "volume up", "volume down", "mute", "unmute",
                "play", "pause", "resume", "stop", "next", "previous"
            }:
                log.debug(f"[STT_ALIAS_BLOCKED_FINAL] old alias tried {raw!r} -> {mapped!r}")
                return raw

            return mapped
        except Exception as e:
            log.debug(f"[STT_ALIAS_BLOCKED_FINAL] alias error: {e}")
            return raw

    return raw

