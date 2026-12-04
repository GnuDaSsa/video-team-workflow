"""Higgsfield MCP default generation route, credit-based duration, and legacy Runway preservation (2026-12-01)."""
from __future__ import annotations

import contextlib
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

import claude_author  # noqa: E402
import generation_settings  # noqa: E402
import lane_sessions  # noqa: E402
import media_registry  # noqa: E402
import preprod  # noqa: E402
import prompt_packet_utils  # noqa: E402
import video_codex_runtime as vcr  # noqa: E402

STYLE = ('Grounded cinematic live action, soft overcast daylight, teal and warm amber palette, '
         'natural skin texture, shallow depth of field, gentle film grain.')
IDENTITY = ('Mina: woman in her late twenties, shoulder-length black bob, cream trench coat, '
            'small silver hoop earrings, calm attentive expression.')


def write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) if not isinstance(value, str) else value,
                    encoding='utf-8')


class HiggsfieldMcpDefaultWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.hold = self.root / 'PROVIDER_HOLD.json'
        self.patches = [
            mock.patch.object(vcr, 'PROJECT_ROOT', self.root / 'projects'),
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

    def _init(self, slug: str = 'hf-demo', provider: str | None = None, preprod_on: bool = True) -> Path:
        ns = SimpleNamespace(slug=slug, brief='Higgsfield MCP default test', mode=vcr.NO_I2V_MODE,
                             preprod=preprod_on, author='codex')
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

    def _seed_preprod_until_images(self, project: Path, *, model: str = 'MAGI-2',
                                   blocks: list[dict] | None = None, approve_images: bool = True) -> None:
        pre = project / 'preprod'
        write(pre / '00_concept/concept_options.md', '# Options\n\n## Option A\na\n\n## Option B\nb\n\n## Option C\nc\n')
        write(pre / '00_concept/concept_lock.json', {
            'title': 'Short', 'logline': 'A quick scene.', 'audience': 'public',
            'mode': 'shortform', 'medium': 'live_action', 'aspect_ratio': '16:9', 'target_runtime_sec': 12,
            'music': 'none',
            'emotional_arc': {'hook': 'h', 'build': 'b', 'peak': 'p', 'out': 'o'},
            'must_avoid': ['text on screen'], 'selected_option': 'A',
        })
        preprod.lock_stage(project, 'concept', 'A안으로')
        write(pre / '01_bible/style_bible.json', {
            'palette_hex': ['#1F4E5F', '#E8A54B', '#F2EDE4'], 'lighting': 'overcast 5600K',
            'texture': 'fine grain', 'lens_grammar': '35mm', 'forbidden_looks': ['neon glow'],
            'style_block_en': STYLE,
            'characters': [{'id': 'CHAR_MINA', 'identity_block_en': IDENTITY, 'sheet_ref_id': 'REF_MINA_SHEET'}],
            'locations': [{'id': 'LOC_DOOR', 'description_en': 'A weathered blue wooden door in a brick alley.'}],
        })
        preprod.lock_stage(project, 'bible')
        board_blocks = blocks or [
            {
                'block_id': 'B01', 'order': 1, 'purpose': 'Short 4s repair shot', 'duration_sec': 4,
                'audio_route': 'native_diegetic_no_dialogue', 'cast': ['CHAR_MINA'], 'location_id': 'LOC_DOOR',
                'refs': ['REF_MINA_SHEET', 'REF_DOOR'], 'end_frame': 'Mina holds the brass handle.',
                'shots': [{
                    'shot_id': 'B01_S1', 'start_sec': 0, 'end_sec': 4, 'shot_size': 'close-up',
                    'angle': 'eye level', 'camera_move': 'static', 'composition': 'door centered',
                    'action': 'Mina reaches out and turns the brass handle', 'copy_line': '(insert)',
                    'must_include': ['brass handle'],
                }],
            },
            {
                'block_id': 'B02', 'order': 2, 'purpose': '8s two-shot beat', 'duration_sec': 8,
                'audio_route': 'native_diegetic_no_dialogue', 'cast': ['CHAR_MINA'], 'location_id': 'LOC_DOOR',
                'refs': ['REF_MINA_SHEET', 'REF_DOOR'], 'end_frame': 'Mina steps inside.',
                'shots': [
                    {'shot_id': 'B02_S1', 'start_sec': 0, 'end_sec': 4, 'shot_size': 'wide shot',
                     'angle': 'eye level', 'camera_move': 'slow push in', 'composition': 'door center',
                     'action': 'Mina pushes the door open', 'copy_line': '(insert)'},
                    {'shot_id': 'B02_S2', 'start_sec': 4, 'end_sec': 8, 'shot_size': 'medium shot',
                     'angle': 'low angle', 'camera_move': 'static', 'composition': 'Mina right third',
                     'action': 'Mina steps into warm light', 'copy_line': '(insert)'},
                ],
            },
        ]
        write(pre / '02_storyboard/storyboard.json', {
            'generation': {'model': model, 'resolution': '720p'},
            'blocks': board_blocks,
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
                                              work_item_id=rid, provider='higgsfield_mcp:nano-banana-pro')
                asset = media_registry.promote(project, asset['asset_id'])
                asset_id = asset['asset_id']
            refs.append({'ref_id': rid, 'purpose': purpose, 'asset_id': asset_id,
                         'generator': 'Higgsfield MCP',
                         'role_en': 'Mina identity' if purpose == 'identity' else 'blue door alley'})
        write(pre / '03_image_prompts/image_plan.json', {'references': refs})
        if approve_images:
            preprod.lock_stage(project, 'images')

    def test_init_defaults_to_auto_mcp_and_preserves_higgsfield_mcp_compat(self) -> None:
        project_auto = self._init(slug='auto-demo')
        manifest_auto = json.loads((project_auto / 'manifest.json').read_text(encoding='utf-8'))
        state_auto = json.loads((project_auto / 'state.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest_auto['generation_provider'], 'auto_mcp')
        self.assertEqual(state_auto['generation_provider'], 'auto_mcp')
        self.assertEqual(generation_settings.project_provider(project_auto), 'auto_mcp')
        self.assertTrue(generation_settings.is_credit_based(project_auto))

        # Explicit higgsfield_mcp projects remain fully supported and credit-based (v5.2 compat).
        project = self._init(slug='hf-compat', provider='higgsfield_mcp')
        manifest = json.loads((project / 'manifest.json').read_text(encoding='utf-8'))
        state = json.loads((project / 'state.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['generation_provider'], 'higgsfield_mcp')
        self.assertEqual(state['generation_provider'], 'higgsfield_mcp')
        self.assertEqual(generation_settings.project_provider(project), 'higgsfield_mcp')
        self.assertTrue(generation_settings.is_credit_based(project))
        errors, lock = generation_settings.validate_duration_lock(project)
        self.assertEqual(errors, [])
        self.assertEqual(lock['billing_mode'], 'credits')
        self.assertEqual(lock['change_policy'], generation_settings.CREDIT_CHANGE_POLICY)
        self.assertIsNone(lock['default_duration_sec'])

    def test_credit_mode_allows_4s_and_8s_storyboard_shelf_attest_and_higgsfield_models(self) -> None:
        for model in ('MAGI-2', 'Seedance 2.5', 'higgsfield:kling-2.1'):
            project = self._init(slug=f'hf-{model.replace(":", "-").replace(".", "").lower()}',
                                 provider='higgsfield_mcp')
            self._seed_preprod_until_images(project, model=model)
            # Storyboard lock synced per-block durations (4s, 8s) automatically without 15s floor.
            errs, exp1 = generation_settings.expected_duration(project, 'B01')
            self.assertEqual((errs, exp1['expected_duration_sec']), ([], 4))
            errs, exp2 = generation_settings.expected_duration(project, 'B02')
            self.assertEqual((errs, exp2['expected_duration_sec']), ([], 8))

            preprod.write_shelf_brief(project, 'B01')
            settings = json.loads((project / 'preprod/04_shelf/B01/settings.json').read_text(encoding='utf-8'))
            self.assertEqual(settings['provider'], 'higgsfield_mcp')
            self.assertEqual(settings['generation_tier'], 'Credits')
            self.assertEqual(settings['duration_sec'], 4)
            prompt_b01 = (
                f'4 seconds, one continuous shot:\n{STYLE}\n{IDENTITY}\n'
                '@Image1 is Mina. @Image2 is the blue door alley.\n'
                'close-up, eye level, static as Mina reaches out and turns the brass handle.\n'
                'End on Mina holds the brass handle.'
            )
            write(project / 'preprod/04_shelf/B01/prompt.txt', prompt_b01)
            self.assertEqual(preprod.validate_shelf_prompt(project, 'B01'), [])
            lock = preprod.lock_shelf(project, 'B01')
            self.assertTrue(lock['attestation'])

            preprod.write_shelf_brief(project, 'B02')
            prompt_b02 = (
                f'8 seconds, 2 shots:\n{STYLE}\n{IDENTITY}\n'
                '@Image1 is Mina. @Image2 is the blue door alley.\n'
                'Shot 1 (0-4s): wide shot, eye level, slow push in as Mina pushes the door open.\n'
                'Shot 2 (4-8s): medium shot, low angle, static as Mina steps into warm light.\n'
                'End on Mina steps inside.'
            )
            write(project / 'preprod/04_shelf/B02/prompt.txt', prompt_b02)
            self.assertEqual(preprod.validate_shelf_prompt(project, 'B02'), [])
            preprod.lock_shelf(project, 'B02')

    def test_unknown_model_and_under_4s_still_fail_closed(self) -> None:
        self.assertIsNone(generation_settings.model_bounds('Unknown'))
        self.assertEqual(generation_settings.model_bounds('MAGI-2'), (4, 30))
        self.assertEqual(generation_settings.model_bounds('Seedance 2.0'), (5, 15))
        self.assertEqual(generation_settings.model_bounds('higgsfield:veo-3'), (4, 30))
        project = self._init(slug='hf-bounds')
        with self.assertRaisesRegex(ValueError, 'DURATION_OUT_OF_RANGE'):
            generation_settings.lock_duration(project, 3, 'user:too-short')
        errs = prompt_packet_utils.validate_model_duration({'provider_model': 'Seedance 2.0', 'duration_sec': 4})
        self.assertTrue(any('duration_under_model_min' in e for e in errs))
        errs_unk = prompt_packet_utils.validate_model_duration({'provider_model': 'Unknown', 'duration_sec': 6})
        self.assertTrue(any('unknown_provider_model' in e for e in errs_unk))

    def test_next_routes_p3_and_p5_to_higgsfield_mcp_and_advances_after_record_mcp_output(self) -> None:
        project = self._init(slug='hf-next', provider='higgsfield_mcp')
        self._seed_preprod_until_images(project, model='Seedance 2.5', approve_images=False)
        nxt_p3 = self._next(project)
        self.assertEqual(nxt_p3['generation_provider'], 'higgsfield_mcp')
        self.assertEqual(nxt_p3['default_execution']['action'], 'HIGGSFIELD_MCP_IMAGE_PRODUCTION')

        # Complete P3 images and P4 shelf release.
        self._seed_preprod_until_images(project, model='Seedance 2.5', approve_images=True)
        for bid, text in (
            ('B01', (f'4 seconds, one continuous shot:\n{STYLE}\n{IDENTITY}\n'
                     '@Image1 is Mina. @Image2 is the blue door alley.\n'
                     'close-up, eye level, static as Mina reaches out and turns the brass handle.\n'
                     'End on Mina holds the brass handle.')),
            ('B02', (f'8 seconds, 2 shots:\n{STYLE}\n{IDENTITY}\n'
                     '@Image1 is Mina. @Image2 is the blue door alley.\n'
                     'Shot 1 (0-4s): wide shot, eye level, slow push in as Mina pushes the door open.\n'
                     'Shot 2 (4-8s): medium shot, low angle, static as Mina steps into warm light.\n'
                     'End on Mina steps inside.')),
        ):
            preprod.write_shelf_brief(project, bid)
            write(project / f'preprod/04_shelf/{bid}/prompt.txt', text)
            preprod.lock_shelf(project, bid)
        preprod.release_shelf(project, ['B01', 'B02'], '릴리스 완료')

        nxt_p5 = self._next(project)
        self.assertEqual(nxt_p5['default_execution']['action'], 'HIGGSFIELD_MCP_VIDEO_PRODUCTION')
        self.assertEqual(nxt_p5['default_execution']['pending_blocks'], ['B01', 'B02'])
        self.assertIn('shelf-verify', nxt_p5['default_execution']['commands'][0])

        # Runway produce loop must refuse higgsfield_mcp projects cleanly.
        with self.assertRaisesRegex(SystemExit, 'PRODUCE_RUNWAY_ONLY'):
            vcr.produce(SimpleNamespace(project=str(project), credits=True, first_check_min=None,
                                        recheck_min=None, max_sessions=5, session_timeout_min=10, owner_wait_sec=10))

        # Ingest + record-mcp-output for both blocks -> next advances to seedance_qc!
        for bid in ('B01', 'B02'):
            clip = self.root / f'{bid}.mp4'
            clip.write_bytes(f'fake-mp4-{bid}'.encode())
            asset = media_registry.ingest(project, clip, kind='video', state='candidate',
                                          work_item_id=bid, origin_lane='seedance',
                                          provider='higgsfield_mcp:seedance-2.5')
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                vcr.record_mcp_output_cmd(SimpleNamespace(
                    project=str(project), block=bid, ref=None,
                    model='Seedance 2.5', asset_id=asset['asset_id'], job_id=f'job-{bid}'))
            rec = json.loads(out.getvalue())
            self.assertTrue(rec['ok'])
            self.assertEqual(rec['all_released_done'], bid == 'B02')

        nxt_qc = self._next(project)
        self.assertEqual(nxt_qc['next_lanes'], ['seedance_qc'])
        self.assertEqual(nxt_qc['default_execution']['action'], 'DISPATCH_LANE_SESSION')
        self.assertIn('--lanes seedance_qc', nxt_qc['default_execution']['commands'][0])

    def test_higgsfield_mcp_is_local_resource_not_blocked_by_runway_hold_or_ego(self) -> None:
        project = self._init(slug='hf-dispatch')
        self.assertEqual(vcr.owner_resource('seedance', 'production', provider='higgsfield_mcp'), 'local')
        self.assertEqual(vcr.owner_resource('image_creator_01', 'production', provider='higgsfield_mcp'), 'local')
        self.assertEqual(vcr.owner_resource('seedance', 'production', provider='higgsfield_web'), 'browser')
        self.assertEqual(vcr.owner_resource('seedance', 'production', provider='runway_ego'), 'browser')
        self.assertEqual(vcr.owner_resource('music', 'lane', provider='higgsfield_mcp'), 'browser')
        self.assertEqual(vcr.owner_resource('flow', 'lane', provider='higgsfield_mcp'), 'browser')

        # Even when Runway PROVIDER_HOLD is active and EGO_CLI / Runway helper are missing,
        # higgsfield_mcp passes browser_stack_problem and is not blocked by Runway hold.
        lane_sessions.write_hold('ACCOUNT_WARNING', project, 'Runway suspended')
        with mock.patch.object(lane_sessions, 'EGO_CLI', self.root / 'missing-ego'):
            self.assertEqual(lane_sessions.browser_stack_problem('seedance:production', provider='higgsfield_mcp'), '')
            self.assertIn('EGO_BROWSER_UNAVAILABLE',
                          lane_sessions.browser_stack_problem('seedance:production', provider='higgsfield_web'))
            self.assertIn('EGO_BROWSER_UNAVAILABLE',
                          lane_sessions.browser_stack_problem('seedance:production', provider='runway_ego'))

        # higgsfield_web requires EGO_CLI, NOT the Runway helper.
        fake_ego = self.root / 'ego-browser'
        fake_ego.write_text('#!/bin/sh\n', encoding='utf-8')
        with mock.patch.object(lane_sessions, 'EGO_CLI', fake_ego), \
                mock.patch.object(lane_sessions, 'LIVE_RUNWAY_HELPER', self.root / 'missing-helper.py'):
            self.assertEqual(lane_sessions.browser_stack_problem('seedance:production', provider='higgsfield_web'), '')
            self.assertIn('EGO_MIGRATION_INCOMPLETE',
                          lane_sessions.browser_stack_problem('seedance:production', provider='runway_ego'))

    def test_higgsfield_prompt_over_6500_emits_advisory_lint_warning_only(self) -> None:
        project = self._init(slug='hf-lint')
        self._seed_preprod_until_images(project, model='Seedance 2.5')
        preprod.write_shelf_brief(project, 'B01')
        long_prompt = (
            f'4 seconds, one continuous shot:\n{STYLE}\n{IDENTITY}\n'
            '@Image1 is Mina. @Image2 is the blue door alley.\n'
            'close-up, eye level, static as Mina reaches out and turns the brass handle. '
            + ('Gentle dust drifts across the brick wall in natural overcast daylight. ' * 95)
            + '\nEnd on Mina holds the brass handle.'
        )
        self.assertGreater(len(long_prompt), 6500)
        self.assertLess(len(long_prompt), 10000)
        write(project / 'preprod/04_shelf/B01/prompt.txt', long_prompt)
        self.assertEqual(preprod.validate_shelf_prompt(project, 'B01'), [])
        warnings = preprod.lint_warnings(project, 'shelf', 'B01')
        self.assertTrue(any(w['id'] == 'higgsfield_prompt_over_6500' for w in warnings), warnings)

    def test_workflow_docs_declare_higgsfield_mcp_default_and_preserve_auxiliary_routes(self) -> None:
        agents = (ROOT / 'runtime/AGENTS.md').read_text(encoding='utf-8')
        for marker in ('Higgsfield MCP', 'higgsfield_mcp', 'media_import_url',
                       'higgsfield_web', 'runway_ego', 'PROVIDER_HOLD', 'Suno'):
            self.assertIn(marker, agents)
        img_tpl = (ROOT / 'runtime/templates/image_creator.md').read_text(encoding='utf-8')
        self.assertIn('higgsfield_mcp', img_tpl)
        self.assertIn('media_import_url', img_tpl)
        self.assertIn('runway_ego', img_tpl)
        vid_tpl = (ROOT / 'runtime/templates/seedance.md').read_text(encoding='utf-8')
        self.assertIn('HIGGSFIELD_MCP_VIDEO_PRODUCTION', vid_tpl)
        self.assertIn('MCP_VIDEO_PRODUCTION', vid_tpl)
        self.assertIn('record-mcp-output', vid_tpl)
        self.assertIn('runway_ego', vid_tpl)
        vd = (ROOT / 'codex-skills/videodirector/SKILL.md').read_text(encoding='utf-8')
        self.assertIn('Higgsfield MCP', vd)
        self.assertIn('Runway MCP', vd)
        self.assertIn('higgsfield_web', vd)


if __name__ == '__main__':
    unittest.main()
