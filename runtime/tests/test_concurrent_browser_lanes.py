"""Three browser lanes at once (owner 2026-11-24): shared-state guards hold per lane."""
from __future__ import annotations
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime/scripts'))
sys.path.insert(0, str(ROOT / 'codex-skills/seedance-prompt-en/scripts'))
os.environ.setdefault('VIDEO_TEAM_RUNTIME_SCRIPTS', str(ROOT / 'runtime/scripts'))
import ego_bridge  # noqa: E402
import lane_sessions  # noqa: E402

RUNWAY = 'https://app.runwayml.com/video-tools/teams/t/ai-tools/generate?sessionId='


def _iso(minutes=0):
    return (dt.datetime.now().astimezone() + dt.timedelta(minutes=minutes)).isoformat(timespec='seconds')


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.env = mock.patch.dict(os.environ, {'VIDEO_TEAM_PROVIDER_HOLD': str(self.tmp / 'hold.json'),
                                                'RUNWAY_UPLOAD_ALIAS_ROOT': str(self.tmp / 'rwup')})
        self.env.start()
        self.lease = mock.patch.object(ego_bridge, 'LEASE_DIR', self.tmp / 'leases')
        self.lease.start()

    def tearDown(self):
        self.lease.stop()
        self.env.stop()

    def project(self, name):
        p = self.tmp / name
        (p / 'lanes').mkdir(parents=True)
        (p / 'manifest.json').write_text('{}')
        return p

    def bind_file(self, project, lane, url):
        path = project / 'lanes' / lane / 'browser_binding.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'version': ego_bridge.VERSION, 'project': str(project), 'lane': lane,
                                    'space_id': 1, 'space_name': ego_bridge.space_name(project, lane),
                                    'page_label': 'p1', 'session_url': url}))
        return path


class SpaceNameTests(Base):
    def test_names_unique_per_project_and_lane(self):
        a, b = self.tmp / '20261124_101010_x', self.tmp / '20261124_101011_x'
        names = {ego_bridge.space_name(p, l) for p in (a, b) for l in ego_bridge.LANES}
        self.assertEqual(len(names), 2 * len(ego_bridge.LANES))

    def test_long_names_keep_a_hash(self):
        a = self.tmp / ('20261124_101010_' + 'a' * 90)
        b = self.tmp / ('20261124_101010_' + 'a' * 89 + 'b')
        self.assertNotEqual(ego_bridge.space_name(a, 'seedance'), ego_bridge.space_name(b, 'seedance'))


class LeaseTests(Base):
    def test_one_runway_session_per_lane_space(self):
        p1, p2 = self.project('p1'), self.project('p2')
        url = RUNWAY + 's1'
        ego_bridge.acquire_session_lease(p1, 'seedance', url, 'vt-p1-seedance')
        self.bind_file(p1, 'seedance', url)
        with self.assertRaisesRegex(ValueError, 'EGO_SESSION_LEASED'):
            ego_bridge.acquire_session_lease(p2, 'seedance', url, 'vt-p2-seedance')
        with self.assertRaisesRegex(ValueError, 'EGO_SESSION_LEASED'):
            ego_bridge.acquire_session_lease(p1, 'image_creator_01', url, 'vt-p1-image_creator_01')
        # other sessions and re-binding by the same holder are fine
        ego_bridge.acquire_session_lease(p2, 'seedance', RUNWAY + 's2', 'vt-p2-seedance')
        ego_bridge.acquire_session_lease(p1, 'seedance', url, 'vt-p1-seedance')

    def test_stale_or_released_lease_is_reclaimed(self):
        p1, p2 = self.project('p1'), self.project('p2')
        url = RUNWAY + 's1'
        ego_bridge.acquire_session_lease(p1, 'seedance', url, 'vt-p1-seedance')  # no binding written: stale
        ego_bridge.acquire_session_lease(p2, 'seedance', url, 'vt-p2-seedance')
        ego_bridge.release_session_lease({'project': str(p2), 'lane': 'seedance', 'session_url': url})
        self.assertFalse(any((self.tmp / 'leases').glob('*.json')))

    def test_non_runway_sites_take_no_lease(self):
        self.assertIsNone(ego_bridge.acquire_session_lease(self.project('p1'), 'music', 'https://suno.com/create', 'x'))


class HoldTests(Base):
    def test_hold_stops_every_lane_page_call(self):
        p = self.project('p1')
        b = self.bind_file(p, 'seedance', RUNWAY + 's1')
        (self.tmp / 'hold.json').write_text(json.dumps({'reason': 'ACCOUNT_WARNING'}))
        with mock.patch.object(ego_bridge, 'run_node') as node:
            rc, _out, err = ego_bridge.browser_js('true', b)
            self.assertEqual(rc, 3)
            self.assertTrue(err.startswith('PROVIDER_HOLD'))
            for call in (lambda: ego_bridge.act('return 1', b), lambda: ego_bridge.wait_js('return 1', 100, b)):
                with self.assertRaisesRegex(ValueError, 'PROVIDER_HOLD'):
                    call()
            node.assert_not_called()

    def test_unreadable_hold_still_holds(self):
        (self.tmp / 'hold.json').write_text('{')
        self.assertIn('UNREADABLE_HOLD_FILE', ego_bridge.hold_refusal())

    def test_run_block_page_turns_hold_into_provider_hold_stop(self):
        import run_block
        p = self.project('p1')
        b = self.bind_file(p, 'seedance', RUNWAY + 's1')
        page = run_block.Page(b)
        (self.tmp / 'hold.json').write_text(json.dumps({'reason': 'ACCOUNT_WARNING'}))
        for call in (lambda: page.js('1'), lambda: page.act('return 1'), lambda: page.wait('return 1', 10)):
            with self.assertRaises(run_block.Stop) as cm:
                call()
            self.assertEqual(cm.exception.code, 'PROVIDER_HOLD')


class UploadRaceTests(Base):
    def test_parallel_lanes_cannot_send_the_same_bytes(self):
        p1, p2 = self.project('20261124_a'), self.project('20261124_b')
        data = b'same bytes'
        sha = hashlib.sha256(data).hexdigest()
        files = []
        for p in (p1, p2):
            f = self.tmp / 'rwup' / p.name / 'B01' / f'RW_{sha[:12].upper()}.png'
            f.parent.mkdir(parents=True)
            f.write_bytes(data)
            files.append((p, f, self.bind_file(p, 'seedance', RUNWAY + p.name)))
        sent, refused = [], []

        def go(project, file, binding):
            with mock.patch.object(ego_bridge, '_stop_on_hold_or_warning', return_value=None), \
                    mock.patch.object(ego_bridge, 'act', return_value={'ok': True}):
                try:
                    ego_bridge.upload(file, binding)
                    sent.append(project.name)
                except ValueError as exc:
                    refused.append(str(exc))
        threads = [threading.Thread(target=go, args=row) for row in files]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(sent), 1)
        self.assertEqual(len(refused), 1)
        self.assertIn('UPLOAD_ATTEMPT_UNRESOLVED', refused[0])


class LedgerLockTests(Base):
    def test_parallel_attach_records_are_not_lost(self):
        import runway_ui_helper as h
        root = self.tmp / 'rwup'
        shas = [hashlib.sha256(str(i).encode()).hexdigest() for i in range(12)]
        threads = [threading.Thread(target=h.record_runway_attach, args=(sha, f'RW_{sha[:12].upper()}.png', 'uploaded'),
                                    kwargs={'root': root}) for sha in shas]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(set(h.load_runway_library(root)['entries']), set(shas))


class AccountSlotTests(Base):
    def test_other_projects_recent_jobs_hold_shared_slots(self):
        me, other, old = self.project('me'), self.project('other'), self.project('old')
        (other / 'state.json').write_text(json.dumps({'provider_jobs': [
            {'block_id': 'B01', 'downloaded': False, 'clicked_at': _iso(-20)},
            {'block_id': 'B02', 'downloaded': True, 'clicked_at': _iso(-10)}]}))
        (old / 'state.json').write_text(json.dumps({'provider_jobs': [
            {'block_id': 'B09', 'downloaded': False, 'clicked_at': _iso(-60 * 24)}]}))
        busy = lane_sessions.account_busy_elsewhere(me, [me, other, old])
        self.assertEqual(busy, ['other:B01'])
        with mock.patch.object(lane_sessions, 'produced_blocks', return_value=set()), \
                mock.patch.object(lane_sessions, 'undownloaded_jobs', return_value=[]):
            self.assertEqual(lane_sessions.production_batch(me, ['B01', 'B02'], slots=1, busy_elsewhere=1),
                             ([], ['B01', 'B02']))
            self.assertEqual(lane_sessions.production_batch(me, ['B01', 'B02'], slots=2, busy_elsewhere=1),
                             (['B01'], ['B02']))


if __name__ == '__main__':
    unittest.main()
