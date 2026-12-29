<template>
  <div class="studio-view">
    <header class="studio-head">
      <div class="series-heading">
        <img v-if="currentSeries?.cover_image" class="series-cover" :src="assetUrl(currentSeries.cover_image)" alt="" />
        <div class="series-copy">
          <h2 class="font-serif-tang">{{ currentSeries?.title || state?.series_title || '漫画创作工坊' }}</h2>
          <p v-if="currentSeries?.source_book_title">改编自《{{ currentSeries.source_book_title }}》</p>
          <p v-else>{{ selectedSeriesId ? '分卷创作与校样' : '从原著小说建立第一部漫画。' }}</p>
        </div>
      </div>
      <div class="series-actions">
        <ThemeChoice v-if="seriesList.length" :model-value="selectedSeriesId" label="切换漫画作品"
          :options="seriesOptions" @change="selectSeries" />
        <button class="minor" @click="openNewSeries"><Plus :size="16" /> 新建漫画</button>
      </div>
    </header>

    <p v-if="errorMsg" role="alert" class="warning">{{ errorMsg }}</p>
    <p v-if="stateError" role="alert" class="warning">{{ stateError }} <button class="minor" @click="fetchState">重试</button></p>
    <p v-if="selectedSeriesId && !state && !stateError" role="status" class="note">正在读取本作卷目…</p>
    <section v-if="state || remoteDevice" class="assignment" aria-label="本卷任务">
      <div class="assignment-body">
        <h3 class="font-serif-tang">{{ taskHeading }}</h3>
        <p v-if="dispatch?.dispatch_message" role="status">{{ dispatch.dispatch_message }}</p>
        <p v-else-if="desktopDispatch && targetVolume">在 Codex 桌面端制作本卷，原图先存入候选目录。验收通过后才进入阅读器。</p>
        <p v-else-if="desktopDispatch && !targetVolume">当前没有待创作的卷。</p>
        <p v-if="remoteDevice || state?.desktop_dispatch === false" class="device-note">此端可查阅卷目；服务提供候选稿时，可就地审核。电脑上的候选稿请到本机唐漫阁查看，绘图也从电脑发起。</p>
        <div v-if="needsSubmission && desktopDispatch && !dispatch.draft_pages" class="handoff">
          <p>切到 Codex 桌面端，确认打开的是本卷候选目录，核对预填的创作指令后点「发送」。如果已经发送，无需重复操作。</p>
          <p>如果输入框为空，请输入「读取本目录的 COMIC_TASK.md，按任务说明制作本卷候选原图」。</p>
        </div>
      </div>
      <div class="assignment-actions">
        <button v-if="canReview" class="primary" @click="openReview">查看候选原图{{ dispatch.draft_pages ? `（${dispatch.draft_pages} 页）` : '' }}</button>
        <button v-if="canReopen" class="minor" :disabled="launching" @click="manageTask('reopen')">重新打开本卷 Codex</button>
        <button v-if="desktopDispatch && targetVolume && !dispatchBlocksStart" class="primary"
          :disabled="launching || !!stateError || state.agent_busy" @click="startVolume">
          {{ launching ? '正在准备任务…' : state.agent_busy ? '工作区正忙' : `交给 Codex：第 ${targetVolume.volume_number} 卷` }}
        </button>
        <button v-if="selectedSeriesId" class="minor" @click="fetchState">刷新状态</button>
      </div>
    </section>

    <section v-if="selectedSeriesId" class="volume-index" aria-label="分卷目录">
      <div class="index-head"><h3 class="font-serif-tang">分卷目录</h3><span>共 {{ volumes.length }} 卷</span></div>
      <ol v-if="volumes.length" class="volume-list">
        <li v-for="vol in visibleVolumes" :key="vol.volume_number">
          <div class="folio" aria-hidden="true">{{ String(vol.volume_number).padStart(2, '0') }}</div>
          <div class="volume-copy">
            <h4 class="font-serif-tang"><span class="sr-only">第 {{ vol.volume_number }} 卷：</span>{{ volumeTitle(vol) }}</h4>
            <p v-if="vol.summary">{{ vol.summary }}</p>
            <small>{{ volumeStatus(vol) }}<template v-if="vol.planned_pages">，计划 {{ vol.planned_pages }} 页</template></small>
          </div>
          <div class="volume-actions">
            <button v-if="vol.completed_pages > 0" class="read-link" :aria-label="`阅读第 ${vol.volume_number} 卷`"
              @click="emit('open-reader', { seriesId: selectedSeriesId, volumeNumber: vol.volume_number, pageNumber: 1 })">
              阅读 <BookOpen :size="15" />
            </button>
            <button v-if="canRemakeVolume(vol)" class="minor remake-btn"
              :disabled="launching || !!stateError || state?.agent_busy"
              :aria-label="`重制第 ${vol.volume_number} 卷`" @click="startRemake(vol)">
              重制动态版
            </button>
          </div>
        </li>
      </ol>
      <p v-else-if="state" class="note">这部作品还没有分卷。</p>
      <nav v-if="pageCount > 1" class="index-nav" aria-label="卷目翻页">
        <button class="minor" :disabled="page === 1" @click="page--">上一页</button>
        <span aria-live="polite">{{ page }} / {{ pageCount }}</span>
        <button class="minor" :disabled="page >= pageCount" @click="page++">下一页</button>
      </nav>
    </section>
    <details v-if="currentSeries" class="manage">
      <summary>作品管理</summary>
      <div><button v-if="desktopDispatch" class="minor" @click="openWorkspace">打开工作区</button>
        <button v-if="canCancel" class="minor" :disabled="launching" @click="manageTask('cancel')">停止跟踪本卷候选</button>
        <button class="minor danger" @click="confirmDeleteSeries">移入回收站</button></div>
    </details>

    <dialog ref="dialogEl" class="tm-dialog studio-dialog" :aria-label="dialogTitle" @cancel.prevent="closeDialog" @click.self="closeDialog">
      <div v-if="mode" class="tm-dialog-content">
        <header class="tm-dialog-header"><h2 class="font-serif-tang">{{ dialogTitle }}</h2>
          <button class="tm-dialog-close" type="button" aria-label="关闭" :disabled="saving || publishing" @click="closeDialog"><X :size="18" /></button>
        </header>
        <form v-if="mode === 'new'" class="series-form" @submit.prevent="submitNewSeries">
          <p class="note">先保存作品和首卷大纲。建档不会启动绘图。</p>
          <div class="field">原著小说
            <ThemeChoice v-model="form.source_book_id" label="选择原著小说" :options="novelOptions" :disabled="saving"
              :placeholder="loadingNovels ? '正在读取原著…' : '选择原著小说'" @change="onSelectSourceNovel" />
          </div>
          <p v-if="!loadingNovels && !novels.length && !dialogError" class="note">还没有原著。请先在「小说中枢」建立小说。</p>
          <label>作品 ID <input v-model.trim="form.series_id" class="tm-dialog-input" required placeholder="例如 changan_night" /></label>
          <label>漫画名称 <input v-model.trim="form.title" class="tm-dialog-input" required /></label>
          <label>一句话简介 <input v-model.trim="form.subtitle" class="tm-dialog-input" /></label>
          <label>第一卷标题 <input v-model.trim="form.first_vol_title" class="tm-dialog-input" required /></label>
          <label>第一卷梗概 <textarea v-model.trim="form.first_vol_summary" class="tm-dialog-input" rows="3"></textarea></label>
          <p v-if="dialogError" role="alert" class="warning">{{ dialogError }}</p>
          <div class="tm-dialog-actions"><button type="button" class="minor" :disabled="saving" @click="closeDialog">取消</button>
            <button type="submit" class="primary" :disabled="saving || !form.source_book_id">{{ saving ? '正在建档…' : '建立漫画档案' }}</button></div>
        </form>
        <template v-if="mode === 'review'">
          <p v-if="loadingDraft" class="note" role="status">正在读取候选目录…</p>
          <template v-else-if="files.length">
            <p class="note">核对人物、分镜和对白位置。可先查看已有页，整卷通过检查后再发布。</p>
            <p v-if="review?.kind === 'remake'" class="note">本次为重制候选；验收发布前，旧版仍保持可读。</p>
            <details v-if="review.story" class="script-note"><summary>本卷剧本</summary><p>{{ review.story }}</p></details>
            <figure class="proof-sheet" :aria-busy="loadingImage">
              <template v-if="imageUrl && currentTimeline">
                <div class="preview-toolbar">
                  <button type="button" class="minor preview-toggle" :aria-pressed="previewMode === 'motion'" @click="previewMode = 'motion'">动效预览</button>
                  <button type="button" class="minor preview-toggle" :aria-pressed="previewMode === 'static'" @click="previewMode = 'static'">合成原图</button>
                  <button
                    v-if="currentTimeline.audio"
                    type="button"
                    class="minor preview-toggle"
                    :aria-pressed="previewSoundOn"
                    @click="previewSoundOn = !previewSoundOn"
                  >
                    <Volume2 v-if="previewSoundOn" :size="14" />
                    <VolumeX v-else :size="14" />
                    <span>{{ previewSoundOn ? '音效开' : '音效关' }}</span>
                  </button>
                  <button
                    v-if="currentTimeline.interaction && previewInteractionDone"
                    type="button"
                    class="minor preview-toggle"
                    @click="previewInteractionDone = false"
                  >
                    重置交互
                  </button>
                </div>
                <MotionTimelineStage
                  :page="previewPage"
                  mode="preview"
                  :progress="previewPercent / 100"
                  :active="true"
                  :show-bubbles="true"
                  :sound-enabled="previewSoundOn"
                  :interaction-completed="previewInteractionDone"
                  :force-static="previewMode === 'static'"
                  :fallback-src="imageUrl"
                  :asset-urls="draftAssetUrls"
                  :alt-text="fileCaption"
                  @interaction-complete="previewInteractionDone = true"
                  @composite-load="imageDecoded = true"
                  @composite-error="imageFailed"
                />
                <div class="preview-scrubber">
                  <label>时间轴进度：{{ previewPercent }}%
                    <input
                      type="range"
                      min="0"
                      max="100"
                      step="1"
                      :value="previewPercent"
                      aria-label="时间轴进度"
                      @input="onPreviewSliderInput"
                    />
                  </label>
                </div>
                <p v-if="draftAssetFailed" class="note">部分分层资源读取失败，当前显示合成原图作为降级对照。</p>
              </template>
              <img v-else-if="imageUrl" :key="imageUrl" :src="imageUrl" :alt="fileCaption" @load="imageDecoded = true" @error="imageFailed" />
              <p v-else-if="loadingImage" role="status">正在读取原图…</p>
              <figcaption>{{ fileCaption }} <span>{{ checked.includes(currentFile) ? '已核对' : '待核对' }}</span></figcaption>
            </figure>
            <div v-if="currentScript" class="script-note">
              <strong>{{ currentScript.title }}</strong>
              <ol v-if="currentScript.panels?.length"><li v-for="(panel, n) in currentScript.panels" :key="n">{{ panel }}</li></ol>
              <p v-if="currentScript.narration">旁白：{{ currentScript.narration }}</p>
              <p v-if="currentScript.dialogue">对白：{{ currentScript.dialogue }}</p>
            </div>
            <div class="proof-nav">
              <button class="minor" :disabled="index === 0 || publishing" @click="index--">上一张</button>
              <span>{{ index + 1 }} / {{ files.length }}</span>
              <button class="minor" :disabled="index === files.length - 1 || publishing" @click="index++">下一张</button>
            </div>
            <div class="review-strip"><span>已核对 {{ checked.length }} / {{ files.length }} 张</span>
              <button class="minor" :disabled="!imageDecoded || publishing || checked.includes(currentFile) || draftChanged" @click="checkPage">确认这张原图</button></div>
            <p v-if="draftChanged" class="note">候选目录已更新，请重新载入本卷后核对。</p>
            <button v-if="dispatch?.status === 'review_ready'" class="primary" :disabled="!canPublish || publishing" @click="publishDraft">
              {{ publishing ? '正在发布…' : '验收通过，发布整卷' }}
            </button>
          </template>
          <p v-else-if="!dialogError" class="note">候选目录里还没有原图。</p>
          <p v-if="dialogError" role="alert" class="warning">{{ dialogError }}</p>
          <button v-if="!loadingDraft && (draftChanged || dialogError || !files.length)" class="minor" :disabled="publishing" @click="openReview">重新载入本卷</button>
        </template>
      </div>
    </dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue';
import { BookOpen, Plus, Volume2, VolumeX, X } from 'lucide-vue-next';
import MotionTimelineStage from './MotionTimelineStage.vue';
import ThemeChoice from './ThemeChoice.vue';
import { requestDialog } from '../utils/dialogRequest';
import { collectTimelineAssetFiles, parseMotionTimeline } from '../utils/motionTimeline.js';
import { apiFetch, assetUrl, IS_CLOUD_WEB } from '../utils/urlBase';

const props = defineProps({ seriesList: { type: Array, default: () => [] } });
const emit = defineEmits(['open-reader', 'refresh-series']);
const selectedSeriesId = ref('');
const state = ref(null);
const startReceipt = ref(null);
const launching = ref(false);
const stateError = ref('');
const errorMsg = ref('');
let stateSeq = 0;
const handheld = /Android|iPad|iPhone|iPod/i.test(globalThis.navigator?.userAgent || '');
const remoteDevice = computed(() => IS_CLOUD_WEB || handheld || state.value?.is_cloud === true);
const desktopDispatch = computed(() => !remoteDevice.value && state.value?.desktop_dispatch === true);
const currentSeries = computed(() => props.seriesList.find(s => s.series_id === selectedSeriesId.value));
const seriesOptions = computed(() => props.seriesList.map(s => ({ value: s.series_id, label: s.title, detail: s.source_book_title || '' })));
const dispatch = computed(() => state.value?.dispatch || startReceipt.value);
const targetVolume = computed(() => state.value?.active_volume || state.value?.next_volume);
const volumes = computed(() => state.value?.volumes || currentSeries.value?.volumes || []);
const page = ref(1);
const pageCount = computed(() => Math.ceil(volumes.value.length / 12));
const visibleVolumes = computed(() => volumes.value.slice((page.value - 1) * 12, page.value * 12));
watch(pageCount, n => { page.value = Math.min(page.value, Math.max(1, n)); });
const taskHeading = computed(() => {
  const volume = dispatch.value?.volume_number;
  if (volume) {
    const prefix = dispatch.value?.kind === 'remake' ? '重制 ' : '';
    return `${prefix}第 ${volume} 卷 · ${statusLabel(dispatch.value.status)}`;
  }
  return targetVolume.value ? `待办：第 ${targetVolume.value.volume_number} 卷` : '本卷任务';
});
const dispatchBlocksStart = computed(() => !!dispatch.value && (!['completed', 'failed', 'paused', 'blocked', 'cancelled'].includes(dispatch.value.status) ||
  (dispatch.value.engine === 'codex_desktop' && dispatch.value.status === 'paused')));
const canRemakeVolume = (vol) => desktopDispatch.value && vol?.status === 'completed' && !dispatchBlocksStart.value;
const needsSubmission = computed(() => dispatch.value?.requires_user_submit === true || dispatch.value?.status === 'awaiting_user');
const canReview = computed(() => !!dispatch.value?.volume_number && !['completed', 'cancelled'].includes(dispatch.value.status) &&
  (dispatch.value.draft_pages > 0 || dispatch.value.status === 'review_ready'));
const canCancel = computed(() => desktopDispatch.value && !!dispatch.value?.task_id && !['completed', 'cancelled'].includes(dispatch.value.status));
const canReopen = computed(() => canCancel.value && (dispatch.value.engine || state.value.engine) === 'codex_desktop' &&
  ['prepared', 'awaiting_user', 'paused'].includes(dispatch.value.status));

function statusLabel(status) {
  if (needsSubmission.value) return dispatch.value?.draft_pages ? '候选稿待收齐' : '等待桌面操作';
  return ({ prepared: '候选目录已准备', dispatching: '准备任务中', unconfirmed: '提交状态待确认', submitted: '指令已提交', review_ready: '待验收',
    completed: '已发布', paused: '已暂停', blocked: '任务受阻', failed: '任务失败', cancelled: '已取消' })[status] || status || '等待状态更新';
}
function volumeTitle(vol) { return (vol.title || '').replace(/^第[^：:]*卷[:：]\s*/, '') || `第 ${vol.volume_number} 卷`; }
function volumeStatus(vol) {
  if (vol.volume_number === dispatch.value?.volume_number) {
    if (vol.status === 'completed' && dispatch.value?.kind === 'remake') {
      return `旧版可读 · 重制${statusLabel(dispatch.value.status)}`;
    }
    if (vol.status !== 'completed') return statusLabel(dispatch.value.status);
  }
  if (vol.status === 'completed') return '已完成';
  if (vol.status === 'in_progress') return '进行中';
  return vol.volume_number === targetVolume.value?.volume_number ? '待创作' : '待解锁';
}
async function requestJson(path, options) {
  const res = await apiFetch(path, options);
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    const msg = Array.isArray(data.detail) ? data.detail.map(d => d.msg).join('；') : data.detail;
    throw new Error(msg || `请求失败（${res.status}）`);
  }
  return res.json();
}
function jsonPost(value) { return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) }; }
async function fetchState() {
  const id = selectedSeriesId.value;
  if (!id) return;
  const seq = ++stateSeq;
  try {
    const data = await requestJson(`/api/creation/state?series_id=${encodeURIComponent(id)}`);
    if (seq !== stateSeq || id !== selectedSeriesId.value) return;
    state.value = data;
    stateError.value = '';
    if (data.dispatch || data.agent_busy === false || (data.agent_lock?.owner && data.agent_lock.owner !== id)) startReceipt.value = null;
  } catch (err) {
    if (seq === stateSeq && id === selectedSeriesId.value) stateError.value = `未能更新本卷状态：${err.message}`;
  }
}
function selectSeries(id) {
  if (id === selectedSeriesId.value) return;
  resetDialog();
  selectedSeriesId.value = id || '';
  state.value = startReceipt.value = null;
  stateError.value = errorMsg.value = '';
  page.value = 1;
  fetchState();
}
async function dispatchStart(volume_number, remake = false) {
  if (launching.value || !desktopDispatch.value || !volume_number || dispatchBlocksStart.value || stateError.value || state.value.agent_busy) return;
  const series_id = selectedSeriesId.value;
  launching.value = true;
  errorMsg.value = '';
  try {
    const body = remake ? { series_id, volume_number, remake: true } : { series_id, volume_number };
    const data = await requestJson('/api/creation/start', jsonPost(body));
    if (series_id !== selectedSeriesId.value) return;
    startReceipt.value = {
      ...data,
      volume_number,
      kind: data.kind || (remake ? 'remake' : 'new'),
      status: data.dispatch_status || data.status,
      dispatch_message: data.message || data.dispatch_message
    };
    // A receipt describes handoff, not generated pages. The polled state owns progress.
    state.value = { ...state.value, dispatch: null };
    emit('refresh-series');
  } catch (err) {
    if (series_id === selectedSeriesId.value) errorMsg.value = `未能确认这次交接：${err.message}。请核对任务状态后再试。`;
  } finally {
    if (series_id === selectedSeriesId.value) await fetchState();
    launching.value = false;
  }
}
function startVolume() {
  return dispatchStart(targetVolume.value?.volume_number, false);
}
function startRemake(vol) {
  if (!canRemakeVolume(vol)) return;
  return dispatchStart(vol.volume_number, true);
}
async function manageTask(action) {
  if (launching.value || (action === 'reopen' ? !canReopen.value : !canCancel.value)) return;
  const id = selectedSeriesId.value, task = dispatch.value;
  if (action === 'cancel') {
    const ok = await requestDialog({ title: '停止跟踪本卷候选', message: `第 ${task.volume_number} 卷的候选文件会保留，但不能再用这次任务发布。此操作不会停止 Codex 桌面端正在做的事。`, action: '停止跟踪', danger: true });
    if (!ok || id !== selectedSeriesId.value || task.task_id !== dispatch.value?.task_id || launching.value) return;
  }
  launching.value = true;
  errorMsg.value = '';
  try {
    await requestJson(`/api/creation/${action}/${encodeURIComponent(id)}/${task.volume_number}`, jsonPost({ task_id: task.task_id }));
  } catch (err) { if (id === selectedSeriesId.value) errorMsg.value = err.message; }
  finally { if (id === selectedSeriesId.value) await fetchState(); launching.value = false; }
}
async function openWorkspace() {
  if (!desktopDispatch.value) return;
  try { await requestJson('/api/creation/open-workspace', { method: 'POST' }); }
  catch (err) { errorMsg.value = `无法打开工作区：${err.message}`; }
}

const dialogEl = ref(null), mode = ref(''), dialogError = ref('');
const saving = ref(false), publishing = ref(false);
const review = ref(null), files = ref([]), index = ref(0), checked = ref([]);
const loadingDraft = ref(false), loadingImage = ref(false), imageUrl = ref(''), imageDecoded = ref(false);
const previewMode = ref('motion'), previewPercent = ref(0), previewSoundOn = ref(false), previewInteractionDone = ref(false);
const draftAssetUrls = ref(null), draftAssetFailed = ref(false);
let dialogSeq = 0;
const dialogTitle = computed(() => {
  if (mode.value !== 'review') return '新建漫画';
  return review.value?.kind === 'remake' ? `第 ${review.value?.volume} 卷重制校样` : `第 ${review.value?.volume} 卷校样`;
});
const currentFile = computed(() => files.value[index.value] || '');
const fileCaption = computed(() => currentFile.value === 'cover.png' ? '作品封面' : `候选原图 ${currentFile.value}`);
const currentScript = computed(() => review.value?.pages?.find(p => p.image === currentFile.value));
const currentTimeline = computed(() => parseMotionTimeline(currentScript.value?.motion_config));
const previewPage = computed(() => currentScript.value ? { ...currentScript.value, page_number: currentScript.value.page_number ?? index.value + 1 } : null);
function onPreviewSliderInput(event) {
  const num = Number(event?.target?.value ?? 0);
  previewPercent.value = Number.isFinite(num) ? Math.min(100, Math.max(0, num)) : 0;
}
const draftChanged = computed(() => !!review.value && (review.value.seriesId !== selectedSeriesId.value ||
  !dispatch.value || dispatch.value.volume_number !== review.value.volume || ['completed', 'cancelled'].includes(dispatch.value.status) ||
  review.value.taskId !== dispatch.value.task_id || review.value.count !== dispatch.value.draft_pages ||
  (!review.value.token && dispatch.value.status === 'review_ready' && !loadingDraft.value)));
const canPublish = computed(() => mode.value === 'review' && !!review.value?.token && dispatch.value?.status === 'review_ready' && !stateError.value &&
  !draftChanged.value && files.value.length > 0 && checked.value.length === files.value.length);
const draftBase = (r) => `/api/creation/draft/${encodeURIComponent(r.seriesId)}/${r.volume}`;
function resetDialog() {
  ++dialogSeq;
  dialogEl.value?.close();
  mode.value = dialogError.value = '';
  review.value = null;
  files.value = checked.value = [];
  index.value = 0;
  previewMode.value = 'motion';
  previewPercent.value = 0;
  previewSoundOn.value = false;
  previewInteractionDone.value = false;
  draftAssetUrls.value = null;
  draftAssetFailed.value = false;
}
function closeDialog() { if (!saving.value && !publishing.value) resetDialog(); }
async function showDialog(name) {
  mode.value = name;
  await nextTick();
  if (mode.value === name && dialogEl.value && !dialogEl.value.open) dialogEl.value.showModal();
}
async function openReview() {
  if (!canReview.value || publishing.value) return;
  const seq = ++dialogSeq;
  const r = {
    seriesId: selectedSeriesId.value,
    volume: dispatch.value.volume_number,
    count: dispatch.value.draft_pages,
    taskId: dispatch.value.task_id,
    kind: dispatch.value.kind || 'new'
  };
  review.value = r;
  files.value = checked.value = [];
  index.value = 0;
  dialogError.value = '';
  loadingDraft.value = true;
  await showDialog('review');
  try {
    const data = await requestJson(draftBase(r));
    if (seq !== dialogSeq) return;
    if (r.taskId && r.taskId !== data.task_id) throw new Error('当前任务已更换，请刷新任务状态后再查看。');
    review.value = { ...r, kind: data.kind || r.kind, story: data.story || '', pages: data.pages || [], token: data.review_token || '' };
    files.value = [...new Set([...(data.cover ? [data.cover] : []), ...(data.files || [])])];
    if (data.review_token && dispatch.value?.status !== 'review_ready') await fetchState();
  } catch (err) { if (seq === dialogSeq) dialogError.value = `未能读取候选目录：${err.message}`; }
  finally { if (seq === dialogSeq) loadingDraft.value = false; }
}
// Fetch the displayed page with the same auth headers as the draft listing.
// Retain at most one image in WebView memory, including when a reader turns pages quickly.
watch([review, currentFile], async ([r, file], _, cleanup) => {
  imageDecoded.value = false;
  imageUrl.value = '';
  previewMode.value = 'motion';
  previewPercent.value = 0;
  previewSoundOn.value = false;
  previewInteractionDone.value = false;
  draftAssetFailed.value = false;
  const tl = currentTimeline.value;
  draftAssetUrls.value = tl ? {} : null;
  loadingImage.value = !!(r && file);
  if (!r || !file) return;
  dialogError.value = '';
  const abort = new AbortController();
  const urls = [];
  cleanup(() => {
    abort.abort();
    for (const url of urls) URL.revokeObjectURL(url);
  });
  try {
    const res = await apiFetch(`${draftBase(r)}/${encodeURIComponent(file)}`, { signal: abort.signal, cache: 'no-store' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const blob = await res.blob();
    if (abort.signal.aborted) return;
    const compositeObjUrl = URL.createObjectURL(blob);
    urls.push(compositeObjUrl);
    imageUrl.value = compositeObjUrl;
    loadingImage.value = false;

    if (tl) {
      const { images, audio } = collectTimelineAssetFiles(tl);
      const assetNames = audio ? [...images, audio] : images;
      const assetMap = {};
      await Promise.all(assetNames.map(async (name) => {
        try {
          const assetRes = await apiFetch(`${draftBase(r)}/${encodeURIComponent(name)}`, { signal: abort.signal, cache: 'no-store' });
          if (!assetRes.ok) throw new Error(`HTTP ${assetRes.status}`);
          const assetBlob = await assetRes.blob();
          if (abort.signal.aborted) return;
          const objUrl = URL.createObjectURL(assetBlob);
          urls.push(objUrl);
          assetMap[name] = objUrl;
        } catch {
          if (!abort.signal.aborted) {
            assetMap[name] = '';
            if (images.includes(name)) draftAssetFailed.value = true;
          }
        }
      }));
      if (!abort.signal.aborted) draftAssetUrls.value = assetMap;
    }
  } catch (err) {
    if (!abort.signal.aborted) {
      dialogError.value = `未能读取原图：${err.message}`;
      loadingImage.value = false;
    }
  }
});
function imageFailed() { imageDecoded.value = false; dialogError.value = '原图无法显示，请重新载入本卷。'; }
function checkPage() {
  if (!imageDecoded.value || !currentFile.value || checked.value.includes(currentFile.value) || draftChanged.value) return;
  checked.value = [...checked.value, currentFile.value];
  const next = files.value.findIndex(file => !checked.value.includes(file));
  if (next >= 0) index.value = next;
}
async function publishDraft() {
  if (!canPublish.value || publishing.value) return;
  const seq = dialogSeq, { seriesId, volume } = review.value;
  publishing.value = true;
  dialogError.value = '';
  try {
    await requestJson(`/api/creation/publish/${encodeURIComponent(seriesId)}/${volume}`, jsonPost({ review_token: review.value.token }));
    if (seq === dialogSeq) resetDialog();
    emit('refresh-series');
    await fetchState();
  } catch (err) {
    if (seq === dialogSeq) {
      review.value.token = '';
      checked.value = [];
      dialogError.value = `未能确认发布：${err.message}。请重新载入本卷后核对。`;
      await fetchState();
    }
  } finally { publishing.value = false; }
}

const novels = ref([]), loadingNovels = ref(false);
const novelOptions = computed(() => novels.value.map(n => ({ value: n.book_id, label: n.title, detail: `${n.chapter_count || 0} 章` })));
const blankForm = () => ({ series_id: '', source_book_id: '', title: '', subtitle: '', first_vol_title: '第一卷：序章', first_vol_summary: '', chapter_file: '' });
const blankAutoDerived = () => ({ series_id: '', title: '', subtitle: '', first_vol_summary: '' });
const form = reactive(blankForm());
const autoDerived = reactive(blankAutoDerived());
async function openNewSeries() {
  const seq = ++dialogSeq;
  Object.assign(form, blankForm());
  Object.assign(autoDerived, blankAutoDerived());
  dialogError.value = '';
  novels.value = [];
  loadingNovels.value = true;
  await showDialog('new');
  try {
    const data = await requestJson('/api/novels');
    if (seq === dialogSeq) novels.value = data.novels || [];
  } catch (err) { if (seq === dialogSeq) dialogError.value = `原著列表读取失败，请关闭后重试：${err.message}`; }
  finally { if (seq === dialogSeq) loadingNovels.value = false; }
}
function onSelectSourceNovel() {
  const n = novels.value.find(item => item.book_id === form.source_book_id);
  if (!n) return;
  const derived = {
    title: n.title + '·漫改版',
    series_id: 'novel_' + Math.abs(Array.from(n.book_id).reduce((a, c) => ((a << 5) - a + c.charCodeAt(0)) | 0, 0)),
    subtitle: `改编自《${n.title}》`,
    first_vol_summary: (n.description || '').slice(0, 200)
  };
  for (const key of Object.keys(derived)) {
    if (!form[key] || form[key] === autoDerived[key]) {
      form[key] = derived[key];
      autoDerived[key] = derived[key];
    }
  }
  form.chapter_file = n.recent_chapters?.[0]?.chapter_file || '';
}
async function submitNewSeries() {
  if (saving.value || !form.source_book_id) return;
  saving.value = true;
  dialogError.value = '';
  try {
    const data = await requestJson('/api/series/create', jsonPost(form));
    const createdId = data?.series?.series_id || form.series_id;
    resetDialog();
    if (createdId) selectSeries(createdId);
    emit('refresh-series');
  } catch (err) { dialogError.value = `建档失败：${err.message}`; }
  finally { saving.value = false; }
}
async function confirmDeleteSeries() {
  const s = currentSeries.value;
  if (!s) return;
  const ans = await requestDialog({ title: '删除漫画', message: `输入完整漫画名「${s.title}」确认移入回收站`, input: '完整漫画名', action: '移入回收站', danger: true });
  if (!ans || selectedSeriesId.value !== s.series_id) return;
  try {
    await requestJson(`/api/series/${encodeURIComponent(s.series_id)}/delete`, jsonPost({ confirm_title: ans }));
    if (selectedSeriesId.value === s.series_id) selectSeries(props.seriesList.find(item => item.series_id !== s.series_id)?.series_id || '');
    emit('refresh-series');
  } catch (err) { errorMsg.value = `删除失败：${err.message}`; }
}
function handleBack() { if (!mode.value) return false; closeDialog(); return true; }
defineExpose({ fetchState, selectSeries, handleBack });
watch(() => props.seriesList.map(s => s.series_id), (ids, previous) => {
  if (!selectedSeriesId.value || (previous?.includes(selectedSeriesId.value) && !ids.includes(selectedSeriesId.value))) selectSeries(ids[0] || '');
}, { immediate: true });
onBeforeUnmount(() => { ++stateSeq; ++dialogSeq; });
</script>

<style scoped>
.studio-view { height: 100%; overflow-y: auto; padding: 18px clamp(14px, 3vw, 36px) 40px; color: var(--text-main); overflow-wrap: anywhere; }
.studio-view > :not(dialog) { max-width: 1024px; margin: 0 auto 16px; }
.studio-head, .series-heading, .series-actions, .assignment, .assignment-actions, .index-head, .index-nav, .proof-nav, .review-strip, .manage > div { display: flex; align-items: center; gap: 12px; }
.studio-head { justify-content: space-between; border-bottom: 1px solid var(--ink-border); padding: 2px 0 18px; }
.series-heading { min-width: 0; }
.series-cover { flex: none; width: 54px; aspect-ratio: 3/4; object-fit: cover; border-radius: 3px 6px 6px 3px; }
.series-copy h2 { font-size: clamp(22px, 3.4vw, 33px); line-height: 1.25; }
.series-copy p, .index-head span, .volume-copy p, .volume-copy small, .note, .handoff span, .proof-nav span, .review-strip span { font-size: 14px; line-height: 1.6; color: var(--dialog-muted); }
.series-actions { flex: 0 1 300px; min-width: 0; }
.primary, .minor, .read-link { display: inline-flex; justify-content: center; align-items: center; gap: 6px; min-height: 44px; padding: 8px 14px; font: inherit; font-size: 14px; line-height: 1.4; border-radius: 9px; cursor: pointer; }
.primary { background: var(--dialog-accent); border: 1px solid var(--dialog-accent); color: #271a0e; font-weight: 700; }
.minor, .read-link { border: 1px solid var(--dialog-border); background: transparent; color: var(--text-main); }
.series-actions .minor { flex-shrink: 0; }
button:disabled { opacity: .55; cursor: default; }
.assignment { background: var(--bg-card); border-inline-start: 4px solid var(--gold); border-radius: 3px 12px 12px 3px; padding: clamp(14px, 2vw, 22px); justify-content: space-between; }
.assignment-body { min-width: 0; }
.assignment-body h3, .index-head h3 { font-size: 20px; line-height: 1.4; }
.assignment-body p { font-size: 14px; max-width: 60ch; line-height: 1.7; margin-top: 4px; }
.device-note { color: var(--dialog-muted); }
.assignment-actions { flex: none; align-items: stretch; flex-direction: column; gap: 6px; }
.handoff { margin-top: 12px; }
.index-head { justify-content: space-between; border-bottom: 1px solid var(--dialog-border); padding: 8px 0; }
.volume-list { list-style: none; }
.volume-list li { display: grid; grid-template-columns: 40px minmax(0, 1fr) auto; align-items: center; column-gap: 12px; padding: 13px 0; border-bottom: 1px solid var(--ink-border); }
.folio { color: var(--gold); text-align: center; font: 600 21px/1.3 Georgia, serif; font-variant-numeric: tabular-nums; }
.volume-copy h4 { font-size: 17px; }
.volume-copy p { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.volume-copy small { font-size: 12px; }
.volume-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.read-link { color: var(--gold-bright); }
.remake-btn { font-size: 13px; }
.preview-toolbar { display: flex; flex-wrap: wrap; gap: 8px; padding: 10px 10px 8px; justify-content: center; }
.preview-toggle { min-height: 36px; padding: 6px 12px; font-size: 13px; }
.preview-toggle[aria-pressed="true"] { border-color: var(--dialog-accent); color: var(--gold-bright); }
.preview-scrubber { padding: 10px 12px 4px; text-align: left; }
.preview-scrubber label { display: grid; gap: 6px; font-size: 13px; color: var(--dialog-muted); }
.preview-scrubber input[type="range"] { width: 100%; accent-color: var(--gold); }
.index-nav { justify-content: center; padding: 10px 0 0; font-size: 14px; }
.manage summary { cursor: pointer; color: var(--dialog-muted); font-size: 14px; padding: 12px 0; min-height: 44px; }
.danger, .warning { color: #ffc7b3; }
.warning { background: #382620; border-left: 3px solid #dc9c81; padding: 8px 12px; font-size: 14px; }
.studio-dialog { margin: auto; width: min(570px, calc(100% - 24px)); }
.series-form { display: grid; gap: 12px; }
.series-form label, .series-form .field { display: grid; gap: 4px; font-size: 14px; }
.manage > div { flex-wrap: wrap; }
.script-note { font-size: 14px; line-height: 1.7; color: var(--dialog-muted); }
.script-note summary { min-height: 44px; padding-block: 10px; cursor: pointer; }
.script-note p { white-space: pre-wrap; }
.script-note ol { padding-inline-start: 22px; }
.proof-sheet { margin: 0; text-align: center; background: var(--dialog-field); }
.proof-sheet img { display: block; width: 100%; height: auto; }
.proof-sheet figcaption { padding: 8px; font-size: 13px; }
.proof-sheet figcaption span { color: var(--gold-bright); margin-left: 8px; }
.proof-nav, .review-strip { justify-content: space-between; flex-wrap: wrap; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
@media (max-width: 760px) {
  .studio-head, .assignment { flex-direction: column; align-items: stretch; }
  .series-actions { flex: auto; }
  .assignment-actions { flex-direction: row; flex-wrap: wrap; }
  .assignment-actions > * { flex: 1 1 auto; }
  .studio-view { padding-bottom: calc(84px + env(safe-area-inset-bottom, 0px)); }
}
@media (max-width: 480px) {
  .series-cover { width: 44px; }
  .volume-list li { grid-template-columns: 26px minmax(0, 1fr) auto; column-gap: 8px; }
  .folio { font-size: 16px; }
  .read-link { padding-inline: 10px; }
  .studio-dialog { margin: auto auto max(10px, env(safe-area-inset-bottom)); max-height: 89dvh; }
}
</style>
