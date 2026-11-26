<template>
  <div class="bookshelf-view">
    <header class="shelf-heading">
      <h1 class="font-serif-tang">藏书阁</h1><span>共 {{ books.length }} 部收藏</span>
    </header>

    <section v-if="featured" class="resume-strip" aria-labelledby="resume-heading">
      <span class="resume-cover book-cloth" aria-hidden="true">
        读<img v-if="cover(featured, featured.bookmark.type)" :key="cover(featured, featured.bookmark.type)" :src="cover(featured, featured.bookmark.type)" alt="" @error="hideBrokenImage" />
      </span>
      <div class="resume-copy">
        <p class="bookmark-label"><Bookmark :size="13" aria-hidden="true" /> 上次读到</p>
        <h2 id="resume-heading" class="font-serif-tang">{{ formatTitle(featured, featured.bookmark.type) }}</h2>
        <p class="position">{{ featured.bookmark.type === 'novel' ? '小说' : '漫画' }}：{{ featured.bookmark.position }}</p>
      </div>
      <button type="button" class="resume-button" @click="openEntry(featured.bookmark)"><Play :size="14" aria-hidden="true" fill="currentColor" />继续阅读</button>
    </section>
    <p v-else-if="books.length" class="shelf-tip">已收藏，还没有可续读的书签。选择一本书，查看可读内容。</p>
    <section v-else class="empty-shelf" aria-labelledby="empty-shelf-heading">
      <BookOpen :size="30" aria-hidden="true" />
      <h2 id="empty-shelf-heading" class="font-serif-tang">书架上还没有作品</h2>
      <p>在「漫阁」或「小说中枢」选择作品，点“加入书架”即可在这里找到。</p>
    </section>

    <div v-if="books.length" class="shelf-grid">
      <button v-for="item in books" :key="item.key" type="button" class="shelf-card" aria-haspopup="dialog" @click="chosenKey = item.key">
        <span class="card-cover book-cloth">
          <span class="cloth-name font-serif-tang" aria-hidden="true">{{ item.title }}</span>
          <img v-if="cover(item)" :key="cover(item)" :src="cover(item)" alt="" loading="lazy" @error="hideBrokenImage" />
          <span class="format-tag">{{ item.novel && item.comic ? '小说 / 动态漫' : item.novel ? '小说' : '动态漫' }}</span>
        </span>
        <span class="card-body">
          <strong class="card-title font-serif-tang">{{ item.title }}</strong>
          <span class="card-meta">{{ counts(item) }}</span>
          <span v-if="item.bookmark" class="card-position">{{ item.bookmark.type === 'novel' ? '小说' : '漫画' }}读至 {{ item.bookmark.position }}</span>
          <span v-else class="card-meta">{{ item.novelEntry || item.comicEntry ? '已收藏 · 尚未开始' : '已收藏 · 暂无可读内容' }}</span>
        </span>
      </button>
    </div>

    <dialog ref="chooser" class="chooser-modal" aria-labelledby="book-chooser-title" @cancel.prevent="closeChooser" @click.self="closeChooser">
      <div v-if="chosenBook" class="chooser-inner">
        <header class="chooser-heading">
          <div><h2 id="book-chooser-title" class="font-serif-tang">{{ chosenBook.title }}</h2><p class="card-meta">{{ counts(chosenBook) }}</p></div>
          <button type="button" class="close-button" aria-label="关闭作品详情" autofocus @click="closeChooser"><X :size="18" aria-hidden="true" /></button>
        </header>
        <p v-if="chosenBook.description" class="book-description">{{ chosenBook.description }}</p>
        <div class="formats">
          <button v-if="chosenBook.novel" type="button" class="format-button" :disabled="!chosenBook.novelEntry" @click="openEntry(chosenBook.novelEntry)">
            <BookOpen :size="20" aria-hidden="true" />
            <span><strong>{{ chosenBook.novelEntry?.resume ? '续读小说' : '阅读小说' }}</strong><small>《{{ formatTitle(chosenBook, 'novel') }}》 · {{ chosenBook.novelEntry?.position || '尚无可读章节' }}</small></span>
          </button>
          <button v-if="chosenBook.comic" type="button" class="format-button" :disabled="!chosenBook.comicEntry" @click="openEntry(chosenBook.comicEntry)">
            <Film :size="20" aria-hidden="true" />
            <span><strong>{{ chosenBook.comicEntry?.resume ? '续读动态漫画' : '阅读动态漫画' }}</strong><small>《{{ formatTitle(chosenBook, 'comic') }}》 · {{ chosenBook.comicEntry?.position || '尚无可读画页' }}</small></span>
          </button>
        </div>
        <div class="manage-row">
          <button type="button" class="manage-button" @click="removeBook">移出书架</button>
          <p>{{ chosenBook.novel?.in_bookshelf && chosenBook.comic?.in_bookshelf ? '同时移出这部小说和漫画，不删除作品。' : '只移出已收藏的版本，不删除作品。' }}</p>
        </div>
        <details v-if="isAdmin" class="admin-options">
          <summary>作品管理</summary>
          <div class="admin-actions">
            <button v-if="chosenBook.novel" type="button" class="manage-button danger" @click="confirmDelete(chosenBook, 'novel')">删除整本小说</button>
            <button v-if="chosenBook.comic" type="button" class="manage-button danger" @click="confirmDelete(chosenBook, 'comic')">删除漫画剧集</button>
          </div>
        </details>
      </div>
    </dialog>
  </div>
</template>

<script setup>
import { Bookmark, BookOpen, Film, Play, X } from 'lucide-vue-next';
import { computed, ref, watch } from 'vue';
import { buildShelf, latestBookmark, seriesArt, seriesVolumes, shelfRemoval } from '../utils/catalog.js';
import { requestDialog } from '../utils/dialogRequest';
import { assetUrl, novelApiUrl } from '../utils/urlBase';

const props = defineProps({
  isAdmin: Boolean,
  seriesList: { type: Array, default: () => [] },
  novelsList: { type: Array, default: () => [] }
});
const emit = defineEmits(['open-reader', 'open-novel', 'remove-from-shelf', 'delete-novel', 'delete-series']);
const chooser = ref(null);
const chosenKey = ref('');
const books = computed(() => buildShelf(props.novelsList, props.seriesList));
const featured = computed(() => latestBookmark(books.value));
const chosenBook = computed(() => books.value.find((b) => b.key === chosenKey.value));

function formatTitle(item, type) {
  return type === 'novel' ? item.novel.title || item.novel.book_id : item.comic.title || item.comic.series_id;
}
function cover(item, type = item.primary) {
  // Use the same desktop/cloud cover route as the novel hub; the session cookie stays out of URLs.
  if (type === 'novel') return novelApiUrl(`/cover?book=${encodeURIComponent(item.novel.book_id)}&size=thumb`);
  return assetUrl(seriesArt(item.comic, item.comic.cover_image));
}
function counts(item) {
  return [item.novel && (item.novel.chapter_count != null ? `小说 ${item.novel.chapter_count} 章` : '原著小说'),
    item.comic && `漫画 ${seriesVolumes(item.comic).length} 卷`].filter(Boolean).join(' · ');
}
function hideBrokenImage(event) { event.currentTarget.hidden = true; }

// A native dialog handles the focus trap, Escape and focus restoration to the cover button.
watch(chosenBook, (item) => {
  if (item && chooser.value && !chooser.value.open) chooser.value.showModal();
  else if (!item) closeChooser();
}, { flush: 'post' });
function closeChooser() {
  if (chooser.value?.open) chooser.value.close();
  chosenKey.value = '';
}
function openEntry(entry) {
  if (!entry) return;
  closeChooser();
  emit(entry.type === 'novel' ? 'open-novel' : 'open-reader', entry.target);
}
function removeBook() {
  if (!chosenBook.value) return;
  const ids = shelfRemoval(chosenBook.value);
  closeChooser();
  if (ids.bookId || ids.seriesId) emit('remove-from-shelf', ids);
}
async function confirmDelete(item, type) {
  if (!props.isAdmin) return;
  const isNovel = type === 'novel';
  const label = isNovel ? '小说' : '漫画';
  const title = formatTitle(item, type);
  const answer = await requestDialog({
    title: `删除${label}`, message: `输入完整${label}名「${title}」确认移入回收站。此操作不是移出个人书架。`,
    input: `完整${label}名`, action: '移入回收站', danger: true
  });
  if (!answer || !props.isAdmin || chosenKey.value !== item.key) return;
  closeChooser();
  if (isNovel) emit('delete-novel', { bookId: item.novel.book_id, confirmTitle: answer });
  else emit('delete-series', { seriesId: item.comic.series_id, confirmTitle: answer });
}
function handleBack() {
  if (!chosenKey.value) return false;
  closeChooser();
  return true;
}
defineExpose({ handleBack });
</script>

<style scoped>
.bookshelf-view { height: 100%; overflow-y: auto; padding: 20px clamp(14px, 2.8vw, 38px) 40px; }
.bookshelf-view button { font: inherit; cursor: pointer; }
.shelf-heading, .resume-strip, .chooser-heading, .manage-row { display: flex; align-items: center; gap: 14px; }
.shelf-heading { justify-content: space-between; margin-bottom: 15px; }
.shelf-heading h1 { color: #f4e5c8; font-size: clamp(21px, 2.4vw, 30px); }
.shelf-heading > span, .card-meta, .manage-row p { font-size: 12px; color: #bead93; }
.resume-strip { padding: 14px 18px; margin-bottom: 18px; background: linear-gradient(110deg, #312518, #1a1611 72%); border: 1px solid #806640; border-radius: 10px; }
.book-cloth { display: grid; position: relative; overflow: hidden; place-items: center; background: repeating-linear-gradient(90deg, #2f281e 0 2px, #332b20 2px 3px); color: #dac193; }
.book-cloth img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; object-position: center 22%; }
.resume-cover { width: 52px; aspect-ratio: 3 / 4; border: 1px solid #846b47; border-radius: 3px 7px 7px 3px; flex-shrink: 0; }
.resume-copy { flex: 1; min-width: 0; }
.bookmark-label { display: inline-flex; align-items: center; gap: 4px; color: var(--gold); font-size: 12px; }
.resume-copy h2 { color: #fff1d8; font-size: 18px; line-height: 1.5; overflow-wrap: anywhere; }
.position, .card-position { font-size: 12px; line-height: 1.5; color: #e4c995; overflow-wrap: anywhere; }
.bookshelf-view .resume-button { display: inline-flex; align-items: center; justify-content: center; gap: 5px; flex-shrink: 0; padding: 8px 14px; min-height: 44px; font-size: 13px; font-weight: 700; color: #211609; background: linear-gradient(135deg, #f2d7a0, #c79952); border: none; border-radius: 22px; }
.shelf-tip { margin-bottom: 15px; font-size: 13px; line-height: 1.65; color: #c6b79e; }
.empty-shelf { padding: clamp(26px, 5vw, 60px); text-align: center; color: var(--gold); background: var(--bg-panel); border: 1px dashed #6a563a; border-radius: 10px; }
.empty-shelf h2 { color: var(--gold-bright); font-size: 20px; margin: 10px 0 6px; }
.empty-shelf p { color: #bead93; font-size: 13px; line-height: 1.65; }
.shelf-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 15px; }
.shelf-card { display: flex; flex-flow: column; text-align: start; min-width: 0; border: 1px solid var(--gold-dim); border-radius: 8px; overflow: hidden; background: var(--bg-panel); color: var(--text-main); }
.shelf-card:hover, .format-button:not(:disabled):hover { border-color: #b3925c; }
.card-cover { width: 100%; aspect-ratio: 4 / 3; }
.cloth-name { writing-mode: vertical-rl; max-height: 78%; max-width: 65%; overflow: hidden; border-block: 1px solid #8d764f; padding: 5px; letter-spacing: .1em; }
.format-tag { position: absolute; right: 6px; bottom: 6px; background: rgba(22,18,13,.92); color: #f0d8ae; padding: 3px 7px; border-radius: 3px; font-size: 11px; }
.card-body { display: grid; gap: 5px; padding: 12px; width: 100%; }
.card-title { color: #f4e4c6; line-height: 1.5; font-size: 16px; overflow-wrap: anywhere; }
.card-position { border-top: 1px solid var(--ink-border); padding-top: 5px; }
.chooser-modal { margin: auto; width: min(460px, calc(100% - 28px)); max-height: 86vh; max-height: 86dvh; padding: 0; border: 1px solid var(--dialog-border); background: var(--dialog-surface); color: var(--dialog-text); border-radius: 14px; overflow-y: auto; overscroll-behavior: contain; color-scheme: dark; box-shadow: var(--dialog-shadow); }
.chooser-modal::backdrop { background: var(--dialog-mask); backdrop-filter: blur(4px); }
.chooser-inner { display: grid; gap: 15px; padding: clamp(15px, 3vw, 23px); }
.chooser-heading { justify-content: space-between; align-items: flex-start; }
.chooser-heading h2 { font-size: 20px; line-height: 1.5; color: #fff1d8; overflow-wrap: anywhere; }
.chooser-heading p { margin-top: 3px; }
.close-button, .manage-button { min-height: 44px; padding: 7px 12px; border: 1px solid var(--dialog-border); border-radius: 7px; color: #edd9b7; background: var(--dialog-field); }
.close-button { min-width: 44px; display: grid; place-items: center; }
.book-description { color: var(--dialog-muted); font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
.formats, .format-button span { display: grid; gap: 8px; }
.format-button { display: flex; align-items: center; gap: 12px; padding: 13px; text-align: start; border-radius: 8px; background: #30271c; border: 1px solid #776344; color: #f4dfba; }
.format-button svg { flex-shrink: 0; }
.format-button span { gap: 3px; min-width: 0; }
.format-button small { color: #cebea4; font-size: 12px; line-height: 1.55; overflow-wrap: anywhere; }
.bookshelf-view .format-button:disabled { background: var(--dialog-field); color: #c2b49d; border-color: #544735; cursor: default; }
.manage-row { flex-wrap: wrap; gap: 6px 10px; padding-top: 12px; border-top: 1px solid var(--ink-border); }
.bookshelf-view .manage-button { font-size: 13px; }
.admin-options { color: var(--dialog-muted); font-size: 13px; }
.admin-options summary { cursor: pointer; padding: 8px 0; }
.admin-actions { display: flex; gap: 6px; flex-wrap: wrap; }
.manage-button.danger { border-color: #84554b; color: #efb4a7; }
@media (max-width: 768px) {
  .bookshelf-view { padding: 12px 12px 20px; }
  .shelf-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .card-body { padding: 9px; }
  .card-title { font-size: 15px; }
  .resume-strip { padding: 10px; gap: 9px; }
  .resume-cover { width: 40px; }
  .resume-copy h2 { font-size: 16px; }
  .bookshelf-view .resume-button { padding-inline: 10px; }
}
@media (max-width: 360px) {
  .resume-strip { flex-wrap: wrap; }
  .resume-button { margin-left: auto; }
}
@media (max-width: 320px) { .shelf-grid { grid-template-columns: 1fr; } }
</style>
