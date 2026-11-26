import test from 'node:test';
import assert from 'node:assert/strict';
import { buildShelf, catalogCover, comicReading, filterVolumes, latestBookmark, novelReading, searchSeries, seriesArt, seriesVolumes, shelfRemoval, volumeArt, volumeTarget } from '../src/utils/catalog.js';

const comic = (fields = {}) => ({ series_id: 'ink', title: '墨记', volumes: [
  { volume_number: 1, completed_pages: 0, title: '开篇' },
  { volume_number: 2, completed_pages: 3, title: '溪桥', summary: '一封来信', cover_thumb: '/comics/ink/vol_02/page_04.webp' }
], ...fields });
const novel = (fields = {}) => ({ book_id: 'letter', title: '来信', chapter_count: 8, ...fields });

test('search is scoped to the selected work and combines with availability, not production status', () => {
  const volumes = seriesVolumes(comic());
  assert.equal(filterVolumes(volumes, 'ready', ' 来信 ')[0].title, '溪桥');
  assert.equal(filterVolumes(volumes, 'unpublished', '溪桥').length, 0);
  assert.equal(filterVolumes(volumes, 'all', '第2卷').length, 1);
  assert.equal(filterVolumes(volumes, 'all', '墨记').length, 0);
  assert.deepEqual(seriesVolumes(undefined), []);
  assert.deepEqual(seriesVolumes(comic({ volumes: [{ series_id: 'other', volume_number: 1 }] })), []);
});

test('missing covers use the same work or a neutral bookcloth, never another series or a UI mockup', () => {
  const s = comic({ cover_image: '/comics/ink/cover.png' });
  assert.equal(volumeArt(s, s.volumes[0]), s.cover_image);
  assert.equal(volumeArt(s, s.volumes[1]), s.volumes[1].cover_thumb);
  for (const path of ['/design-refs/ui_mockup.png', '/comics/other/cover.png', '/comic/comics/other/cover.png']) {
    assert.equal(seriesArt(s, path), '');
  }
  assert.equal(volumeArt(comic(), {}), '');
});

test('catalogue search matches title, author and tags, preserves IDs and never searches volume metadata', () => {
  const s = comic({ tags: ['水墨', '绘本'], author: 'Lin' });
  const twin = { ...s, series_id: 'ink-2', author: '陆林', tags: ['奇谈'] };
  const list = [null, {}, s, twin];
  assert.deepEqual(searchSeries(list, '墨记').map((v) => v.series_id), ['ink', 'ink-2']);
  assert.deepEqual(searchSeries(list, '  Ｌｉｎ 水墨 '), [s]);
  assert.deepEqual(searchSeries(list, '奇谈'), [twin]);
  assert.deepEqual(searchSeries(list, '溪桥'), []);
  assert.deepEqual(searchSeries(list, '  '), [s, twin]);
  assert.deepEqual(filterVolumes(s.volumes, 'all', '第 ２ 卷'), [s.volumes[1]]);
});

test('cover selection falls back to an owned page or bookcloth, not a mockup or a neighbouring work', () => {
  const s = comic();
  assert.equal(catalogCover({ ...s, cover_image: '/design-refs/ui_mockup.png' }), s.volumes[1].cover_thumb);
  assert.equal(catalogCover({ ...s, volumes: [{ series_id: 'other', volume_number: 1, cover_thumb: '/comics/other/1.png' }] }), '');
  assert.equal(catalogCover({ series_id: 'ink', cover_image: '/comics/other/cover.png' }), '');
  assert.equal(catalogCover({ ...s, cover_image: '/comics/ink/main.png' }), '/comics/ink/main.png');
});

test('a new comic starts at its first readable volume, a real saved first page is still a bookmark', () => {
  const s = comic({ in_bookshelf: true, last_read_volume: 2, last_read_page: 1 });
  assert.deepEqual(comicReading(s), { type: 'comic', resume: false, at: 0, position: '第 2 卷起读', target: { seriesId: 'ink', volumeNumber: 2, pageNumber: 4 } });
  assert.equal(volumeTarget(s, s.volumes[0]), null);
  assert.equal(comicReading({ ...s, last_read_at: 9 }).target.pageNumber, 1);
  assert.equal(comicReading({ ...s, last_read_at: 9 }).resume, true);
  assert.equal(comicReading({ ...s, last_read_at: 9, last_read_volume: 6 }).resume, false);
  assert.equal(comicReading(comic({ volumes: [] })), null);
});

test('new novels show no percentage; saved values refer only to the named chapter', () => {
  assert.equal(novelReading(novel({ last_read_percent: 50 })).resume, false);
  assert.equal(novelReading(novel({ chapter_count: 0 })), null);
  const n = novel({ last_read_chapter: '03_江边.md', last_read_percent: 0 });
  assert.deepEqual(novelReading(n).target, { bookId: 'letter', chapterFile: '03_江边.md' });
  assert.match(novelReading(n).position, /03 江边 · 章内 0%/);
  assert.doesNotMatch(novelReading({ ...n, last_read_percent: undefined }).position, /%/);
  assert.doesNotMatch(novelReading({ ...n, last_read_percent: 180 }).position, /%/);
});

test('linked but unsaved formats remain readable and cannot be toggled into the shelf on removal', () => {
  const n = novel({ linked_comics: [{ series_id: 'ink' }] });
  const s = comic();
  for (const [novelSaved, comicSaved] of [[true, false], [false, true], [true, true], [false, false]]) {
    const books = buildShelf([{ ...n, in_bookshelf: novelSaved }], [{ ...s, in_bookshelf: comicSaved }]);
    assert.equal(books.length, Number(novelSaved || comicSaved));
    if (!books.length) continue;
    assert.ok(books[0].novelEntry && books[0].comicEntry);
    assert.deepEqual(shelfRemoval(books[0]), { bookId: novelSaved ? 'letter' : '', seriesId: comicSaved ? 'ink' : '' });
  }
});

test('with multiple adaptations, pair the saved formats first and remove each saved ID only once', () => {
  const n = novel({ in_bookshelf: true });
  const adaptations = ['one', 'two', 'three'].map((id) => comic({ series_id: id, source_book_id: n.book_id, in_bookshelf: id !== 'one' }));
  const books = buildShelf([n], adaptations);
  assert.deepEqual(books.map(shelfRemoval), [{ bookId: 'letter', seriesId: 'two' }, { bookId: '', seriesId: 'three' }]);
});

test('resume follows the latest saved format, not catalogue order or an unshelved partner', () => {
  const n = novel({ in_bookshelf: true, last_read_chapter: '首章.md', chapter_progress_map: { '首章.md': { updated_at: 8, read_percent: 23 } } });
  const s = comic({ in_bookshelf: true, source_book_id: 'letter', last_read_at: 6, last_read_volume: 2, last_read_page: 2 });
  assert.equal(latestBookmark(buildShelf([n], [s])).bookmark.type, 'novel');
  assert.equal(latestBookmark(buildShelf([n], [{ ...s, last_read_at: 9 }])).bookmark.type, 'comic');
  assert.equal(latestBookmark(buildShelf([novel({ in_bookshelf: true })], [{ ...s, in_bookshelf: false }])), null);
  assert.equal(latestBookmark(buildShelf([], [comic({ in_bookshelf: true, last_read_volume: 1, last_read_page: 1 })])), null);
});
