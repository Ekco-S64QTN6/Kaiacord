#!/usr/bin/env python3
"""Separate each record's voice and melody from its drums, once.

For every record of the library without them, writes `memory/records/stems/`
(`utils/audio/stems.py`): the voice and the melody as audio, and when each is
heard. Records mixed by `!music records` then change voices between lines
instead of fading one under the other, and the booth's VOCAL and MELODY buttons
work on them.

Hybrid Demucs (torchaudio's `HDEMUCS_HIGH_MUSDB_PLUS`, about 320 MB fetched
once from pytorch.org), on the CPU, niced; about an eighth of a record's length
each. It waits while a set is playing, and can be stopped and run again.

    venv/bin/python3 tools/maintenance/record_stems.py                 what there is to do
    nice -19 venv/bin/python3 tools/maintenance/record_stems.py --apply
    venv/bin/python3 tools/maintenance/record_stems.py --compress --apply    FLACs written before become Opus
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

#: What the model was trained at, and how it is fed: long enough to hear the
#: music, short enough to hold, each joined to the last across OVERLAP_S.
MODEL_RATE = 44100
CHUNK_S = 30.0
OVERLAP_S = 2.0


def set_playing() -> bool:
    from utils.audio import voice_busy
    return voice_busy.set_decoding()


_PARENT = os.getppid()
_with_parent = False


def wait_until_quiet(say) -> None:
    told = False
    while set_playing():
        _leave_with_parent()
        if not told:
            say("a set is playing: waiting")
            told = True
        time.sleep(5)
    _leave_with_parent()


def _leave_with_parent() -> None:
    if _with_parent and os.getppid() != _PARENT:
        sys.exit(143)                                       # the bot has gone


def decode(path: str):
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path, "-f", "f32le",
                          "-ar", str(MODEL_RATE), "-ac", "2", "pipe:1"], capture_output=True, timeout=600).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).T.copy()


def separate(model, x, quiet):
    """(drums, bass, melody, voice), each 2×n, of a whole record."""
    import numpy as np
    import torch
    ref = x.mean(axis=0)
    mu, sd = float(ref.mean()), float(ref.std()) + 1e-8
    n, step, size = x.shape[1], int((CHUNK_S - OVERLAP_S) * MODEL_RATE), int(CHUNK_S * MODEL_RATE)
    lap = int(OVERLAP_S * MODEL_RATE)
    out = np.zeros((4, 2, n), dtype=np.float32)
    weight = np.zeros(n, dtype=np.float32)
    for a in range(0, n, step):
        quiet()
        part = x[:, a:a + size]
        m = part.shape[1]
        if m < lap and a:
            break
        fed = np.pad(part, ((0, 0), (0, max(0, lap * 2 - m))))
        with torch.inference_mode():
            y = model(torch.from_numpy((fed - mu) / sd)[None])[0].numpy()[:, :, :m] * sd
        w = np.ones(m, dtype=np.float32)
        if a:
            k = min(lap, m)
            w[:k] = np.linspace(0.0, 1.0, k, dtype=np.float32) + 1e-4
        if a + m < n:
            k = min(lap, m)
            w[-k:] = np.minimum(w[-k:], np.linspace(1.0, 0.0, k, dtype=np.float32) + 1e-4)
        out[:, :, a:a + m] += y * w
        weight[a:a + m] += w
        if a + m >= n:
            break
    return out / np.maximum(weight, 1e-4)


def curve(x, rate: int):
    import numpy as np
    hop = MODEL_RATE // rate
    k = x.shape[-1] // hop
    p = np.square(x[..., :k * hop]).mean(axis=0).reshape(k, hop).mean(axis=1)
    return 10 * np.log10(p + 1e-10)


#: Quieter than this for GATE_S and a voice is the model's hiss.
GATE_DB, GATE_S = -55.0, 0.10


def gated(voice):
    import numpy as np
    hop = int(GATE_S * MODEL_RATE)
    n = voice.shape[1]
    k = int(np.ceil(n / hop))
    p = np.pad(voice, ((0, 0), (0, k * hop - n)))
    level = 10 * np.log10(np.square(p).mean(axis=0).reshape(k, hop).mean(axis=1) + 1e-12)
    up = np.convolve(np.pad((level > GATE_DB).astype(np.float32), 1, mode="edge"), np.ones(3), "valid") > 0
    gain = np.interp(np.arange(n), (np.arange(k) + 0.5) * hop, up.astype(np.float32)).astype(np.float32)
    return voice * gain


def chroma(x, rate: int):
    """Twelve pitch classes `rate` times a second, of what bass and melody play:
    each FFT bin from 55 Hz to 2 kHz to its nearest note, square-rooted so one
    loud note is not the whole chord."""
    import numpy as np
    mono = x.mean(axis=0)
    hop, size = MODEL_RATE // rate, 16384
    k = max(0, len(mono) // hop)
    freqs = np.fft.rfftfreq(size, 1 / MODEL_RATE)
    use = (freqs >= 55) & (freqs <= 2000)
    note = np.round(12 * np.log2(freqs[use] / 440.0)).astype(int) % 12
    out = np.zeros((k, 12), dtype=np.float32)
    win = np.hanning(size).astype(np.float32)
    for i in range(k):
        seg = mono[i * hop:i * hop + size]
        if len(seg) < size:
            seg = np.pad(seg, (0, size - len(seg)))
        mag = np.abs(np.fft.rfft(seg * win))[use]
        out[i] = np.sqrt(np.bincount(note, weights=mag ** 2, minlength=12))
    return out


#: Opus, each channel coded by itself: coded as pairs, a melody was at times
#: hidden behind a voice the mixer then takes away. A fifth to a third of FLAC.
SOUND_CODEC = ["-c:a", "libopus", "-b:a", "320k", "-mapping_family", "255"]


def encode(source: list, sound: Path, data=None, check=None) -> None:
    """ffmpeg's `source` written to `sound`, which is there whole or not at all.
    `check` reads the finished file and raises if it is not to be kept."""
    sound.parent.mkdir(parents=True, exist_ok=True)
    tmp = sound.with_name(f".{sound.stem}.{os.getpid()}.tmp{sound.suffix}")
    try:
        subprocess.run(["ffmpeg", "-y", "-nostdin", "-loglevel", "error", *source, *SOUND_CODEC, str(tmp)],
                       input=data, check=True, timeout=600)
        if check:
            check(tmp)
        with open(tmp, "rb") as fh:
            os.fsync(fh.fileno())
        os.replace(tmp, sound)
    finally:
        tmp.unlink(missing_ok=True)


def write(sound: Path, melody, voice) -> None:
    import numpy as np
    pcm = np.clip(np.concatenate([melody, voice]).T, -1.0, 1.0).astype(np.float32)
    encode(["-f", "f32le", "-ar", str(MODEL_RATE), "-ac", "4", "-ch_layout", "quad", "-i", "pipe:0"], sound, pcm.tobytes())


#: A part and its compressed copy differ by at least this much less than the
#: part itself, or by less than anyone hears. Shifted, cut short or with its
#: channels swapped, a copy differs by about as much as the part is loud.
SAME_DB, UNHEARD_DB = -8.0, -60.0
CHECK_RATE = 48000


def compare(old: Path, new: Path) -> None:
    """Raises ValueError unless `new` holds what `old` does: as long, and each pair the same sound."""
    import numpy as np
    block = CHECK_RATE * 4 * 2                               # a second of four channels, s16
    pipes = [subprocess.Popen(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(f), "-f", "s16le", "-ar",
                               str(CHECK_RATE), "pipe:1"], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL) for f in (old, new)]
    length, part, error = [0, 0], np.zeros(2), np.zeros(2)
    try:
        while True:
            a, b = (p.stdout.read(block) for p in pipes)
            length[0] += len(a) // 8
            length[1] += len(b) // 8
            if not a and not b:
                break
            n = min(len(a), len(b)) // 8 * 8
            x, y = (np.frombuffer(d[:n], np.int16).reshape(-1, 4).astype(np.float64) / 32768 for d in (a, b))
            for k in (0, 1):
                part[k] += np.square(x[:, 2 * k:2 * k + 2]).sum()
                error[k] += np.square(x[:, 2 * k:2 * k + 2] - y[:, 2 * k:2 * k + 2]).sum()
        if any(p.wait(timeout=30) for p in pipes):
            raise ValueError("one of the two cannot be read")
    finally:
        for p in pipes:
            p.kill()
            p.wait()
            p.stdout.close()
    if not length[0] or abs(length[0] - length[1]) > CHECK_RATE // 100:
        raise ValueError(f"{length[0] / CHECK_RATE:.2f} s became {length[1] / CHECK_RATE:.2f} s")
    level, off = (10 * np.log10(v / (2 * length[0]) + 1e-12) for v in (part, error))
    for name, whole, gone in zip(("melody", "voice"), level, off):
        if gone > UNHEARD_DB and gone > whole + SAME_DB:
            raise ValueError(f"the {name} came out different ({gone - whole:.1f} dB)")


def compress(flac: Path) -> int:
    """A FLAC written before, as Opus; the FLAC goes once its copy has been compared with it. Bytes freed."""
    from utils.audio import stems
    sound, size = flac.with_suffix(stems.SOUND), flac.stat().st_size
    encode(["-i", str(flac)], sound, check=lambda made: compare(flac, made))
    flac.unlink()
    return size - sound.stat().st_size


def compress_all(folder: Path, at_once: int, limit: int, say) -> int:
    from concurrent.futures import ThreadPoolExecutor
    from utils.audio import stems
    todo = sorted(folder.glob(f"*{stems.OLD_SOUND}"))
    todo = todo[:limit] if limit else todo

    def one_file(flac):
        wait_until_quiet(say)
        try:
            return compress(flac)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"{flac.name[:16]}: kept as it was: {e}", flush=True)
            return None
    freed = kept = 0
    pool = ThreadPoolExecutor(max(1, at_once))
    try:
        for i, got in enumerate(pool.map(one_file, todo), 1):
            freed, kept = freed + (got or 0), kept + (got is None)
            if i % 100 == 0:
                say(f"[{i}/{len(todo)}] {freed / 1e9:.1f} GB freed")
    finally:
        pool.shutdown(cancel_futures=True)                  # stopped: the files under way are finished, no more begun
    print(f"compressed {len(todo) - kept}, kept {kept}, {freed / 1e9:.1f} GB freed")
    return 1 if kept else 0


def one(model, path: str, quiet) -> dict:
    from utils.audio import library, stems
    identity = library.audio_signature(path)
    found = stems.files(path)
    if identity is None or found is None:
        raise ValueError("no audio identity")
    x = decode(path)
    if x.shape[1] < 10 * MODEL_RATE:
        raise ValueError("too short")
    _drums, bass, melody, voice = separate(model, x, quiet)
    # What the model leaves where nobody sings is its own hiss: taken out of the
    # voice, so the record keeps it and the file stays small.
    voice = gated(voice)
    rhythm = x - melody - voice
    m = stems.Map(curve(x, stems.RATE), curve(voice, stems.RATE), curve(melody, stems.RATE),
                  curve(rhythm, stems.RATE), chroma(bass + melody, stems.CHROMA_RATE))
    if library.audio_signature(path, refresh=True) != identity:
        raise ValueError("the file changed while it was read")
    sound = found[0].with_suffix(stems.SOUND)
    write(sound, melody, voice)
    stems.save_map(found[1], m)                             # last: it says the audio is there
    sound.with_suffix(stems.OLD_SOUND).unlink(missing_ok=True)
    sung = sum(b - a for a, b in m.lines())
    return {"seconds": x.shape[1] / MODEL_RATE, "sung": sung, "bytes": sound.stat().st_size}


def stem_dir() -> Path:
    from utils.audio import stems
    from utils.infrastructure.monitoring.telemetry_paths import telemetry_path
    return Path(telemetry_path(str(stems.STEM_DIR)))


def alone():
    """The lock of a run that writes (the bot's background run and one by hand
    are not to meet), held while the file it returns is open; None if taken."""
    import fcntl
    stem_dir().mkdir(parents=True, exist_ok=True)
    lock = open(stem_dir() / ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return lock
    except OSError:
        lock.close()
        print("already running")
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="separate; without it, say what there is to do")
    ap.add_argument("--catalog", type=Path, help="dj_catalog.json (default: music.library_catalog)")
    ap.add_argument("--crate", type=Path, help="rows of records to use instead (the bot's own list)")
    ap.add_argument("--only", help="records whose path contains this")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--threads", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--compress", action="store_true", help="turn the FLACs written before into Opus (--threads at once)")
    ap.add_argument("--quiet", action="store_true", help="only the last line")
    ap.add_argument("--with-parent", action="store_true", help=argparse.SUPPRESS)   # end when the bot does
    args = ap.parse_args()
    global _with_parent
    _with_parent = args.with_parent
    try:
        os.nice(19)
    except OSError:
        pass
    from utils.audio import library, stems
    say = (lambda s: None) if args.quiet else (lambda s: print(s, flush=True))
    if args.compress:
        old = [f.stat().st_size for f in stem_dir().glob(f"*{stems.OLD_SOUND}")]
        print(f"{len(old)} to compress, {sum(old) / 1e9:.1f} GB now", flush=True)
        if not args.apply or not old or not (lock := alone()):
            return 0
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
        with lock:
            return compress_all(stem_dir(), args.threads, args.limit, say)
    if args.crate:
        paths = [r["path"] for r in json.loads(args.crate.read_text(encoding="utf-8"))]
    else:
        catalog = args.catalog
        if not catalog:
            from utils.infrastructure.system.yaml_config import config
            catalog = config.get("music.library_catalog", "") or ""
        paths = [r.path for r in library.load(catalog)]
        if not paths:
            print("no records: the catalog is missing or empty", file=sys.stderr)
            return 2
    if args.only:
        paths = [p for p in paths if args.only.lower() in p.lower()]
    todo = sets_first([p for p in dict.fromkeys(paths) if stems.audio(p) is None])
    print(f"{len(paths)} records, {len(paths) - len(todo)} separated, {len(todo)} to do", flush=True)
    if not args.apply or not todo:
        return 0
    todo = todo[:args.limit] if args.limit else todo
    lock = alone()
    if lock is None:
        return 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    os.environ["CUDA_VISIBLE_DEVICES"] = ""                # the GPU is the model's
    import torch
    from torchaudio.pipelines import HDEMUCS_HIGH_MUSDB_PLUS
    torch.set_num_threads(args.threads)
    model = None                           # loaded for the first record there is to separate
    done = failed = left = 0
    for i, path in enumerate(todo, 1):
        quiet = lambda: wait_until_quiet(say)
        quiet()
        if stems.audio(path) is not None:       # another run finished it since the list was made
            continue
        start = time.time()
        try:
            seconds = _seconds(path)
            if seconds and seconds > stems.MAX_RECORD_S:
                left += 1
                say(f"[{i}/{len(todo)}] {Path(path).stem}: {seconds / 60:.0f} min, a mix — left alone")
                continue
            if seconds is not None and seconds < stems.MIN_RECORD_S:
                left += 1
                print(f"[{i}/{len(todo)}] {Path(path).stem[:60]}: {seconds:.0f} s, too short to be the record "
                      "(a broken download?) — left alone", flush=True)
                continue
            if model is None:
                model = HDEMUCS_HIGH_MUSDB_PLUS.get_model().eval()
            got = one(model, path, quiet)
            done += 1
            say(f"[{i}/{len(todo)}] {Path(path).stem[:60]}: {got['seconds']:.0f} s in {time.time() - start:.0f} s, "
                f"sung {got['sung']:.0f} s, {got['bytes'] / 1e6:.1f} MB")
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
            failed += 1
            print(f"[{i}/{len(todo)}] {Path(path).stem[:60]}: failed — {e}", flush=True)
    print(f"separated {done}, failed {failed}, left alone {left}, of {len(todo)}")
    return 1 if failed and not done else 0


def sets_first(paths: list) -> list:
    """The records of her sets before the rest of the library."""
    try:
        from utils.audio import setlist
        played = {p for s in setlist.load().get("sets") or [] for p in s}
    except Exception:
        played = set()
    return sorted(paths, key=lambda p: p not in played)


def _seconds(path: str):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True, timeout=30).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return None


if __name__ == "__main__":
    sys.exit(main())
