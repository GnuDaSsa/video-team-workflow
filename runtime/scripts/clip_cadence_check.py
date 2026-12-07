#!/usr/bin/env python3
"""Report adjacent duplicate frames without dropping, interpolating or retiming.

Byte/numeric signatures use normalized mean absolute difference (0..1).
Opaque string hashes support exact equality only. Indexing is zero based;
static intentional holds also match, so the report still needs visual review.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile


def _distance(left, right):
    if isinstance(left, str) or isinstance(right, str):
        if not isinstance(left, str) or not isinstance(right, str):
            raise ValueError('Do not mix hashes with numeric signatures')
        return 0.0 if left == right else 1.0
    if len(left) != len(right) or not len(left):
        raise ValueError('Frame signatures must have the same nonzero size')
    return sum(abs(float(a) - float(b)) for a, b in zip(left, right)) / (255.0 * len(left))


def detect_duplicate_frames(signatures, threshold=0.0):
    """Pure Python, single pass over signatures; no media tools are needed."""
    if not math.isfinite(threshold) or not 0.0 <= threshold < 1.0:
        raise ValueError('threshold must be finite in [0, 1)')
    duplicates, unique, previous = [], [], None
    for i, signature in enumerate(signatures):
        if not len(signature):
            raise ValueError('Empty frame signature')
        if not isinstance(signature, str) and not all(
                isinstance(v, (int, float)) and math.isfinite(v) and 0 <= v <= 255 for v in signature):
            raise ValueError('Numeric signatures must contain finite byte-scale values (0..255)')
        if i and _distance(previous, signature) <= threshold:
            duplicates.append(i)
        else:
            unique.append(i)
        previous = signature
    gaps = [b - a for a, b in zip(duplicates, duplicates[1:])]
    stride = gaps[0] if len(gaps) >= 2 and len(set(gaps)) == 1 else None
    return {'duplicate_indices': duplicates, 'unique_indices': unique,
            'periodic_stride': stride, 'recommended_unique_count': len(unique),
            'frame_count': len(unique) + len(duplicates)}


def extract_unique_frames(frames, report):
    """Select the original frame objects 1:1; never resample or synthesize."""
    if len(frames) != report['frame_count']:
        raise ValueError('Frame sequence and cadence report length disagree')
    return [frames[i] for i in report['unique_indices']]


def inspect_video(path, fps_target=24.0, threshold=0.0):
    if not math.isfinite(fps_target) or fps_target <= 0:
        raise ValueError('fps-target must be finite and positive')
    info = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                           '-show_entries', 'stream=avg_frame_rate,width,height',
                           '-of', 'json', str(path)], check=True, capture_output=True, text=True)
    streams = json.loads(info.stdout).get('streams', [])
    if not streams:
        raise ValueError('No video stream')
    # Preserve every decoded frame; fps-target is advice, NOT an ffmpeg filter.
    # Small grayscale signatures bound memory; the detector is still heuristic.
    command = ['ffmpeg', '-v', 'error', '-nostdin', '-i', str(path), '-map', '0:v:0',
               '-an', '-vf', 'scale=64:64:flags=area,format=gray', '-vsync', '0',
               '-f', 'rawvideo', 'pipe:1']
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors) as process:
            def frames():
                while True:
                    frame = process.stdout.read(4096)
                    if not frame:
                        return
                    if len(frame) != 4096:
                        raise ValueError('Incomplete decoded frame')
                    yield frame
            try:
                result = detect_duplicate_frames(frames(), threshold)
            except Exception:
                process.kill()
                process.wait()
                raise
            if process.wait() != 0:
                errors.seek(0)
                raise ValueError(errors.read().decode('utf-8', errors='replace')[-2000:])
    if not result['frame_count']:
        raise ValueError('No decoded frames')
    result.update(ok=True, source=str(path), stream=streams[0], fps_target=fps_target,
                  unique_duration_sec=result['recommended_unique_count'] / fps_target,
                  signature='64x64 grayscale', threshold=threshold,
                  review_required=bool(result['duplicate_indices']),
                  note='Detection only. Review static holds before removing frames; no interpolation.')
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('video_path', type=Path)
    parser.add_argument('--fps-target', type=float, default=24.0)
    parser.add_argument('--threshold', type=float, default=0.0)
    args = parser.parse_args(argv)
    try:
        result = inspect_video(args.video_path, args.fps_target, args.threshold)
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(json.dumps({'ok': False, 'reason_code': 'CADENCE_CHECK_ERROR', 'error': str(exc)}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
