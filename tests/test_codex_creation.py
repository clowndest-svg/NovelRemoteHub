"""Offline regression coverage: only synthetic files, no desktop or network."""
import json
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

if __package__:
    from .support_unified_hub import offline_hub, request_json
else:
    from support_unified_hub import offline_hub, request_json


class CodexDraftTests(unittest.TestCase):
    def setUp(self):
        self.root, self.cfg, self.db, self.app, runner = self.enterContext(offline_hub())
        self.headers = {}
        self.req = lambda path, body=None: runner.run(request_json(self.app.app, path, body, self.headers))
        _, login = self.req('/api/auth/login', {'username': 'admin', 'password': 'admin888'})
        self.headers['X-Novel-Token'] = login['token']
        self.assertEqual(self.req('/api/novel/books/create', {'title': '模拟原著'})[0], 200)
        self.series = 'comic_test'
        self.assertEqual(self.req('/api/series/create', {'series_id': self.series, 'title': '模拟作品', 'source_book_id': '模拟原著'})[0], 200)
        # A deliberately small, fixture-only plan keeps full image decoding cheap.
        self.live = self.cfg.COMICS_DIR / self.series / 'vol_01'
        outline_path = self.live.parent / 'master_outline.json'
        outline = json.loads(outline_path.read_text(encoding='utf-8'))
        outline['volumes'][0]['planned_pages'] = 2
        self.write_json(outline_path, outline)
        self.db.sync_workspace_comics()
        from backend import comic_agent
        self.enterContext(patch.object(comic_agent, 'get_model_catalog', return_value={'id':'codex_desktop','models':[],'available':True}))
        self.launch = self.enterContext(patch.object(comic_agent, 'open_draft'))
        self.payload = {'series_id': self.series, 'volume_number': 1}
        self.url = lambda verb: f'/api/creation/{verb}/{self.series}/1'

    @staticmethod
    def write_json(path, data):
        path.write_text(json.dumps(data), encoding='utf-8')

    def start(self):
        status, task = self.req('/api/creation/start', self.payload)
        self.assertEqual(status, 200, task)
        return task

    def complete_files(self, task):
        from backend.comic_publication import CODEX_RECEIPT, file_digest
        draft = Path(task['draft_dir'])
        rows, records = [], []
        for n in range(1, 3):
            name = f'page_{n:02d}.png'
            Image.new('RGB', (708, 944), (100, n, 120)).save(draft / name)
            rows.append({'page': n, 'image': name, 'panels':['镜头一', '镜头二'], 'title': '模拟分镜',
                         'narration':'', 'dialogue':'', 'motion_config':{'camera':'still'}, 'bubbles':[]})
            records.append({'page': n, 'filename': name, 'sha256': file_digest(draft / name)})
        Image.new('RGB', (708, 944), (222, 10, 120)).save(draft / 'cover.png')
        self.write_json(draft / 'script.json', {'total_pages':2, 'pages': rows})
        (draft / 'story.md').write_text('模拟剧本', encoding='utf-8')
        self.write_json(draft / CODEX_RECEIPT, {'source':'codex_desktop', 'task_id':task['task_id'], 'pages':records,
                                                'cover':{'sha256':file_digest(draft / 'cover.png')}})
        return draft

    def test_start_preserves_legacy_readable_pages(self):
        from backend.comic_publication import POLICY
        self.live.mkdir(parents=True, exist_ok=True)
        policy = self.live / POLICY
        policy.unlink(missing_ok=True)
        image = self.live / 'page_01.png'
        Image.new('RGB', (708, 944), 'blue').save(image)
        original = image.read_bytes()
        self.db.sync_workspace_comics()
        self.assertNotEqual(self.req('/api/creation/start', self.payload)[0], 200)
        self.assertFalse(policy.exists())
        self.assertEqual(image.read_bytes(), original)
        self.assertEqual(self.db.get_volume_pages(self.series, 1)['volume']['completed_pages'], 1)
        self.launch.assert_not_called()

    def test_complete_review_binds_the_whole_snapshot(self):
        task = self.start()
        draft = self.complete_files(task)
        self.db.sync_workspace_comics()
        self.assertEqual(self.db.get_volume_pages(self.series, 1)['pages'], [])
        status, bundle = self.req(self.url('draft'))
        self.assertEqual(status, 200)
        self.assertEqual((bundle['files'], bundle['cover'], len(bundle['pages'])), (['page_01.png','page_02.png'], 'cover.png', 2))
        token = bundle['review_token']
        self.assertTrue(token)
        self.assertEqual(self.req(self.url('publish'), {})[0], 422)
        (draft / 'story.md').write_text('审核后新剧本', encoding='utf-8')
        self.assertEqual(self.req(self.url('publish'), {'review_token':token})[0], 409)
        self.assertFalse((self.live / 'publication.json').exists())
        updated = self.req(self.url('draft'))[1]
        self.assertEqual(updated['story'], '审核后新剧本')
        self.assertNotEqual(updated['review_token'], token)
        self.assertEqual(self.req(self.url('publish'), {'review_token':updated['review_token']})[0], 200)
        self.assertEqual(self.db.get_volume_pages(self.series, 1)['volume']['completed_pages'], 2)
        self.assertEqual(self.req(self.url('publish'), {'review_token':updated['review_token']})[0], 409)

    def test_cancel_retry_never_adopts_old_files_or_review(self):
        from backend.comic_publication import CODEX_RECEIPT
        first = self.start()
        old = self.complete_files(first)
        old_bundle = self.req(self.url('draft'))[1]
        old_id = {'task_id':first['task_id']}
        self.assertEqual(self.req(self.url('cancel'), old_id)[0], 200)
        second = self.start()
        fresh = Path(second['draft_dir'])
        self.assertNotEqual(fresh, old)
        self.assertTrue(old.is_dir())
        self.assertFalse((fresh / 'page_01.png').exists())
        self.assertEqual(self.req(self.url('reopen'), old_id)[0], 409)
        self.assertEqual(self.req(self.url('cancel'), old_id)[0], 409)
        for name in [CODEX_RECEIPT,'story.md','script.json','cover.png', *old_bundle['files']]:
            shutil.copyfile(old / name, fresh / name)
        self.assertIsNone(self.req(self.url('draft'))[1]['review_token'])
        self.complete_files(second)
        self.assertNotEqual(self.req(self.url('draft'))[1]['review_token'], old_bundle['review_token'])
        self.assertEqual(self.req(self.url('publish'), {'review_token':old_bundle['review_token']})[0], 409)
        self.assertFalse((self.live / 'publication.json').exists())

    def test_failed_launch_is_resumable_without_new_draft(self):
        self.launch.side_effect = RuntimeError('模拟没有可交互桌面')
        self.assertEqual(self.req('/api/creation/start', self.payload)[0], 503)
        task = self.req(f'/api/creation/state?series_id={self.series}')[1]['dispatch']
        self.assertEqual(task['status'], 'paused')
        self.assertTrue(Path(task['draft_dir']).is_dir())
        self.launch.side_effect = None
        status, reopened = self.req(self.url('reopen'), {'task_id': task['task_id']})
        self.assertEqual(status, 200)
        self.assertEqual(reopened['draft_dir'], task['draft_dir'])
        self.assertTrue(reopened['requires_user_submit'])

    def test_deleted_series_does_not_leave_the_studio_busy(self):
        from contextlib import closing
        task = self.start()
        with closing(self.db.get_conn()) as conn, conn:
            conn.execute('DELETE FROM series WHERE series_id=?', (self.series,))
        self.assertFalse(self.req('/api/creation/state?series_id=other_series')[1]['agent_busy'])
        self.assertEqual(self.req(self.url('reopen'), {'task_id':task['task_id']})[0], 409)
        self.assertTrue(Path(task['draft_dir']).is_dir())

    def test_no_review_for_partial_repeated_or_invalid_artwork(self):
        from backend.comic_publication import CODEX_RECEIPT, file_digest
        task = self.start()
        draft = self.complete_files(task)
        receipt = json.loads((draft / CODEX_RECEIPT).read_text())
        missing = draft / 'page_02.png'
        missing.unlink()
        self.assertIsNone(self.req(self.url('draft'))[1]['review_token'])
        shutil.copyfile(draft / 'page_01.png', missing)
        receipt['pages'][1]['sha256'] = file_digest(missing)
        self.write_json(draft / CODEX_RECEIPT, receipt)
        self.assertIsNone(self.req(self.url('draft'))[1]['review_token'])
        missing.write_bytes(b'not an image')
        receipt['pages'][1]['sha256'] = file_digest(missing)
        self.write_json(draft / CODEX_RECEIPT, receipt)
        self.assertIsNone(self.req(self.url('draft'))[1]['review_token'])
        self.complete_files(task)
        script = json.loads((draft / 'script.json').read_text())
        script['pages'][0].pop('panels')
        self.write_json(draft / 'script.json', script)
        self.assertIsNone(self.req(self.url('draft'))[1]['review_token'])
        self.assertFalse((self.live / 'publication.json').exists())
