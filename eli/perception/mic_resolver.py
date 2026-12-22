"""
ELI microphone resolver — pick a capture device that actually delivers audio,
for any user on any machine, with a Bluetooth or wired mic, with no manual
configuration.

Why this exists
---------------
"Just use the OS default input" is not enough in the wild:

* On Linux/PipeWire+Pulse the default *source* is frequently a stale or phantom
  device — e.g. a Bluetooth headset that disconnected but is still registered as
  default. Opening it blocks forever and never delivers frames.
* The raw ALSA ``default`` PCM is often wired through dead JACK/virtual PCMs and
  blocks on read.
* Probing audio devices in-process is unsafe: opening some ALSA plugin PCMs (or
  abandoning a blocked PortAudio stream) can segfault the interpreter.

Strategy
--------
Resolve a *working* device by actively probing candidates, each probe isolated
in a short-lived **subprocess** (so a hang or segfault cannot take ELI down) and
bounded by a timeout (so a dead device cannot stall startup). An active read is
both the correct liveness signal (a suspended PipeWire source resumes within
~1s when actually read) and far faster than recording-to-file.

On **every** platform, PortAudio inputs are ranked before probing: USB and
headset/Bluetooth mics (AirPods, Turtle Beach Chat, Trust USB, …) ahead of
built-in/webcam/virtual routes; the OS default breaks ties but does not override
a better-ranked live device. Linux additionally tries Pulse/PipeWire sources
(``PULSE_SOURCE`` pin) after direct hardware when the ``pulse`` wrapper is needed.

Result is cached for the process. Honors ``ELI_MIC_DEVICE_INDEX`` (explicit
override, no probing) and ``ELI_MIC_AUTORESOLVE=0`` (disable, use OS default).
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import sys
from dataclasses import dataclass
from typing import List, Optional, Tuple

try:  # logging is best-effort; never let it break resolution
    from eli.utils.log import get_logger  # type: ignore

    log = get_logger(__name__)
except Exception:  # pragma: no cover - logging optional
    import logging

    log = logging.getLogger(__name__)


@dataclass
class CaptureChoice:
    """A resolved capture target.

    device_index: PortAudio index to hand to ``sr.Microphone`` (None = default).
    pulse_source: if set, ELI should ``os.environ['PULSE_SOURCE'] = …`` before
        opening the mic so libpulse connects to this specific source.
    reason: human-readable explanation, surfaced in diagnostics/logs.
    device_name: PortAudio name captured in the SAME enumeration as device_index.
        Indices are not stable between ``PyAudio()`` instances, so callers should
        re-resolve via :func:`live_device_index` rather than trust the raw index.
    """

    device_index: Optional[int]
    pulse_source: Optional[str]
    reason: str
    device_name: Optional[str] = None


_CACHED: Optional[CaptureChoice] = None


@contextlib.contextmanager
def _quiet_alsa():
    """Silence the ALSA/JACK stderr storm PortAudio emits while enumerating devices.

    Constructing ``pyaudio.PyAudio()`` on Linux probes every ALSA plugin and the JACK
    server, printing dozens of ``Unknown PCM``/``jack server is not running`` lines each
    time — pure noise that makes a healthy launch look broken. Redirect fd 2 for the
    duration; always restored, and a no-op if the dup fails.
    """
    saved = None
    devnull = None
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        saved = os.dup(2)
        os.dup2(devnull, 2)
    except Exception:
        saved = None
    try:
        yield
    finally:
        try:
            if saved is not None:
                os.dup2(saved, 2)
                os.close(saved)
            if devnull is not None:
                os.close(devnull)
        except Exception:
            log.debug("mic_resolver: stderr restore failed", exc_info=True)


def _device_name_at(index: Optional[int]) -> Optional[str]:
    """PortAudio device name at ``index`` in a fresh enumeration (None if unavailable)."""
    if index is None:
        return None
    try:
        import pyaudio
    except Exception:
        return None
    p = None
    try:
        with _quiet_alsa():
            p = pyaudio.PyAudio()
            if 0 <= index < p.get_device_count():
                return str(p.get_device_info_by_index(index).get("name") or "") or None
    except Exception:
        return None
    finally:
        if p is not None:
            try:
                p.terminate()
            except Exception:
                log.debug("mic_resolver: PyAudio terminate failed", exc_info=True)
    return None


def live_device_index(choice: "CaptureChoice") -> Optional[int]:
    """Re-resolve ``choice`` to an index valid in THIS process, by device name.

    PortAudio indices are NOT stable across ``PyAudio()`` instances on Linux: the list
    is rebuilt each time and shifts with whichever ALSA/JACK plugins happen to
    initialise. The resolver probed with one instance (e.g. 'pulse' at 14 of 19) and the
    caller opens with another (which may only see 10) — handing the raw integer over
    then blows up with "Device index out of range" and silently falls back to the OS
    default, which can be a completely different microphone. Look the NAME up freshly
    against the enumeration the caller will actually use; fall back to the stored index
    only when the name can't be found (or was never captured).
    """
    name = getattr(choice, "device_name", None)
    idx = choice.device_index
    if not name:
        return idx
    try:
        import pyaudio
    except Exception:
        return idx
    p = None
    try:
        with _quiet_alsa():
            p = pyaudio.PyAudio()
            count = p.get_device_count()
            # Exact name match on an input-capable device wins.
            for i in range(count):
                try:
                    info = p.get_device_info_by_index(i)
                except Exception:
                    continue
                if info.get("maxInputChannels", 0) > 0 and str(info.get("name") or "") == name:
                    return i
            # Name is gone (device unplugged / different audio stack): only trust the
            # stored index if it is still in range AND still an input device.
            if idx is not None and 0 <= idx < count:
                try:
                    if p.get_device_info_by_index(idx).get("maxInputChannels", 0) > 0:
                        return idx
                except Exception:
                    log.debug("mic_resolver: device info read failed", exc_info=True)
            return None  # let the caller use the OS default rather than a wrong device
    except Exception:
        return idx
    finally:
        if p is not None:
            try:
                p.terminate()
            except Exception:
                log.debug("mic_resolver: PyAudio terminate failed", exc_info=True)


def _autoresolve_enabled() -> bool:
    return os.environ.get("ELI_MIC_AUTORESOLVE", "1").lower() not in {"0", "false", "no", "off"}


def _probe_timeout() -> float:
    try:
        return max(1.5, float(os.environ.get("ELI_MIC_PROBE_TIMEOUT", "3.0")))
    except (TypeError, ValueError):
        return 3.0


def _max_candidates() -> int:
    try:
        return max(1, int(os.environ.get("ELI_MIC_PROBE_MAX", "16")))
    except (TypeError, ValueError):
        return 16


# ── PortAudio enumeration (in-process: enumeration is safe; opening is not) ──
def _pulse_device_index() -> Optional[int]:
    """Index of the PortAudio 'pulse' device (PipeWire/PulseAudio route)."""
    try:
        import pyaudio
    except Exception:
        return None
    p = None
    try:
        with _quiet_alsa():
            p = pyaudio.PyAudio()
            for i in range(p.get_device_count()):
                try:
                    info = p.get_device_info_by_index(i)
                except Exception:
                    continue
                if info.get("maxInputChannels", 0) > 0 and info.get("name") == "pulse":
                    return i
    except Exception:
        return None
    finally:
        if p is not None:
            try:
                p.terminate()
            except Exception:
                log.debug("mic_resolver: PyAudio.terminate() failed", exc_info=True)
    return None


def _input_device_indices() -> List[Tuple[int, str]]:
    """All PortAudio input devices as (index, name), default first (legacy helper)."""
    default_idx, devices = _enumerate_input_devices()
    if default_idx is None:
        return devices
    out: List[Tuple[int, str]] = []
    default_name = next((nm for i, nm in devices if i == default_idx), "")
    out.append((default_idx, default_name))
    for idx, nm in devices:
        if idx != default_idx:
            out.append((idx, nm))
    return out


def _enumerate_input_devices() -> Tuple[Optional[int], List[Tuple[int, str]]]:
    """All PortAudio input devices as (index, name), plus the OS default index.

    The NAME is captured inside the enumeration that produced the index — the only
    place the two are guaranteed to correspond (indices shift between PyAudio
    instances; see live_device_index).
    """
    try:
        import pyaudio
    except Exception:
        return None, []
    p = None
    devices: List[Tuple[int, str]] = []
    default_idx: Optional[int] = None
    try:
        with _quiet_alsa():
            p = pyaudio.PyAudio()
        try:
            default_idx = int(p.get_default_input_device_info().get("index"))
        except Exception:
            default_idx = None
        for i in range(p.get_device_count()):
            try:
                info = p.get_device_info_by_index(i)
            except Exception:
                continue
            if info.get("maxInputChannels", 0) > 0:
                devices.append((i, str(info.get("name") or "")))
    except Exception:
        return default_idx, devices
    finally:
        if p is not None:
            try:
                p.terminate()
            except Exception:
                log.debug("mic_resolver: PyAudio.terminate() failed", exc_info=True)
    return default_idx, devices


# ── PulseAudio/PipeWire source enumeration (subprocess, isolated) ──
def _pactl(*args: str, timeout: float = 2.0) -> Optional[str]:
    try:
        r = subprocess.run(
            ["pactl", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if r.returncode == 0:
            return r.stdout
    except Exception:
        return None
    return None


def _pulse_sources() -> Tuple[List[str], Optional[str]]:
    """Return (ordered non-monitor source names, default source name).

    Order: default first, then wired ``alsa_input`` sources, then Bluetooth,
    then anything else. Monitors are excluded — they are loopbacks of outputs,
    not microphones.
    """
    listing = _pactl("list", "short", "sources")
    if listing is None:
        return [], None
    default = (_pactl("get-default-source") or "").strip() or None

    names: List[str] = []
    for line in listing.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        name = parts[1].strip()
        if not name or name.endswith(".monitor"):
            continue
        names.append(name)

    def rank(n: str) -> int:
        if default and n == default:
            return 0
        if n.startswith("alsa_input"):
            return 1
        if n.startswith("bluez_input"):
            return 2
        return 3

    names.sort(key=rank)
    return names, default


# ── Probe a single candidate in an isolated subprocess ──
def _probe(device_index: Optional[int], pulse_source: Optional[str], timeout: float) -> bool:
    """True if the candidate delivers audio frames within ``timeout`` seconds.

    Runs ``python -m eli.perception.mic_resolver --probe`` so a hang or segfault
    is confined to the child; the parent enforces the timeout.
    """
    cmd = [
        sys.executable,
        "-m",
        "eli.perception.mic_resolver",
        "--probe",
        "-" if device_index is None else str(device_index),
        pulse_source or "-",
    ]
    env = dict(os.environ)
    env.pop("ELI_MIC_DEVICE_INDEX", None)  # don't recurse into override logic
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
        return r.returncode == 0 and r.stdout.strip().startswith("LIVE")
    except subprocess.TimeoutExpired:
        return False
    except Exception:
        return False


def _rank_capture_name(name: str, *, is_os_default: bool = False) -> tuple:
    """Cross-platform probe priority — lower tuple sorts earlier.

    USB / headset / Bluetooth before built-in and webcam; virtual loopback
    wrappers (pulse, Stereo Mix, Sound Mapper, …) last. ``is_os_default`` only
    breaks ties so a user's chosen default wins among peers, never ahead of a
    clearly better-ranked external mic.
    """
    low = (name or "").lower()
    n = name or ""
    tie = 0 if is_os_default else 1

    _VIRTUAL = (
        "sound mapper", "stereo mix", "loopback", ".monitor",
        "lavrate", "samplerate", "speexrate", "upmix", "vdownmix",
        "what u hear", "wave out mix", "secondary sound capture",
        "iec958", "spdif", "a52", "speex",
    )
    if low == "pulse" or any(v in low for v in _VIRTUAL):
        return (9, tie, n)
    if any(v in low for v in ("webcam", "camera", "facetime hd camera", "c920", "c922")):
        return (8, tie, n)
    # Gaming headsets often expose a stereo "Game" endpoint with no mic.
    if "game" in low and "chat" not in low and "mic" not in low:
        return (7, tie, n)
    if "usb" in low:
        return (0, tie, n)
    if any(v in low for v in ("airpod", "airpods", "bluetooth", "bluez")):
        return (1, tie, n)
    if "headset" in low or " chat" in f" {low}" or low.endswith(" chat"):
        return (2, tie, n)
    if "mic" in low or "microphone" in low:
        return (3, tie, n)
    if n == "default":
        return (4, tie, n)
    if low.startswith("hw:") or "hw:" in low:
        return (5, tie, n)
    if any(v in low for v in ("analog", "built-in", "built in", "internal", "array")):
        return (6, tie, n)
    return (5, tie, n)


def _rank_hardware_name(name: str) -> tuple:
    """Backward-compatible alias for Linux-focused tests."""
    return _rank_capture_name(name)


def _portaudio_candidates(*, exclude_pulse_wrapper: bool = True) -> List[Tuple[Optional[int], Optional[str], str, Optional[str]]]:
    """Ranked PortAudio inputs on every OS — USB/headset/Bluetooth before built-in/webcam/virtual."""
    default_idx, devices = _enumerate_input_devices()
    items = [
        (idx, nm)
        for idx, nm in devices
        if nm and (not exclude_pulse_wrapper or nm != "pulse")
    ]
    items.sort(
        key=lambda t: _rank_capture_name(t[1], is_os_default=(t[0] == default_idx))
    )
    return [(idx, None, f"portaudio:{idx}:{nm}", nm) for idx, nm in items]


# What the speakers play, looped back as an input: never a microphone.
_LOOPBACK = (".monitor", "monitor of", "stereo mix", "loopback", "what u hear", "wave out mix")


def _is_loopback(name: str) -> bool:
    low = (name or "").lower()
    return any(v in low for v in _LOOPBACK)


def _chosen_input(default_idx: Optional[int], devices: List[Tuple[int, str]], pulse_idx: Optional[int],
                  default_source: Optional[str]) -> Optional[Tuple[Optional[int], Optional[str], str, Optional[str]]]:
    """The input the system is set to, probed first: the person chose it, or the system moved to it when a headset
    connected, and it is what a browser on the same machine hears. Ranked by name instead, a USB microphone left in
    the room came before the Bluetooth headset being worn. On Linux the Pulse/PipeWire default source, by its own
    PortAudio device where PortAudio lists sources, else pinned through the 'pulse' device; unknown without pactl, as
    the ALSA default may be a loopback. Elsewhere PortAudio's default input. A loopback of an output is no choice."""
    if sys.platform.startswith("linux"):
        if not default_source or _is_loopback(default_source):
            return None
        idx = next((i for i, nm in devices if nm == default_source), None)
        if idx is not None:
            return (idx, None, f"portaudio:{idx}:{default_source}", default_source)
        return None if pulse_idx is None else (pulse_idx, default_source, f"pulse:{default_source}", "pulse")
    name = next((nm for i, nm in devices if i == default_idx), None)
    if name is None or _is_loopback(name):
        return None
    return (default_idx, None, f"portaudio:{default_idx}:{name}", name)


def _candidates() -> List[Tuple[Optional[int], Optional[str], str, Optional[str]]]:
    """Ordered (device_index, pulse_source, label, device_name) candidates to probe: the input the system is set
    to (_chosen_input), then the PortAudio inputs by name, then on Linux the Pulse/PipeWire sources.

    device_name is captured alongside the index in the same enumeration, so the pair
    stays consistent even though the index alone would not be.
    """
    cands: List[Tuple[Optional[int], Optional[str], str, Optional[str]]] = []
    pulse_idx, sources, default = None, [], None
    if sys.platform.startswith("linux"):
        pulse_idx = _pulse_device_index()
        sources, default = _pulse_sources()
    chosen = _chosen_input(*_enumerate_input_devices(), pulse_idx, default)
    if chosen is not None:
        cands.append(chosen)
    cands.extend(_portaudio_candidates())
    if pulse_idx is not None:
        cands.append((pulse_idx, None, "pulse:default-source", "pulse"))
        cands.extend((pulse_idx, s, f"pulse:{s}", "pulse") for s in sources)
    seen = set()
    cands = [c for c in cands if (c[0], c[1]) not in seen and not seen.add((c[0], c[1]))]
    return cands or [(None, None, "portaudio:default", None)]


def resolve_capture(force: bool = False) -> CaptureChoice:
    """Resolve a working capture device, probing candidates as needed (cached)."""
    global _CACHED
    if _CACHED is not None and not force:
        return _CACHED

    explicit_pulse = os.environ.get("ELI_MIC_PULSE_SOURCE", "").strip()
    if explicit_pulse:
        pulse_idx = _pulse_device_index()
        choice = CaptureChoice(
            pulse_idx,
            explicit_pulse,
            f"ELI_MIC_PULSE_SOURCE override ({explicit_pulse})",
            "pulse" if pulse_idx is not None else None,
        )
        if _probe(pulse_idx, explicit_pulse, _probe_timeout()):
            _CACHED = choice
            return _CACHED
        log.warning(
            "[MIC] ELI_MIC_PULSE_SOURCE=%r did not deliver audio during probe — falling back",
            explicit_pulse,
        )

    # 1) Explicit PortAudio index — honoured verbatim, no probing.
    explicit = os.environ.get("ELI_MIC_DEVICE_INDEX")
    if explicit is not None:
        try:
            idx = int(explicit)
            _CACHED = CaptureChoice(
                idx,
                None,
                "ELI_MIC_DEVICE_INDEX override",
                device_name=_device_name_at(idx),
            )
            return _CACHED
        except (TypeError, ValueError):
            log.debug("mic_resolver: invalid ELI_MIC_DEVICE_INDEX=%r, ignoring", explicit, exc_info=True)

    # 2) Auto-resolve disabled — use OS default.
    if not _autoresolve_enabled():
        _CACHED = CaptureChoice(None, None, "autoresolve disabled (ELI_MIC_AUTORESOLVE=0)")
        return _CACHED

    # 3) Probe candidates until one delivers audio.
    timeout = _probe_timeout()
    limit = _max_candidates()
    cands = _candidates()[:limit]
    for device_index, pulse_source, label, device_name in cands:
        if _probe(device_index, pulse_source, timeout):
            # The NAME came from the same enumeration as the index (see _candidates);
            # re-looking it up here would race the very instability we guard against.
            _CACHED = CaptureChoice(device_index, pulse_source, f"probed live: {label}",
                                    device_name=device_name)
            log.info(
                "[MIC] Auto-selected input: %s (index=%s, name=%r%s)",
                label,
                device_index,
                device_name,
                f", pulse={pulse_source!r}" if pulse_source else "",
            )
            return _CACHED

    # 4) Nothing probed live — fall back to OS default; the STT calibration
    #    watchdog prevents a hang, and diagnostics will flag the dead mic.
    _CACHED = CaptureChoice(None, None, "no live capture device found; using OS default")
    log.warning(
        "[MIC] No input device delivered audio during probing. Falling back to the OS "
        "default. Connect a mic, check the system default input source, or set "
        "ELI_MIC_DEVICE_INDEX to a known-good device."
    )
    return _CACHED


def diagnostics() -> dict:
    """Snapshot for stt_diagnostics() (does not force a probe)."""
    c = _CACHED
    return {
        "autoresolve_enabled": _autoresolve_enabled(),
        "probe_timeout_s": _probe_timeout(),
        "resolved_device_index": None if c is None else c.device_index,
        "resolved_pulse_source": None if c is None else c.pulse_source,
        "resolved_reason": None if c is None else c.reason,
    }


# ── Subprocess probe entrypoint ──
def _run_probe(device_arg: str, source_arg: str) -> int:
    """Open the target, read ~1s of audio, print LIVE on success. Exit 0 = live."""
    if source_arg and source_arg != "-":
        os.environ["PULSE_SOURCE"] = source_arg
    try:
        import audioop

        import pyaudio
    except Exception as e:  # pragma: no cover
        print(f"DEAD import: {e}")
        return 2

    def _native_rate(p, idx: Optional[int]) -> int:
        try:
            info = p.get_device_info_by_index(idx) if idx is not None else p.get_default_input_device_info()
            rate = int(float(info.get("defaultSampleRate") or 16000))
            return max(8000, min(rate, 48000))
        except Exception:
            return 16000

    min_rms = int(os.environ.get("ELI_MIC_PROBE_MIN_RMS", "50"))

    # Every other PyAudio construction here runs under _quiet_alsa(); this startup probe didn't,
    # so the ALSA/JACK enumeration storm (dmix, "Unknown PCM cards.pcm.rear", "jack server is not
    # running") hit the console every launch and made a healthy boot look broken. The verdict is on
    # stdout, so silencing fd 2 hides only the noise. Construction is inside the try too, it can
    # raise, and used to do so outside any handler.
    p = None
    try:
        with _quiet_alsa():
            p = pyaudio.PyAudio()
            if device_arg and device_arg != "-":
                idx: Optional[int] = int(device_arg)
            else:
                idx = None
                if not sys.platform.startswith("linux"):
                    try:
                        idx = int(p.get_default_input_device_info().get("index"))
                    except Exception:
                        idx = None
            rate = _native_rate(p, idx)
            st = p.open(
                format=pyaudio.paInt16,
                channels=1,
                rate=rate,
                input=True,
                input_device_index=idx,
                frames_per_buffer=1024,
            )
            frames = b""
            for _ in range(16):  # ~1s
                frames += st.read(1024, exception_on_overflow=False)
            st.close()
        rms = audioop.rms(frames, 2) if frames else 0
        if len(frames) < 512 or rms < min_rms:
            print(f"DEAD silent rms={rms} rate={rate} bytes={len(frames)}")
            return 3
        print(f"LIVE rms={rms} rate={rate} bytes={len(frames)}")
        return 0
    except Exception as e:
        print(f"DEAD open/read: {e}")
        return 3
    finally:
        try:
            if p is not None:
                p.terminate()
        except Exception:
            log.debug("mic_resolver: PyAudio.terminate() failed", exc_info=True)


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--probe":
        sys.exit(_run_probe(sys.argv[2], sys.argv[3]))
    # Manual run: print the resolved choice.
    print(resolve_capture(force=True))
