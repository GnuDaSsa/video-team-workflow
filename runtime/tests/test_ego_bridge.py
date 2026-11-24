"""ego_bridge guards and run_block generate-once exactly-once gate (no browser)."""
import datetime as dt, hashlib, json, os, sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
PROP = str(ROOT / 'codex-skills/seedance-prompt-en/scripts')
sys.path.insert(0, str(ROOT / 'runtime/scripts'))
sys.path.insert(0, PROP)
os.environ.setdefault("VIDEO_TEAM_PROVIDER_HOLD", str(Path(tempfile.mkdtemp())/'nohold.json'))
import run_block, ego_bridge

def now(m=0): return (dt.datetime.now().astimezone()+dt.timedelta(minutes=m)).isoformat(timespec='seconds')

class Gate(unittest.TestCase):
    def setUp(self):
        self.p = Path(tempfile.mkdtemp()); (self.p/'lanes/seedance/run_block').mkdir(parents=True)
        (self.p/'state.json').write_text('{"provider_jobs": []}')
    def runs(self, outcome, at):
        (self.p/'lanes/seedance/run_block/runs.jsonl').write_text(json.dumps({'block':'B01','outcome':outcome,'started_at':at})+'\n')
    def test_ready_fresh_open(self):
        self.runs('READY', now()); self.assertEqual(run_block.generate_gate(self.p,'B01'), [])
    def test_ready_stale(self):
        self.runs('READY', now(-45)); self.assertIn('RUN_BLOCK_READY_STALE', run_block.generate_gate(self.p,'B01'))
    def test_active_job(self):
        self.runs('READY', now()); (self.p/'state.json').write_text(json.dumps({'provider_jobs':[{'block_id':'B01','downloaded':False,'clicked_at':now(-1)}]}))
        self.assertIn('GENERATE_JOB_ALREADY_ACTIVE', run_block.generate_gate(self.p,'B01'))
    def test_unresolved_click_then_no_card(self):
        self.runs('READY', now()); run_block._append_intent(self.p, {'ts': now(-2), 'block':'B01','state':'CLICKED'})
        self.assertIn('GENERATE_PRIOR_CLICK_UNRESOLVED', run_block.generate_gate(self.p,'B01'))
        self.assertIn('GENERATE_PRIOR_CLICK_UNRESOLVED', run_block.generate_gate(self.p,'B01', after_no_card=True))
        (self.p/'lanes/seedance/recovery_events.jsonl').write_text(json.dumps({'ts':now(-1),'block_id':'B01','incident':'RUNWAY_UI_STALE'})+'\n')
        self.assertEqual(run_block.generate_gate(self.p,'B01', after_no_card=True), [])
    def test_resolved_by_downloaded_job(self):
        self.runs('READY', now()); run_block._append_intent(self.p, {'ts': now(-30), 'block':'B01','state':'CLICKED'})
        (self.p/'state.json').write_text(json.dumps({'provider_jobs':[{'block_id':'B01','downloaded':True,'clicked_at':now(-29)}]}))
        self.assertEqual(run_block.generate_gate(self.p,'B01'), [])

class Upload(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()); os.environ['RUNWAY_UPLOAD_ALIAS_ROOT'] = str(self.root)
        self.proj = Path(tempfile.mkdtemp())/'20261123_x'; (self.proj/'lanes/seedance').mkdir(parents=True)
        data = b'\x89PNG fake bytes'; sha = hashlib.sha256(data).hexdigest()
        self.f = self.root/self.proj.name/'B01'/f'RW_{sha[:12].upper()}.png'; self.f.parent.mkdir(parents=True); self.f.write_bytes(data); self.sha=sha
        self.b = {'project': str(self.proj), 'lane': 'seedance'}
    def test_ok_then_attempt_blocks(self):
        r = ego_bridge.upload_guard(self.f, self.b); self.assertEqual(r['sha256'], self.sha)
        ego_bridge._append_jsonl(ego_bridge._attempts_path(self.b), {'sha256': self.sha, 'state': 'SENT'})
        with self.assertRaisesRegex(ValueError, 'UPLOAD_ATTEMPT_UNRESOLVED'): ego_bridge.upload_guard(self.f, self.b)
        self.assertTrue(ego_bridge.upload_guard(self.f, self.b, confirm_not_uploaded=True))
    def test_ledger_blocks(self):
        import runway_ui_helper as h
        h.record_runway_attach(self.sha, self.f.name, 'uploaded', project=str(self.proj), block_id='B01', asset_id='A1')
        with self.assertRaisesRegex(ValueError, 'UPLOAD_BLOCKED_ALREADY_IN_RUNWAY_UPLOADS'): ego_bridge.upload_guard(self.f, self.b)
    def test_outside_bundle_and_name(self):
        other = Path(tempfile.mkdtemp())/self.f.name; other.write_bytes(self.f.read_bytes())
        with self.assertRaisesRegex(ValueError, 'UPLOAD_OUTSIDE_BUNDLE'): ego_bridge.upload_guard(other, self.b)
        lower = self.f.with_name(self.f.name.replace(self.f.stem[3:], self.f.stem[3:].lower()))
        self.f.rename(lower)
        self.assertTrue(ego_bridge.upload_guard(lower, self.b))  # lowercase hex of the same bytes is accepted
        lower.rename(self.f)
        bad = self.f.with_name('RW_000000000000.png'); bad.write_bytes(b'x')
        with self.assertRaisesRegex(ValueError, 'UPLOAD_NAME_HASH_MISMATCH'): ego_bridge.upload_guard(bad, self.b)

class Identity(unittest.TestCase):
    def test_sites(self):
        self.assertEqual(ego_bridge.page_identity('https://app.runwayml.com/video-tools/teams/x/ai-tools/generate?sessionId=s')['session'], 's')
        self.assertIsNone(ego_bridge.page_identity('https://suno.com/create')['session'])
        for bad in ('https://evil.com/x', 'https://app.runwayml.com/video-tools/teams/x/ai-tools/generate', 'http://suno.com/create'):
            with self.assertRaises(ValueError): ego_bridge.page_identity(bad)
    def test_click_forbidden(self):
        for sel in ('text=Generate', 'loc=role:button[name="Create"]', 'button.upgrade'):
            with self.assertRaisesRegex(ValueError, 'FORBIDDEN'): ego_bridge.click(sel, Path('/nonexistent'))
if __name__ == "__main__":
    unittest.main()
