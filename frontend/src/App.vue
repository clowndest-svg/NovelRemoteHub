<template>
  <RequestDialog />
  <div class="app-layout">
    <!-- Left Ink-Wash Plum-Blossom Sidebar (Matching GPT UI Mockup) -->
    <aside v-if="!isFullscreenReader" class="sidebar">
      <div class="sidebar-artwork" :style="{ backgroundImage: `url(${assetUrl('/design-refs/sidebar_bg.png')})` }"></div>
      <div class="sidebar-scrim"></div>

      <div class="sidebar-inner">
        <div class="brand-box">
          <div class="brand-emblem font-serif-tang">唐</div>
          <div>
            <div class="brand-name font-serif-tang">唐漫阁</div>
            <div class="brand-sub">国风漫画 · 动态平台</div>
          </div>
        </div>

        <nav v-if="!authRequired && !bootError && !booting" class="nav-list" aria-label="主导航">
          <button class="nav-item" :class="{ active: activeTab === 'home' }" @click="goTab('home')">
            <Home :size="18" class="nav-svg" />
            <div>
              <div class="nav-zh">漫阁</div>
              <div class="nav-en">Comics</div>
            </div>
          </button>

          <button class="nav-item" :class="{ active: activeTab === 'bookshelf' }" @click="goTab('bookshelf')">
            <BookMarked :size="18" class="nav-svg" />
            <div>
              <div class="nav-zh">书架</div>
              <div class="nav-en">Bookshelf</div>
            </div>
          </button>

          <button class="nav-item" :class="{ active: activeTab === 'reader' }" @click="openDefaultReader">
            <Film :size="18" class="nav-svg" />
            <div>
              <div class="nav-zh">动态阅读</div>
              <div class="nav-en">Dynamic Reader</div>
            </div>
          </button>

          <button v-if="isAdmin" class="nav-item" :class="{ active: activeTab === 'studio' }" @click="goTab('studio')">
            <Sparkles :size="18" class="nav-svg" />
            <div>
              <div class="nav-zh">AI创作工坊</div>
              <div class="nav-en">Creation Studio</div>
            </div>
          </button>

          <button class="nav-item" :class="{ active: activeTab === 'novel' }" @click="openNovelHub">
            <BookOpen :size="18" class="nav-svg" />
            <div>
              <div class="nav-zh">小说中枢</div>
              <div class="nav-en">Novel Hub</div>
            </div>
          </button>
        </nav>

        <div class="sidebar-footer">
          <div class="sys-chip">
            <span class="dot" :class="{ online: health.local_db_healthy }"></span>
            <span>{{ connectionLabel }}</span>
          </div>
          <div class="ws-chip" title="JuQingChuangZuo 专属工作区">
            <Lock :size="12" />
            <span>JuQingChuangZuo</span>
          </div>
        </div>
      </div>
    </aside>

    <!-- Main Content Shell -->
    <div class="main-container">
      <!-- Top Header -->
      <header v-if="authRequired || activeTab !== 'reader'" class="top-header">
        <button type="button" class="mobile-brand-mini" aria-label="返回漫阁首页" @click="goTab('home')">
          <span class="m-emblem font-serif-tang">唐</span>
          <span class="m-title font-serif-tang">{{ mobileSectionTitle }}</span>
        </button>

        <nav v-if="!authRequired && !bootError && !booting" class="top-tabs" aria-label="栏目">
          <button class="top-tab" :aria-current="activeTab === 'home' ? 'page' : undefined" @click="goTab('home')">漫阁</button>
          <button class="top-tab" :aria-current="activeTab === 'bookshelf' ? 'page' : undefined" @click="goTab('bookshelf')">藏书阁</button>
          <button class="top-tab" @click="openDefaultReader">动态漫</button>
          <button v-if="isAdmin" class="top-tab" :aria-current="activeTab === 'studio' ? 'page' : undefined" @click="goTab('studio')">创作工坊</button>
          <button class="top-tab" :aria-current="activeTab === 'novel' ? 'page' : undefined" @click="openNovelHub">小说中枢</button>
        </nav>

        <div class="header-right">
          <button v-if="isAdmin" class="hdr-icon-btn" :title="retryCloudOnly ? '重试云端同步' : '同步工作区'" :disabled="syncBusy" @click="syncAll">
            <RefreshCw :size="16" />
          </button>

          <div v-if="isAdmin" class="notify-wrap">
            <button class="hdr-icon-btn" title="创作完成提醒" @click="toggleNotifyPanel">
              <Bell :size="16" />
              <span v-if="unreadCount > 0" class="unread-dot">{{ unreadCount }}</span>
            </button>

            <div v-if="showNotifyMenu" class="notify-dropdown">
              <div class="notify-head">
                <span>创作提醒与消息</span>
                <button class="read-all-btn" @click="markAllRead">全部已读</button>
              </div>
              <div v-if="notifications.length === 0" class="notify-empty">暂无新消息</div>
              <button
                v-for="n in notifications"
                :key="n.id"
                class="notify-item"
                :class="{ unread: !n.is_read }"
                @click="handleNotificationClick(n)"
              >
                <span class="notify-title">{{ n.title }}</span>
                <span class="notify-body">{{ n.body }}</span>
              </button>
            </div>
          </div>

          <button
            class="user-chip"
            :aria-label="authRequired ? '登录' : (currentUser.username + '的账户信息')"
            :title="authRequired ? '登录' : '个人信息'"
            @click="openAccountModal"
          >
            <span class="user-avatar font-serif-tang">{{ (currentUser.username || '唐').slice(0, 1).toUpperCase() }}</span>
            <span class="user-name">{{ currentUser.username || "未登录" }}</span>
          </button>
        </div>
      </header>

      <!-- Global Toast -->
      <div v-if="toastMsg" role="status" class="global-toast">{{ toastMsg }}</div>

      <!-- Active View -->
      <main class="view-body">
        <section v-if="booting" class="catalog-status" aria-live="polite">
          <BookOpen :size="30" aria-hidden="true" />
          <h2 class="font-serif-tang">正在连接唐漫阁…</h2>
        </section>

        <section v-else-if="bootError" class="catalog-status" role="alert">
          <BookOpen :size="30" aria-hidden="true" />
          <h2 class="font-serif-tang">{{ bootError }}</h2>
          <p>未能验证服务状态，你的登录凭证与阅读记录保持完好。</p>
          <button class="btn-gold" :disabled="bootRetrying" @click="retryBoot">
            {{ bootRetrying ? "正在重连…" : "重新连接服务" }}
          </button>
        </section>

        <div v-else-if="authRequired" class="auth-gate-card">
          <div class="auth-seal font-serif-tang">✦ 唐漫阁 × 智笔云枢 · 统一通行证 ✦</div>
          <h2 class="font-serif-tang">{{ registering ? "注册读者账号" : "登录唐漫阁" }}</h2>
          <p>用同一账号阅读小说和动态漫，同步你的阅读位置。</p>
          <form class="auth-form" @submit.prevent="submitUnifiedLogin">
            <input
              v-model.trim="loginForm.username"
              type="text"
              autocomplete="username"
              aria-label="用户名"
              required
              :placeholder="registering ? '用户名（2–32 位）' : '用户名'"
              class="auth-input"
            />
            <input
              v-model="loginForm.password"
              type="password"
              aria-label="密码"
              :autocomplete="registering ? 'new-password' : 'current-password'"
              :minlength="registering ? 8 : undefined"
              required
              :placeholder="registering ? '密码（至少 8 位）' : '请输入登录密码'"
              class="auth-input"
            />
            <div v-if="loginError" role="alert" class="auth-error">{{ loginError }}</div>
            <button type="submit" class="btn-gold" :disabled="loginBusy || loginCooldown > 0">
              {{ loginCooldown > 0 ? `请等待 ${loginCooldown}s…` : loginBusy ? "请稍候…" : registering ? "注册并进入" : "登录" }}
            </button>
          </form>
          <button type="button" class="btn-novel-link" :disabled="loginBusy" @click="registering = !registering; loginError = ''; loginForm.password = ''; if (registering) loginForm.username = ''">
            {{ registering ? "已有账号？去登录" : "注册账号" }}
          </button>
        </div>

        <section v-else-if="catalogNotice" class="catalog-status" aria-live="polite">
          <BookOpen :size="30" aria-hidden="true" />
          <h2 class="font-serif-tang">{{ catalogNotice }}</h2>
          <template v-if="catalogFailed">
            <p>未能取得完整目录，你的收藏和阅读记录没有改变。</p>
            <button class="btn-gold" @click="retryCatalog">重新加载目录</button>
          </template>
        </section>
        <template v-else>
        <HomeView
          v-if="activeTab === 'home'" ref="homeRef" :key="`${currentUser.username}:${sessionEpoch}`"
          :is-admin="isAdmin"
          :user-key="`${currentUser.username}:${sessionEpoch}`"
          :series-list="seriesList"
          @open-reader="openReader"
          @toggle-bookshelf="toggleBookshelf"
          @go-creation="activeTab = 'studio'"
        />
        <BookshelfView
          v-if="activeTab === 'bookshelf'"
          ref="bookshelfRef"
          :is-admin="isAdmin"
          :series-list="seriesList"
          :novels-list="novelsList"
          @open-reader="openReader"
          @open-novel="openNovelFromAny"
          @remove-from-shelf="removeFromShelf"
          @delete-novel="handleDeleteNovel"
          @delete-series="handleDeleteSeries"
        />
        <ReaderView
          :key="currentUser.username + ':' + readerTarget.seriesId"
          v-else-if="activeTab === 'reader'"
          ref="comicReaderRef"
          :is-admin="isAdmin"
          :series="selectedSeries"
          :novels-list="novelsList"
          :initial-volume="readerTarget.volumeNumber"
          :initial-page="readerTarget.pageNumber"
          @back-home="navigateBackFromReader"
          @auth-required="handleAuthRequired"
          @open-novel="openNovelFromAny"
          @progress-saved="updateResumePoint"
          @toggle-fullscreen="(v) => (isFullscreenReader = v)"
        />
        <CreationStudioView
          v-else-if="isAdmin && activeTab === 'studio'"
          ref="studioRef"
          :series-list="seriesList"
          @open-reader="openReader"
          @refresh-series="fetchSeries(); fetchNovels()"
        />
        <NovelHubView
          v-else-if="activeTab === 'novel'"
          ref="novelHubRef"
          :key="`${currentUser.username}:${sessionEpoch}`"
          :is-admin="isAdmin"
          :novels-catalog="novelsList"
          :initial-book-id="novelNavTarget.bookId"
          :initial-chapter-file="novelNavTarget.chapterFile"
          :navigation-id="novelNavTarget.seq"
          @open-studio="openStudioFromNovel"
          @open-comic-reader="openReader"
          @toggle-novel-bookshelf="toggleNovelBookshelf"
          @novel-progress-saved="updateNovelResumePoint"
          @auth-required="handleAuthRequired"
          @refresh-novels="fetchNovels"
          @refresh-series="fetchSeries"
          @toast="showToast"
        />
        </template>
      </main>
    </div>

    <!-- Mobile APK 5-Tab Bottom Navigation Bar (Matching ui_mobile_apk.png) -->
    <nav v-if="!authRequired && !bootError && !booting && !isFullscreenReader" class="mobile-bottom-nav" aria-label="主导航">
      <button class="m-nav-btn" :class="{ active: activeTab === 'novel' }" @click="openNovelHub">
        <BookOpen :size="18" />
        <span>小说</span>
      </button>
      <button class="m-nav-btn" :class="{ active: activeTab === 'home' }" @click="goTab('home')">
        <Home :size="18" />
        <span>漫阁</span>
      </button>
      <button class="m-nav-btn" :class="{ active: activeTab === 'reader' }" @click="openDefaultReader">
        <Film :size="18" />
        <span>动态漫</span>
      </button>
      <button class="m-nav-btn" :class="{ active: activeTab === 'bookshelf' }" @click="goTab('bookshelf')">
        <BookMarked :size="18" />
        <span>书架</span>
      </button>
      <button v-if="isAdmin" class="m-nav-btn" :class="{ active: activeTab === 'studio' }" @click="goTab('studio')">
        <Sparkles :size="18" />
        <span>工坊</span>
      </button>
    </nav>

    <!-- Volume Completion Celebration Modal -->
    <div v-if="isAdmin && popupNotice" class="modal-backdrop">
      <div class="modal-card" role="dialog" aria-modal="true" aria-label="创作完成提醒">
        <div class="modal-seal font-serif-tang">✦ 创作完成提醒 ✦</div>
        <h3 class="font-serif-tang">{{ popupNotice.title }}</h3>
        <p>{{ popupNotice.body }}</p>
        <div class="modal-actions">
          <button
            class="btn-gold"
            @click="handleNotificationClick(popupNotice)"
          >
            立即进入动态观看
          </button>
          <button
            class="btn-secondary"
            @click="
              activeTab = 'studio';
              dismissPopup();
            "
          >
            去创作下一卷
          </button>
          <button class="btn-secondary" @click="dismissPopup">稍后查看</button>
        </div>
      </div>
    </div>

    <div v-if="showAccountModal && !authRequired" class="modal-backdrop" @click.self="closeAccountModal">
      <div class="modal-card acct-modal" role="dialog" aria-modal="true" aria-labelledby="account-title">
        <h3 id="account-title" class="font-serif-tang">
          {{ { profile: "个人信息", switch: "切换账号", pwd: "修改密码", users: "账号管理" }[acctTab] }}
        </h3>

        <div v-if="acctTab === 'profile'" class="acct-profile">
          <div class="acct-identity">
            <span class="user-avatar font-serif-tang">{{ currentUser.username.slice(0, 1).toUpperCase() }}</span>
            <div>
              <strong class="acct-username">{{ currentUser.username }}</strong>
              <span class="acct-role">{{ isAdmin ? "管理员" : "读者" }}</span>
            </div>
          </div>
          <div class="acct-settings">
            <a href="#account-password" @click.prevent="setAccountTab('pwd')">修改密码</a>
            <a v-if="isAdmin" href="#account-users" @click.prevent="setAccountTab('users'); loadUsersList()">账号管理</a>
          </div>
          <div class="modal-actions">
            <button type="button" class="btn-gold" @click="setAccountTab('switch')">切换账号</button>
            <button type="button" class="btn-secondary" @click="doLogout">退出登录</button>
          </div>
        </div>

        <form v-else-if="acctTab === 'switch'" class="auth-form" @submit.prevent="submitSwitchAccount">
          <input v-model.trim="switchForm.username" type="text" required autocomplete="username" aria-label="目标账号" placeholder="输入目标账号" class="auth-input" />
          <input v-model="switchForm.password" type="password" required autocomplete="current-password" aria-label="目标账号密码" placeholder="输入该账号密码" class="auth-input" />
          <div v-if="acctError" class="auth-error">{{ acctError }}</div>
          <div class="modal-actions">
            <button type="submit" class="btn-gold" :disabled="switchBusy || acctCooldown > 0">
              {{ acctCooldown > 0 ? `请等待 ${acctCooldown}s…` : switchBusy ? "正在切换…" : "确认切换" }}
            </button>
            <button type="button" class="btn-secondary" :disabled="switchBusy" @click="setAccountTab('profile')">返回</button>
          </div>
        </form>

        <form v-else-if="acctTab === 'pwd'" class="auth-form" @submit.prevent="submitChangePassword">
          <input v-model="pwdForm.old_password" type="password" required placeholder="当前原密码" class="auth-input" />
          <input v-model="pwdForm.new_password" type="password" minlength="8" required placeholder="新密码（至少 8 位）" class="auth-input" />
          <div v-if="acctError" class="auth-error">{{ acctError }}</div>
          <div class="modal-actions">
            <button type="submit" class="btn-gold" :disabled="acctActionBusy">{{ acctActionBusy ? "正在保存…" : "保存新密码" }}</button>
            <button type="button" class="btn-secondary" :disabled="acctActionBusy" @click="setAccountTab('profile')">返回</button>
          </div>
        </form>

        <div v-else-if="acctTab === 'users'" class="auth-form">
          <div class="users-mini-list">
            <span v-for="u in usersList" :key="u.username" class="u-badge">
              {{ u.username }} ({{ u.role }})
            </span>
          </div>
          <form class="auth-form" @submit.prevent="submitRegisterUser">
            <input v-model.trim="regForm.username" type="text" required placeholder="新账号用户名 (2-32位)" class="auth-input" />
            <input v-model="regForm.password" type="password" minlength="8" required placeholder="初始密码（至少 8 位）" class="auth-input" />
            <div v-if="acctError" class="auth-error">{{ acctError }}</div>
            <div class="modal-actions">
              <button type="submit" class="btn-gold" :disabled="acctActionBusy || acctCooldown > 0">
                {{ acctCooldown > 0 ? `请等待 ${acctCooldown}s…` : acctActionBusy ? "正在创建…" : "创建新读者账号" }}
              </button>
              <button type="button" class="btn-secondary" :disabled="acctActionBusy" @click="setAccountTab('profile')">返回</button>
            </div>
          </form>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import RequestDialog from "./components/RequestDialog.vue";
import { Bell, BookMarked, BookOpen, Film, Home, Lock, RefreshCw, Sparkles } from "lucide-vue-next";
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import BookshelfView from "./components/BookshelfView.vue";
import CreationStudioView from "./components/CreationStudioView.vue";
import HomeView from "./components/HomeView.vue";
import NovelHubView from "./components/NovelHubView.vue";
import ReaderView from "./components/ReaderView.vue";
import { syncWorkspace } from "./utils/syncStatus";
import { soundEngine } from "./utils/soundEngine";
import {
  IS_CLOUD_WEB,
  apiFetch,
  assetUrl,
  authApiFetch,
  novelApiFetch,
  readCookie,
  safeStorage,
  writeSessionMarker
} from "./utils/urlBase";

const activeTab = ref("home");
const tabHistory = ref(["home"]);
let suppressTabPush = false;
const isFullscreenReader = ref(false);
const booting = ref(true);
const bootError = ref("");
const bootRetrying = ref(false);
const authRequired = ref(false);
const registering = ref(false);
const toastMsg = ref("");
const seriesList = ref([]);
const novelsList = ref([]);
const novelNavTarget = reactive({ bookId: "", chapterFile: "", seq: 0 });
const notifications = ref([]);
const showNotifyMenu = ref(false);
const popupNotice = ref(null);
const studioRef = ref(null);
const novelHubRef = ref(null);
const homeRef = ref(null);
const bookshelfRef = ref(null);
const comicReaderRef = ref(null);
const health = reactive({ ok: null, local_db_healthy: false });
const connectionLabel = computed(() => {
  if (health.ok === null) return "正在连接服务";
  if (!health.ok) return "服务暂时不可用";
  if (health.db_mode === "cloud_failover") return "正在使用云端备用库";
  if (!health.local_db_healthy) return "数据库暂时不可用";
  if (health.db_mode === "local_synced") return "本地与云端已同步";
  return health.is_cloud ? "云端书库已连接" : "本地书库已连接";
});
const currentUser = reactive({ username: "", role: "reader" });
const sessionEpoch = ref(0);
const isAdmin = computed(() => !authRequired.value && !bootError.value && (currentUser.username === "admin" || currentUser.role === "admin"));
const loginForm = reactive({ username: safeStorage.get("novel_username") || "admin", password: "" });
const loginBusy = ref(false);
const loginError = ref("");
const loginCooldown = ref(0);
let loginCooldownTimer = null;

// Unified Account Center Modal
const showAccountModal = ref(false);
const acctTab = ref("profile");
const switchBusy = ref(false);
const acctActionBusy = ref(false);
const acctError = ref("");
const acctCooldown = ref(0);
let acctCooldownTimer = null;
const switchForm = reactive({ username: "", password: "" });
const pwdForm = reactive({ old_password: "", new_password: "" });
const regForm = reactive({ username: "", password: "" });
const usersList = ref([]);

const mobileSectionTitle = computed(() => {
  const map = { home: "唐漫阁", novel: "小说中枢", bookshelf: "藏书阁", studio: "AI创作工坊", reader: "动态漫" };
  return map[activeTab.value] || "唐漫阁";
});

function showToast(msg) {
  toastMsg.value = msg;
  setTimeout(() => {
    if (toastMsg.value === msg) toastMsg.value = "";
  }, 3200);
}
const readerTarget = reactive({
  seriesId: "changan_fox",
  volumeNumber: 1,
  pageNumber: 1
});

let pollTimer = null;
let lastSeenNotifId = 0;
const syncBusy = ref(false);
const retryCloudOnly = ref(false);
const catalogState = reactive({ series: "idle", novels: "idle" });
const catalogSeq = { series: 0, novels: 0 };
const requiredLists = computed(() => ({ home: ["series"], bookshelf: ["series", "novels"], reader: ["series"] })[activeTab.value] || []);
const catalogFailed = computed(() => requiredLists.value.some(k => catalogState[k] === "error"));
const catalogNotice = computed(() => {
  if (catalogFailed.value) return "目录暂时不可用";
  if (requiredLists.value.some(k => ["idle", "loading"].includes(catalogState[k]))) return "正在读取目录…";
  return "";
});
function retryCatalog() {
  return Promise.all(requiredLists.value.map(k => k === "series" ? fetchSeries() : fetchNovels()));
}
function handleAuthRequired() {
  isFullscreenReader.value = false;
  authRequired.value = true;
  sessionEpoch.value += 1;
  resetCatalog();
}
function resetCatalog() {
  for (const k of ["series", "novels"]) { catalogSeq[k]++; catalogState[k] = "idle"; }
  seriesList.value = []; novelsList.value = [];
  retryCloudOnly.value = false; lastSeenNotifId = 0; showNotifyMenu.value = false;
}

const selectedSeries = computed(() => {
  return seriesList.value.find((s) => s.series_id === readerTarget.seriesId) || seriesList.value[0] || null;
});

const unreadCount = computed(() => notifications.value.filter((n) => !n.is_read).length);

function startCooldown(targetRef, seconds, assignTimer) {
  const initial = Math.max(1, Math.min(600, Math.ceil(Number(seconds) || 30)));
  targetRef.value = initial;
  const id = setInterval(() => {
    if (targetRef.value <= 1) {
      targetRef.value = 0;
      clearInterval(id);
    } else {
      targetRef.value -= 1;
    }
  }, 1000);
  assignTimer(id);
}

function formatApiFailure(res, data, fallbackMsg, onRateLimited) {
  if (res?.status === 429) {
    const retrySec = Math.max(
      1,
      Number(res.headers?.get?.("Retry-After")) || Number(data?.retry_after) || 30
    );
    onRateLimited?.(retrySec);
    return data?.error || data?.detail || `操作过于频繁，请在 ${retrySec} 秒后重试`;
  }
  if (res?.status === 503 && data?.code === "LOCAL_DB_UNAVAILABLE") {
    return data?.detail || "本机数据库暂不可用，当前写操作已被保护性拦截，请稍后重试";
  }
  return data?.error || data?.detail || fallbackMsg;
}

async function goTab(tab) {
  if (tab === activeTab.value) return;
  if (activeTab.value === 'reader' && await comicReaderRef.value?.flushReadingProgress?.() === false) {
    showToast('阅读进度尚未同步。请在阅读器重试，或按返回选择不保存离开。');
    return;
  }
  if (activeTab.value === 'novel' && await novelHubRef.value?.flushReadingProgress?.() === false) {
    showToast('小说阅读进度尚未同步，请检查登录状态或网络后重试。');
    return;
  }
  activeTab.value = tab;
}
function openNovelHub() { return goTab('novel'); }

function openNovelFromAny({ bookId, chapterFile = "" }) {
  isFullscreenReader.value = false;
  novelNavTarget.bookId = bookId || "";
  novelNavTarget.chapterFile = chapterFile || "";
  novelNavTarget.seq++;
  activeTab.value = "novel";
}

function openStudioFromNovel(seriesId) {
  if (!isAdmin.value) return;
  activeTab.value = "studio";
  fetchSeries().then(() => {
    if (studioRef.value && seriesId) {
      studioRef.value.selectSeries(seriesId);
    }
  });
}

function setAccountTab(tab) {
  acctError.value = "";
  switchForm.username = "";
  switchForm.password = "";
  pwdForm.old_password = "";
  pwdForm.new_password = "";
  regForm.password = "";
  acctTab.value = tab;
}

function openAccountModal() {
  if (authRequired.value) {
    document.querySelector(".auth-gate-card input")?.focus();
    return;
  }
  setAccountTab("profile");
  showAccountModal.value = true;
}

function closeAccountModal() {
  if (switchBusy.value) return;
  setAccountTab("profile");
  showAccountModal.value = false;
}

async function applySessionData(data, fallbackUser) {
  const uname = data?.username || fallbackUser || "";
  if (!uname && !data?.token) return;
  sessionEpoch.value += 1;
  currentUser.username = uname || "admin";
  currentUser.role = data?.role || (currentUser.username === "admin" ? "admin" : "reader");
  if (data?.token) {
    safeStorage.set("novel_token", data.token);
  }
  safeStorage.set("novel_username", currentUser.username);
  safeStorage.remove("tmg_logged_out");
  try {
    if (typeof document !== "undefined") {
      document.cookie = "tmg_logged_out=; path=/; max-age=0; SameSite=Lax";
    }
  } catch {}
  const marker =
    data?.session_marker ||
    data?.tmg_sid ||
    readCookie("tmg_sid") ||
    (data?.token ? `${currentUser.username}:${String(data.token).slice(-12)}` : `${currentUser.username}:${Date.now()}`);
  writeSessionMarker(marker);
}

async function fetchHealth() {
  try {
    const res = await apiFetch("/api/health");
    if (!res.ok) throw new Error("health unavailable");
    const data = await res.json();
    if (typeof data?.is_cloud === "boolean" && data.is_cloud !== IS_CLOUD_WEB) {
      console.warn("[TangManGe] Runtime is_cloud differs from static IS_CLOUD_WEB:", data.is_cloud, IS_CLOUD_WEB);
    }
    Object.assign(health, data);
  } catch { Object.assign(health, { ok: false, local_db_healthy: false }); }
}

async function fetchAuthMe({ isBoot = false } = {}) {
  try {
    const res = await apiFetch("/api/auth/me");
    if (res.status === 401) {
      authRequired.value = true;
      bootError.value = "";
      return "auth";
    }
    if (!res.ok) {
      if (isBoot) bootError.value = "服务暂时不可用，请稍后重连";
      return "error";
    }
    const data = await res.json();
    if (data.username) {
      currentUser.username = data.username;
      currentUser.role = data.role || (data.is_admin || data.username === "admin" ? "admin" : "reader");
      authRequired.value = false;
      bootError.value = "";
      if (!isAdmin.value && activeTab.value === "studio") activeTab.value = "home";
      safeStorage.set("novel_username", data.username);
      const sid = data.session_marker || data.tmg_sid || readCookie("tmg_sid");
      if (sid) writeSessionMarker(sid);
      return "ok";
    }
    if (isBoot) authRequired.value = true;
    return "auth";
  } catch {
    if (isBoot) bootError.value = "未能连接后台服务，请检查网络或服务状态";
    return "offline";
  }
}

async function retryBoot() {
  if (bootRetrying.value) return;
  bootRetrying.value = true;
  try {
    await fetchHealth();
    const state = await fetchAuthMe({ isBoot: true });
    if (state === "ok") {
      await Promise.all([fetchSeries(), fetchNovels(), fetchNotifications()]);
    }
  } finally {
    bootRetrying.value = false;
    booting.value = false;
  }
}

async function submitUnifiedLogin() {
  if (loginBusy.value || loginCooldown.value > 0) return;
  loginError.value = "";
  loginBusy.value = true;
  try {
    const res = await authApiFetch(registering.value ? "register" : "login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: loginForm.username || "admin",
        password: loginForm.password
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      loginError.value = formatApiFailure(res, data, "账号或密码错误", (sec) => {
        clearInterval(loginCooldownTimer);
        startCooldown(loginCooldown, sec, (id) => { loginCooldownTimer = id; });
      });
      return;
    }
    await applySessionData(data, loginForm.username);
    authRequired.value = false;
    bootError.value = "";
    registering.value = false;
    loginForm.password = "";
    await Promise.all([fetchAuthMe(), fetchSeries(), fetchNovels(), fetchNotifications()]);
    showToast(`欢迎回来，${currentUser.username}`);
  } catch {
    loginError.value = "网络异常，请检查服务连接";
  } finally {
    loginBusy.value = false;
  }
}

async function submitSwitchAccount() {
  if (switchBusy.value || acctCooldown.value > 0) return;
  switchBusy.value = true;
  try {
    acctError.value = "";
    await Promise.all([novelHubRef.value?.flushReadingProgress?.(), comicReaderRef.value?.flushReadingProgress?.()]);
    const res = await authApiFetch("login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: switchForm.username,
        password: switchForm.password
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      acctError.value = formatApiFailure(res, data, "账号或密码错误", (sec) => {
        clearInterval(acctCooldownTimer);
        startCooldown(acctCooldown, sec, (id) => { acctCooldownTimer = id; });
      });
      return;
    }
    activeTab.value = "home";
    await applySessionData(data, switchForm.username);
    resetCatalog();
    notifications.value = [];
    popupNotice.value = null;
    novelNavTarget.bookId = "";
    novelNavTarget.chapterFile = "";
    tabHistory.value = ["home"];
    switchForm.password = "";
    showAccountModal.value = false;
    authRequired.value = false;
    await Promise.all([fetchAuthMe(), fetchSeries(), fetchNovels(), fetchNotifications()]);
    showToast(`已切换账号为 ${currentUser.username}`);
  } catch {
    acctError.value = "网络异常，请检查服务连接";
  } finally {
    switchBusy.value = false;
  }
}

async function submitChangePassword() {
  if (acctActionBusy.value) return;
  acctError.value = "";
  acctActionBusy.value = true;
  try {
    const res = await authApiFetch("change_password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(pwdForm)
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      acctError.value = formatApiFailure(res, data, "修改密码失败");
      return;
    }
    pwdForm.old_password = "";
    pwdForm.new_password = "";
    showAccountModal.value = false;
    showToast("密码修改成功，请重新登录");
    await doLogout();
  } catch {
    acctError.value = "网络异常，请检查服务连接";
  } finally {
    acctActionBusy.value = false;
  }
}

async function loadUsersList() {
  try {
    const res = await authApiFetch("users");
    if (res.ok) {
      const data = await res.json();
      usersList.value = data.users || [];
    }
  } catch {}
}

async function submitRegisterUser() {
  if (acctActionBusy.value || acctCooldown.value > 0) return;
  acctError.value = "";
  acctActionBusy.value = true;
  try {
    const res = await authApiFetch("register_user", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(regForm)
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      acctError.value = formatApiFailure(res, data, "注册失败", (sec) => {
        clearInterval(acctCooldownTimer);
        startCooldown(acctCooldown, sec, (id) => { acctCooldownTimer = id; });
      });
      return;
    }
    regForm.username = "";
    regForm.password = "";
    await loadUsersList();
    showToast("新读者账号已写入统一数据库");
  } catch {
    acctError.value = "网络异常，请检查服务连接";
  } finally {
    acctActionBusy.value = false;
  }
}

async function doLogout() {
  await Promise.all([novelHubRef.value?.flushReadingProgress?.(), comicReaderRef.value?.flushReadingProgress?.()]);
  let serverCleared = false;
  try {
    const res = await authApiFetch("logout", { method: "POST" });
    serverCleared = res.ok;
  } catch {}
  safeStorage.remove("novel_token");
  writeSessionMarker("");
  safeStorage.set("tmg_logged_out", "1");
  try {
    if (typeof document !== "undefined") {
      document.cookie = "novel_token=; path=/; max-age=0; SameSite=Lax";
      document.cookie = "tmg_sid=; path=/; max-age=0; SameSite=Lax";
      document.cookie = "tmg_logged_out=1; path=/; max-age=604800; SameSite=Lax";
    }
  } catch {}
  showAccountModal.value = false;
  authRequired.value = true;
  bootError.value = "";
  isFullscreenReader.value = false;
  sessionEpoch.value += 1;
  currentUser.username = "";
  currentUser.role = "reader";
  activeTab.value = "home";
  novelNavTarget.bookId = "";
  novelNavTarget.chapterFile = "";
  tabHistory.value = ["home"];
  resetCatalog();
  notifications.value = [];
  popupNotice.value = null;
  if (!serverCleared) {
    showToast("已退出本地会话；由于网络未连通，服务端凭证将在联网后拦截失效");
  }
}

async function fetchCatalog(key, path, apply) {
  const seq = ++catalogSeq[key];
  if (catalogState[key] !== "ready") catalogState[key] = "loading";
  try {
    const res = await apiFetch(path);
    if (seq !== catalogSeq[key]) return;
    if (res.status === 401) { handleAuthRequired(); return; }
    if (!res.ok) throw new Error("catalog unavailable");
    const data = await res.json();
    if (seq !== catalogSeq[key]) return;
    apply(data);
    catalogState[key] = "ready";
  } catch {
    if (seq === catalogSeq[key]) catalogState[key] = "error";
  }
}
function fetchSeries() {
  return fetchCatalog("series", "/api/series", data => {
    if (!Array.isArray(data)) throw new Error("invalid catalog");
    seriesList.value = data;
  });
}
function fetchNovels() {
  return fetchCatalog("novels", "/api/novels", data => {
    if (!Array.isArray(data.novels)) throw new Error("invalid catalog");
    novelsList.value = data.novels;
  });
}
function updateResumePoint(point) {
  const series = seriesList.value.find(s => s.series_id === point?.series_id);
  if (series) Object.assign(series, { last_read_volume: point.volume_number, last_read_page: point.page_number, last_read_at: Date.now() / 1000 });
}
function updateNovelResumePoint(pos) {
  if (!pos?.book_id || !pos?.chapter_file) return;
  const novel = novelsList.value.find(n => n.book_id === pos.book_id);
  if (!novel) return;
  const nowSec = Date.now() / 1000;
  const prevMap = novel.chapter_progress_map || {};
  const prevChap = prevMap[pos.chapter_file] || {};
  const pct = Math.max(Number(prevChap.read_percent) || 0, Number(pos.read_percent) || 0);
  novel.last_read_chapter = pos.chapter_file;
  novel.last_read_percent = pct;
  novel.last_read_at = nowSec;
  novel.chapter_progress_map = {
    ...prevMap,
    [pos.chapter_file]: {
      ...prevChap,
      ...pos,
      read_percent: pct,
      updated_at: nowSec
    }
  };
}
async function syncAll() {
  if (!isAdmin.value || syncBusy.value) return;
  syncBusy.value = true;
  const user = currentUser.username;
  try {
    const result = await syncWorkspace(apiFetch, { cloudWeb: IS_CLOUD_WEB, retryCloudOnly: retryCloudOnly.value });
    if (currentUser.username !== user) return;
    retryCloudOnly.value = result.retryCloudOnly;
    showToast(result.message);
    await Promise.all([fetchHealth(), fetchSeries(), fetchNovels()]);
    studioRef.value?.fetchState();
  } finally { syncBusy.value = false; }
}

async function fetchNotifications() {
  if (!isAdmin.value) return;
  try {
    const res = await apiFetch("/api/notifications");
    if (res.status === 401) { handleAuthRequired(); return; }
    if (!res.ok) return;
    const list = await res.json();
    if (!Array.isArray(list)) return;
    notifications.value = list;
    const latestUnread = list.find((n) => !n.is_read);
    if (latestUnread && latestUnread.id > lastSeenNotifId) {
      lastSeenNotifId = latestUnread.id;
      const inImmersiveReading =
        activeTab.value === "reader" ||
        isFullscreenReader.value ||
        (activeTab.value === "novel" && Boolean(novelHubRef.value?.isReading?.()));
      if (inImmersiveReading) {
        showToast(`✦ ${latestUnread.title}`);
      } else {
        popupNotice.value = latestUnread;
        soundEngine.playCompletionFanfare();
      }
      fetchSeries();
      if (studioRef.value) studioRef.value.fetchState();
    }
  } catch {}
}

function openReader({ seriesId, volumeNumber, pageNumber }) {
  readerTarget.seriesId = seriesId || "changan_fox";
  readerTarget.volumeNumber = volumeNumber || 1;
  readerTarget.pageNumber = pageNumber || 1;
  activeTab.value = "reader";
}

function openDefaultReader() {
  const s = selectedSeries.value;
  if (!s) { activeTab.value = "home"; showToast("暂无可阅读的作品"); return; }
  openReader({
    seriesId: s.series_id,
    volumeNumber: s?.last_read_volume || 1,
    pageNumber: s?.last_read_page || 1
  });
}

const pendingShelf = new Set();
async function changeShelf(path, method, refresh, title = "作品") {
  if (pendingShelf.has(path)) return;
  pendingShelf.add(path);
  try {
    const res = await apiFetch(path, { method });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error("shelf unavailable");
    await refresh();
    if (method === "POST") showToast(`${title}已${data.in_bookshelf ? '加入' : '移出'}书架`);
    return true;
  } catch { return false; }
  finally { pendingShelf.delete(path); }
}
async function toggleBookshelf(seriesId) {
  const ok = await changeShelf(`/api/bookshelf/${encodeURIComponent(seriesId)}/toggle`, "POST", fetchSeries);
  if (ok === false) showToast("未能更新漫画收藏，请刷新后重试。");
}
async function toggleNovelBookshelf(bookId) {
  const ok = await changeShelf(`/api/novels/${encodeURIComponent(bookId)}/bookshelf/toggle`, "POST", fetchNovels);
  if (ok === false) showToast("未能更新小说收藏，请刷新后重试。");
}
async function removeFromShelf({ bookId, seriesId }) {
  const jobs = [];
  if (bookId) jobs.push(changeShelf(`/api/novels/${encodeURIComponent(bookId)}/bookshelf`, "DELETE", fetchNovels));
  if (seriesId) jobs.push(changeShelf(`/api/bookshelf/${encodeURIComponent(seriesId)}`, "DELETE", fetchSeries));
  const result = await Promise.all(jobs);
  if (result.length) showToast(result.every(v => v === true) ? "已移出书架，阅读记录保留。" : "收藏未全部更新，请刷新后重试。");
}

const deletingBusy = ref(false);
async function handleDeleteNovel({ bookId, confirmTitle }) {
  if (!bookId || !confirmTitle || deletingBusy.value) return;
  deletingBusy.value = true;
  try {
    const res = await novelApiFetch("/delete_book", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ book_id: bookId, confirm_title: confirmTitle })
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok) {
      await Promise.all([fetchNovels(), fetchSeries()]);
      showToast(data.message || `《${bookId}》已移入回收站`);
    } else {
      showToast(formatApiFailure(res, data, "删除小说失败"));
    }
  } catch {
    showToast("网络异常，未能删除小说");
  } finally {
    deletingBusy.value = false;
  }
}

async function handleDeleteSeries({ seriesId, confirmTitle }) {
  if (!seriesId || !confirmTitle || deletingBusy.value) return;
  deletingBusy.value = true;
  try {
    const res = await apiFetch(`/api/series/${encodeURIComponent(seriesId)}/delete`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm_title: confirmTitle })
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok) {
      await Promise.all([fetchSeries(), fetchNovels()]);
      showToast(data.message || "漫画剧集已移入回收站");
    } else {
      showToast(formatApiFailure(res, data, "删除漫画失败"));
    }
  } catch {
    showToast("网络异常，未能删除漫画");
  } finally {
    deletingBusy.value = false;
  }
}

function toggleNotifyPanel() {
  showNotifyMenu.value = !showNotifyMenu.value;
}

async function markRead(path) {
  try {
    const res = await apiFetch(path, { method: "POST" });
    if (!res.ok) throw new Error("notification unavailable");
    await fetchNotifications();
  } catch { showToast("已读状态未更新，请重试。"); }
}
function markAllRead() { return markRead("/api/notifications/read-all"); }
function handleNotificationClick(n) {
  showNotifyMenu.value = false;
  dismissPopup();
  if (n.series_id && n.volume_number) openReader({ seriesId: n.series_id, volumeNumber: n.volume_number, pageNumber: 1 });
  if (!n.is_read) markRead(`/api/notifications/${n.id}/read`);
}
function dismissPopup() { popupNotice.value = null; }

function onWindowMessage(e) {
  if (typeof window !== "undefined" && e?.origin !== window.location.origin) return;
  if (isAdmin.value && e?.data?.type === "tmg-open-studio") {
    activeTab.value = "studio";
    fetchSeries().then(() => {
      if (studioRef.value && e.data.seriesId) {
        studioRef.value.selectSeries(e.data.seriesId);
      }
    });
  }
}

function navigateBackFromReader() {
  isFullscreenReader.value = false;
  if (tabHistory.value.length > 1) {
    tabHistory.value.pop();
    const prev = tabHistory.value[tabHistory.value.length - 1] || "home";
    suppressTabPush = true;
    activeTab.value = prev === "reader" ? "home" : prev;
  } else {
    activeTab.value = "home";
  }
}

function handleNativeBack() {
  const dialog = [...document.querySelectorAll(".tm-dialog[open]")].at(-1);
  if (dialog) {
    dialog.dispatchEvent(new Event("cancel", { cancelable: true }));
    return true;
  }
  if (showAccountModal.value) {
    if (!switchBusy.value) {
      if (acctTab.value === "profile") closeAccountModal();
      else setAccountTab("profile");
    }
    return true;
  }
  if (popupNotice.value) {
    dismissPopup();
    return true;
  }
  if (showNotifyMenu.value) {
    showNotifyMenu.value = false;
    return true;
  }
  if (activeTab.value === "home" && homeRef.value?.handleBack?.()) return true;
  if (activeTab.value === "studio" && studioRef.value?.handleBack?.()) return true;
  if (activeTab.value === "novel" && novelHubRef.value?.handleBack?.()) {
    return true;
  }
  if (activeTab.value === "bookshelf" && bookshelfRef.value?.handleBack?.()) {
    return true;
  }
  if (activeTab.value === "reader" && comicReaderRef.value?.handleBack?.()) {
    return true;
  }
  if (tabHistory.value.length > 1) {
    tabHistory.value.pop();
    const prevTab = tabHistory.value[tabHistory.value.length - 1] || "home";
    suppressTabPush = true;
    isFullscreenReader.value = false;
    activeTab.value = prevTab;
    return true;
  }
  if (activeTab.value !== "home") {
    suppressTabPush = true;
    tabHistory.value = ["home"];
    isFullscreenReader.value = false;
    activeTab.value = "home";
    return true;
  }
  return false;
}

watch(activeTab, (nv) => {
  if (suppressTabPush) {
    suppressTabPush = false;
    return;
  }
  const top = tabHistory.value[tabHistory.value.length - 1];
  if (top !== nv) {
    tabHistory.value.push(nv);
    if (tabHistory.value.length > 24) tabHistory.value.shift();
  }
});

function onOverlayEscape(event) {
  if (event.key !== "Escape" || event.defaultPrevented || document.querySelector(".tm-dialog[open]")) return;
  if (!document.querySelector(".modal-backdrop, .nh-modal-mask, .chooser-backdrop")) return;
  event.preventDefault();
  handleNativeBack();
}

function runScheduledPoll() {
  if (authRequired.value || bootError.value || booting.value) return;
  if (typeof document !== "undefined" && document.hidden) return;
  fetchNotifications();
  if (activeTab.value === "studio" && studioRef.value) {
    studioRef.value.fetchState();
    fetchSeries();
  }
}

function onVisibilityChange() {
  if (typeof document !== "undefined" && !document.hidden) {
    runScheduledPoll();
  }
}

onMounted(async () => {
  window.__handleNativeBack = handleNativeBack;
  window.addEventListener("keydown", onOverlayEscape);
  window.showToast = showToast;
  const params = new URLSearchParams(window.location.search);
  const qTab = params.get("tab");
  const qSeries = params.get("series");
  if (qTab && ["home", "bookshelf", "reader", "studio"].includes(qTab)) {
    activeTab.value = qTab;
  }
  window.addEventListener("message", onWindowMessage);
  if (typeof document !== "undefined") {
    document.addEventListener("visibilitychange", onVisibilityChange);
  }

  try {
    const [, authState] = await Promise.all([fetchHealth(), fetchAuthMe({ isBoot: true })]);
    if (authState === "ok") {
      await Promise.all([fetchSeries(), fetchNovels(), fetchNotifications()]);
    }
  } finally {
    booting.value = false;
  }
  if (qSeries && studioRef.value) {
    studioRef.value.selectSeries(qSeries);
  }
  pollTimer = setInterval(runScheduledPoll, 4000);
});

onBeforeUnmount(() => {
  clearInterval(pollTimer);
  clearInterval(loginCooldownTimer);
  clearInterval(acctCooldownTimer);
  window.removeEventListener("message", onWindowMessage);
  window.removeEventListener("keydown", onOverlayEscape);
  if (typeof document !== "undefined") {
    document.removeEventListener("visibilitychange", onVisibilityChange);
  }
  if (window.__handleNativeBack === handleNativeBack) delete window.__handleNativeBack;
});
</script>

<style scoped>
.app-layout {
  display: flex;
  width: 100%;
  height: 100%;
  background: #0f0d0b;
}

.sidebar {
  position: relative;
  width: 218px;
  flex-shrink: 0;
  border-right: 1px solid rgba(216, 177, 110, 0.22);
  overflow: hidden;
  background: #14100d;
}

.sidebar-artwork {
  position: absolute;
  inset: 0;
  background-size: cover;
  background-position: center;
  opacity: 0.72;
  pointer-events: none;
}

.sidebar-scrim {
  position: absolute;
  inset: 0;
  background: linear-gradient(180deg, rgba(16, 13, 10, 0.55) 0%, rgba(16, 13, 10, 0.85) 36%, rgba(16, 13, 10, 0.78) 65%, rgba(16, 13, 10, 0.38) 100%);
  pointer-events: none;
}

.sidebar-inner {
  position: relative;
  z-index: 2;
  height: 100%;
  display: flex;
  flex-direction: column;
  padding: 18px 14px;
}

.brand-box {
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 4px 6px 18px;
  border-bottom: 1px solid rgba(216, 177, 110, 0.18);
}

.brand-emblem {
  width: 38px;
  height: 38px;
  border-radius: 10px;
  background: linear-gradient(135deg, #f3d79e, #b88135);
  color: #1a1209;
  font-size: 20px;
  font-weight: 900;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 4px 18px rgba(216, 177, 110, 0.42);
}

.brand-name {
  font-size: 20px;
  font-weight: 700;
  color: #fff2da;
  letter-spacing: 2px;
}

.brand-sub {
  font-size: 10.5px;
  color: #c7b59a;
}

.nav-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 20px;
  flex: 1;
}

.nav-item {
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 13px;
  border-radius: 12px;
  border: 1px solid transparent;
  background: transparent;
  color: #d7c8b2;
  text-align: left;
  transition: all 0.22s ease;
}

.nav-item:hover {
  background: rgba(216, 177, 110, 0.1);
  color: #fff4df;
}

.nav-item.active {
  background: linear-gradient(90deg, rgba(216, 177, 110, 0.28) 0%, rgba(216, 177, 110, 0.08) 100%);
  border-color: rgba(242, 206, 138, 0.68);
  color: #fff2d6;
  box-shadow: 0 0 22px rgba(216, 177, 110, 0.2), inset 0 0 12px rgba(216, 177, 110, 0.14);
}

.nav-svg {
  color: #e6c280;
  flex-shrink: 0;
}

.nav-zh {
  font-size: 13.5px;
  font-weight: 600;
}

.nav-en {
  font-size: 10px;
  color: #a6957f;
}

.sidebar-footer {
  padding-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.sys-chip,
.ws-chip {
  font-size: 11px;
  color: #e2d3bc;
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 5px 9px;
  border-radius: 8px;
  background: rgba(14, 11, 8, 0.72);
  backdrop-filter: blur(6px);
  border: 1px solid rgba(216, 177, 110, 0.18);
}

.dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #e2a23b;
}
.dot.online {
  background: #4cd480;
  box-shadow: 0 0 8px #4cd480;
}

.main-container {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  height: 100%;
}

.top-header {
  height: 58px;
  padding: 0 26px;
  border-bottom: 1px solid rgba(216, 177, 110, 0.16);
  background: rgba(20, 16, 13, 0.96);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
}

.top-tabs {
  display: flex;
  gap: 22px;
}

.top-tab {
  background: none;
  border: 0;
  font-family: inherit;
  white-space: nowrap;
  cursor: pointer;
  font-size: 13.5px;
  color: #a39480;
  padding: 6px 0;
  border-bottom: 2px solid transparent;
  transition: color 0.2s;
}
.top-tab:hover {
  color: #f3e5cc;
}
.top-tab[aria-current="page"] {
  color: #ffe8bd;
  font-weight: 700;
  border-bottom-color: #d8b16e;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 10px;
}

.notify-wrap {
  position: relative;
}

.hdr-icon-btn {
  cursor: pointer;
  position: relative;
  width: 35px;
  height: 35px;
  border-radius: 50%;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid rgba(216, 177, 110, 0.24);
  color: #e9d2a8;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.2s;
}
.hdr-icon-btn:hover {
  background: rgba(216, 177, 110, 0.16);
  border-color: rgba(216, 177, 110, 0.55);
}

.unread-dot {
  position: absolute;
  top: -4px;
  right: -4px;
  min-width: 17px;
  height: 17px;
  border-radius: 999px;
  background: #c83228;
  color: #fff;
  font-size: 10.5px;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
}

.notify-dropdown {
  position: absolute;
  top: 44px;
  right: 0;
  width: 330px;
  background: #1b1612;
  border: 1px solid rgba(216, 177, 110, 0.42);
  border-radius: 14px;
  box-shadow: 0 20px 44px rgba(0, 0, 0, 0.72);
  z-index: 60;
  overflow: hidden;
}

.notify-head {
  padding: 11px 14px;
  border-bottom: 1px solid rgba(216, 177, 110, 0.16);
  display: flex;
  justify-content: space-between;
  font-size: 13px;
  color: #f4d9a3;
}

.read-all-btn {
  cursor: pointer;
  background: none;
  border: none;
  color: #bda88a;
  font-size: 12px;
}

.notify-empty {
  padding: 20px;
  text-align: center;
  font-size: 12.5px;
  color: #8f806d;
}

.notify-item {
  display: grid; width: 100%; text-align: left; background: none; border: 0;
  cursor: pointer;
  padding: 10px 14px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.04);
}
.notify-item.unread {
  background: rgba(216, 177, 110, 0.09);
}
.notify-title {
  font-size: 13px;
  font-weight: 700;
  color: #ffe8bd;
}
.notify-body {
  margin-top: 3px;
  font-size: 12px;
  color: #b7a893;
}

.user-avatar {
  width: 35px;
  height: 35px;
  border-radius: 50%;
  background: linear-gradient(135deg, #ebd097, #9c6821);
  color: #19120a;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1px solid rgba(255, 232, 184, 0.45);
}

.catalog-status { display: grid; justify-items: center; align-content: center; height: 100%; gap: 14px; padding: 24px; text-align: center; color: var(--gold-bright); }
.catalog-status p { color: var(--text-main); }
.mobile-brand-mini { background: none; border: 0; }
.header-right { margin-left: auto; }
.view-body {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.modal-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.75);
  backdrop-filter: blur(6px);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 100;
}

.modal-card {
  width: 460px;
  background: linear-gradient(180deg, #241d16 0%, #15110d 100%);
  border: 1px solid rgba(216, 177, 110, 0.58);
  border-radius: 18px;
  padding: 28px;
  text-align: center;
  box-shadow: 0 28px 65px rgba(0, 0, 0, 0.85);
}

.modal-seal {
  font-size: 13px;
  color: #f4d9a3;
  margin-bottom: 10px;
}

.modal-card h3 {
  font-size: 24px;
  color: #fff3dd;
  margin-bottom: 10px;
}

.modal-card p {
  font-size: 13.5px;
  line-height: 1.65;
  color: #d6c8b4;
  margin-bottom: 22px;
}

.modal-actions {
  display: flex;
  justify-content: center;
  gap: 12px;
}

.btn-gold {
  cursor: pointer;
  padding: 10px 22px;
  border-radius: 999px;
  border: none;
  background: linear-gradient(135deg, #f1d59c, #c49042);
  color: #1b140b;
  font-weight: 700;
}

.btn-secondary {
  cursor: pointer;
  padding: 10px 18px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid rgba(216, 177, 110, 0.35);
  color: #f0d7a6;
}

.novel-iframe {
  width: 100%;
  height: 100%;
  border: none;
  background: #0f0d0b;
}

.auth-gate-card {
  max-width: 440px;
  margin: 60px auto;
  padding: 32px 26px;
  border-radius: 18px;
  background: linear-gradient(180deg, #1d1712 0%, #14100d 100%);
  border: 1px solid rgba(216, 177, 110, 0.45);
  box-shadow: 0 20px 60px rgba(0, 0, 0, 0.72), 0 0 28px rgba(216, 177, 110, 0.14);
  text-align: center;
  display: flex;
  flex-direction: column;
  gap: 14px;
  align-items: center;
}
.auth-seal {
  font-size: 13px;
  color: #f4d9a3;
}
.auth-gate-card p {
  font-size: 13px;
  color: #bcae99;
  line-height: 1.6;
}
.auth-form {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.auth-input {
  width: 100%;
  padding: 11px 14px;
  border-radius: 10px;
  background: rgba(15, 13, 11, 0.85);
  border: 1px solid rgba(216, 177, 110, 0.35);
  color: #f6ebd9;
  font-size: 14px;
  outline: none;
}
.auth-input:focus {
  border-color: #f5dda9;
}
.auth-error {
  font-size: 12px;
  color: #fca5a5;
}
.btn-novel-link {
  border: 0;
  background: transparent;
  cursor: pointer;
  font-size: 12px;
  color: #d8b16e;
  text-decoration: underline;
  margin-top: 4px;
}
.user-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 10px 3px 4px;
  border-radius: 999px;
  border: 1px solid rgba(216, 177, 110, 0.3);
  background: rgba(216, 177, 110, 0.08);
}
.user-name {
  font-size: 12px;
  color: #efe1c6;
  max-width: 72px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.btn-logout-mini {
  cursor: pointer;
  background: none;
  border: none;
  color: #b9a487;
  font-size: 11px;
  padding: 2px 4px;
}
.btn-logout-mini:hover {
  color: #fca5a5;
}

.mobile-brand-mini,
.mobile-bottom-nav {
  display: none;
}

.global-toast {
  position: fixed;
  top: 66px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 2000;
  padding: 8px 18px;
  border-radius: 999px;
  background: rgba(24, 18, 12, 0.96);
  border: 1px solid rgba(242, 206, 138, 0.65);
  color: #ffe8bd;
  font-size: 12.5px;
  box-shadow: 0 10px 30px rgba(0, 0, 0, 0.72);
}

.acct-modal {
  max-width: 430px;
}
.acct-profile {
  display: grid;
  gap: 16px;
}
.acct-identity {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px;
  border: 1px solid rgba(216, 177, 110, 0.25);
  border-radius: 12px;
  text-align: left;
}
.acct-identity > div {
  min-width: 0;
}
.acct-identity .user-avatar {
  flex-shrink: 0;
}
.acct-username,
.acct-role {
  display: block;
}
.acct-username {
  overflow-wrap: anywhere;
}
.acct-role {
  margin-top: 4px;
  color: #c5b299;
  font-size: 12px;
}
.acct-settings {
  display: flex;
  justify-content: center;
  flex-wrap: wrap;
  gap: 16px;
}
.acct-settings a {
  color: #d8b16e;
  font-size: 12px;
  text-underline-offset: 3px;
}
.users-mini-list {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  justify-content: center;
}
.u-badge {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 6px;
  background: rgba(216, 177, 110, 0.14);
  color: #edd09a;
}

@media (max-width: 768px) {
  .app-layout { flex-direction: column; height: 100%; height: 100dvh; padding: env(safe-area-inset-top, 0px) env(safe-area-inset-right, 0px) 0 env(safe-area-inset-left, 0px); }
  .main-container { height: auto; min-height: 0; }
  .hdr-icon-btn, .user-chip { min-height: 44px; min-width: 44px; }
  .modal-card { max-height: 85dvh; overflow-y: auto; }
  .notify-dropdown { position: fixed; inset: calc(50px + env(safe-area-inset-top, 0px)) 8px auto auto; width: min(330px, calc(100vw - 16px)); max-height: 65dvh; overflow-y: auto; }
  .sidebar,
  .top-tabs,
  .user-name {
    display: none;
  }
  .top-header {
    padding: 0 12px;
    height: 50px;
    gap: 8px;
  }
  .mobile-brand-mini {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .m-emblem {
    width: 28px;
    height: 28px;
    border-radius: 8px;
    background: linear-gradient(135deg, #f3d79e, #b88135);
    color: #1a1209;
    font-size: 15px;
    font-weight: 900;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }
  .m-title {
    font-size: 16px;
    font-weight: 700;
    color: #fff2da;
    white-space: nowrap;
  }
  .user-chip {
    padding: 2px;
  }
  .mobile-bottom-nav {
    flex: none;
    height: calc(57px + env(safe-area-inset-bottom, 0px));
    background: rgba(16, 13, 10, 0.97);
    backdrop-filter: blur(14px);
    border-top: 1px solid rgba(216, 177, 110, 0.34);
    display: flex;
    align-items: center;
    justify-content: space-around;
    z-index: 80;
    padding-bottom: env(safe-area-inset-bottom);
  }
  .m-nav-btn {
    cursor: pointer;
    background: none;
    border: none;
    color: #9e907c;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 3px;
    font-size: 11px;
    min-width: 44px; min-height: 44px; justify-content: center;
    padding: 4px 8px;
  }
  .m-nav-btn.active {
    color: #f5dda9;
    font-weight: 700;
  }
}
</style>
