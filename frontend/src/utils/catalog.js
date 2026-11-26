// Search the entire catalogue before taking a page; titles are labels, not keys.
function searchText(value) {
  return String(value ?? '').normalize('NFKC').trim().toLowerCase();
}

export function searchSeries(seriesList, query = '') {
  const terms = searchText(query).split(/\s+/u).filter(Boolean);
  return seriesList.filter((series) => {
    if (!series?.series_id) return false;
    if (!terms.length) return true;
    const fields = [series.title || series.series_id, series.author, ...[].concat(series.tags || [])].map(searchText);
    return terms.every((term) => fields.some((field) => field.includes(term)));
  });
}

// Catalogue entries describe what exists; a shelf membership alone is not a bookmark.
export function seriesVolumes(series) {
  return (series?.volumes || []).filter((v) => v && Number.isInteger(Number(v.volume_number)) && Number(v.volume_number) > 0 && (!v.series_id || v.series_id === series.series_id));
}

export function isReadable(volume) {
  return Number(volume?.completed_pages) > 0;
}

export function filterVolumes(volumes, filter, query) {
  const term = searchText(query);
  const volumeNumber = term.replace(/\s+/gu, '');
  return volumes.filter((v) => {
    if (filter === 'ready' && !isReadable(v)) return false;
    if (filter === 'unpublished' && isReadable(v)) return false;
    return !term || `第${v.volume_number}卷`.includes(volumeNumber) || [v.title, v.subtitle, v.summary]
      .some((text) => searchText(text).includes(term));
  });
}

// Older catalogues return the UI design mockup as a missing-cover sentinel.
// Never present it, or another series' local asset, as this work's artwork.
export function seriesArt(series, path) {
  if (!series?.series_id || !path) return '';
  let url;
  try { url = new URL(path, 'https://catalog.invalid/'); } catch { return ''; }
  if (!['http:', 'https:'].includes(url.protocol) || /\/design-refs\//i.test(url.pathname)) return '';
  const owner = url.pathname.match(/\/comics\/([^/]+)\//i)?.[1];
  if (owner) {
    try { if (decodeURIComponent(owner) !== series.series_id) return ''; } catch { return ''; }
  }
  return path;
}

export function catalogCover(series, volumes = seriesVolumes(series)) {
  const cover = seriesArt(series, series?.cover_image);
  if (cover) return cover;
  for (const volume of volumes) {
    const page = seriesArt(series, volume.cover_thumb);
    if (page) return page;
  }
  return '';
}

export function volumeArt(series, volume) {
  return seriesArt(series, volume.cover_thumb) || seriesArt(series, series?.cover_image);
}

export function volumeTarget(series, volume) {
  if (!series?.series_id || !isReadable(volume)) return null;
  // The API returns the first published image as cover_thumb; page 1 can still be a draft.
  const firstImage = seriesArt(series, volume.cover_thumb).match(/\/page_(\d+)\.(?:png|webp|jpe?g)(?:[?#].*)?$/i);
  return { seriesId: series.series_id, volumeNumber: Number(volume.volume_number), pageNumber: Number(firstImage?.[1]) || 1 };
}

export function comicReading(series) {
  const volumes = seriesVolumes(series);
  const at = Number(series?.last_read_at);
  const saved = volumes.find((v) => Number(v.volume_number) === Number(series?.last_read_volume) && isReadable(v));
  const page = Number(series?.last_read_page);
  if (series?.series_id && Number.isFinite(at) && at > 0 && saved && Number.isInteger(page) && page > 0) {
    return {
      type: 'comic', resume: true, at, position: `第 ${saved.volume_number} 卷 · 第 ${page} 幕`,
      target: { seriesId: series.series_id, volumeNumber: Number(saved.volume_number), pageNumber: page }
    };
  }
  const first = volumes.find(isReadable);
  const target = volumeTarget(series, first);
  return target ? { type: 'comic', resume: false, at: 0, position: `第 ${target.volumeNumber} 卷起读`, target } : null;
}

export function novelReading(novel) {
  if (!novel?.book_id || novel.chapter_count === 0) return null;
  const file = novel.last_read_chapter || '';
  const target = { bookId: novel.book_id, chapterFile: file };
  if (!file) return Number(novel.chapter_count) > 0 ? { type: 'novel', resume: false, at: 0, position: '从首章起读', target } : null;
  const chapter = novel.chapter_progress_map?.[file];
  const percent = novel.last_read_percent ?? chapter?.read_percent;
  const hasPercent = percent != null && percent !== '' && Number.isFinite(Number(percent)) && percent >= 0 && percent <= 100;
  const title = novel.recent_chapters?.find((c) => c.chapter_file === file)?.chapter_title || file.replace(/\.md$/i, '').replace(/_/g, ' ');
  return {
    type: 'novel', resume: true, at: Number(chapter?.updated_at || novel.last_read_at) || 0,
    position: hasPercent ? `${title} · 章内 ${Math.round(percent)}%` : title, target
  };
}

export function shelfRemoval(item) {
  return {
    bookId: item.novel?.in_bookshelf ? item.novel.book_id : '',
    seriesId: item.comic?.in_bookshelf ? item.comic.series_id : ''
  };
}

function shelfItem(novel, comic, primary) {
  const novelEntry = novelReading(novel);
  const comicEntry = comicReading(comic);
  const bookmark = [novel?.in_bookshelf && novelEntry, comic?.in_bookshelf && comicEntry]
    .filter((entry) => entry?.resume).sort((a, b) => b.at - a.at)[0] || null;
  return {
    key: primary === 'novel' ? `book-${novel.book_id}` : `series-${comic.series_id}`,
    title: primary === 'novel' ? novel.title || novel.book_id : comic.title || comic.series_id,
    description: primary === 'novel' ? novel.description : comic.description || comic.subtitle,
    primary, novel, comic, novelEntry, comicEntry, bookmark
  };
}

export function buildShelf(novels, seriesList) {
  const novelsById = new Map();
  const linkBySeries = new Map();
  for (const novel of novels) {
    if (!novel?.book_id) continue;
    novelsById.set(novel.book_id, novel);
    for (const link of novel.linked_comics || []) linkBySeries.set(link.series_id, novel);
  }
  const comicsByNovel = new Map();
  const sourceOf = (s) => novelsById.get(s.source_book_id) || linkBySeries.get(s.series_id);
  for (const s of seriesList) {
    if (!s?.series_id) continue;
    const source = sourceOf(s);
    if (!source) continue;
    if (!comicsByNovel.has(source)) comicsByNovel.set(source, []);
    comicsByNovel.get(source).push(s);
  }
  const items = [];
  const usedSeries = new Set();
  for (const novel of novelsById.values()) {
    if (!novel.in_bookshelf) continue;
    const comics = comicsByNovel.get(novel) || [];
    const comic = comics.find((s) => s.in_bookshelf) || comics[0] || null;
    if (comic) usedSeries.add(comic.series_id);
    items.push(shelfItem(novel, comic, 'novel'));
  }
  for (const s of seriesList) {
    if (!s?.series_id || !s.in_bookshelf || usedSeries.has(s.series_id)) continue;
    const source = sourceOf(s);
    // If several adaptations are saved, each membership appears on exactly one card.
    items.push(shelfItem(source && !source.in_bookshelf ? source : null, s, 'comic'));
  }
  return items;
}

export function latestBookmark(items) {
  return items.reduce((latest, item) => item.bookmark && (!latest || item.bookmark.at > latest.bookmark.at) ? item : latest, null);
}
