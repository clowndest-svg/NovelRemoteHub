"""Offline Codex publication regressions; only ephemeral synthetic art is used."""
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from backend import comic_publication as pub


class CandidateTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.task = 'ab' * 16
        self.draft = Path(tmp).resolve() / self.task
        self.draft.mkdir()
        self.live = self.draft.parent / 'series' / 'vol_02'
        self.pages, entries = [], []
        for n in (1, 2):
            name = f'page_{n:02}.png'
            Image.new('RGB', (720, 960), (n, 90, 18)).save(self.draft / name)
            self.pages.append({'page': n, 'image': name, 'title': f'镜头 {n}', 'narration': '', 'dialogue': '',
                               'bubbles': [], 'motion_config': {'camera': 'still'}, 'panels': ['近景', '远景']})
            entries.append({'page': n, 'filename': name, 'sha256': pub.file_digest(self.draft / name)})
        cover = self.draft / 'cover.png'
        Image.new('RGB', (720, 960), (70, 20, 200)).save(cover)
        self.receipt = {'source': 'codex_desktop', 'task_id': self.task, 'pages': entries,
                        'cover': {'sha256': pub.file_digest(cover)}}
        self.save(pub.CODEX_RECEIPT, self.receipt)
        self.save('script.json', {'total_pages': 2, 'pages': self.pages})
        (self.draft / 'story.md').write_text('合成测试剧本', encoding='utf-8')

    def save(self, name, value):
        (self.draft / name).write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')

    def inspect(self):
        return pub.inspect_draft(self.draft, 2, task_id=self.task, require_cover=True)

    def publish(self, token):
        pub.publish_draft(self.draft, self.live, 2, task_id=self.task, require_cover=True, expected_token=token)

    def test_publish_requires_review_of_exact_content(self):
        token = self.inspect().token(self.task)
        with self.assertRaises(ValueError):
            self.publish(None)
        self.assertFalse(self.live.exists())
        (self.draft / 'story.md').write_text('修改后的测试剧本', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.publish(token)
        self.assertFalse(self.live.exists())
        changed = self.inspect().token(self.task)
        self.publish(changed)
        self.assertEqual(list(pub.published_files(self.live, 2)), [1, 2])
        self.assertEqual(pub.file_digest(self.live.parent / 'cover.png'), self.receipt['cover']['sha256'])
        with self.assertRaises(ValueError):
            self.publish(changed)

    def test_no_fallback_to_legacy_or_other_job_receipt(self):
        self.save(pub.RECEIPT, {'source': 'chatgpt_browser_download', 'conversation_url': 'https://chatgpt.com/c/demo'})
        (self.draft / pub.CODEX_RECEIPT).unlink()
        with self.assertRaises((OSError, ValueError)):
            self.inspect()
        self.save(pub.CODEX_RECEIPT, {**self.receipt, 'task_id': 'cd' * 16})
        with self.assertRaises(ValueError):
            self.inspect()

    def test_each_page_needs_matching_storyboard_and_actual_image(self):
        self.pages[1]['panels'] = []
        self.save('script.json', {'total_pages': 2, 'pages': self.pages})
        with self.assertRaises(ValueError):
            self.inspect()
        self.pages[1]['panels'] = ['远景', '近景']
        self.save('script.json', {'total_pages': 2, 'pages': self.pages})
        bad = self.draft / 'page_02.png'
        bad.write_bytes(b'not an image')
        self.receipt['pages'][1]['sha256'] = pub.file_digest(bad)
        self.save(pub.CODEX_RECEIPT, self.receipt)
        with self.assertRaises(ValueError):
            self.inspect()

    def test_extra_and_duplicate_pages_are_not_review_ready(self):
        other = self.draft / 'page_03.png'
        other.write_bytes((self.draft / 'page_01.png').read_bytes())
        with self.assertRaises(ValueError):
            self.inspect()
        other.replace(self.draft / 'page_02.png')
        self.receipt['pages'][1]['sha256'] = self.receipt['pages'][0]['sha256']
        self.save(pub.CODEX_RECEIPT, self.receipt)
        with self.assertRaises(ValueError):
            self.inspect()

    def test_reencoding_the_same_pixels_does_not_count_as_a_new_page(self):
        duplicate = self.draft / 'page_02.png'
        with Image.open(self.draft / 'page_01.png') as original:
            original.save(duplicate, compress_level=0)
        new_hash = pub.file_digest(duplicate)
        self.assertNotEqual(new_hash, self.receipt['pages'][0]['sha256'])
        self.receipt['pages'][1]['sha256'] = new_hash
        self.save(pub.CODEX_RECEIPT, self.receipt)
        with self.assertRaisesRegex(ValueError, '画面完全重复'):
            self.inspect()

    def test_rejects_metadata_unusable_by_the_database_or_reader(self):
        for prop, value in [('prompt', {}), ('motion_config', {'effect_zones': None}), ('bubbles', [{}])]:
            with self.subTest(prop=prop):
                bad_page = {**self.pages[1], prop: value}
                self.save('script.json', {'total_pages': 2, 'pages': [self.pages[0], bad_page]})
                with self.assertRaises(ValueError):
                    self.inspect()

    def test_cover_change_also_requires_a_new_review(self):
        token = self.inspect().token(self.task)
        cover = self.draft / 'cover.png'
        Image.new('RGB', (720, 960), (75, 20, 200)).save(cover)
        self.receipt['cover']['sha256'] = pub.file_digest(cover)
        self.save(pub.CODEX_RECEIPT, self.receipt)
        with self.assertRaises(ValueError):
            self.publish(token)
        self.assertFalse((self.live / pub.MANIFEST).exists())


if __name__ == '__main__':
    unittest.main()
