#!/usr/bin/env python3
"""Deterministic waveform evidence, not ASR or a substitute for listening.

Times are milliseconds. ``lead_f`` is positive for an EARLY subtitle;
``min_lead`` uses the gate convention (display frame minus measured onset).
Continuous speech has no reliable acoustic word boundary and requires review.
Only the optional decoder fallback needs ffmpeg; PCM16/24/32 and IEEE float32
RIFF WAV (including WAVE_FORMAT_EXTENSIBLE) are decoded with the stdlib.
"""
from __future__ import annotations

import argparse
from array import array
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import struct
import subprocess
import tempfile


@dataclass
class AudioData:
    sample_rate: int
    channels: int
    samples: array  # normalized interleaved samples; no channel cancellation

    @property
    def frames(self):
        return len(self.samples) // self.channels

    @property
    def duration_ms(self):
        return self.frames * 1000.0 / self.sample_rate


class UnsupportedWav(ValueError):
    pass


def _decode_wav(path):
    raw = Path(path).read_bytes()
    if len(raw) < 12 or raw[:4] != b'RIFF' or raw[8:12] != b'WAVE':
        raise UnsupportedWav('Expected a little-endian RIFF WAV')
    limit = struct.unpack_from('<I', raw, 4)[0] + 8
    if limit > len(raw):
        raise ValueError('Truncated RIFF WAV')
    fmt, chunks, pos = None, [], 12
    while pos + 8 <= limit:
        name, size = struct.unpack_from('<4sI', raw, pos)
        pos += 8
        if pos + size > limit:
            raise ValueError('Truncated WAV chunk')
        if name == b'fmt ':
            fmt = raw[pos:pos + size]
        elif name == b'data':
            chunks.append(raw[pos:pos + size])
        pos += size + (size % 2)
    if fmt is None or len(fmt) < 16 or not chunks:
        raise ValueError('Missing WAV fmt/data')
    encoding, channels, rate, _, alignment, bits = struct.unpack_from('<HHIIHH', fmt)
    if encoding == 0xfffe:
        if len(fmt) < 40 or struct.unpack_from('<H', fmt, 16)[0] < 22:
            raise ValueError('Truncated extensible WAV format')
        guid = fmt[24:40]
        if guid[4:] != bytes.fromhex('00001000800000aa00389b71'):
            raise UnsupportedWav('Unknown extensible WAV subtype')
        encoding = struct.unpack_from('<I', guid)[0]
    if (encoding, bits) not in {(1, 16), (1, 24), (1, 32), (3, 32)}:
        raise UnsupportedWav('Unsupported WAV encoding/bit depth')
    width = bits // 8
    if channels < 1 or rate < 1 or alignment != channels * width:
        raise ValueError('Invalid WAV rate/channels/alignment')
    data = b''.join(chunks)
    if not data or len(data) % alignment:
        raise ValueError('Empty or incomplete WAV sample frame')
    samples = array('f')
    if encoding == 3:
        for (value,) in struct.iter_unpack('<f', data):
            if not math.isfinite(value):
                raise ValueError('Non-finite float WAV sample')
            samples.append(value)
    elif bits == 24:
        for i in range(0, len(data), 3):
            value = int.from_bytes(data[i:i + 3], 'little', signed=True)
            samples.append(value / 8388608.0)
    else:
        scale = float(2 ** (bits - 1))
        samples.extend(value / scale for (value,) in struct.iter_unpack(
            '<h' if bits == 16 else '<i', data))
    return AudioData(rate, channels, samples)


def load_wav(path, ffmpeg_fallback=True):
    try:
        return _decode_wav(path)
    except UnsupportedWav:
        if not ffmpeg_fallback:
            raise
        # Do not silently repair truncated or non-finite input. Only unsupported
        # formats use this explicitly reported decoding path, preserving rate.
        with tempfile.TemporaryDirectory(prefix='audio-sync-decode-') as tmp:
            decoded = Path(tmp) / 'decoded.wav'
            subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(path),
                            '-map', '0:a:0', '-c:a', 'pcm_s24le', str(decoded)],
                           check=True, capture_output=True)
            return _decode_wav(decoded)


def dbfs(power):
    return 10.0 * math.log10(power) if power > 0 else -120.0


def _energy(audio):
    if audio.sample_rate <= 0 or audio.channels <= 0 or not audio.frames:
        raise ValueError('Audio must contain frames with a positive rate/channels')
    if len(audio.samples) % audio.channels:
        raise ValueError('Incomplete interleaved frame')
    result = array('d')
    for i in range(0, len(audio.samples), audio.channels):
        values = audio.samples[i:i + audio.channels]
        if not all(math.isfinite(v) for v in values):
            raise ValueError('Non-finite audio sample')
        result.append(sum(v * v for v in values) / audio.channels)
    return result


def _windows(energy, rate, window_ms=10.0, step_ms=1.0):
    if window_ms <= 0 or step_ms <= 0:
        raise ValueError('RMS window and step must be positive')
    width = min(len(energy), max(1, round(rate * window_ms / 1000)))
    step = max(1, round(rate * step_ms / 1000))
    # Rolling sum is O(n), rather than re-summing every overlapping 10 ms window.
    power = sum(energy[:width])
    previous = 0
    for start in range(0, len(energy) - width + 1, step):
        if start:
            power += sum(energy[previous + width:start + width]) - sum(energy[previous:start])
        yield start, start + width, dbfs(max(0.0, power) / width)
        previous = start


def rms_windows(audio, window_ms=10.0, step_ms=1.0):
    return [{'start_ms': start * 1000.0 / audio.sample_rate,
             'end_ms': end * 1000.0 / audio.sample_rate, 'dbfs': level}
            for start, end, level in _windows(_energy(audio), audio.sample_rate, window_ms, step_ms)]


def _regions(energy, rate, threshold_dbfs, min_duration_ms, silent=False):
    if not math.isfinite(threshold_dbfs) or min_duration_ms <= 0:
        raise ValueError('Invalid threshold or minimum duration')
    power_limit = 10.0 ** (threshold_dbfs / 10.0)
    spans, begin, end = [], None, None

    def finish():
        if begin is None:
            return
        a, b = begin, end
        if not silent:
            # A forward RMS window can see a consonant up to 9 ms early. Refine
            # its boundary in samples so a subtitle does not inherit that lead.
            while a < b and energy[a] < power_limit:
                a += 1
            while b > a and energy[b - 1] < power_limit:
                b -= 1
        if (b - a) * 1000.0 / rate + 1e-9 >= min_duration_ms:
            spans.append((a, b))

    for a, b, level in _windows(energy, rate):
        active = level <= threshold_dbfs if silent else level >= threshold_dbfs
        if active:
            if begin is None:
                begin = a
            end = b
        else:
            finish()
            begin, end = None, None
    finish()
    return spans


def detect_onset(audio, threshold_dbfs=-42.0, min_sustain_ms=30.0, noise_floor_dbfs=None):
    """Use an explicit threshold or measured/provided noise floor +12 dB."""
    threshold = noise_floor_dbfs + 12.0 if noise_floor_dbfs is not None else threshold_dbfs
    spans = _regions(_energy(audio), audio.sample_rate, threshold, min_sustain_ms)
    return spans[0][0] * 1000.0 / audio.sample_rate if spans else None


def _time(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(field + ' must be finite nonnegative milliseconds')
    return float(value)


def audit_words(audio, words, fps=24.0, threshold_dbfs=-42.0, noise_floor_dbfs=None):
    """Measure onsets between each ASR start and the next distinct ASR start.

    An optional ``end_ms`` tightens that search. A word in continuous speech
    cannot be measured independently and is flagged rather than trusting ASR.
    Adjacent starts <=30ms apart (ASR OR manifest) also require listening.
    """
    if not math.isfinite(fps) or fps <= 0:
        raise ValueError('fps must be finite and positive')
    if not words:
        raise ValueError('A nonempty words list is required')
    starts = [_time(w['start_ms'], 'start_ms') for w in words]
    displays = [_time(w['manifest_ms'], 'manifest_ms') for w in words]
    if starts != sorted(starts):
        raise ValueError('words must be ordered by start_ms')
    threshold = noise_floor_dbfs + 12.0 if noise_floor_dbfs is not None else threshold_dbfs
    spans = [(a * 1000.0 / audio.sample_rate, b * 1000.0 / audio.sample_rate)
             for a, b in _regions(_energy(audio), audio.sample_rate, threshold, 30.0)]
    rows, suspicious, margins = [], [], []
    for i, word in enumerate(words):
        begin = starts[i]
        following = next((v for v in starts[i + 1:] if v > begin), audio.duration_ms)
        end = min(following, _time(word.get('end_ms', audio.duration_ms), 'end_ms'), audio.duration_ms)
        if begin >= end:
            raise ValueError('word search interval is empty or outside the WAV')
        onset = next((a for a, _ in spans if begin <= a < end), None)
        row = {'word': str(word['word']), 'start_ms': begin, 'manifest_ms': displays[i],
               'search_end_ms': end, 'onset_ms': onset, 'lead_f': None}
        if onset is None:
            row['issue'] = ('continuous_speech_requires_listening'
                            if any(a < begin < b for a, b in spans) else 'no_sustained_onset')
        else:
            onset_f = math.ceil(onset * fps / 1000.0 - 1e-9)
            display_f = math.ceil(displays[i] * fps / 1000.0 - 1e-9)
            row.update(onset_f=onset_f, manifest_f=display_f, lead_f=onset_f - display_f)
            margins.append(display_f - onset_f)
        rows.append(row)
        if i and (starts[i] - starts[i - 1] <= 30.0 or abs(displays[i] - displays[i - 1]) <= 30.0):
            suspicious.append({'indices': [i - 1, i], 'reason': 'adjacent_starts_within_30ms'})
    early = [i for i, row in enumerate(rows) if row['lead_f'] is not None and row['lead_f'] > 0]
    unresolved = [i for i, row in enumerate(rows) if row.get('issue')]
    return {'ok': not (early or unresolved or suspicious), 'words': rows,
            'early_indices': early, 'unresolved_indices': unresolved,
            'same_start_suspicions': suspicious,
            'min_lead': min(margins) if margins and not (unresolved or suspicious) else None,
            'measured_min_lead': min(margins) if margins else None,
            'threshold_dbfs': threshold}


TAG_PATTERN = re.compile(r'(?<![A-Za-z])(?:bright|warmly|calm|softly|pause|reassuring|'
                         r'lively|gentle|intriguing|confident|resonant|whispering)(?![A-Za-z])', re.I)


def check_edges_and_tags(audio, transcript=''):
    energy = _energy(audio)
    def level(ms, tail=False):
        count = max(1, round(audio.sample_rate * ms / 1000.0))
        part = energy[-count:] if tail else energy[:count]
        return dbfs(sum(part) / len(part))
    first10, last300, last20 = level(10), level(300, True), level(20, True)
    first_ms = max(1, round(audio.sample_rate / 1000.0))
    initial_peak = dbfs(max(energy[:first_ms]))
    front = first10 > -35.0 and initial_peak > -20.0
    tail = last20 > -35.0 or dbfs(energy[-1]) > -35.0
    leaks = [{'tag': m.group().lower(), 'start': m.start(), 'end': m.end()}
             for m in TAG_PATTERN.finditer(transcript)]
    return {'ok': not (front or tail or leaks), 'front_clipped': front, 'end_clipped': tail,
            'first_10ms_dbfs': first10, 'initial_peak_dbfs': initial_peak,
            'last_300ms_dbfs': last300, 'last_20ms_dbfs': last20,
            'tail_decay_db': last20 - last300, 'tag_leaks': leaks,
            'note': 'Edge flags are acoustic suspects; verify consonants and final words by listening.'}


def find_silent_pauses(audio, min_pause_ms=250.0, threshold_dbfs=-45.0):
    energy = _energy(audio)
    spans = _regions(energy, audio.sample_rate, threshold_dbfs, min_pause_ms, silent=True)
    pauses = []
    for a, b in spans:
        midpoint = (a + b) // 2
        # Search near the middle, not near a neighbouring consonant. A zero in
        # digital silence counts; quiet DC is reported honestly as non-crossing.
        radius = min((b - a) // 4, max(1, round(audio.sample_rate * .02)))
        choices = range(max(a + 1, midpoint - radius), min(b, midpoint + radius + 1))
        def crosses(i):
            return all(audio.samples[(i - 1) * audio.channels + c] *
                       audio.samples[i * audio.channels + c] <= 0 for c in range(audio.channels))
        crossings = [i for i in choices if crosses(i)]
        cut = min(crossings, key=lambda i: (energy[i], abs(i - midpoint))) if crossings else midpoint
        pauses.append({'start_ms': a * 1000.0 / audio.sample_rate,
                       'end_ms': b * 1000.0 / audio.sample_rate,
                       'duration_ms': (b - a) * 1000.0 / audio.sample_rate,
                       'cut_sample': cut, 'cut_ms': cut * 1000.0 / audio.sample_rate,
                       'zero_crossing': bool(crossings), 'recommended_fade_in_ms': 15})
    return pauses


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    check = sub.add_parser('check')
    check.add_argument('--wav', required=True, type=Path)
    check.add_argument('--fps', type=float, default=24.0)
    check.add_argument('--manifest-json', type=Path, help='words array or object containing words')
    check.add_argument('--transcript', default=None, help='Actual transcription, not the prompt')
    check.add_argument('--threshold-dbfs', type=float, default=-42.0)
    check.add_argument('--noise-floor-dbfs', type=float, help='Overrides threshold with floor +12 dB')
    pauses = sub.add_parser('find-pauses')
    pauses.add_argument('--wav', required=True, type=Path)
    pauses.add_argument('--threshold-dbfs', type=float, default=-45.0)
    pauses.add_argument('--min-pause-ms', type=float, default=250.0)
    args = parser.parse_args(argv)
    try:
        audio = load_wav(args.wav)
        result = {'sample_rate': audio.sample_rate, 'channels': audio.channels,
                  'duration_ms': audio.duration_ms}
        if args.command == 'find-pauses':
            result.update(ok=True, pauses=find_silent_pauses(audio, args.min_pause_ms, args.threshold_dbfs))
        else:
            result.update(check_edges_and_tags(audio, args.transcript or ''))
            result['transcript_checked'] = args.transcript is not None
            result['onset_ms'] = detect_onset(audio, args.threshold_dbfs, noise_floor_dbfs=args.noise_floor_dbfs)
            result['words_checked'] = args.manifest_json is not None
            if result['onset_ms'] is None:
                result.update(ok=False, reason_code='NO_SUSTAINED_SPEECH')
            if args.manifest_json:
                manifest = json.loads(args.manifest_json.read_text(encoding='utf-8'))
                words = manifest['words'] if isinstance(manifest, dict) else manifest
                if not isinstance(words, list) or not words:
                    raise ValueError('Manifest must contain a nonempty words list')
                result['word_audit'] = audit_words(audio, words, args.fps, args.threshold_dbfs, args.noise_floor_dbfs)
                result['ok'] = result['ok'] and result['word_audit']['ok']
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if result['ok'] else 2
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(json.dumps({'ok': False, 'reason_code': 'AUDIO_SYNC_ERROR', 'error': str(exc)}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
