<template>
  <div ref="home" class="home-view">
    <section v-if="!catalog.length" class="empty-leaf" aria-labelledby="empty-home-heading">
      <BookOpen aria-hidden="true" :size="30" />
      <h1 id="empty-home-heading" class="font-serif-tang">阁内暂无漫画</h1>
      <p>{{ isAdmin ? '在创作工坊建立作品后，这里会显示封面和卷目。' : '有作品上架后，就可以在这里选卷阅读。' }}</p>
    </section>

    <template v-else>
      <header class="catalog-head">
        <div class="catalog-heading">
          <h1 class="font-serif-tang">漫阁图录</h1><span>共 {{ catalog.length }} 部</span>
        </div>
        <label class="search-field">
          <Search aria-hidden="true" :size="17" /><span>全库</span>
          <input v-model="workQuery" type="search" aria-label="全库搜索：作品名、作者或标签" placeholder="作品名、作者或标签" />
        </label>
      </header>
      <p ref="resultsHeading" class="result-count" role="status" tabindex="-1">
        {{ workQuery.trim() ? `找到 ${matches.length} 部作品` : '全部作品' }}<template v-if="matches.length">，显示第 {{ start + 1 }}–{{ start + cards.length }} 部</template>
      </p>
      <ul v-if="matches.length" class="work-grid" aria-label="漫画作品">
        <li v-for="card in cards" :key="card.id">
          <button ref="cardButtons" type="button" class="work-card" :data-series-id="card.id" aria-haspopup="dialog" @click="selectSeries(card.id)">
            <span class="work-cover" aria-hidden="true">
              <span class="cloth-name font-serif-tang">{{ card.title }}</span>
              <img v-if="card.cover" :key="card.cover" :src="assetUrl(card.cover)" alt="" loading="lazy" decoding="async" @error="hideBrokenImage" />
            </span>
            <strong class="work-title font-serif-tang">{{ card.title }}</strong>
            <span class="work-byline"><span v-if="card.byline">{{ card.byline }}</span><small>{{ card.count ? `${card.count} 卷` : '暂无卷目' }}</small></span>
          </button>
        </li>
      </ul>
      <div v-else class="empty-leaf">
        <h2 class="font-serif-tang">没有找到作品</h2><p>换个作品名、作者或标签试试。</p>
        <button type="button" class="quiet-button" @click="clearWorkSearch">查看全部作品</button>
      </div>
      <nav v-if="pageCount > 1" class="pager" aria-label="作品翻页">
        <button type="button" :disabled="page === 1" @click="turnPage(-1)"><ChevronLeft aria-hidden="true" :size="17" />上一页</button>
        <span>第 {{ page }} / {{ pageCount }} 页</span>
        <button type="button" :disabled="page === pageCount" @click="turnPage(1)">下一页<ChevronRight aria-hidden="true" :size="17" /></button>
      </nav>

      <!-- Keeping the catalogue mounted preserves its exact page, scroll and opener.
           The app's Android back handler also routes cancel to open tm-dialogs. -->
      <dialog ref="detail" class="tm-dialog work-detail" aria-labelledby="work-detail-heading" @cancel.prevent="closeDetail">
        <template v-if="selected">
          <div class="detail-bar"><button type="button" autofocus @click="closeDetail"><ChevronLeft aria-hidden="true" :size="18" />返回图录</button></div>
          <div class="detail-body">
            <header class="detail-head">
              <div class="work-cover detail-cover" aria-hidden="true">
                <span class="cloth-name font-serif-tang">{{ seriesTitle }}</span>
                <img v-if="detailCover" :key="detailCover" :src="assetUrl(detailCover)" alt="" @error="hideBrokenImage" />
              </div>
              <div class="detail-title">
                <h2 id="work-detail-heading" class="font-serif-tang">{{ seriesTitle }}</h2>
                <p v-if="selected.subtitle" class="font-serif-tang">{{ selected.subtitle }}</p>
                <p v-if="selected.author || selected.era" class="credits"><span v-if="selected.author">{{ selected.author }} 著</span><span v-if="selected.era">{{ selected.era }}</span></p>
              </div>
            </header>
            <p v-if="selected.description && selected.description !== selected.subtitle" class="description">{{ selected.description }}</p>
            <p v-if="selected.source_book_id" class="source-note">原著：《{{ selected.source_book_title || selected.source_book_id }}》</p>
            <ul v-if="tags.length" class="work-tags" aria-label="作品标签"><li v-for="tag in tags" :key="tag">{{ tag }}</li></ul>
            <div class="detail-actions">
              <button v-if="reading" type="button" class="gold-button" @click="readTarget(reading.target)">
                <Play aria-hidden="true" :size="15" fill="currentColor" />{{ reading.resume ? '继续阅读' : '开始阅读' }}
              </button>
              <button type="button" class="quiet-button" :aria-pressed="!!selected.in_bookshelf" @click="emit('toggle-bookshelf', selected.series_id)">
                <Bookmark aria-hidden="true" :size="15" :fill="selected.in_bookshelf ? 'currentColor' : 'none'" />{{ selected.in_bookshelf ? '移出书架' : '加入书架' }}
              </button>
              <button v-if="isAdmin" type="button" class="text-button" @click="emit('go-creation')">打开创作工坊</button>
            </div>
            <p v-if="reading?.resume" class="read-note">上次读到{{ reading.position }}</p><p v-else-if="!reading" class="read-note">本作尚无可读画页。</p>

            <section class="directory" aria-labelledby="volume-heading">
              <div class="directory-head">
                <h3 id="volume-heading" class="font-serif-tang">卷目 <small>共 {{ volumes.length }} 卷</small></h3>
                <label v-if="volumes.length" class="search-field"><Search aria-hidden="true" :size="16" /><span>本作</span>
                  <input v-model="volumeQuery" type="search" aria-label="本作卷目搜索：卷名、卷号或简介" placeholder="卷名、卷号或简介" />
                </label>
              </div>
              <div v-if="volumes.length" class="filters" role="group" aria-label="卷目状态">
                <button v-for="tab in tabs" :key="tab.id" type="button" :aria-pressed="volumeFilter === tab.id" @click="volumeFilter = tab.id">{{ tab.label }}</button>
              </div>
              <p v-if="volumeQuery.trim()" class="search-note" role="status">本作匹配 {{ filteredVolumes.length }} 卷</p>
              <div v-if="!volumes.length" class="empty-leaf compact"><h4 class="font-serif-tang">尚未编入卷目</h4><p>本作发布卷目后，目录会在这里更新。</p></div>
              <div v-else-if="!filteredVolumes.length" class="empty-leaf compact">
                <h4 class="font-serif-tang">没有匹配的卷目</h4><p>可更换关键词或取消卷目筛选。</p>
                <button type="button" class="quiet-button" @click="clearVolumeSearch">查看全部卷目</button>
              </div>
              <ul v-else class="volume-list" aria-label="本作卷目">
                <li v-for="vol in filteredVolumes" :key="vol.volume_number">
                  <button type="button" class="volume-row" :disabled="!isReadable(vol)" :aria-label="`${isReadable(vol) ? '阅读' : '尚无画页：'}第 ${vol.volume_number} 卷：${vol.title || seriesTitle}`" @click="readTarget(volumeTarget(selected, vol))">
                    <span class="vol-number font-serif-tang">第 {{ vol.volume_number }} 卷</span>
                    <span class="vol-text"><strong>{{ vol.title || seriesTitle }}</strong><small v-if="vol.summary">{{ vol.summary }}</small><small>{{ volumeState(vol) }}<template v-if="Number(vol.planned_pages) > 0"> / 规划 {{ vol.planned_pages }} 幕</template></small></span>
                    <ChevronRight v-if="isReadable(vol)" aria-hidden="true" :size="17" />
                  </button>
                </li>
              </ul>
            </section>
          </div>
        </template>
      </dialog>
    </template>
  </div>
</template>

<script>
// Reading unmounts HomeView. Keep a one-time return point scoped to the active
// user key so background catalog refreshes never discard search/page/scroll state,
// while account switches or logouts never leak another user's view state.
const readerReturns = new Map();
const PAGE_SIZE = 24;
</script>

<script setup>
import { Bookmark, BookOpen, ChevronLeft, ChevronRight, Play, Search } from 'lucide-vue-next';
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { assetUrl } from '../utils/urlBase';
import { catalogCover, comicReading, filterVolumes, isReadable, searchSeries, seriesVolumes, volumeTarget } from '../utils/catalog.js';

const props = defineProps({
  isAdmin: Boolean,
  userKey: { type: String, default: '' },
  seriesList: { type: Array, default: () => [] }
});
const emit = defineEmits(['open-reader', 'toggle-bookshelf', 'go-creation']);
const tabs = [{ id: 'all', label: '全部卷目' }, { id: 'ready', label: '可阅读' }, { id: 'unpublished', label: '尚无画页' }];
const returnKey = () => String(props.userKey || '');
const previous = readerReturns.get(returnKey());
readerReturns.delete(returnKey());
const home = ref(null), resultsHeading = ref(null), detail = ref(null), cardButtons = ref([]);
const workQuery = ref(previous?.workQuery ?? '');
const page = ref(previous?.page ?? 1);
const selectedId = ref(previous?.id ?? '');
const volumeFilter = ref(previous?.volumeFilter ?? 'all');
const volumeQuery = ref(previous?.volumeQuery ?? '');
const catalog = computed(() => props.seriesList.filter((s) => s?.series_id));
const matches = computed(() => workQuery.value.trim() ? searchSeries(catalog.value, workQuery.value) : catalog.value);
const pageCount = computed(() => Math.max(1, Math.ceil(matches.value.length / PAGE_SIZE)));
const start = computed(() => (page.value - 1) * PAGE_SIZE);
const cards = computed(() => matches.value.slice(start.value, start.value + PAGE_SIZE).map((s) => {
  const vols = seriesVolumes(s);
  return { id: s.series_id, title: s.title || s.series_id, cover: catalogCover(s, vols), count: vols.length, byline: s.author || [].concat(s.tags || [])[0] || s.era };
}));
const selected = computed(() => selectedId.value && catalog.value.find((s) => s.series_id === selectedId.value));
const seriesTitle = computed(() => selected.value?.title || selectedId.value);
const tags = computed(() => [].concat(selected.value?.tags || []));
const volumes = computed(() => seriesVolumes(selected.value));
const detailCover = computed(() => catalogCover(selected.value, volumes.value));
const reading = computed(() => comicReading(selected.value));
const filteredVolumes = computed(() => filterVolumes(volumes.value, volumeFilter.value, volumeQuery.value));

watch(workQuery, () => { page.value = 1; });
watch(pageCount, (count) => { page.value = Math.min(page.value, count); }, { immediate: true });
watch(selected, syncDetail, { flush: 'post' });
onMounted(() => {
  if (!previous) return;
  home.value.scrollTop = previous.scrollTop;
  focusCard(previous.id);
  syncDetail();
});

function focusCard(id) {
  cardButtons.value.find((button) => button.dataset?.seriesId === String(id))?.focus({ preventScroll: true });
}
async function turnPage(delta) {
  page.value = Math.max(1, Math.min(pageCount.value, page.value + delta));
  await nextTick();
  home.value.scrollTop = 0;
  resultsHeading.value?.focus({ preventScroll: true });
}
async function clearWorkSearch() {
  workQuery.value = '';
  await nextTick();
  resultsHeading.value?.focus();
}
function selectSeries(id) {
  volumeQuery.value = '';
  volumeFilter.value = 'all';
  selectedId.value = id;
}
function syncDetail() {
  if (!selected.value) { if (selectedId.value) closeDetail(); return; }
  if (detail.value && !detail.value.open) { detail.value.showModal(); detail.value.scrollTop = 0; }
}
function closeDetail() {
  const id = selectedId.value;
  if (!id) return false;
  if (detail.value?.open) detail.value.close();
  selectedId.value = '';
  readerReturns.delete(returnKey());
  focusCard(id);
  return true;
}
defineExpose({ handleBack: closeDetail });
function readTarget(target) {
  if (!target) return;
  readerReturns.clear();
  readerReturns.set(returnKey(), { workQuery: workQuery.value, page: page.value, id: selectedId.value, scrollTop: home.value?.scrollTop ?? 0,
    volumeFilter: volumeFilter.value, volumeQuery: volumeQuery.value });
  emit('open-reader', target);
}
function volumeState(vol) {
  if (!isReadable(vol)) return vol.status === 'in_progress' ? '绘制中' : '待绘制';
  return `${vol.status === 'completed' ? '已完卷' : '已绘制'} ${vol.completed_pages} 幕`;
}
async function clearVolumeSearch() {
  volumeQuery.value = '';
  volumeFilter.value = 'all';
  await nextTick();
  detail.value?.querySelector('input')?.focus();
}
function hideBrokenImage(event) { event.currentTarget.hidden = true; }
</script>

<style scoped>
.home-view { height: 100%; min-width: 0; overflow-y: auto; padding: 20px clamp(14px, 3vw, 42px) 40px; --caption: #c1b39c; }
.home-view button, .home-view input { color: inherit; font: inherit; }
.home-view button { cursor: pointer; }
.home-view button:disabled { cursor: default; }
.catalog-head, .directory-head { display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: 12px 24px; }
.catalog-head { padding: 4px 0 18px; border-bottom: 1px solid var(--gold-dim); }
.catalog-heading { display: flex; align-items: baseline; gap: 12px; }
.catalog-heading h1 { color: var(--text-main); font-size: clamp(25px, 3vw, 35px); letter-spacing: .06em; }
.catalog-heading span, .work-byline, .result-count, .pager span, .credits, .read-note, .search-note, .source-note { color: var(--caption); font-size: 13px; line-height: 1.6; }
.search-field { display: flex; align-items: center; gap: 8px; min-height: 44px; min-width: 0; max-width: 100%; width: 23em; padding: 0 12px; border: 1px solid #756045; border-radius: 7px; background: var(--bg-panel); color: var(--gold); }
.search-field span { font-size: 13px; font-weight: 600; white-space: nowrap; padding-right: 9px; border-right: 1px solid var(--gold-dim); }
.search-field svg, .volume-row svg { flex: none; }
.search-field:focus-within { outline: 2px solid var(--gold-bright); outline-offset: 2px; }
.search-field input { min-width: 0; width: 100%; min-height: 42px; background: none; border: 0; outline: none; color: var(--text-main); font-size: 16px; color-scheme: dark; }
.search-field input::placeholder { color: #b5a790; opacity: 1; }
.result-count { margin: 13px 0; }
.work-grid, .work-tags, .volume-list { list-style: none; }
.work-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(146px, 1fr)); gap: 22px clamp(12px, 1.7vw, 24px); }
.work-grid li { min-width: 0; }
.work-card { display: block; width: 100%; text-align: start; border: 0; border-radius: 3px; background: none; }
.work-cover { isolation: isolate; display: grid; position: relative; overflow: hidden; place-items: center; width: 100%; aspect-ratio: 3 / 4; border: 1px solid #685c43; border-radius: 2px 6px 6px 2px; background: repeating-linear-gradient(0deg, #273d36 0 2px, #2d423b 2px 3px); }
.work-cover::after { content: ''; position: absolute; inset: 0 auto 0 3.5%; width: 3px; border-inline: 1px solid rgb(0 0 0 / 28%); background: rgb(255 255 255 / 10%); pointer-events: none; }
.cloth-name { writing-mode: vertical-rl; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-height: 76%; line-height: 1.35; padding: 9px 3px; background: #e1d5b9; color: #283a32; border-inline: 2px double #797258; letter-spacing: .12em; font-size: clamp(16px, 2vw, 23px); }
.work-cover img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; object-position: center 28%; }
.work-title { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; overflow-wrap: anywhere; margin-top: 9px; color: var(--text-main); font-size: 17px; line-height: 1.45; }
.work-byline { display: flex; align-items: baseline; gap: 6px; margin-top: 3px; }
.work-byline span { min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.work-byline small { flex: none; color: var(--gold); font-size: 12px; }
.work-byline span + small { border-left: 1px solid var(--gold-dim); padding-left: 7px; }
@media (hover: hover) { .work-card:hover .work-cover { border-color: var(--gold-bright); } .work-card:hover .work-title { color: var(--gold-bright); } }
.pager, .detail-actions, .filters, .credits, .work-tags { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
.pager { justify-content: center; margin-top: 26px; }
.pager button, .detail-bar button, .gold-button, .quiet-button, .text-button, .filters button { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 44px; padding: 6px 12px; border: 1px solid var(--gold-dim); border-radius: 6px; background: var(--bg-panel); }
.pager button:disabled { opacity: .45; }
.work-detail { margin: auto; width: min(720px, calc(100% - 32px)); padding: 0; background: var(--bg-panel); color: var(--text-main); }
.detail-bar { z-index: 1; position: sticky; top: 0; padding: 2px clamp(16px, 3vw, 30px); background: var(--bg-panel); border-bottom: 1px solid var(--ink-border); }
.detail-bar button, .text-button { border: 0; background: none; color: var(--gold); }
.detail-bar button { margin-left: -8px; padding-inline: 8px; font-size: 14px; }
.detail-body { padding: clamp(16px, 3vw, 30px); overflow-wrap: anywhere; }
.detail-head { display: flex; align-items: center; gap: clamp(14px, 3vw, 24px); }
.detail-cover { flex: none; width: clamp(70px, 14vw, 106px); }
.detail-cover .cloth-name { font-size: 15px; }
.detail-title { min-width: 0; }
.detail-title h2 { font-size: clamp(23px, 3vw, 32px); line-height: 1.35; }
.detail-title p { margin-top: 6px; }
.detail-title .font-serif-tang:not(h2), .source-note { color: var(--caption); }
.description, .source-note, .work-tags { margin-top: 12px; }
.description { line-height: 1.7; font-size: 14px; white-space: pre-line; }
.work-tags { gap: 5px 8px; }
.work-tags li { color: var(--gold); font-size: 12px; border: 1px solid var(--gold-dim); padding: 2px 6px; border-radius: 3px; }
.detail-actions { margin-top: 18px; gap: 6px 10px; }
.home-view .gold-button { color: #251c0e; background: var(--gold-bright); border-color: transparent; font-weight: 650; }
.home-view .quiet-button { color: var(--gold-bright); border-color: #806946; }
.read-note { margin-top: 6px; }
.directory { margin-top: 24px; border-top: 1px solid var(--gold-dim); padding-top: 17px; }
.directory-head h3 { font-size: 21px; }
.directory-head small { font: 400 13px/1.5 system-ui, sans-serif; color: var(--caption); }
.directory-head .search-field { width: 17em; }
.filters { margin-block: 10px; gap: 5px; }
.filters button { font-size: 13px; border-color: transparent; color: var(--caption); }
.filters button[aria-pressed='true'] { color: var(--gold-bright); border-color: #806946; }
.search-note { margin-bottom: 8px; }
.volume-list li { border-top: 1px solid var(--ink-border); }
.volume-row { display: flex; align-items: center; gap: 12px; width: 100%; min-height: 58px; padding: 12px 4px; border: 0; background: none; text-align: start; }
.volume-row:not(:disabled):hover { background: var(--bg-card); }
.vol-number { color: var(--gold-bright); min-width: 4em; }
.vol-text { flex: 1; min-width: 0; }
.vol-text strong, .vol-text small { display: block; overflow-wrap: anywhere; }
.vol-text small { color: var(--caption); font-size: 12px; line-height: 1.5; margin-top: 2px; }
.work-detail .volume-row:disabled { opacity: 1; color: var(--caption); }
.empty-leaf { padding: clamp(26px, 5vw, 54px) 14px; text-align: center; background: var(--bg-panel); border: 1px dashed #6a563a; border-radius: 9px; }
.empty-leaf svg, .empty-leaf h2, .empty-leaf h4 { color: var(--gold-bright); }
.empty-leaf h2 { font-size: 20px; }
.empty-leaf p { color: var(--caption); font-size: 14px; line-height: 1.6; margin-top: 6px; }
.empty-leaf button { margin-top: 12px; }
.empty-leaf.compact { padding: 20px 12px; }
@media (max-width: 700px) {
  .home-view { padding: 12px max(14px, env(safe-area-inset-right, 0px)) calc(80px + env(safe-area-inset-bottom, 0px)) max(14px, env(safe-area-inset-left, 0px)); }
  .catalog-head { align-items: stretch; flex-direction: column; gap: 10px; padding: 0 0 12px; }
  .catalog-head .search-field { width: 100%; }
  .work-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px 12px; }
  .work-title { font-size: 16px; }
  .work-detail { width: 100%; max-width: 100%; height: 100%; height: 100dvh; max-height: 100%; max-height: 100dvh; border: 0; border-radius: 0; }
  .detail-bar { padding-top: max(2px, env(safe-area-inset-top, 0px)); padding-left: max(16px, env(safe-area-inset-left, 0px)); }
  .detail-body { padding: 16px max(16px, env(safe-area-inset-right, 0px)) max(24px, env(safe-area-inset-bottom, 0px)) max(16px, env(safe-area-inset-left, 0px)); }
}
@media (max-width: 460px) { .directory-head .search-field { width: 100%; } }
</style>
