"""Dual MCP reset-cycle priority routing (Runway MCP + Higgsfield MCP) tests (2026-12-05)."""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / 'runtime' / 'scripts'
os.environ.setdefault('VIDEO_TEAM_RUNTIME_SCRIPTS', str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS))

import generation_settings  # noqa: E402
import lane_sessions  # noqa: E402
import mcp_credit_cycles  # noqa: E402
import media_registry  # noqa: E402
import preprod  # noqa: E402
import prompt_packet_utils  # noqa: E402
import video_codex_runtime as vcr  # noqa: E402

KST = mcp_credit_cycles.KST
STYLE = ('Grounded cinematic live action, soft overcast daylight, teal and warm amber palette, '
         'natural skin texture, shallow depth of field, gentle film grain.')
IDENTITY = ('Mina: woman in her late twenties, shoulder-length black bob, cream trench coat, '
            'small silver hoop earrings, calm attentive expression.')


def write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) if not isinstance(value, str) else value,
                    encoding='utf-8')


class DualMcpCycleRouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.hold = self.root / 'PROVIDER_HOLD.json'
        self.patches = [
            mock.patch.object(vcr, 'PROJECT_ROOT', self.root),
            mock.patch.object(vcr, 'PROJECTS_HOME', self.root / 'projects'),
            mock.patch.object(vcr, 'DISPATCH_LOCK', self.root / '.dispatch.lock'),
            mock.patch.object(lane_sessions, 'HOLD_PATH', self.hold),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        (self.root / 'projects').mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _init(self, slug: str = 'dual-mcp', provider: str | None = None) -> Path:
        ns = SimpleNamespace(slug=slug, brief='Dual MCP routing test', mode=vcr.NO_I2V_MODE,
                             preprod=True, author='codex')
        if provider is not None:
            ns.provider = provider
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            vcr.init_project(ns)
        project = Path(out.getvalue().strip())
        manifest = json.loads((project / 'manifest.json').read_text(encoding='utf-8'))
        manifest['knowledge_routing']['enabled'] = False
        write(project / 'manifest.json', manifest)
        return project

    def _next(self, project: Path) -> dict:
        out = io.StringIO()
        with mock.patch.object(vcr.lane_sessions, 'load_policy',
                               return_value={'auto_lane_sessions': True, 'approval_quote': 'q'}), \
                contextlib.redirect_stdout(out):
            vcr.next_cmd(SimpleNamespace(project=str(project)))
        return json.loads(out.getvalue())

    def _seed_until_shelf_released(self, project: Path, *, model: str = 'Seedance 2.5',
                                   approve_images: bool = True, release_shelf: bool = True) -> None:
        pre = project / 'preprod'
        write(pre / '00_concept/concept_options.md', '# Options\n\n## Option A\na\n\n## Option B\nb\n\n## Option C\nc\n')
        write(pre / '00_concept/concept_lock.json', {
            'title': 'Short', 'logline': 'A quick scene.', 'audience': 'public',
            'mode': 'shortform', 'medium': 'live_action', 'aspect_ratio': '16:9', 'target_runtime_sec': 10,
            'music': 'none',
            'emotional_arc': {'hook': 'h', 'build': 'b', 'peak': 'p', 'out': 'o'},
            'must_avoid': ['text on screen'], 'selected_option': 'A',
        })
        preprod.lock_stage(project, 'concept', 'A안')
        write(pre / '01_bible/style_bible.json', {
            'palette_hex': ['#1F4E5F', '#E8A54B', '#F2EDE4'], 'lighting': 'overcast 5600K',
            'texture': 'fine grain', 'lens_grammar': '35mm', 'forbidden_looks': ['neon glow'],
            'style_block_en': STYLE,
            'characters': [{'id': 'CHAR_MINA', 'identity_block_en': IDENTITY, 'sheet_ref_id': 'REF_MINA_SHEET'}],
            'locations': [{'id': 'LOC_DOOR', 'description_en': 'A weathered blue wooden door in a brick alley.'}],
        })
        preprod.lock_stage(project, 'bible')
        write(pre / '02_storyboard/storyboard.json', {
            'generation': {'model': model, 'resolution': '720p'},
            'blocks': [
                {
                    'block_id': 'B01', 'order': 1, 'purpose': 'Short 5s opening', 'duration_sec': 5,
                    'audio_route': 'native_diegetic_no_dialogue', 'cast': ['CHAR_MINA'], 'location_id': 'LOC_DOOR',
                    'refs': ['REF_MINA_SHEET', 'REF_DOOR'], 'end_frame': 'Mina holds the brass handle.',
                    'shots': [{
                        'shot_id': 'B01_S1', 'start_sec': 0, 'end_sec': 5, 'shot_size': 'close-up',
                        'angle': 'eye level', 'camera_move': 'static', 'composition': 'door centered',
                        'action': 'Mina reaches out and turns the brass handle', 'copy_line': '(insert)',
                        'must_include': ['brass handle'],
                    }],
                },
                {
                    'block_id': 'B02', 'order': 2, 'purpose': '5s follow-up', 'duration_sec': 5,
                    'audio_route': 'native_diegetic_no_dialogue', 'cast': ['CHAR_MINA'], 'location_id': 'LOC_DOOR',
                    'refs': ['REF_MINA_SHEET', 'REF_DOOR'], 'end_frame': 'Mina steps inside.',
                    'shots': [{
                        'shot_id': 'B02_S1', 'start_sec': 0, 'end_sec': 5, 'shot_size': 'medium shot',
                        'angle': 'eye level', 'camera_move': 'slow push in', 'composition': 'Mina centered',
                        'action': 'Mina pushes the door open and steps inside', 'copy_line': '(insert)',
                    }],
                },
            ],
        })
        preprod.lock_stage(project, 'storyboard', '콘티 확정')
        refs = []
        for rid, purpose in (('REF_MINA_SHEET', 'identity'), ('REF_DOOR', 'environment')):
            write(pre / f'03_image_prompts/{rid}.prompt.txt',
                  f'Photorealistic reference image for {rid.lower()}, neutral daylight, full detail.')
            asset_id = None
            if approve_images:
                src = self.root / f'{rid}.png'
                src.write_bytes(rid.encode())
                asset = media_registry.ingest(project, src, kind='image', state='candidate',
                                              work_item_id=rid, provider='runway_mcp:gen4_image')
                asset = media_registry.promote(project, asset['asset_id'])
                asset_id = asset['asset_id']
            refs.append({'ref_id': rid, 'purpose': purpose, 'asset_id': asset_id,
                         'generator': 'Dual MCP (auto_mcp)',
                         'role_en': 'Mina identity' if purpose == 'identity' else 'blue door alley'})
        write(pre / '03_image_prompts/image_plan.json', {'references': refs})
        if not approve_images:
            return
        preprod.lock_stage(project, 'images')
        if not release_shelf:
            return
        for bid, action, end_frame in (
            ('B01', 'close-up, eye level, static as Mina reaches out and turns the brass handle.',
             'Mina holds the brass handle.'),
            ('B02', 'medium shot, eye level, slow push in as Mina pushes the door open and steps inside.',
             'Mina steps inside.'),
        ):
            preprod.write_shelf_brief(project, bid)
            prompt = (
                f'5 seconds, one continuous shot:\n{STYLE}\n{IDENTITY}\n'
                f'@Image1 is Mina. @Image2 is the blue door alley.\n{action}\nEnd on {end_frame}'
            )
            write(project / f'preprod/04_shelf/{bid}/prompt.txt', prompt)
            preprod.lock_shelf(project, bid)
        preprod.release_shelf(project, ['B01', 'B02'], '선반 릴리스')

    def test_month_boundary_short_month_clamping_and_year_rollover(self) -> None:
        # Non-leap Feb clamping: reset_day=31 after Jan 31 -> Feb 28, 2027.
        jan31 = dt.datetime(2027, 1, 31, 9, 0, 0, tzinfo=KST)
        r = mcp_credit_cycles.compute_next_reset({'reset_day': 31}, jan31)
        self.assertEqual(r, dt.datetime(2027, 2, 28, 0, 0, 0, tzinfo=KST))

        # Leap-year Feb clamping: reset_day=31 after Jan 31, 2028 -> Feb 29, 2028.
        jan31_leap = dt.datetime(2028, 1, 31, 0, 0, 0, tzinfo=KST)
        r_leap = mcp_credit_cycles.compute_next_reset({'reset_day': 31}, jan31_leap)
        self.assertEqual(r_leap, dt.datetime(2028, 2, 29, 0, 0, 0, tzinfo=KST))

        # 30-day April clamping: reset_day=31 after Mar 31 -> Apr 30.
        mar31 = dt.datetime(2027, 3, 31, 12, 0, 0, tzinfo=KST)
        self.assertEqual(
            mcp_credit_cycles.compute_next_reset({'reset_day': 31}, mar31),
            dt.datetime(2027, 4, 30, 0, 0, 0, tzinfo=KST),
        )

        # Year-end rollover: Dec 20 with reset_day=5 -> Jan 5 next year.
        dec20 = dt.datetime(2026, 12, 20, 15, 30, 0, tzinfo=KST)
        self.assertEqual(
            mcp_credit_cycles.compute_next_reset({'reset_day': 5}, dec20),
            dt.datetime(2027, 1, 5, 0, 0, 0, tzinfo=KST),
        )

        # Same-month future day: Dec 5 with reset_day=10 -> Dec 10 same year.
        dec05 = dt.datetime(2026, 12, 5, 10, 0, 0, tzinfo=KST)
        self.assertEqual(
            mcp_credit_cycles.compute_next_reset({'reset_day': 10}, dec05),
            dt.datetime(2026, 12, 10, 0, 0, 0, tzinfo=KST),
        )

        # Past explicit next_reset_at rolls forward cleanly preserving time-of-day.
        past = {'reset_day': 31, 'next_reset_at': '2027-01-31T08:30:00+09:00'}
        self.assertEqual(
            mcp_credit_cycles.compute_next_reset(past, dt.datetime(2027, 1, 31, 9, 0, 0, tzinfo=KST)),
            dt.datetime(2027, 2, 28, 8, 30, 0, tzinfo=KST),
        )

    def test_runway_prioritized_when_runway_resets_sooner(self) -> None:
        now = dt.datetime(2026, 12, 5, 12, 0, 0, tzinfo=KST)
        mcp_credit_cycles.update_provider_cycle('runway_mcp', runtime_root=self.root, reset_day=10, remaining_credits=300)
        mcp_credit_cycles.update_provider_cycle('higgsfield_mcp', runtime_root=self.root, reset_day=22, remaining_credits=1000)
        decision = mcp_credit_cycles.select_mcp_provider(runtime_root=self.root, now=now)
        self.assertTrue(decision['ok'])
        self.assertEqual(decision['reason_code'], 'PRIMARY_SELECTED')
        self.assertEqual(decision['selected_provider'], 'runway_mcp')
        self.assertEqual(decision['fallback_provider'], 'higgsfield_mcp')
        self.assertFalse(decision['fallback_used'])
        self.assertEqual(decision['priority_order'], ['runway_mcp', 'higgsfield_mcp'])

    def test_higgsfield_prioritized_when_higgsfield_resets_sooner_including_month_wrap(self) -> None:
        # On Dec 25: reset_day=3 (Higgsfield -> Jan 3, D-9) beats reset_day=18 (Runway -> Jan 18, D-24).
        now = dt.datetime(2026, 12, 25, 12, 0, 0, tzinfo=KST)
        mcp_credit_cycles.update_provider_cycle('runway_mcp', runtime_root=self.root, reset_day=18, remaining_credits=500)
        mcp_credit_cycles.update_provider_cycle('higgsfield_mcp', runtime_root=self.root, reset_day=3, remaining_credits=400)
        decision = mcp_credit_cycles.select_mcp_provider(runtime_root=self.root, now=now)
        self.assertTrue(decision['ok'])
        self.assertEqual(decision['selected_provider'], 'higgsfield_mcp')
        self.assertEqual(decision['fallback_provider'], 'runway_mcp')
        self.assertEqual(decision['priority_order'], ['higgsfield_mcp', 'runway_mcp'])

    def test_same_reset_day_tie_breaker_is_deterministic(self) -> None:
        now = dt.datetime(2026, 12, 5, 12, 0, 0, tzinfo=KST)
        # Confirmed credits beat unconfirmed None on identical reset day.
        mcp_credit_cycles.update_provider_cycle('runway_mcp', runtime_root=self.root, reset_day=15)
        mcp_credit_cycles.update_provider_cycle('higgsfield_mcp', runtime_root=self.root, reset_day=15, remaining_credits=250)
        d1 = mcp_credit_cycles.select_mcp_provider(runtime_root=self.root, now=now)
        self.assertEqual(d1['selected_provider'], 'higgsfield_mcp')

        # Identical reset day AND identical credits -> deterministic runway_mcp first.
        mcp_credit_cycles.update_provider_cycle('runway_mcp', runtime_root=self.root, reset_day=15, remaining_credits=250)
        d2 = mcp_credit_cycles.select_mcp_provider(runtime_root=self.root, now=now)
        self.assertEqual(d2['priority_order'], ['runway_mcp', 'higgsfield_mcp'])
        self.assertEqual(d2['selected_provider'], 'runway_mcp')

    def test_automatic_fallback_on_primary_exhausted_reserve_insufficient_or_hold(self) -> None:
        now = dt.datetime(2026, 12, 5, 12, 0, 0, tzinfo=KST)
        # Case 1: primary remaining_credits == 0 -> automatic fallback to secondary.
        mcp_credit_cycles.update_provider_cycle('runway_mcp', runtime_root=self.root, reset_day=8, remaining_credits=0)
        mcp_credit_cycles.update_provider_cycle('higgsfield_mcp', runtime_root=self.root, reset_day=20, remaining_credits=500)
        d_zero = mcp_credit_cycles.select_mcp_provider(runtime_root=self.root, now=now)
        self.assertTrue(d_zero['ok'])
        self.assertEqual(d_zero['reason_code'], 'FALLBACK_SELECTED')
        self.assertEqual(d_zero['selected_provider'], 'higgsfield_mcp')
        self.assertTrue(d_zero['fallback_used'])
        self.assertEqual(d_zero['fallback_from'], 'runway_mcp')
        self.assertIn('credits_exhausted', d_zero['fallback_reason'])

        # Case 2: primary remaining <= min_reserve_credits -> fallback.
        mcp_credit_cycles.update_provider_cycle('runway_mcp', runtime_root=self.root, reset_day=8,
                                                remaining_credits=50, min_reserve_credits=50, status='ok')
        d_res = mcp_credit_cycles.select_mcp_provider(runtime_root=self.root, now=now)
        self.assertEqual(d_res['selected_provider'], 'higgsfield_mcp')
        self.assertTrue(d_res['fallback_used'])

        # Case 3: primary has usable credits < required_credits -> fallback.
        mcp_credit_cycles.update_provider_cycle('runway_mcp', runtime_root=self.root, reset_day=8,
                                                remaining_credits=80, min_reserve_credits=50, status='ok')
        d_req = mcp_credit_cycles.select_mcp_provider(runtime_root=self.root, now=now, required_credits=40)
        self.assertEqual(d_req['selected_provider'], 'higgsfield_mcp')
        self.assertIn('insufficient_credits', d_req['fallback_reason'])

        # Case 4: primary on hold -> fallback.
        mcp_credit_cycles.update_provider_cycle('runway_mcp', runtime_root=self.root, reset_day=8,
                                                remaining_credits=500, min_reserve_credits=0, status='hold')
        d_hold = mcp_credit_cycles.select_mcp_provider(runtime_root=self.root, now=now)
        self.assertEqual(d_hold['selected_provider'], 'higgsfield_mcp')
        self.assertEqual(d_hold['fallback_reason'], 'status:hold')

    def test_both_exhausted_blocks_with_mcp_credits_exhausted(self) -> None:
        now = dt.datetime(2026, 12, 5, 12, 0, 0, tzinfo=KST)
        mcp_credit_cycles.update_provider_cycle('runway_mcp', runtime_root=self.root, reset_day=9, remaining_credits=0)
        mcp_credit_cycles.update_provider_cycle('higgsfield_mcp', runtime_root=self.root, reset_day=24, status='exhausted')
        d = mcp_credit_cycles.select_mcp_provider(runtime_root=self.root, now=now)
        self.assertFalse(d['ok'])
        self.assertTrue(d['blocked'])
        self.assertEqual(d['reason_code'], 'MCP_CREDITS_EXHAUSTED')
        self.assertIsNone(d['selected_provider'])
        self.assertEqual(d['earliest_next_reset_at'], '2026-12-09T00:00:00+09:00')

    def test_unconfigured_and_partial_cycle_config_handling(self) -> None:
        now = dt.datetime(2026, 12, 5, 12, 0, 0, tzinfo=KST)
        # Neither configured -> CYCLE_CONFIG_REQUIRED with setup CLI commands.
        d_none = mcp_credit_cycles.select_mcp_provider(runtime_root=self.root, now=now)
        self.assertFalse(d_none['ok'])
        self.assertEqual(d_none['reason_code'], 'CYCLE_CONFIG_REQUIRED')
        self.assertEqual(len(d_none['setup_commands']), 2)

        # Partial config (only runway_mcp configured) -> selects configured primary + warns missing higgsfield_mcp.
        mcp_credit_cycles.update_provider_cycle('runway_mcp', runtime_root=self.root, reset_day=12, remaining_credits=100)
        d_part = mcp_credit_cycles.select_mcp_provider(runtime_root=self.root, now=now)
        self.assertTrue(d_part['ok'])
        self.assertEqual(d_part['selected_provider'], 'runway_mcp')
        self.assertTrue(any('CYCLE_CONFIG_PARTIAL' in w for w in d_part['warnings']))
        self.assertEqual(d_part['missing_cycle_providers'], ['higgsfield_mcp'])

    def test_project_level_cycle_override_merges_over_global(self) -> None:
        now = dt.datetime(2026, 12, 5, 12, 0, 0, tzinfo=KST)
        project = self._init(slug='proj-override')
        mcp_credit_cycles.update_provider_cycle('runway_mcp', runtime_root=self.root, reset_day=10, remaining_credits=400)
        mcp_credit_cycles.update_provider_cycle('higgsfield_mcp', runtime_root=self.root, reset_day=20, remaining_credits=400)
        # Project override marks runway_mcp on hold -> this project routes to higgsfield_mcp without touching global.
        mcp_credit_cycles.update_provider_cycle('runway_mcp', project=project, status='hold')
        d_proj = mcp_credit_cycles.select_mcp_provider(project=project, runtime_root=self.root, now=now)
        d_glob = mcp_credit_cycles.select_mcp_provider(runtime_root=self.root, now=now)
        self.assertEqual(d_proj['selected_provider'], 'higgsfield_mcp')
        self.assertTrue(d_proj['fallback_used'])
        self.assertEqual(d_glob['selected_provider'], 'runway_mcp')
        self.assertFalse(d_glob['fallback_used'])

    def test_cli_mcp_cycles_set_show_select_and_strict_exit(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            vcr.mcp_cycles_cmd(SimpleNamespace(
                cycles_action='set', provider='runway_mcp', project='',
                reset_day=11, clear_reset_day=False, next_reset_at=None, clear_next_reset_at=False,
                credits='120', min_reserve=20.0, status='ok', enabled='true', note='recovered account',
                now='2026-12-05T10:00:00+09:00',
            ))
        res_set = json.loads(out.getvalue())
        self.assertEqual(res_set['provider'], 'runway_mcp')
        self.assertEqual(res_set['entry']['reset_day'], 11)
        self.assertEqual(res_set['entry']['remaining_credits'], 120)

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            vcr.mcp_cycles_cmd(SimpleNamespace(
                cycles_action='set', provider='higgsfield_mcp', project='',
                reset_day=25, clear_reset_day=False, next_reset_at=None, clear_next_reset_at=False,
                credits='500', min_reserve=0.0, status='ok', enabled='true', note=None,
                now='2026-12-05T10:00:00+09:00',
            ))
        out_show = io.StringIO()
        with contextlib.redirect_stdout(out_show):
            vcr.mcp_cycles_cmd(SimpleNamespace(
                cycles_action='show', project='', provider=None,
                now='2026-12-05T10:00:00+09:00', text=False,
            ))
        shown = json.loads(out_show.getvalue())
        self.assertEqual(shown['routing']['selected_provider'], 'runway_mcp')
        self.assertEqual(shown['routing']['fallback_provider'], 'higgsfield_mcp')

        # Select with required=150 exceeds runway_mcp usable (120-20=100) -> auto fallback to higgsfield_mcp!
        out_sel = io.StringIO()
        with contextlib.redirect_stdout(out_sel):
            vcr.mcp_cycles_cmd(SimpleNamespace(
                cycles_action='select', project='', provider=None, required=150.0,
                now='2026-12-05T10:00:00+09:00', text=False, strict=True,
            ))
        sel = json.loads(out_sel.getvalue())
        self.assertEqual(sel['selected_provider'], 'higgsfield_mcp')
        self.assertTrue(sel['fallback_used'])

        # Select with required=600 exceeds both -> strict exits with code 2 and prints MCP_CREDITS_EXHAUSTED!
        out_blk = io.StringIO()
        with contextlib.redirect_stdout(out_blk), self.assertRaises(SystemExit) as cm:
            vcr.mcp_cycles_cmd(SimpleNamespace(
                cycles_action='select', project='', provider=None, required=600.0,
                now='2026-12-05T10:00:00+09:00', text=False, strict=True,
            ))
        self.assertEqual(cm.exception.code, 2)
        self.assertEqual(json.loads(out_blk.getvalue())['reason_code'], 'MCP_CREDITS_EXHAUSTED')

    def test_next_end_to_end_auto_mcp_primary_then_credit_depletion_fallback_then_qc(self) -> None:
        project = self._init(slug='e2e-dual')
        self._seed_until_shelf_released(project, model='runway:gen4_turbo', approve_images=False)

        # Unconfigured at P3 -> MCP_CYCLE_CONFIG_REQUIRED.
        nxt_unconf = self._next(project)
        self.assertEqual(nxt_unconf['default_execution']['action'], 'MCP_CYCLE_CONFIG_REQUIRED')

        # Configure cycles: runway_mcp resets in 2 days (50 credits), higgsfield_mcp in 15 days (200 credits).
        soon = (dt.datetime.now(KST) + dt.timedelta(days=2)).isoformat(timespec='seconds')
        later = (dt.datetime.now(KST) + dt.timedelta(days=15)).isoformat(timespec='seconds')
        mcp_credit_cycles.update_provider_cycle('runway_mcp', runtime_root=self.root,
                                                next_reset_at=soon, remaining_credits=50)
        mcp_credit_cycles.update_provider_cycle('higgsfield_mcp', runtime_root=self.root,
                                                next_reset_at=later, remaining_credits=200)

        # P3 routes to runway_mcp first with higgsfield_mcp as fallback.
        nxt_p3 = self._next(project)
        self.assertEqual(nxt_p3['default_execution']['action'], 'MCP_IMAGE_PRODUCTION')
        self.assertEqual(nxt_p3['default_execution']['selected_provider'], 'runway_mcp')
        self.assertEqual(nxt_p3['default_execution']['fallback_provider'], 'higgsfield_mcp')

        # Finish P3 & release P4 shelf -> P5 routes to runway_mcp first.
        self._seed_until_shelf_released(project, model='runway:gen4_turbo', approve_images=True, release_shelf=True)
        nxt_p5_1 = self._next(project)
        self.assertEqual(nxt_p5_1['default_execution']['action'], 'MCP_VIDEO_PRODUCTION')
        self.assertEqual(nxt_p5_1['default_execution']['selected_provider'], 'runway_mcp')
        self.assertEqual(nxt_p5_1['default_execution']['fallback_provider'], 'higgsfield_mcp')

        # Produce B01 via runway_mcp spending all 50 credits -> record-mcp-output syncs remaining=0!
        c1 = self.root / 'B01.mp4'
        c1.write_bytes(b'fake-mp4-b01')
        a1 = media_registry.ingest(project, c1, kind='video', state='candidate',
                                   work_item_id='B01', origin_lane='seedance',
                                   provider='runway_mcp:gen4_turbo')
        # Provider mismatch must fail closed.
        with self.assertRaisesRegex(SystemExit, 'MCP_PROVIDER_MISMATCH'):
            vcr.record_mcp_output_cmd(SimpleNamespace(
                project=str(project), block='B01', ref=None, provider='higgsfield_mcp',
                model='runway:gen4_turbo', asset_id=a1['asset_id'], job_id='rw-1',
                credits_used=50, remaining_credits=None))
        out1 = io.StringIO()
        with contextlib.redirect_stdout(out1):
            vcr.record_mcp_output_cmd(SimpleNamespace(
                project=str(project), block='B01', ref=None, provider='runway_mcp',
                model='runway:gen4_turbo', asset_id=a1['asset_id'], job_id='rw-1',
                credits_used=50, remaining_credits=None))
        rec1 = json.loads(out1.getvalue())
        self.assertEqual(rec1['provider'], 'runway_mcp')
        self.assertEqual(rec1['entry']['credits_used'], 50)
        self.assertEqual(rec1['entry']['remaining_credits'], 0)
        self.assertFalse(rec1['all_released_done'])

        # Now `next` for remaining block B02 AUTOMATICALLY falls back to higgsfield_mcp!
        nxt_p5_2 = self._next(project)
        self.assertEqual(nxt_p5_2['default_execution']['action'], 'MCP_VIDEO_PRODUCTION')
        self.assertEqual(nxt_p5_2['default_execution']['selected_provider'], 'higgsfield_mcp')
        self.assertTrue(nxt_p5_2['default_execution']['fallback_used'])
        self.assertEqual(nxt_p5_2['default_execution']['pending_blocks'], ['B02'])

        # Produce B02 via higgsfield_mcp -> advances cleanly to seedance_qc!
        c2 = self.root / 'B02.mp4'
        c2.write_bytes(b'fake-mp4-b02')
        a2 = media_registry.ingest(project, c2, kind='video', state='candidate',
                                   work_item_id='B02', origin_lane='seedance',
                                   provider='higgsfield_mcp:seedance-2.5')
        out2 = io.StringIO()
        with contextlib.redirect_stdout(out2):
            vcr.record_mcp_output_cmd(SimpleNamespace(
                project=str(project), block='B02', ref=None, provider='higgsfield_mcp',
                model='Seedance 2.5', asset_id=a2['asset_id'], job_id='hf-2',
                credits_used=40, remaining_credits=160))
        rec2 = json.loads(out2.getvalue())
        self.assertEqual(rec2['provider'], 'higgsfield_mcp')
        self.assertTrue(rec2['all_released_done'])

        nxt_qc = self._next(project)
        self.assertEqual(nxt_qc['next_lanes'], ['seedance_qc'])
        self.assertEqual(nxt_qc['default_execution']['action'], 'DISPATCH_LANE_SESSION')

    def test_auto_mcp_and_runway_mcp_are_local_non_browser_and_refuse_retired_produce(self) -> None:
        self.assertEqual(generation_settings.model_bounds('runway:gen4_turbo'), (4, 30))
        self.assertEqual(
            generation_settings.GENERATION_PROVIDERS,
            ('auto_mcp', 'runway_mcp', 'higgsfield_mcp', 'runway_unlimited_manual'),
        )
        for prov in ('auto_mcp', 'runway_mcp', 'higgsfield_mcp', 'runway_unlimited_manual'):
            self.assertEqual(vcr.owner_resource('seedance', 'production', provider=prov), 'local')
            self.assertEqual(vcr.owner_resource('image_creator_01', 'production', provider=prov), 'local')
            self.assertEqual(lane_sessions.browser_stack_problem('seedance:production', provider=prov), '')
            proj = self._init(slug=f'prod-{prov}', provider=prov)
            with self.assertRaisesRegex(SystemExit, 'PRODUCE_UNLIMITED_RETIRED'):
                vcr.produce(SimpleNamespace(project=str(proj), credits=True, first_check_min=None,
                                            recheck_min=None, max_sessions=5, session_timeout_min=10, owner_wait_sec=10))
        # Historical manifests with retired automated browser provider values normalize safely to auto_mcp.
        for retired in ('runway_ego', 'higgsfield_web'):
            legacy_dir = self.root / f'legacy-{retired}'
            write(legacy_dir / 'manifest.json', {'generation_provider': retired})
            self.assertEqual(generation_settings.project_provider(legacy_dir), 'auto_mcp')
            self.assertTrue(generation_settings.is_credit_based(legacy_dir))
            with self.assertRaisesRegex(SystemExit, 'unknown generation provider'):
                vcr.init_project(SimpleNamespace(slug=f'bad-{retired}', brief='x', mode=vcr.NO_I2V_MODE,
                                                 provider=retired, preprod=True, author='codex'))

    def test_runway_unlimited_manual_enforces_15s_rule_mcp_images_and_local_manual_board(self) -> None:
        project = self._init(slug='manual-15s', provider='runway_unlimited_manual')
        self.assertFalse(generation_settings.is_credit_based(project))
        self.assertTrue(generation_settings.is_unlimited_manual(project))

        # 1. Unlimited 15s packing rule is enforced on runway_unlimited_manual.
        errs, lock = generation_settings.validate_duration_lock(project)
        self.assertEqual(errs, [])
        self.assertEqual(lock['billing_mode'], 'unlimited')
        self.assertEqual(lock['default_duration_sec'], 15)
        with self.assertRaisesRegex(ValueError, 'SHORTER_DURATION_EXPLICIT_USER_OR_BRIEF_REQUIRED'):
            generation_settings.lock_duration(project, 8, 'planner_revision:cannot-shorten-unlimited')

        # Seed a 15s storyboard (P0 -> P2) without approving images yet -> P3 routes to Runway MCP!
        pre = project / 'preprod'
        write(pre / '00_concept/concept_options.md', '# Options\n\n## Option A\na\n\n## Option B\nb\n\n## Option C\nc\n')
        write(pre / '00_concept/concept_lock.json', {
            'title': 'Manual 15s', 'logline': 'A 15s test.', 'audience': 'public',
            'mode': 'shortform', 'medium': 'live_action', 'aspect_ratio': '16:9', 'target_runtime_sec': 15,
            'music': 'none', 'generation_provider': 'runway_unlimited_manual', 'generation_tier': 'Relaxed Mode',
            'emotional_arc': {'hook': 'h', 'build': 'b', 'peak': 'p', 'out': 'o'},
            'must_avoid': ['text on screen'], 'selected_option': 'A',
        })
        preprod.lock_stage(project, 'concept', 'A안')
        write(pre / '01_bible/style_bible.json', {
            'palette_hex': ['#1F4E5F', '#E8A54B', '#F2EDE4'], 'lighting': 'overcast 5600K',
            'texture': 'fine grain', 'lens_grammar': '35mm', 'forbidden_looks': ['neon glow'],
            'style_block_en': STYLE,
            'characters': [{'id': 'CHAR_MINA', 'identity_block_en': IDENTITY, 'sheet_ref_id': 'REF_MINA_SHEET'}],
            'locations': [{'id': 'LOC_DOOR', 'description_en': 'A weathered blue wooden door in a brick alley.'}],
        })
        preprod.lock_stage(project, 'bible')
        write(pre / '02_storyboard/storyboard.json', {
            'generation': {'model': 'Seedance 2.5', 'resolution': '720p'},
            'blocks': [{
                'block_id': 'B01', 'order': 1, 'purpose': '15s packed block', 'duration_sec': 15,
                'audio_route': 'native_diegetic_no_dialogue', 'cast': ['CHAR_MINA'], 'location_id': 'LOC_DOOR',
                'refs': ['REF_MINA_SHEET', 'REF_DOOR'], 'end_frame': 'Mina steps inside.',
                'shots': [
                    {'shot_id': 'B01_S1', 'start_sec': 0, 'end_sec': 7, 'shot_size': 'wide shot',
                     'angle': 'eye level', 'camera_move': 'slow push in', 'composition': 'door center',
                     'action': 'Mina approaches the brass handle', 'copy_line': '(insert)'},
                    {'shot_id': 'B01_S2', 'start_sec': 7, 'end_sec': 15, 'shot_size': 'close-up',
                     'angle': 'low angle', 'camera_move': 'static', 'composition': 'Mina centered',
                     'action': 'Mina turns the handle and steps inside', 'copy_line': '(insert)'},
                ],
            }],
        })
        preprod.lock_stage(project, 'storyboard', '15초 콘티 확정')
        for rid in ('REF_MINA_SHEET', 'REF_DOOR'):
            write(pre / f'03_image_prompts/{rid}.prompt.txt', f'Photorealistic reference for {rid.lower()}, neutral light.')
        write(pre / '03_image_prompts/image_plan.json', {'references': [
            {'ref_id': 'REF_MINA_SHEET', 'purpose': 'identity', 'asset_id': None, 'role_en': 'Mina identity'},
            {'ref_id': 'REF_DOOR', 'purpose': 'environment', 'asset_id': None, 'role_en': 'blue door alley'},
        ]})

        # 2. P3 images ALWAYS use official Runway MCP even on runway_unlimited_manual projects (owner 01:08).
        nxt_p3 = self._next(project)
        self.assertEqual(nxt_p3['default_execution']['action'], 'RUNWAY_MCP_IMAGE_PRODUCTION')
        self.assertEqual(nxt_p3['default_execution']['selected_provider'], 'runway_mcp')

        # Approve P3 images & release 15s P4 shelf.
        refs_ok = []
        for rid, purpose, role in (('REF_MINA_SHEET', 'identity', 'Mina identity'),
                                   ('REF_DOOR', 'environment', 'blue door alley')):
            src = self.root / f'{rid}_m.png'
            src.write_bytes(rid.encode())
            asset = media_registry.ingest(project, src, kind='image', state='candidate',
                                          work_item_id=rid, provider='runway_mcp:gen4_image')
            asset = media_registry.promote(project, asset['asset_id'])
            refs_ok.append({'ref_id': rid, 'purpose': purpose, 'asset_id': asset['asset_id'], 'role_en': role})
        write(pre / '03_image_prompts/image_plan.json', {'references': refs_ok})
        preprod.lock_stage(project, 'images')
        preprod.write_shelf_brief(project, 'B01')
        prompt_15s = (
            f'15 seconds, 2 shots:\n{STYLE}\n{IDENTITY}\n'
            '@Image1 is Mina. @Image2 is the blue door alley.\n'
            'Shot 1 (0-7s): wide shot, eye level, slow push in as Mina approaches the brass handle.\n'
            'Shot 2 (7-15s): close-up, low angle, static as Mina turns the handle and steps inside.\n'
            'End on Mina steps inside.'
        )
        write(pre / '04_shelf/B01/prompt.txt', prompt_15s)
        preprod.lock_shelf(project, 'B01')
        preprod.release_shelf(project, ['B01'], '15초 선반 릴리스')

        # 3. P5 routes to RUNWAY_UNLIMITED_MANUAL_BOARD (web automation 0%, 15s rule active).
        nxt_p5 = self._next(project)
        self.assertEqual(nxt_p5['default_execution']['action'], 'RUNWAY_UNLIMITED_MANUAL_BOARD')
        self.assertFalse(nxt_p5['default_execution']['web_automation'])
        self.assertTrue(nxt_p5['default_execution']['rule_15s_active'])
        self.assertIn('manual-board', nxt_p5['default_execution']['commands'][0])

        # 4. Build local manual HTML board and verify 1-click copy + ref paths + Relaxed Mode metadata.
        out_board = io.StringIO()
        with contextlib.redirect_stdout(out_board):
            vcr.manual_board_cmd(SimpleNamespace(project=str(project), blocks=None, output=''))
        board_res = json.loads(out_board.getvalue())
        self.assertTrue(board_res['ok'])
        self.assertFalse(board_res['web_automation'])
        html_text = Path(board_res['board_html']).read_text(encoding='utf-8')
        self.assertIn('원클릭 복사', html_text)
        self.assertIn('15s (15초 룰)', html_text)
        self.assertIn('Relaxed Mode', html_text)
        self.assertIn('Mina approaches the brass handle', html_text)
        self.assertTrue(board_res['ref_dirs'])

        # 5. Record owner's manually downloaded clip -> advances cleanly to seedance_qc!
        clip = self.root / 'B01_manual.mp4'
        clip.write_bytes(b'fake-manual-15s-mp4')
        v_asset = media_registry.ingest(project, clip, kind='video', state='candidate',
                                        work_item_id='B01', origin_lane='seedance',
                                        provider='runway_unlimited_manual:Seedance-2.5')
        out_rec = io.StringIO()
        with contextlib.redirect_stdout(out_rec):
            vcr.record_manual_output_cmd(SimpleNamespace(
                project=str(project), block='B01', model='Seedance 2.5', asset_id=v_asset['asset_id']))
        rec = json.loads(out_rec.getvalue())
        self.assertTrue(rec['ok'])
        self.assertTrue(rec['all_released_done'])
        self.assertEqual(rec['provider'], 'runway_unlimited_manual')

        nxt_qc = self._next(project)
        self.assertEqual(nxt_qc['next_lanes'], ['seedance_qc'])
        self.assertEqual(nxt_qc['default_execution']['action'], 'DISPATCH_LANE_SESSION')

    def test_pinned_higgsfield_mcp_and_runway_mcp_work_without_cycle_dates(self) -> None:
        # Backward compatibility: explicit higgsfield_mcp project still runs without mcp_credit_cycles.json.
        p_hf = self._init(slug='pin-hf', provider='higgsfield_mcp')
        self._seed_until_shelf_released(p_hf, model='Seedance 2.5')
        nxt_hf = self._next(p_hf)
        self.assertEqual(nxt_hf['default_execution']['action'], 'HIGGSFIELD_MCP_VIDEO_PRODUCTION')
        self.assertEqual(nxt_hf['default_execution']['selected_provider'], 'higgsfield_mcp')

        p_rw = self._init(slug='pin-rw', provider='runway_mcp')
        self._seed_until_shelf_released(p_rw, model='runway:gen4.5')
        nxt_rw = self._next(p_rw)
        self.assertEqual(nxt_rw['default_execution']['action'], 'RUNWAY_MCP_VIDEO_PRODUCTION')
        self.assertEqual(nxt_rw['default_execution']['selected_provider'], 'runway_mcp')

    def test_docs_reflect_dual_mcp_cycle_priority_policy_and_unlimited_retirement(self) -> None:
        agents = (ROOT / 'runtime/AGENTS.md').read_text(encoding='utf-8')
        for marker in ('auto_mcp', 'runway_mcp', 'higgsfield_mcp', 'runway_unlimited_manual',
                       'manual-board', 'mcp_credit_cycles.json', 'MCP_CREDITS_EXHAUSTED',
                       'mcp-cycles', 'Suno', 'Google Flow'):
            self.assertIn(marker, agents)
        for retired in ('higgsfield_web', 'runway_ego'):
            self.assertNotIn(retired, agents)
        ga = (ROOT / 'GLOBAL_AGENTS.md').read_text(encoding='utf-8')
        self.assertIn('auto_mcp', ga)
        self.assertIn('runway_unlimited_manual', ga)
        self.assertIn('Runway MCP', ga)
        self.assertIn('Higgsfield MCP', ga)
        self.assertNotIn('runway_ego', ga)


if __name__ == '__main__':
    unittest.main()
