"""Offline stdlib-only regression tests; every write uses an isolated temp root."""
from __future__ import annotations

from array import array
import contextlib
import copy
import io
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / 'runtime/scripts'
sys.path.insert(0, str(SCRIPTS))

import audio_sync_harness as audio
import clip_cadence_check as cadence
import post_4k_gate as post
import video_codex_runtime as runtime


def signal(duration=1.6, spans=((.15, .45), (1.0, 1.3)), rate=8000, channels=1):
    samples = array('f')
    for i in range(round(duration * rate)):
        value = .3 * math.sin(2 * math.pi * 200 * i / rate) if any(a <= i / rate < b for a, b in spans) else 0
        samples.extend(value if c == 0 else -value for c in range(channels))
    return audio.AudioData(rate, channels, samples)


def write_wav(path, data, bits=16, floating=False, extensible=False):
    encoding = 3 if floating else 1
    if floating:
        raw = b''.join(struct.pack('<f', v) for v in data.samples)
    else:
        raw = b''.join(round(v * (2 ** (bits - 1) - 1)).to_bytes(bits // 8, 'little', signed=True) for v in data.samples)
    fmt = struct.pack('<HHIIHH', 0xfffe if extensible else encoding, data.channels,
                      data.sample_rate, data.sample_rate * data.channels * bits // 8,
                      data.channels * bits // 8, bits)
    if extensible:
        fmt += struct.pack('<HHI', 22, bits, 0) + struct.pack('<I', encoding) + bytes.fromhex('00001000800000aa00389b71')
    body = b'WAVE' + b'fmt ' + struct.pack('<I', len(fmt)) + fmt + b'JUNK\x01\x00\x00\x00x\x00'
    body += b'data' + struct.pack('<I', len(raw)) + raw + (b'\x00' if len(raw) % 2 else b'')
    path.write_bytes(b'RIFF' + struct.pack('<I', len(body)) + body)


class AudioHarnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def test_pcm16_pcm24_pcm32_and_float32_without_ffmpeg(self):
        for bits, floating, extensible in ((16, False, False), (24, False, False),
                                          (32, False, False), (32, True, False),
                                          (24, False, True), (32, True, True)):
            with self.subTest(bits=bits, floating=floating, extensible=extensible):
                p = self.root / 'input.wav'
                original = signal(channels=2)
                write_wav(p, original, bits, floating, extensible)
                with mock.patch.object(audio.subprocess, 'run', side_effect=AssertionError('No external decoder')):
                    decoded = audio.load_wav(p)
                self.assertEqual((decoded.sample_rate, decoded.channels, decoded.frames), (8000, 2, original.frames))
                self.assertAlmostEqual(audio.detect_onset(decoded), 150, delta=1)

    def test_antiphase_stereo_does_not_cancel_voice(self):
        onset = audio.detect_onset(signal(channels=2))
        self.assertAlmostEqual(onset, 150, delta=1)

    def test_rms_default_window_and_step(self):
        windows = audio.rms_windows(signal())
        self.assertEqual(windows[0]['end_ms'] - windows[0]['start_ms'], 10)
        self.assertEqual(windows[1]['start_ms'] - windows[0]['start_ms'], 1)

    def test_short_impulse_not_sustained_speech(self):
        data = signal(spans=((.1, .12), (.8, 1.1)))
        self.assertAlmostEqual(audio.detect_onset(data), 800, delta=1)

    def test_silence_has_no_onset(self):
        self.assertIsNone(audio.detect_onset(signal(spans=())))

    def test_noise_floor_plus_twelve_db(self):
        data = signal()
        self.assertIsNone(audio.detect_onset(data, noise_floor_dbfs=-15))
        self.assertAlmostEqual(audio.detect_onset(data, noise_floor_dbfs=-54), 150, delta=1)

    def test_synthetic_wav_detects_early_word_after_pause(self):
        p = self.root / 'speech.wav'
        write_wav(p, signal(), bits=24)
        result = audio.audit_words(audio.load_wav(p), [
            {'word': '첫말', 'start_ms': 100, 'manifest_ms': 200},
            {'word': '슬쩍', 'start_ms': 700, 'manifest_ms': 750},
        ])
        self.assertEqual(result['early_indices'], [1])
        self.assertGreater(result['words'][1]['lead_f'], 0)
        self.assertLess(result['min_lead'], 0)
        self.assertAlmostEqual(result['words'][1]['onset_ms'], 1000, delta=1)

    def test_subtitles_after_measured_onsets_pass(self):
        result = audio.audit_words(signal(), [
            {'word': '첫말', 'start_ms': 100, 'manifest_ms': 200},
            {'word': '다음말', 'start_ms': 700, 'manifest_ms': 1100},
        ])
        self.assertTrue(result['ok'])
        self.assertGreaterEqual(result['min_lead'], 0)

    def test_identical_manifest_or_asr_starts_require_review(self):
        for starts, manifests in (([100, 700], [700, 700]), ([100, 120], [200, 300])):
            with self.subTest(starts=starts):
                result = audio.audit_words(signal(), [
                    {'word': 'a', 'start_ms': starts[0], 'manifest_ms': manifests[0]},
                    {'word': 'b', 'start_ms': starts[1], 'manifest_ms': manifests[1]},
                ])
                self.assertEqual(len(result['same_start_suspicions']), 1)
                self.assertFalse(result['ok'])

    def test_continuous_word_not_falsely_measured(self):
        result = audio.audit_words(signal(spans=((.1, 1.4),)), [
            {'word': '첫말', 'start_ms': 0, 'manifest_ms': 200},
            {'word': '붙은말', 'start_ms': 400, 'manifest_ms': 450},
        ])
        self.assertEqual(result['unresolved_indices'], [1])
        self.assertEqual(result['words'][1]['issue'], 'continuous_speech_requires_listening')
        self.assertIsNone(result['min_lead'])

    def test_word_search_bounded_by_next_word(self):
        result = audio.audit_words(signal(spans=((1., 1.2),)), [
            {'word': '무음', 'start_ms': 100, 'manifest_ms': 200},
            {'word': '발화', 'start_ms': 700, 'manifest_ms': 1100},
        ])
        self.assertEqual(result['unresolved_indices'], [0])

    def test_bad_word_times_fail_closed(self):
        for value in (-1, float('nan'), True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                audio.audit_words(signal(), [{'word': 'a', 'start_ms': value, 'manifest_ms': 0}])
        with self.assertRaises(ValueError):
            audio.audit_words(signal(), [{'word': 'a', 'start_ms': 3000, 'manifest_ms': 3000}])

    def test_front_and_end_clipping_suspects(self):
        normal = audio.check_edges_and_tags(signal())
        self.assertFalse(normal['front_clipped'])
        self.assertFalse(normal['end_clipped'])
        front = audio.check_edges_and_tags(signal(spans=((0, .4),)))
        self.assertTrue(front['front_clipped'])
        tail = audio.check_edges_and_tags(signal(spans=((.3, 1.6),)))
        self.assertTrue(tail['end_clipped'])
        self.assertGreater(tail['last_20ms_dbfs'], -35)

    def test_english_tag_leaks_and_word_boundaries(self):
        result = audio.check_edges_and_tags(signal(), '[BRIGHT] 안녕 warmly pause calm softly')
        self.assertEqual([x['tag'] for x in result['tag_leaks']], ['bright', 'warmly', 'pause', 'calm', 'softly'])
        self.assertFalse(result['ok'])
        self.assertEqual(audio.check_edges_and_tags(signal(), 'brightening calmness')['tag_leaks'], [])

    def test_pause_zero_crossing_and_minimum_duration(self):
        pauses = audio.find_silent_pauses(signal())
        middle = [p for p in pauses if 400 < p['start_ms'] < 600][0]
        self.assertGreaterEqual(middle['duration_ms'], 250)
        self.assertLess(middle['end_ms'], 1001)
        self.assertTrue(middle['zero_crossing'])
        self.assertTrue(middle['start_ms'] < middle['cut_ms'] < middle['end_ms'])
        self.assertEqual(middle['recommended_fade_in_ms'], 15)
        short = signal(duration=1, spans=((0, .4), (.6, 1)))
        self.assertEqual(audio.find_silent_pauses(short), [])

    def test_quiet_dc_pause_does_not_claim_zero_crossing(self):
        data = audio.AudioData(8000, 1, array('f', [.001] * 8000))
        self.assertFalse(audio.find_silent_pauses(data)[0]['zero_crossing'])

    def test_truncated_input_never_silently_repaired(self):
        p = self.root / 'bad.wav'
        write_wav(p, signal())
        p.write_bytes(p.read_bytes()[:-3])
        with mock.patch.object(audio.subprocess, 'run') as decode, self.assertRaises(ValueError):
            audio.load_wav(p)
        decode.assert_not_called()

    def test_nonfinite_float_samples_rejected(self):
        p = self.root / 'bad.wav'
        write_wav(p, audio.AudioData(8000, 1, array('f', [float('nan')])), 32, True)
        with self.assertRaises(ValueError):
            audio.load_wav(p)

    def test_cli_check_json_failure_and_find_pauses(self):
        wav = self.root / 'voice.wav'
        manifest = self.root / 'words.json'
        write_wav(wav, signal())
        manifest.write_text(json.dumps([{'word': '슬쩍', 'start_ms': 700, 'manifest_ms': 750}]))
        proc = subprocess.run([sys.executable, str(SCRIPTS / 'audio_sync_harness.py'), 'check',
                               '--wav', str(wav), '--manifest-json', str(manifest), '--transcript', 'warmly'],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        result = json.loads(proc.stdout)
        self.assertTrue(result['transcript_checked'])
        self.assertEqual(result['word_audit']['early_indices'], [0])
        proc = subprocess.run([sys.executable, str(SCRIPTS / 'audio_sync_harness.py'), 'find-pauses', '--wav', str(wav)],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(json.loads(proc.stdout)['pauses'])

    def test_no_transcript_is_reported_as_not_checked(self):
        wav = self.root / 'voice.wav'
        write_wav(wav, signal())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(audio.main(['check', '--wav', str(wav)]), 0)
        self.assertFalse(json.loads(out.getvalue())['transcript_checked'])


class CadenceHarnessTests(unittest.TestCase):
    def test_25fps_periodic_duplicate_indices_and_exact_unique_extraction(self):
        frames = [bytes([i]) for i in range(100)]
        for i in (24, 49, 74, 99):
            frames[i] = frames[i - 1]
        report = cadence.detect_duplicate_frames(frames)
        self.assertEqual(report['duplicate_indices'], [24, 49, 74, 99])
        self.assertEqual(report['periodic_stride'], 25)
        self.assertEqual(report['recommended_unique_count'], 96)
        selected = cadence.extract_unique_frames(frames, report)
        self.assertEqual(len(selected), 96)
        for output, source_index in zip(selected, report['unique_indices']):
            self.assertIs(output, frames[source_index])
        self.assertEqual(len(frames), 100)

    def test_string_hashes_exact_and_run_duplicates(self):
        report = cadence.detect_duplicate_frames(['hash-a', 'hash-a', 'hash-a', 'hash-b'])
        self.assertEqual(report['duplicate_indices'], [1, 2])
        self.assertEqual(report['unique_indices'], [0, 3])
        self.assertIsNone(report['periodic_stride'])

    def test_near_duplicate_normalized_byte_distance(self):
        frames = [bytes([100, 100]), bytes([101, 100]), bytes([150, 120])]
        self.assertEqual(cadence.detect_duplicate_frames(frames)['duplicate_indices'], [])
        self.assertEqual(cadence.detect_duplicate_frames(frames, threshold=.002)['duplicate_indices'], [1])

    def test_empty_unique_and_irregular_sequences(self):
        self.assertEqual(cadence.detect_duplicate_frames([])['unique_indices'], [])
        report = cadence.detect_duplicate_frames(['a', 'a', 'b', 'b', 'c', 'd', 'd'])
        self.assertIsNone(report['periodic_stride'])
        self.assertEqual(report['duplicate_indices'], [1, 3, 6])

    def test_bad_threshold_or_signature_rejected(self):
        for threshold in (-.1, 1., float('nan')):
            with self.subTest(threshold=threshold), self.assertRaises(ValueError):
                cadence.detect_duplicate_frames([b'a'], threshold)
        for frames in ((b'',), (b'a', b'ab'), ([float('nan')],), ([256],)):
            with self.subTest(frames=frames), self.assertRaises(ValueError):
                cadence.detect_duplicate_frames(frames)

    def test_no_ffmpeg_reports_error_json(self):
        out = io.StringIO()
        with mock.patch.object(cadence.subprocess, 'run', side_effect=FileNotFoundError('ffprobe unavailable')), contextlib.redirect_stdout(out):
            self.assertEqual(cadence.main(['absent.mp4']), 2)
        self.assertEqual(json.loads(out.getvalue())['reason_code'], 'CADENCE_CHECK_ERROR')


class Post4KGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / 'work'
        self.root.mkdir()
        self.valid = {'proxy_720p_approved': True, 'audio_final_approved': True,
                      'official_terms_verified': True, 'forbidden_terms_hits': 0, 'subtitle_rms_min_lead': 0}

    def fixture(self):
        values = {'final_v32.mp4': b'FINAL', 'proxy.mp4': b'PROXY', 'sources/raw_v1.mov': b'RAW',
                  'v31/old.mp4': b'OLD', 'cache/frame.png': b'FRAME', 'notes.md': b'NOTES',
                  'asset_registry.sqlite': b'DB', 'unknown.mov': b'UNKNOWN', 'v31/source.wav': b'KEEP'}
        for name, data in values.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return ['final_v32.mp4', 'proxy.mp4', 'sources', 'v31/source.wav']

    def test_approval_gate_pass_and_each_requirement_blocks(self):
        self.assertTrue(post.check(self.valid)['ok'])
        for key in self.valid:
            data = dict(self.valid)
            del data[key]
            with self.subTest(key=key):
                self.assertEqual(post.check(data)['violations'], [key])
                self.assertEqual(post.check(data)['reason_code'], 'PRE_4K_GATE_BLOCKED')

    def test_gate_rejects_truthy_strings_bools_and_nonfinite_leads(self):
        for key, value in [('proxy_720p_approved', 'true'), ('audio_final_approved', 1),
                           ('forbidden_terms_hits', False), ('forbidden_terms_hits', .0),
                           ('subtitle_rms_min_lead', False), ('subtitle_rms_min_lead', float('nan')),
                           ('subtitle_rms_min_lead', float('inf')), ('subtitle_rms_min_lead', -1)]:
            with self.subTest(key=key, value=value):
                self.assertFalse(post.check({**self.valid, key: value})['ok'])

    def test_gate_cli_exit_two_and_pass(self):
        path = self.base / 'checklist.json'
        for data, expected in (({}, 2), (self.valid, 0), ([], 2)):
            path.write_text(json.dumps(data))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(post.main(['check', '--checklist-json', str(path)]), expected)
            self.assertEqual(json.loads(out.getvalue())['ok'], expected == 0)

    def test_sweep_default_dry_run_changes_nothing(self):
        keep = self.fixture()
        before = {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        trash = self.base / 'Trash'
        result = post.sweep(self.root, keep, trash_root=trash)
        self.assertTrue(result['dry_run'])
        self.assertEqual(result['estimated_reclaim_bytes'], 8)
        self.assertEqual([row['path'] for row in result['candidates']], ['cache/frame.png', 'v31/old.mp4'])
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
        self.assertFalse(trash.exists())

    def test_apply_only_moves_to_unique_trash_with_journal(self):
        keep = self.fixture()
        trash = self.base / 'Trash'
        result = post.sweep(self.root, keep, apply=True, trash_root=trash)
        self.assertTrue(result['ok'])
        self.assertFalse(result['dry_run'])
        self.assertEqual(len(result['moved']), 2)
        batch = Path(result['trash_batch'])
        self.assertEqual((batch / 'files/v31/old.mp4').read_bytes(), b'OLD')
        self.assertFalse((self.root / 'v31/old.mp4').exists())
        self.assertEqual((self.root / 'final_v32.mp4').read_bytes(), b'FINAL')
        self.assertEqual(len(json.loads((batch / 'sweep-manifest.json').read_text())['moved']), 2)
        self.assertEqual(post.sweep(self.root, keep, apply=True, trash_root=trash)['moved'], [])

    def test_preserved_descendant_and_hardlink_are_protected(self):
        keep = self.fixture()
        os.link(self.root / 'final_v32.mp4', self.root / 'alias_v1.mp4')
        result = post.plan_sweep(self.root, keep)
        self.assertNotIn('alias_v1.mp4', [r['path'] for r in result['candidates']])
        self.assertNotIn('v31/source.wav', [r['path'] for r in result['candidates']])

    def test_sources_protected_even_if_not_explicit_keep(self):
        self.fixture()
        result = post.plan_sweep(self.root, ['final_v32.mp4'])
        self.assertNotIn('sources/raw_v1.mov', [r['path'] for r in result['candidates']])

    def test_symlink_files_and_directories_not_followed(self):
        keep = self.fixture()
        outside = self.base / 'outside_v1.mp4'
        outside.write_bytes(b'EXTERNAL')
        (self.root / 'linked_v1.mp4').symlink_to(outside)
        (self.root / 'v29').symlink_to(self.base, target_is_directory=True)
        result = post.sweep(self.root, keep, apply=True, trash_root=self.base / 'Trash')
        self.assertTrue(result['ok'])
        self.assertEqual(outside.read_bytes(), b'EXTERNAL')
        self.assertTrue((self.root / 'linked_v1.mp4').is_symlink())

    def test_unsafe_roots_and_keep_typos_block(self):
        keep = self.fixture()
        for preserved in ([], ['missing.mp4'], ['../outside']):
            with self.subTest(preserved=preserved), self.assertRaises(ValueError):
                post.plan_sweep(self.root, preserved)
        with self.assertRaises(ValueError):
            post.sweep(self.root, keep, apply=True, trash_root=self.root / 'Trash')
        with self.assertRaises(ValueError):
            post.plan_sweep(Path.home(), [Path.home()])

    def test_partial_move_failure_preserves_recovery_map(self):
        keep = self.fixture()
        rename = os.rename
        count = []
        def fail_second(src, dst):
            count.append(src)
            if len(count) == 2:
                raise OSError('cross-device or permission error')
            return rename(src, dst)
        with mock.patch.object(post.os, 'rename', side_effect=fail_second):
            result = post.sweep(self.root, keep, apply=True, trash_root=self.base / 'Trash')
        self.assertFalse(result['ok'])
        self.assertEqual(result['reason_code'], 'SWEEP_PARTIAL')
        self.assertEqual(len(result['moved']), 1)
        self.assertTrue((self.root / 'v31/old.mp4').exists())
        self.assertTrue((Path(result['trash_batch']) / 'sweep-manifest.json').is_file())


class StageContextAndDocsTests(unittest.TestCase):
    def test_agents_size_bridge_and_three_pointer_documents(self):
        agents = (ROOT / 'runtime/AGENTS.md').read_text()
        self.assertLessEqual(len(agents.encode()), 7500)
        for name in ('tracks_mcp_and_manual', 'preprod_voice_and_prompts', 'media_qc_and_4k_gates'):
            self.assertIn('runtime/docs/' + name + '.md', agents)
            self.assertTrue((ROOT / 'runtime/docs' / (name + '.md')).is_file())
        self.assertIn('<!-- codex-harness-kit:bridge:start -->', agents)
        self.assertIn('Follow the harness workflow in `AGENTS.harness.md`', agents)

    def test_details_keep_original_critical_clauses(self):
        prompts = (ROOT / 'runtime/docs/preprod_voice_and_prompts.md').read_text()
        tracks = (ROOT / 'runtime/docs/tracks_mcp_and_manual.md').read_text()
        qc = (ROOT / 'runtime/docs/media_qc_and_4k_gates.md').read_text()
        for marker in ('### 2.2a', '### 2.3b', 'phonetic-pangram-voice-sheet.md', 'previousText', '48kHz', 'AUTHOR_RUN_IN_LANE'):
            self.assertIn(marker, prompts)
        for marker in ('### 1.4', '### 2.5', 'MCP_CREDITS_EXHAUSTED', '15초 룰', 'PROVIDER_HOLD', 'ego_bridge.py handoff'):
            self.assertIn(marker, tracks)
        for marker in ('public-promo-4k-post-production-playbook.md', 'RMS', '25fps', 'GOP', '~/.Trash', 'MEDIA_HARD_GATE'):
            self.assertIn(marker, qc)

    def test_stage_context_matches_selected_action_without_mutation(self):
        cases = [
            ({'action': 'ASK_USER', 'gate': 'concept_approval'}, 'director', 'lane', 'preprod_voice_and_prompts', 0),
            ({'action': 'LOCK_STAGE', 'gate': 'bible'}, 'director', 'lane', 'preprod_voice_and_prompts', 0),
            ({'action': 'ASK_USER', 'gate': 'shelf_release'}, 'seedance', 'production', 'preprod_voice_and_prompts', 0),
            ({'action': 'DISPATCH_LANE_SESSION'}, 'planner', 'lane', 'preprod_voice_and_prompts', 0),
            ({'action': 'MCP_VIDEO_PRODUCTION'}, 'seedance', 'production', 'tracks_mcp_and_manual', 0),
            ({'action': 'RUNWAY_UNLIMITED_MANUAL_BOARD'}, 'seedance', 'production', 'tracks_mcp_and_manual', 0),
            ({'action': 'MCP_CREDITS_EXHAUSTED'}, 'seedance', 'production', 'tracks_mcp_and_manual', 0),
            ({'action': 'DISPATCH_LANE_SESSION'}, 'seedance_qc', 'lane', 'media_qc_and_4k_gates', 2),
            ({'action': 'DISPATCH_LANE_SESSION'}, 'package', 'lane', 'media_qc_and_4k_gates', 2),
            ({'action': 'DISPATCH_LANE_SESSION'}, 'image_qc', 'lane', 'media_qc_and_4k_gates', 1),
            ({'action': 'DISPATCH_LANE_SESSION'}, 'music', 'lane', 'tracks_mcp_and_manual', 0),
        ]
        for execution, lane, phase, document, count in cases:
            with self.subTest(lane=lane, action=execution):
                result = {'default_execution': execution, 'next_dispatch': [{'lane': lane, 'phase': phase}]}
                before = copy.deepcopy(result)
                context = runtime.stage_context(result)
                self.assertEqual(context['docs'][0], 'runtime/docs/' + document + '.md')
                self.assertLessEqual(len(context['docs']), 2)
                self.assertEqual(len(context['harnesses']), count)
                self.assertEqual(result, before)

    def test_image_production_includes_only_track_and_preprod(self):
        context = runtime.stage_context({'default_execution': {'action': 'RUNWAY_MCP_IMAGE_PRODUCTION'}})
        self.assertEqual(len(context['docs']), 2)
        self.assertEqual(context['harnesses'], [])

    def test_next_json_adds_context_and_preserves_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            result = {'project': directory, 'next_lanes': ['planner'], 'phase': 'planning', 'lanes': {}}
            out = io.StringIO()
            with mock.patch.object(runtime.lane_gates, 'next_actions', return_value=result), \
                 mock.patch.object(runtime.generation_settings, 'project_provider', return_value='auto_mcp'), \
                 mock.patch.object(runtime.mcp_credit_cycles, 'select_mcp_provider', return_value={'ok': True}), \
                 mock.patch.object(runtime, 'lane_phase', return_value=None), \
                 mock.patch.object(runtime.preprod, 'is_preprod_project', return_value=False), \
                 mock.patch.object(runtime.lane_sessions, 'load_policy', return_value={}), \
                 contextlib.redirect_stdout(out):
                runtime.next_cmd(SimpleNamespace(project=directory))
            output = json.loads(out.getvalue())
            self.assertEqual(output['next_lanes'], ['planner'])
            self.assertEqual(output['default_execution']['action'], 'CONTINUE_IN_CURRENT_CONVERSATION')
            self.assertEqual(output['generation_provider'], 'auto_mcp')
            self.assertEqual(output['stage_context']['docs'], ['runtime/docs/preprod_voice_and_prompts.md'])


class ScopedSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.target = Path(self.tmp.name).resolve() / 'installed'
        self.target.mkdir()

    def run_sync(self, *args):
        proc = subprocess.run(['zsh', str(ROOT / 'tools/sync_runtime.sh'), '--target', str(self.target), *args],
                              capture_output=True, text=True)
        return proc.returncode, json.loads(proc.stdout)

    def test_scoped_apply_and_check_preserve_user_data_and_unmanaged_files(self):
        sentinels = {'session_policy.json': b'USER', 'mcp_credit_cycles.json': b'CREDITS',
                     'project/state.json': b'PROJECT', 'runtime/scripts/model_routing.py': b'UNRELATED',
                     'runtime/tests/test_project_storage.py': b'UNTRACKED'}
        for path, data in sentinels.items():
            dest = self.target / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        code, result = self.run_sync('--check')
        self.assertEqual(code, 1)
        self.assertFalse((self.target / 'AGENTS.md').exists())
        code, result = self.run_sync()
        self.assertEqual(code, 0, result)
        self.assertEqual(result['scope'], 'three_layer_release')
        self.assertEqual(self.run_sync('--check')[0], 0)
        self.assertEqual((self.target / 'AGENTS.md').read_bytes(), (ROOT / 'runtime/AGENTS.md').read_bytes())
        for path, data in sentinels.items():
            self.assertEqual((self.target / path).read_bytes(), data)

    def test_unrelated_live_drift_blocks_before_any_writes(self):
        (self.target / 'AGENTS.md').write_text('owner local changes')
        code, result = self.run_sync()
        self.assertEqual(code, 1)
        self.assertEqual(result['conflicts'], ['AGENTS.md'])
        self.assertEqual(list(self.target.iterdir()), [self.target / 'AGENTS.md'])

    def test_path_escape_and_policy_file_are_rejected(self):
        for path in ('../AGENTS.md', 'session_policy.json', 'runtime/scripts/../../session_policy.json'):
            with self.subTest(path=path):
                self.assertEqual(self.run_sync('--file', path)[0], 2)

    def test_target_symlink_parent_is_rejected(self):
        outside = self.target.parent / 'elsewhere'
        outside.mkdir()
        (self.target / 'runtime').symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.run_sync()[0], 2)
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
