"""produce loop, browser/local lane slots, provider hold, dead-session transition (2026-11-11)."""
import contextlib
import datetime as dt
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import lane_sessions  # noqa: E402
import video_codex_runtime as vcr  # noqa: E402


class FakeClock:
    def __init__(self):
        self.t = dt.datetime(2026, 11, 11, 10, 0, 0)
        self.slept = 0.0

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.slept += seconds
        self.t += dt.timedelta(seconds=seconds)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / 'p1'
        (self.project / 'lanes' / 'seedance').mkdir(parents=True)
        (self.project / 'queues').mkdir()
        self.state = {'provider_jobs': []}
        self.save_state()
        self.hold = self.root / 'PROVIDER_HOLD.json'
        patches = [mock.patch.object(lane_sessions, 'HOLD_PATH', self.hold),
                   mock.patch.object(vcr, 'DISPATCH_LOCK', self.root / '.dispatch.lock')]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def save_state(self):
        (self.project / 'state.json').write_text(json.dumps(self.state), encoding='utf-8')


class LaneResourceTests(Base):
    def test_owner_resource_classes(self):
        # Image/video production runs via dual MCP (local); only pure non-MCP tools (music, flow) use Ego Lite browser.
        self.assertEqual(vcr.owner_resource('seedance', 'production'), 'local')
        self.assertEqual(vcr.owner_resource('image_creator_01', 'production'), 'local')
        self.assertEqual(vcr.owner_resource('seedance', 'prompting'), 'local')
        self.assertEqual(vcr.owner_resource('music', 'lane'), 'browser')
        self.assertEqual(vcr.owner_resource('flow', 'lane'), 'browser')
        self.assertEqual(vcr.owner_resource('image_qc', 'lane'), 'local')
        self.assertEqual(vcr.owner_resource('seedance_qc', None), 'local')

    def _dispatch(self, lane, phase, owners):
        codex = self.root / 'codex'
        codex.write_text('')
        other = self.root / 'p2'
        with mock.patch.object(vcr, 'CODEX', codex), \
                mock.patch.object(vcr, 'lane_phase', return_value=phase), \
                mock.patch.object(vcr.lane_sessions, 'load_policy', return_value={'recorded_at': 'x'}), \
                mock.patch.object(vcr, 'project_dirs', return_value=[other]), \
                mock.patch.object(vcr, 'active_lane_owners', side_effect=lambda p: owners if p == other else []), \
                mock.patch.object(vcr.lane_gates, 'gate_check', return_value=(False, 'TEST_STOP')), \
                mock.patch.object(vcr.lane_gates, 'non_bypassable_reason', return_value='TEST_STOP'):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                vcr.dispatch(SimpleNamespace(project=str(self.project), lanes=[lane], phase='auto'))
            return json.loads(out.getvalue())

    def test_fourth_browser_lane_is_refused_but_local_lane_runs(self):
        # owner 2026-11-24 / 2026-12-05: up to three non-MCP Ego Lite browser lanes (music/flow) + 1 local/MCP lane
        two = [{'lane': 'music', 'pid': 1, 'phase': 'lane'},
               {'lane': 'flow', 'pid': 2, 'phase': 'lane'}]
        out = self._dispatch('music', None, two)
        self.assertEqual(out['skipped'][0]['reason'], 'TEST_STOP')  # third browser lane passes the cap
        three = two + [{'lane': 'flow', 'pid': 3, 'phase': 'lane'}]
        with self.assertRaises(SystemExit) as cm:
            self._dispatch('music', None, three)
        self.assertIn('SEQUENTIAL_OWNER_EXISTS', str(cm.exception))
        self.assertIn('3 browser lane owner(s)', str(cm.exception))
        # local and MCP lanes pass the browser cap check (stopping at the stubbed gate)
        out = self._dispatch('image_qc', None, three)
        self.assertEqual(out['skipped'][0]['reason'], 'TEST_STOP')
        out_mcp = self._dispatch('seedance', 'production', three)
        self.assertEqual(out_mcp['skipped'][0]['reason'], 'TEST_STOP')

    def test_caps_are_three_browser_one_local(self):
        self.assertEqual((lane_sessions.BROWSER_LANE_CAP, lane_sessions.LOCAL_LANE_CAP), (3, 1))

    def test_second_local_lane_is_refused(self):
        qc = [{'lane': 'seedance_qc', 'pid': 1, 'phase': 'lane'}]
        with self.assertRaises(SystemExit) as cm:
            self._dispatch('image_qc', None, qc)
        self.assertIn('local lane owner', str(cm.exception))

    def test_hold_refuses_browser_lanes_only(self):
        lane_sessions.write_hold('ACCOUNT_WARNING', self.project, 'Are you using an autoclicker?')
        with self.assertRaises(SystemExit) as cm:
            self._dispatch('music', None, [])
        self.assertIn('PROVIDER_HOLD', str(cm.exception))
        # Local and dual-MCP lanes are never blocked by browser PROVIDER_HOLD.
        self.assertEqual(self._dispatch('image_qc', None, [])['skipped'][0]['reason'], 'TEST_STOP')
        self.assertEqual(self._dispatch('seedance', 'production', [])['skipped'][0]['reason'], 'TEST_STOP')

    def test_unreadable_hold_still_holds_and_lane_cannot_clear(self):
        self.hold.write_text('{', encoding='utf-8')
        self.assertEqual(lane_sessions.hold_active()['reason'], 'UNREADABLE_HOLD_FILE')
        with mock.patch.dict('os.environ', {'VIDEO_TEAM_LANE': 'seedance'}):
            with self.assertRaises(SystemExit) as cm:
                lane_sessions.clear_hold('ok')
        self.assertIn('HOLD_CLEAR_FROM_LANE_REFUSED', str(cm.exception))

    def test_unknown_owner_phase_counts_as_browser(self):
        self.assertEqual(vcr.owner_resource('seedance', 'lane'), 'browser')
        self.assertEqual(vcr.owner_resource('seedance', 'unknown_phase'), 'browser')

    def test_hold_clear_needs_user_quote_and_archives(self):
        lane_sessions.write_hold('ACCOUNT_WARNING', self.project, 'warning text')
        with self.assertRaises(SystemExit):
            lane_sessions.clear_hold('')
        out = lane_sessions.clear_hold('경고 닫았어 다시 ㄱ')
        self.assertTrue(out['cleared'])
        self.assertFalse(self.hold.exists())
        self.assertIn('경고 닫았어', (self.root / 'PROVIDER_HOLD.cleared.jsonl').read_text(encoding='utf-8'))


class WaitAndLedgerTests(Base):
    def test_dead_session_without_result_is_marked_stopped(self):
        lane = self.project / 'lanes' / 'seedance'
        (lane / 'pid').write_text('424242\n')
        (lane / 'status.json').write_text(json.dumps(
            {'status': 'RUNNING', 'provider_jobs': [{'block_id': 'B01'}]}), encoding='utf-8')
        out = lane_sessions.wait(self.project, 'seedance', lambda pid: False, timeout_min=0)
        self.assertEqual(out['result']['status'], 'NO_RESULT')
        status = json.loads((lane / 'status.json').read_text(encoding='utf-8'))
        self.assertEqual(status['status'], 'FAILED')
        self.assertEqual(status['result_status'], 'NO_RESULT')
        self.assertEqual(status['reason_code'], 'DEAD_NO_RESULT')
        self.assertEqual(status['provider_jobs'], [{'block_id': 'B01'}])

    def test_corrupt_ledger_stops_instead_of_regenerating(self):
        (self.project / 'state.json').write_text('{"provider_jobs": [', encoding='utf-8')
        with self.assertRaises(SystemExit) as cm:
            lane_sessions.produced_blocks(self.project)
        self.assertIn('LEDGER_CORRUPT', str(cm.exception))

    def test_write_json_is_atomic_replace(self):
        target = self.project / 'x.json'
        vcr.write_json(target, {'a': 1})
        self.assertEqual(json.loads(target.read_text()), {'a': 1})
        self.assertEqual([p.name for p in target.parent.glob('.x.json.*')], [])

    def test_slots_follow_model(self):
        self.assertEqual(lane_sessions.provider_slots(self.project, 'Seedance 2.5'), 1)
        self.assertEqual(lane_sessions.provider_slots(self.project, 'Seedance 2.0'), 2)
        self.assertEqual(lane_sessions.provider_slots(self.project, 'Seedance 2.5', credits=True), 2)


class ProduceLoopTests(Base):
    """Runway Unlimited browser `produce` loop is retired (owner 2026-12-05); dual MCP replaces it."""

    def test_produce_command_refuses_cleanly_as_retired(self):
        args = SimpleNamespace(project=str(self.project), credits=True, first_check_min=None, recheck_min=None,
                               max_sessions=5, session_timeout_min=10, owner_wait_sec=10)
        with self.assertRaisesRegex(SystemExit, 'PRODUCE_UNLIMITED_RETIRED'):
            vcr.produce(args)


if __name__ == '__main__':
    unittest.main()
