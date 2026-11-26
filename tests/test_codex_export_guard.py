"""Exercise publication export with synthetic local files and a memory-only receiver."""
import hashlib
import json
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

if __package__:
    from .support_unified_hub import offline_hub
else:
    from support_unified_hub import offline_hub


class SyncPlanTests(unittest.TestCase):
    def setUp(self):
        _, cfg, _, _, _ = self.enterContext(offline_hub())
        from backend import comic_sync_bridge
        self.sync = comic_sync_bridge
        self.series = cfg.COMICS_DIR / 'example'
        self.live = self.series / 'vol_01'
        self.live.mkdir(parents=True)
        (self.series / 'master_outline.json').write_text(json.dumps({'volumes': [{'volume': 1, 'planned_pages': 2}]}))
        (self.live / self.sync.POLICY).write_text('{}')
        self.manifest = {'version': 1, 'metadata': {}, 'files': {}}
        # Synthetic bytes suffice here: this stage checks a publisher's seal,
        # not the separate image validator (tested in test_codex_candidate_integrity).
        for name in ('story.md', 'script.json', 'page_01.png', 'page_02.png'):
            raw = name.encode('ascii')
            (self.live / name).write_bytes(raw)
            group = 'files' if name.endswith('.png') else 'metadata'
            self.manifest[group][name] = hashlib.sha256(raw).hexdigest()
        self.sent = []
        self.enterContext(patch.object(self.sync, 'get_bridge_token', return_value='offline'))
        self.upload = self.enterContext(patch.object(self.sync, 'upload_rel_file', side_effect=self.receive))
        self.enterContext(redirect_stdout(StringIO()))

    def receive(self, rel, raw, token):
        self.sent.append(rel)
        return {'ok': True}

    def seal(self):
        (self.live / self.sync.MANIFEST).write_text(json.dumps(self.manifest))

    def test_unsealed_and_orphan_volumes_export_no_candidates(self):
        stray = self.series / 'vol_03'
        stray.mkdir()
        (stray / 'story.md').write_text('not an outlined volume')
        self.sync.sync_series_to_cloud('example')
        self.assertEqual(self.sent, ['example/master_outline.json', f'example/vol_01/{self.sync.POLICY}'])

    def test_reduced_manifest_cannot_certify_its_own_page_count(self):
        del self.manifest['files']['page_02.png']
        self.seal()
        with self.assertRaises(ValueError):
            self.sync.sync_series_to_cloud('example')
        self.upload.assert_not_called()

    def test_missing_policy_does_not_downgrade_a_sealed_volume(self):
        self.seal()
        (self.live / self.sync.POLICY).unlink()
        with self.assertRaises(ValueError):
            self.sync.sync_series_to_cloud('example')
        self.upload.assert_not_called()

    def test_sync_rechecks_the_actual_bytes_before_uploading(self):
        self.seal()
        def change_after_plan(rel, raw, token):
            self.receive(rel, raw, token)
            if rel.endswith('master_outline.json'):
                (self.live / 'page_02.png').write_bytes(b'changed')
            return {'ok': True}
        self.upload.side_effect = change_after_plan
        with self.assertRaises(ValueError):
            self.sync.sync_series_to_cloud('example')
        self.assertNotIn('example/vol_01/page_02.png', self.sent)
        self.assertNotIn('example/vol_01/' + self.sync.MANIFEST, self.sent)

    def test_success_sends_manifest_last(self):
        self.seal()
        self.sync.sync_series_to_cloud('example')
        self.assertEqual(self.sent[-1], 'example/vol_01/' + self.sync.MANIFEST)
        self.assertIn('example/vol_01/page_01.png', self.sent)


if __name__ == '__main__':
    unittest.main()
