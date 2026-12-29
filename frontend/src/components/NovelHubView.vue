<template>
  <div class="novel-hub-view">
    <!-- Top Book Hero Card (Fixed 3:4 Cover + Complete Action Toolbar) -->
    <section class="novel-hero-card">
      <div class="nh-book-select-row">
        <span class="nh-badge font-serif-tang">{{ isAdmin ? "智笔云枢 · 创作与发布" : "小说阅读" }}</span>
        <ThemeChoice v-model="selectedBookId" label="选择小说" :options="books.map(b => ({value:b.id || b.title, label:b.title, detail:(b.chapter_count || 0) + ' 章'}))" @change="onBookChange()" />
        <div class="nh-quick-pills">
          <button class="nh-icon-pill" @click="showBookHall = true">📚 书架大厅</button>
          <template v-if="isAdmin">
          <button class="nh-icon-pill" @click="openCreateBook">+ 构思新书</button>
          <button class="nh-icon-pill" @click="openEditBook">✏️ 资料/封面</button>
          <button class="nh-icon-pill" @click="openTasksModal">📊 任务看板 ({{ activeTasks.length }})</button>
          <button class="nh-icon-pill" @click="openAutoWriteModal">🤖 自动连更</button>
          <button class="nh-icon-pill" @click="openSettingsModal">⚙️ 系统设置</button>
          <button class="nh-icon-pill" @click="showGuideModal = true">📖 SOP指南</button>
          </template>
        </div>
      </div>

      <div v-if="activeBook" class="nh-hero-body">
        <div class="nh-cover-wrap nh-book-cloth">
          <span class="nh-cloth-name font-serif-tang" aria-hidden="true">{{ activeBook.title }}</span>
          <img
            :key="(activeBook.id || activeBook.title) + '_' + coverVersion"
            :src="coverSrc(activeBook)"
            alt=""
            @error="hideBrokenCover"
          />
        </div>

        <div class="nh-book-meta">
          <div class="nh-title-line">
            <h2 class="font-serif-tang">《{{ activeBook.title }}》</h2>
            <span v-if="linkedComicForBook" class="nh-linked-tag" @click="openLinkedComic">
              🎬 已关联动态漫 · 点击看漫 ›
            </span>
          </div>

          <div class="nh-tags-row">
            <span v-for="t in parseTags(activeBook.genre)" :key="t" class="nh-tag">{{ t }}</span>
            <span class="nh-tag type-tag">{{ novelTypeLabel(activeBook.novel_type) }}</span>
          </div>

          <div class="nh-stats-line">
            <span>作者：{{ activeBook.author || '作者' }}</span>
            <span>·</span>
            <span>正文章节：{{ chapters.length || activeBook.chapter_count || 0 }} 章</span>
            <span v-if="activeBook.word_count">· {{ formatWords(activeBook.word_count) }}</span>
          </div>

          <p v-if="activeBook.description" class="nh-desc">{{ activeBook.description }}</p>

          <!-- Chapter Progress Bar -->
          <div v-if="isAdmin" class="nh-progress-wrap">
            <div class="nh-progress-label">
              <span>📖 创作进度：共 {{ chapters.length }} 章</span>
              <span>{{ activeBook.word_count ? formatWords(activeBook.word_count) : '连载中' }}</span>
            </div>
            <div class="nh-progress-track">
              <div class="nh-progress-fill" :style="{ width: chapters.length > 0 ? Math.min(100, Math.max(18, chapters.length * 2)) + '%' : '10%' }"></div>
            </div>
          </div>

          <!-- Primary CTA Row -->
          <div class="nh-cta-row">
            <button v-if="isAdmin" class="btn-adapt-gold" :disabled="adapting" @click="adaptBookToComic">
              <Sparkles :size="15" />
              <span>{{ adapting ? '正在入库建档...' : linkedComicForBook ? '前往唐漫阁制作 / 看联动漫 →' : '✨ 一键漫改 · 导入唐漫阁' }}</span>
            </button>
            <button v-if="chapters.length > 0" class="btn-read-outline" @click="resumeReading">
              <BookOpen :size="15" />
              <span>{{ lastReadFile ? "继续阅读" : "开始阅读" }}</span>
            </button>
            <button class="btn-read-outline" @click="toggleActiveBookShelf">
              <span>{{ isActiveInBookshelf ? '★ 已在书架' : '☆ 加入书架' }}</span>
            </button>
            <button v-if="isAdmin" class="btn-read-outline" @click="triggerSyncNow">
              <RefreshCw :size="14" />
              <span>{{ syncingNow ? '同步中...' : '☁️ 立即双向同步' }}</span>
            </button>
          </div>
        </div>
      </div>

      <!-- 5-Tile Clean Action Bar -->
      <div v-if="isAdmin" class="nh-tiles-grid">
        <button class="nh-tile" :class="{ active: subPanel === 'chapters' }" @click="subPanel = 'chapters'">
          <div class="nh-tile-ico"><ListOrdered :size="18" /></div>
          <span>章节与正文</span>
        </button>
        <button class="nh-tile" :class="{ active: subPanel === 'ai' }" @click="subPanel = 'ai'; loadAiPanelData()">
          <div class="nh-tile-ico"><Wand2 :size="18" /></div>
          <span>AI 创作调度</span>
        </button>
        <button class="nh-tile" :class="{ active: subPanel === 'settings' }" @click="subPanel = 'settings'; loadSettings()">
          <div class="nh-tile-ico"><ScrollText :size="18" /></div>
          <span>设定大典</span>
        </button>
        <button class="nh-tile" :class="{ active: subPanel === 'tomato' }" @click="subPanel = 'tomato'; initTomatoPanel()">
          <div class="nh-tile-ico"><CheckCircle2 :size="18" /></div>
          <span>番茄智审/发布</span>
        </button>
        <button class="nh-tile" :class="{ active: subPanel === 'extras' }" @click="subPanel = 'extras'; initExtrasPanel()">
          <div class="nh-tile-ico"><ImageIcon :size="18" /></div>
          <span>互动/插画库</span>
        </button>
      </div>
    </section>

    <!-- Panel 1: Chapters & Volumes Structure -->
    <section v-if="subPanel === 'chapters'" class="nh-panel">
      <div class="nh-panel-head">
        <div>
          <h3 class="font-serif-tang">作品结构与分卷目录</h3>
          <span class="nh-panel-sub">{{ isAdmin ? "点击章节可阅读、编辑和审校" : "点击章节开始阅读" }}</span>
        </div>
        <div class="nh-head-right">
          <div class="nh-search-mini">
            <Search :size="14" />
            <input v-model="chapterFilter" placeholder="搜索章节..." />
          </div>
          <button v-if="isAdmin" class="nh-icon-pill gold" @click="showCreateChapter = true">+ 新建/写章</button>
        </div>
      </div>

      <div v-if="loadingChapters" class="nh-empty" role="status">正在载入章节目录...</div>
      <div v-else-if="catalogError" class="nh-empty" role="alert">
        {{ catalogError }} <button type="button" class="nh-icon-pill" @click="loadChapters">重试</button>
      </div>
      <div v-else-if="filteredVolumes.length === 0" class="nh-empty">
        {{ chapterFilter.trim() ? "没有匹配的章节，请更换关键词" : isAdmin ? "暂无正文，可新建章节或前往 AI 创作调度" : "暂无正文章节" }}
      </div>
      <div v-else class="nh-volumes-list">
        <div v-for="vol in filteredVolumes" :key="vol.volume" class="nh-vol-group">
          <div class="nh-vol-header" @click="toggleVolume(vol.volume)">
            <div class="nh-vol-left">
              <FolderOpen :size="16" class="gold-ico" />
              <span class="font-serif-tang">{{ vol.volume }}</span>
            </div>
            <div class="nh-vol-right">
              <span>({{ vol.chapters.length }} 章)</span>
              <ChevronRight :size="16" :class="{ rotated: expandedVols[vol.volume] !== false }" />
            </div>
          </div>

          <div v-show="expandedVols[vol.volume] !== false" class="nh-chapters-grid">
            <div v-for="ch in vol.chapters" :key="ch.filename" class="nh-ch-card" @click="openChapter(ch)">
              <div class="nh-ch-title">{{ ch.title || ch.filename }}</div>
              <div class="nh-ch-meta">
                <span>{{ ch.char_count ? `${ch.char_count} 字` : '点击阅读' }}</span>
                <span style="display:flex; gap:8px; align-items:center;">
                  <span v-if="chapterProgress[ch.filename]">已读 {{ chapterProgress[ch.filename].read_percent }}%</span>
                  <button v-if="isAdmin" type="button" class="nh-ch-del-btn" title="删除本章" @click.stop="deleteChapter(ch)">🗑️</button>
                  <span>{{ isAdmin ? "阅读/编辑 ›" : "阅读 ›" }}</span>
                </span>
              </div>
              <button
                v-if="getChapterComicLink(ch)"
                type="button"
                class="nh-ch-comic-pill"
                @click.stop="openChapterComic(ch)"
              >
                🎬 {{ getChapterComicLink(ch).scene_label || `第${getChapterComicLink(ch).volume_number}卷 第${getChapterComicLink(ch).page_start}幕` }} ›
              </button>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- Panel 2: Full AI Creation Dispatcher (4 Workflows + Engine/Model/Tier + Outline Check + Live Queue) -->
    <section v-else-if="subPanel === 'ai'" class="nh-panel">
      <div class="nh-panel-head">
        <div>
          <h3 class="font-serif-tang">AI 全能创作调度中枢</h3>
          <span class="nh-panel-sub">支持 Antigravity / ChatGPT(Codex) / DeepSeek 三引擎协同、细纲完备检视与实时日志</span>
        </div>
        <div class="nh-head-right">
          <button class="nh-icon-pill" @click="wakeClient">⚡ 唤醒电脑端</button>
          <button class="nh-icon-pill" @click="refreshAgentsCatalog">🔄 刷新模型目录</button>
          <button class="nh-icon-pill" @click="loadAiPanelData">刷新状态</button>
        </div>
      </div>

      <div class="ai-status-row">
        <span class="ai-chip" :class="{ online: aiStatus.online }">
          {{ aiStatus.online ? '● 电脑写作守护在线' : '○ 电脑离线（可云端 DeepSeek 直连或排队）' }}
        </span>
        <span v-if="autoWriteStatus?.enabled" class="ai-chip online">
          ● 每日自动连更 {{ autoWriteStatus.schedule_time || '06:00' }}
        </span>
        <span v-if="currentModelObj" class="ai-chip online">
          {{ currentModelObj.name || currentModelObj.id }}<template v-if="aiForm.reasoning_effort"> · {{ effortDisplayLabel(aiForm.reasoning_effort) }}</template>
        </span>
      </div>

      <div class="ai-wf-tabs">
        <button
          v-for="wf in workflows"
          :key="wf.id"
          class="nh-icon-pill"
          :class="{ gold: aiForm.workflow === wf.id }"
          @click="aiForm.workflow = wf.id; if (wf.id === 'serial') checkOutlines()"
        >
          {{ wf.label }}
        </button>
      </div>

      <div class="ai-form-grid">
        <div>
          <label class="nh-lbl">执行引擎</label>
          <ThemeChoice v-model="aiForm.engine_mode" label="执行引擎" :options="enginesList.map(e => ({value:e.id, label:e.name || e.id, detail:e.available === false ? '未在线' : ''}))" @change="onEngineChange()" />
        </div>
        <div>
          <label class="nh-lbl">选用模型</label>
          <ThemeChoice v-model="aiForm.model_tier" label="选用模型" :options="currentEngineModels.map(m => ({value:m.id, label:m.name || m.id, disabled:m.disabled, detail:m.disabled ? '当前不可用' : ''}))" placeholder="暂无模型" @change="onModelChange()" />
        </div>
        <div>
          <label class="nh-lbl">思考深度</label>
          <ThemeChoice v-model="aiForm.reasoning_effort" label="思考深度" :options="currentModelEfforts.map(e => ({value:e.id, label:effortDisplayLabel(e.id, e.name)}))" :disabled="currentModelEfforts.length < 2" placeholder="由模型决定" @change="saveAgentPrefs()" />
        </div>
        <div v-if="aiForm.workflow === 'serial'">
          <label class="nh-lbl">连更章数 (1-10章)</label>
          <div style="display:flex; gap:6px;">
            <input v-model.number="aiForm.chapter_count" type="number" min="1" max="10" class="nh-input" />
            <button class="nh-icon-pill" @click="checkOutlines">检视细纲</button>
          </div>
        </div>
      </div>

      <div v-if="outlineCheckInfo" class="nh-outline-check">
        <span>📋 《{{ activeBook?.title || outlineCheckInfo.book_id }}》第 {{ outlineCheckInfo.start_chapter }} 章起连续 {{ outlineCheckInfo.target_count }} 章细纲检查：</span>
        <strong :style="{ color: outlineCheckInfo.ready ? '#6ee7b7' : '#fcd34d' }">
          {{ outlineCheckText }}
        </strong>
      </div>

      <label class="nh-lbl">具体指令与剧情提示</label>
      <textarea
        v-model="aiForm.prompt"
        rows="3"
        class="nh-input"
        placeholder="例：按设定集继续推进下一章剧情，写出人物张力与爽点，章末留强力钩子。"
      ></textarea>

      <div class="ai-dispatch-actions">
        <button class="btn-adapt-gold" :disabled="dispatching" @click="submitAiTask">
          <Sparkles :size="15" />
          <span>{{ dispatching ? '正在派发指令...' : '立即派发创作任务' }}</span>
        </button>
        <span v-if="aiMessage" class="ai-msg">{{ aiMessage }}</span>
      </div>

      <div v-if="activeTasks.length > 0" class="ai-tasks-box">
        <div class="nh-lbl">正在进行中的创作队列（{{ activeTasks.length }}）</div>
        <div v-for="t in activeTasks" :key="t.id" class="ai-task-item">
          <div class="ai-task-top">
            <strong>《{{ t.book_id }}》· {{ t.action }} ({{ t.status }})</strong>
            <button class="nh-icon-pill danger" @click="cancelTask(t.id)">终止任务</button>
          </div>
          <div class="ai-task-log">{{ t.latest_log || t.progress || '排队中...' }}</div>
        </div>
      </div>
    </section>

    <!-- Panel 3: Settings Docs (00_设定集) -->
    <section v-else-if="subPanel === 'settings'" class="nh-panel">
      <div class="nh-panel-head">
        <div>
          <h3 class="font-serif-tang">00_设定集 · 世界观与大纲文档</h3>
          <span class="nh-panel-sub">所有AI小说续写及唐漫阁漫改均以此处设定文档作为权威记忆基石</span>
        </div>
        <button class="nh-icon-pill gold" @click="createNewSettingDoc">+ 新增设定文档</button>
      </div>

      <div class="nh-settings-layout">
        <div class="nh-setting-files">
          <button
            v-for="s in settingDocs"
            :key="s.filename || s"
            class="nh-setting-item"
            :class="{ active: activeSettingFile === (s.filename || s) }"
            @click="openSettingDoc(s.filename || s)"
          >
            <span>📜 {{ s.title || s.filename || s }}</span>
          </button>
        </div>
        <div v-if="activeSettingFile" class="nh-setting-editor">
          <div class="nh-se-head">
            <span>{{ activeSettingFile }}</span>
            <button class="nh-icon-pill gold" :disabled="loadingSettingDoc || savingSetting" @click="saveSettingDoc">
              {{ loadingSettingDoc ? '读取中...' : savingSetting ? '保存中...' : '💾 保存设定' }}
            </button>
          </div>
          <textarea v-model="activeSettingContent" :disabled="loadingSettingDoc" rows="15" class="nh-editor-area"></textarea>
        </div>
      </div>
    </section>

    <!-- Panel 4: Tomato Review, Repair & Publish Center -->
    <section v-else-if="subPanel === 'tomato'" class="nh-panel">
      <div class="nh-panel-head">
        <div>
          <h3 class="font-serif-tang">🍅 番茄小说全维度智审与发布导出工作台</h3>
          <span class="nh-panel-sub">敏感词扫描、高频错别字替换、全本TXT打包、油猴一键自动发布后台</span>
        </div>
        <div class="nh-head-right">
          <button class="nh-icon-pill gold" @click="downloadTomatoZip">📦 导出全本TXT(.zip)</button>
          <button class="nh-icon-pill" @click="openFanqieModal">⚡ 番茄自动发布脚本</button>
        </div>
      </div>

      <div class="nh-tomato-picker">
        <ThemeChoice v-model="tomatoTargetFile" label="选择审校章节" :options="chapterChoices" @change="runStandaloneTomatoAudit()" />
        <button class="nh-icon-pill" :disabled="loadingTomatoAudit || fixingTomato" @click="runStandaloneTomatoAudit">
          {{ loadingTomatoAudit ? '体检中...' : '🔍 全面体检' }}
        </button>
        <button class="nh-icon-pill gold" :disabled="loadingTomatoAudit || fixingTomato || !tomatoTargetFile" @click="runStandaloneTomatoFix">
          {{ fixingTomato ? '修复保存中...' : '✨ 一键修复并保存' }}
        </button>
        <button class="nh-icon-pill" :disabled="loadingTomatoAudit || fixingTomato || !tomatoTargetFile" @click="repairChapterWithAi">🤖 AI深度精修回炉</button>
      </div>

      <div v-if="loadingTomatoAudit" class="nh-empty" role="status">正在扫描审校章节正文...</div>
      <div v-else-if="standaloneAudit" class="nh-tomato-result">
        <div class="nh-audit-summary">
          <span>综合评分：<strong style="color:#f5dda9; font-size:16px;">{{ standaloneAudit.audit?.score ?? 100 }} 分</strong></span>
          <span>净字数：{{ standaloneAudit.char_count || 0 }}</span>
          <span>敏感风险：{{ (standaloneAudit.audit?.sensitive_hits || []).length }}</span>
          <span>疑似错别字：{{ (standaloneAudit.audit?.typo_hits || []).length }}</span>
          <span>排版警告：{{ (standaloneAudit.audit?.layout_warnings || []).length }}</span>
        </div>
        <div v-if="(standaloneAudit.audit?.typo_hits || []).length" class="nh-tomato-list">
          <button
            v-for="(h, i) in standaloneAudit.audit.typo_hits"
            :key="'ty'+i"
            class="nh-icon-pill"
            :disabled="fixingTomato"
            @click="replaceSingleTypo(h.wrong, h.correct)"
          >
            点击修正：{{ h.wrong }} → {{ h.correct }}
          </button>
        </div>
        <div v-if="(standaloneAudit.audit?.sensitive_hits || []).length" class="nh-tomato-list">
          <span v-for="(s, i) in standaloneAudit.audit.sensitive_hits" :key="'se'+i" class="t-hit warn">
            敏感风控：{{ s.word || s }}
          </span>
        </div>
        <textarea v-model="standaloneTomatoText" rows="12" class="nh-editor-area"></textarea>
      </div>
    </section>

    <!-- Panel 5: Chapter Extras ("作者有话说" & AI Illustrations) -->
    <section v-else-if="subPanel === 'extras'" class="nh-panel">
      <div class="nh-panel-head">
        <div>
          <h3 class="font-serif-tang">🎨 章节「作者有话说」与概念插画库</h3>
          <span class="nh-panel-sub">查看章节配图、编辑作者感言与互动章评，支持 AI 生成概念插图</span>
        </div>
        <ThemeChoice v-model="extrasTargetFile" label="选择互动与插画章节" :options="chapterChoices" @change="loadChapterExtras()" />
      </div>

      <div class="nh-extras-grid">
        <div>
          <label class="nh-lbl">✍️ 作者有话说（随发布同步）</label>
          <textarea v-model="extrasForm.author_note" :disabled="loadingExtras" rows="5" class="nh-input" placeholder="写给读者的感言、剧情伏笔彩蛋..."></textarea>
          <label class="nh-lbl" style="margin-top:10px;">💬 精选段评/章评预设（每行一条）</label>
          <textarea v-model="extrasForm.comments_text" :disabled="loadingExtras" rows="4" class="nh-input" placeholder="预设互动话题..."></textarea>
          <div style="display:flex; gap:8px; margin-top:10px; flex-wrap:wrap;">
            <button class="nh-icon-pill gold" :disabled="loadingExtras || savingExtras || !extrasTargetFile" @click="saveChapterExtras">
              {{ loadingExtras ? '读取中...' : savingExtras ? '保存中...' : '💾 保存互动文案' }}
            </button>
            <button class="nh-icon-pill" :disabled="loadingExtras || !extrasTargetFile" @click="dispatchIllustTask">🎨 召唤AI绘制本章4张插图</button>
          </div>
        </div>
        <div class="nh-illust-gallery">
          <div class="nh-lbl">已生成概念插图（{{ (extrasData?.illustrations || []).length }} 张）</div>
          <div v-if="!(extrasData?.illustrations || []).length" class="nh-empty">本章暂未绘制概念插图</div>
          <div class="nh-illust-imgs">
            <img
              v-for="(img, idx) in extrasData?.illustrations || []"
              :key="idx"
              :src="illustrationSrc(img.thumbnail_filename || img.filename)"
              @click="lightboxImg = illustrationSrc(img.filename)"
            />
          </div>
        </div>
      </div>
    </section>

    <!-- Fullscreen Tomato Novel Reader (仿真翻页 / 左右平滑 / 上下连读 / 音量键 / 听书 / 智审) -->
    <TomatoNovelReader
      v-if="readingChapter"
      ref="tomatoReaderRef"
      :key="`${selectedBookId}:${readerSession}`"
      :is-admin="isAdmin"
      :chapter-progress="chapterProgress"
      :book-id="selectedBookId"
      :book-title="activeBook?.title || selectedBookId"
      :chapters="chapters"
      :current-chapter="readingChapter"
      :initial-content="chapterDraft"
      :initial-audit="tomatoAudit"
      :chapter-comic-link="getChapterComicLink(readingChapter)"
      :fetch-chapter-content="fetchChapterContent"
      :save-chapter-content="onReaderSaveChapter"
      :saving-chapter="savingChapter"
      @close="closeNovelReader"
      @chapter-change="onReaderChapterChange"
      @reading-progress="saveReadingPosition"
      @save-chapter="onReaderSaveChapter"
      @run-audit="onReaderRunAudit"
      @run-autofix="onReaderAutoFix"
      @open-comic="(ch) => { void flushReadingProgress(); openChapterComic(ch); readingChapter = null; }"
      @delete-chapter="(ch) => deleteChapter(ch)"
      @toast="(m) => emit('toast', m)"
    />

    <!-- Modal 1: Bookshelf Hall (Visual Book Cover Switcher) -->
    <div v-if="showBookHall" class="nh-modal-mask" @click.self="showBookHall = false">
      <div class="nh-modal-box wide" role="dialog" aria-modal="true" aria-label="小说书架">
        <div class="nh-modal-top">
          <h3 class="font-serif-tang">📚 小说书架大厅（共 {{ books.length }} 本）</h3>
          <button class="nh-icon-pill" @click="showBookHall = false">关闭</button>
        </div>
        <div class="nh-hall-grid">
          <div
            v-for="b in books"
            :key="b.id || b.title"
            class="nh-hall-card"
            :class="{ active: (b.id || b.title) === selectedBookId }"
            @click="selectedBookId = b.id || b.title; showBookHall = false; onBookChange()"
          >
            <div class="nh-hall-cover nh-book-cloth">
              <span class="nh-cloth-name font-serif-tang" aria-hidden="true">{{ b.title }}</span>
              <img :key="(b.id || b.title) + '_' + coverVersion" :src="coverSrc(b)" alt="" loading="lazy" @error="hideBrokenCover" />
            </div>
            <div class="nh-hall-info">
              <strong class="font-serif-tang">《{{ b.title }}》</strong>
              <span>{{ b.genre || '网文连载' }}</span>
              <span>{{ b.chapter_count || 0 }} 章 · {{ formatWords(b.word_count) || '创作中' }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Modal 2: Edit Book Meta & Upload Cover & Safe Delete -->
    <div v-if="showEditBook" class="nh-modal-mask" @click.self="showEditBook = false">
      <div class="nh-modal-box" role="dialog" aria-modal="true" aria-label="编辑作品资料">
        <div class="nh-modal-top">
          <h3 class="font-serif-tang">✏️ 编辑作品资料与封面</h3>
          <button class="nh-icon-pill" @click="showEditBook = false">关闭</button>
        </div>
        <label class="nh-lbl">作品名称</label>
        <input v-model="editBookForm.title" class="nh-input" />
        <label class="nh-lbl">作者 / 笔名</label>
        <input v-model="editBookForm.author" class="nh-input" />
        <label class="nh-lbl">题材类型</label>
        <input v-model="editBookForm.genre" class="nh-input" />
        <label class="nh-lbl">作品体量策略</label>
        <ThemeChoice v-model="editBookForm.novel_type" label="作品类型" :options="[{value:'million_long', label:'百万字以上长篇连载'}, {value:'mid_short', label:'中短篇精品（5万~30万字）'}, {value:'short_story', label:'短篇故事（1万~5万字）'}]" />
        <label class="nh-lbl">更换封面图片（PNG/JPG）</label>
        <p v-if="isApkWebview" class="nh-panel-sub">当前 Android 客户端暂不支持直接打开系统相册，请在手机浏览器或桌面端更换封面。</p>
        <input v-else type="file" accept="image/*" class="nh-input" @change="onCoverFilePicked" />
        <label class="nh-lbl">作品简介</label>
        <textarea v-model="editBookForm.description" rows="3" class="nh-input"></textarea>
        <div class="nh-modal-actions" style="justify-content:space-between;">
          <button class="nh-icon-pill danger" :disabled="submittingMeta" @click="confirmDeleteCurrentBook">🗑 安全删书</button>
          <div style="display:flex; gap:8px;">
            <button class="nh-icon-pill" :disabled="submittingMeta" @click="showEditBook = false">取消</button>
            <button class="nh-icon-pill gold" :disabled="submittingMeta" @click="submitEditBook">{{ submittingMeta ? '保存中...' : '💾 保存资料' }}</button>
          </div>
        </div>
      </div>
    </div>

    <!-- Modal 3: System Global Settings (Scale, DeepSeek API, Engine Prefs, Auto-Write Schedule) -->
    <div v-if="showSettingsModal" class="nh-modal-mask" @click.self="showSettingsModal = false">
      <div class="nh-modal-box wide" role="dialog" aria-modal="true" aria-label="系统设置">
        <div class="nh-modal-top">
          <h3 class="font-serif-tang">⚙️ 智笔云枢 · 系统全局设置</h3>
          <button class="nh-icon-pill" @click="showSettingsModal = false">关闭</button>
        </div>
        <div class="nh-settings-form">
          <label class="nh-lbl">全站默认创作篇幅策略</label>
          <ThemeChoice v-model="sysSettings.default_novel_type" label="默认作品类型" :options="[{value:'million_long', label:'百万字超长篇连载'}, {value:'mid_short', label:'中短篇连载'}, {value:'short_story', label:'短篇故事'}]" />

          <div class="nh-switch-row">
            <span>启用 DeepSeek 官方 API 直连云端创作通道</span>
            <input v-model="sysSettings.deepseek_enabled" type="checkbox" />
          </div>
          <div v-if="sysSettings.deepseek_enabled" class="nh-sub-box">
            <label class="nh-lbl">DeepSeek API Key (sk-...)</label>
            <div style="display:flex; gap:6px;">
              <input v-model="sysSettings.deepseek_api_key" type="password" class="nh-input" placeholder="sk-..." />
              <button class="nh-icon-pill" @click="testDeepSeek">测试连通</button>
            </div>
            <label class="nh-lbl">Base URL / 默认模型</label>
            <div class="ai-form-grid">
              <input v-model="sysSettings.deepseek_base_url" class="nh-input" placeholder="https://api.deepseek.com" />
              <ThemeChoice v-model="sysSettings.deepseek_model" label="DeepSeek 模型" :options="[{value:'deepseek-chat', label:'deepseek-chat (V4.1 Flash)'}, {value:'deepseek-reasoner', label:'deepseek-reasoner (V4 Pro 推理)'}]" />
            </div>
          </div>

          <div class="nh-switch-row">
            <span>开启每日全自动连更（电脑在线优先级高于 DeepSeek 兜底）</span>
            <input v-model="sysSettings.auto_write_enabled" type="checkbox" />
          </div>
          <label class="nh-lbl">每日定时连更时间（24小时制 HH:MM）</label>
          <input v-model="sysSettings.auto_write_time" placeholder="06:00" class="nh-input" />
        </div>
        <div class="nh-modal-actions">
          <button class="nh-icon-pill" @click="showSettingsModal = false">取消</button>
          <button class="nh-icon-pill gold" @click="saveSysSettings">💾 保存全局设置</button>
        </div>
      </div>
    </div>

    <!-- Modal 4: Auto-Write Dashboard -->
    <div v-if="showAutoWriteModal" class="nh-modal-mask" @click.self="showAutoWriteModal = false">
      <div class="nh-modal-box" role="dialog" aria-modal="true" aria-label="每日自动连更">
        <div class="nh-modal-top">
          <h3 class="font-serif-tang">🤖 每日全自动连更巡检看板</h3>
          <button class="nh-icon-pill" @click="showAutoWriteModal = false">关闭</button>
        </div>
        <p class="nh-panel-sub">三梯队顺序：Antigravity 本地工作区 ➔ Codex ➔ 云端 DeepSeek API 自动兜底。</p>
        <div class="nh-sub-box" style="font-size:12.5px; line-height:1.7;">
          <div>定时状态：{{ autoWriteStatus?.enabled ? `已启用（每日 ${autoWriteStatus.schedule_time || '06:00'}）` : '当前关闭' }}</div>
          <div>本地桥接：{{ autoWriteStatus?.local_online ? '● 在线' : '○ 离线' }}</div>
          <div>上次运行：{{ autoWriteStatus?.last_run_msg || '暂无记录' }}</div>
        </div>
        <div class="nh-modal-actions">
          <button class="nh-icon-pill" @click="showAutoWriteModal = false; openSettingsModal()">去配置时间与Key</button>
          <button class="nh-icon-pill gold" @click="triggerAutoWriteNow">🚀 立即触发自动续写</button>
        </div>
      </div>
    </div>

    <!-- Modal 5: Tasks Queue Dashboard -->
    <div v-if="showTasksModal" class="nh-modal-mask" @click.self="showTasksModal = false">
      <div class="nh-modal-box wide" role="dialog" aria-modal="true" aria-label="任务看板">
        <div class="nh-modal-top">
          <h3 class="font-serif-tang">📊 全书创作队列看板（{{ activeTasks.length }}）</h3>
          <button class="nh-icon-pill" @click="showTasksModal = false">关闭</button>
        </div>
        <div v-if="activeTasks.length === 0" class="nh-empty">当前没有正在运行或排队的创作任务</div>
        <div v-for="t in activeTasks" :key="t.id" class="ai-task-item">
          <div class="ai-task-top">
            <strong>《{{ t.book_id }}》 · {{ t.action }} ({{ t.status }})</strong>
            <button class="nh-icon-pill danger" @click="cancelTask(t.id)">取消</button>
          </div>
          <div class="ai-task-log">{{ t.latest_log || t.progress || '等待电脑领取' }}</div>
        </div>
      </div>
    </div>

    <!-- Modal 6: Fanqie Auto Publish Script -->
    <div v-if="showFanqieModal" class="nh-modal-mask" @click.self="showFanqieModal = false">
      <div class="nh-modal-box" role="dialog" aria-modal="true" aria-label="番茄发布">
        <div class="nh-modal-top">
          <h3 class="font-serif-tang">⚡ 番茄作家后台一键发布助手</h3>
          <button class="nh-icon-pill" @click="showFanqieModal = false">关闭</button>
        </div>
        <p class="nh-panel-sub">配合篡改猴 (Tampermonkey) 在番茄小说作家后台一键填入已清洗排版的章节、标题与作者有话说。</p>
        <div style="display:flex; gap:8px; flex-wrap:wrap;">
          <a :href="novelApiUrl('/cloud/fanqie_publisher.user.js')" target="_blank" class="nh-icon-pill gold" style="text-decoration:none;">
            📥 打开 / 安装发布脚本 (.user.js)
          </a>
        </div>
      </div>
    </div>

    <!-- Modal 7: Workflow SOP Guide -->
    <div v-if="showGuideModal" class="nh-modal-mask" @click.self="showGuideModal = false">
      <div class="nh-modal-box wide" role="dialog" aria-modal="true" aria-label="操作指南">
        <div class="nh-modal-top">
          <h3 class="font-serif-tang">📖 百万字小说 × 动态漫一体化创作 SOP 指南</h3>
          <button class="nh-icon-pill" @click="showGuideModal = false">关闭</button>
        </div>
        <div class="nh-guide-body">
          <p><strong>第一步：构思小说 & 建立设定</strong> —— 在「小说中枢」点击 <code>+ 构思新书</code>（如《雪中狐缘·长安稻花》），完善 <code>00_设定集</code> 世界观与分卷大纲。</p>
          <p><strong>第二步：连续创作 & 番茄智审</strong> —— 通过 Antigravity / DeepSeek 生成或手动编辑正文，利用「🍅 番茄智审/发布」扫描敏感词与错别字并一键排版保存。</p>
          <p><strong>第三步：一键漫改进入唐漫阁</strong> —— 只有小说中枢已存在原著小说时，才可点击 <code>✨ 一键漫改</code> 建立数据库外键关联并开启「AI 创作工坊」22 幕动态漫画绘制。</p>
          <p><strong>第四步：本地 ↔ 云端双向同步</strong> —— 桌面 EXE 与手机 APK 共享统一数据库与账号，支持断网本地直编与本地异常云端自动兜底。</p>
        </div>
      </div>
    </div>

    <!-- Modal 8: Create New Novel -->
    <div v-if="showCreateBook" class="nh-modal-mask" @click.self="showCreateBook = false">
      <div class="nh-modal-box" role="dialog" aria-modal="true" aria-label="新建小说">
        <h3 class="font-serif-tang">构思新建小说作品</h3>
        <label class="nh-lbl">作品名称</label>
        <input v-model.trim="newBookForm.title" placeholder="例：大唐星海问道录" class="nh-input" />
        <label class="nh-lbl">作者名</label>
        <input v-model.trim="newBookForm.author" placeholder="作者" class="nh-input" />
        <label class="nh-lbl">题材标签</label>
        <input v-model.trim="newBookForm.genre" placeholder="科幻修真 / 古风奇幻" class="nh-input" />
        <label class="nh-lbl">作品简介</label>
        <textarea v-model="newBookForm.description" rows="3" class="nh-input" placeholder="输入故事核心设定与简介..."></textarea>
        <div class="nh-modal-actions">
          <button class="nh-icon-pill" @click="showCreateBook = false">取消</button>
          <button class="nh-icon-pill gold" @click="submitCreateBook">创建并入统一库</button>
        </div>
      </div>
    </div>

    <!-- Modal 9: Create New Chapter -->
    <div v-if="showCreateChapter" class="nh-modal-mask" @click.self="showCreateChapter = false">
      <div class="nh-modal-box" role="dialog" aria-modal="true" aria-label="新建章节">
        <h3 class="font-serif-tang">新建章节 · 《{{ activeBook?.title }}》</h3>
        <label class="nh-lbl">所属分卷</label>
        <input v-model.trim="newChapForm.volume" placeholder="第一卷" class="nh-input" />
        <label class="nh-lbl">章节文件名（.md）</label>
        <input v-model.trim="newChapForm.file" placeholder="第001章_初入长安.md" class="nh-input" />
        <label class="nh-lbl">正文内容</label>
        <textarea v-model="newChapForm.content" rows="7" class="nh-input" placeholder="# 第001章 初入长安&#10;&#10;正文..."></textarea>
        <div class="nh-modal-actions">
          <button class="nh-icon-pill" @click="showCreateChapter = false">取消</button>
          <button class="nh-icon-pill gold" @click="submitNewChapter">💾 保存章节</button>
        </div>
      </div>
    </div>

    <!-- Modal 10: Illustration Lightbox -->
    <div v-if="lightboxImg" class="nh-modal-mask" role="dialog" aria-modal="true" aria-label="插画预览" @click.self="lightboxImg = ''">
      <button type="button" class="tm-dialog-close tm-lightbox-close" aria-label="关闭插画" @click="lightboxImg = ''">×</button>
      <img :src="lightboxImg" class="nh-lightbox-img" alt="章节插画" />
    </div>
  </div>
</template>

<script setup>
import { requestDialog } from "../utils/dialogRequest";
import { requestChapter, requestChapterJson } from "../utils/chapterContent.js";
import { catalogModels, modelForId, chosenEffort, effortDisplayLabel } from "../utils/modelCatalog";
import ThemeChoice from "./ThemeChoice.vue";
import {
  BookOpen,
  CheckCircle2,
  ChevronRight,
  FolderOpen,
  Image as ImageIcon,
  ListOrdered,
  RefreshCw,
  ScrollText,
  Search,
  Sparkles,
  Wand2
} from "lucide-vue-next";
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { createLatestRequest, createNovelProgressQueue } from "../utils/latestRequest.js";
import { IS_APK_WEBVIEW, IS_CLOUD_WEB, apiFetch, novelApiFetch, novelApiUrl, safeStorage } from "../utils/urlBase.js";
import TomatoNovelReader from "./TomatoNovelReader.vue";

const props = defineProps({
  novelsCatalog: { type: Array, default: () => [] },
  initialBookId: { type: String, default: "" },
  initialChapterFile: { type: String, default: "" },
  navigationId: Number,
  isAdmin: Boolean
});

const emit = defineEmits([
  "open-studio",
  "open-comic-reader",
  "toggle-novel-bookshelf",
  "novel-progress-saved",
  "auth-required",
  "refresh-novels",
  "refresh-series",
  "toast"
]);

const isApkWebview = IS_APK_WEBVIEW;
const books = ref([]);
const chapterProgress = ref(Object.create(null));
const lastReadFile = ref("");
let catalogRequest = 0;
let chapterRequest = 0;
const selectedBookId = ref(props.initialBookId || safeStorage.get("nrh_active_book") || "");
const coverVersion = ref(0);
const volumes = ref([]);
const chapters = ref([]);
const chapterChoices = computed(() => chapters.value.map(c => ({ value: c.filename, label: c.title || c.filename })));
const loadingChapters = ref(false);
const catalogError = ref("");
const chapterFilter = ref("");
const expandedVols = reactive({});
const subPanel = ref("chapters");
const adapting = ref(false);
const syncingNow = ref(false);

// Modals state
const showBookHall = ref(false);
const showEditBook = ref(false);
const showSettingsModal = ref(false);
const showAutoWriteModal = ref(false);
const showTasksModal = ref(false);
const showFanqieModal = ref(false);
const showGuideModal = ref(false);
const showCreateBook = ref(false);
const showCreateChapter = ref(false);
const lightboxImg = ref("");

// Reader / Editor state
const tomatoReaderRef = ref(null);
const readerSession = ref(0);
const readingChapter = ref(null);
const chapterDraft = ref("");
const editingChapter = ref(false);
const savingChapter = ref(false);
const readerTheme = ref("obsidian");
const readerFont = ref(17);
const tomatoAudit = ref(null);
const showTomatoPanel = ref(false);

// Settings Docs
const settingDocs = ref([]);
const activeSettingFile = ref("");
const activeSettingContent = ref("");
const loadingSettingDoc = ref(false);
const savingSetting = ref(false);

// Standalone Tomato tab
const tomatoTargetFile = ref("");
const standaloneAudit = ref(null);
const standaloneTomatoText = ref("");
const loadingTomatoAudit = ref(false);
const fixingTomato = ref(false);

// Extras & Illustrations tab
const extrasTargetFile = ref("");
const extrasData = ref(null);
const extrasForm = reactive({ author_note: "", comments_text: "" });
const loadingExtras = ref(false);
const savingExtras = ref(false);
const submittingMeta = ref(false);

// Latest-request concurrency controllers
const booksReq = createLatestRequest();
const settingDocReq = createLatestRequest({ onLoadingChange: (v) => { loadingSettingDoc.value = v; } });
const tomatoAuditReq = createLatestRequest({ onLoadingChange: (v) => { loadingTomatoAudit.value = v; } });
const extrasReq = createLatestRequest({ onLoadingChange: (v) => { loadingExtras.value = v; } });
const outlineReq = createLatestRequest();

let unmounted = false;

const progressQueue = createNovelProgressQueue({
  request: apiFetch,
  debounceMs: 350,
  onSaved(pos) {
    if (!unmounted) emit("novel-progress-saved", pos);
  },
  onAuthRequired() {
    if (unmounted) return;
    emit("toast", "登录已失效，请重新登录以同步阅读进度");
    emit("auth-required");
  },
  onStatus(status) {
    if (!unmounted && status === "unsynced") {
      emit("toast", "阅读位置未同步，请检查登录状态或网络");
    }
  }
});

// AI Dispatcher & Queue
const workflows = [
  { id: "standard", label: "✍️ 标准续写" },
  { id: "outline", label: "🧭 设定细纲" },
  { id: "serial", label: "🚀 自动多章连更" },
  { id: "freeform", label: "✨ 自由指令" }
];
const aiStatus = reactive({ online: false });
const autoWriteStatus = ref(null);
const enginesList = ref([{ id: "antigravity", name: "Antigravity", available: false, models: [] }]);
const activeTasks = ref([]);
const dispatching = ref(false);
const aiMessage = ref("");
const outlineCheckInfo = ref(null);
const aiForm = reactive({
  action: "creative_instruction",
  workflow: "standard",
  engine_mode: "antigravity",
  model_tier: "",
  reasoning_effort: "high",
  chapter_count: 1,
  prompt: ""
});

// Edit Book & Create Forms
const editBookForm = reactive({ title: "", author: "", genre: "", novel_type: "million_long", description: "", cover_base64: "" });
const sysSettings = reactive({
  default_novel_type: "million_long",
  deepseek_enabled: false,
  deepseek_api_key: "",
  deepseek_base_url: "https://api.deepseek.com",
  deepseek_model: "deepseek-chat",
  auto_write_enabled: false,
  auto_write_time: "06:00"
});
const newBookForm = reactive({ title: "", author: "作者", genre: "科幻修真 / 古风", description: "" });
const newChapForm = reactive({ volume: "第一卷", file: "", content: "" });

const activeBook = computed(
  () => books.value.find((b) => (b.id || b.title) === selectedBookId.value) || books.value[0] || null
);

const activeCatalogEntry = computed(() => {
  const bid = activeBook.value?.id || activeBook.value?.title || selectedBookId.value;
  return props.novelsCatalog.find((n) => n.book_id === bid || n.title === activeBook.value?.title) || null;
});

const isActiveInBookshelf = computed(() => {
  if (activeCatalogEntry.value) return activeCatalogEntry.value.in_bookshelf !== false;
  return activeBook.value?.in_bookshelf !== false;
});

const linkedComicForBook = computed(() => {
  const links = activeBook.value?.linked_comics?.length
    ? activeBook.value.linked_comics
    : activeCatalogEntry.value?.linked_comics;
  return Array.isArray(links) && links.length > 0 ? links[0] : null;
});

const currentEngineModels = computed(() => {
  const eng = enginesList.value.find((e) => e.id === aiForm.engine_mode);
  return catalogModels(eng);
});

const currentModelObj = computed(
  () =>
    modelForId(currentEngineModels.value, aiForm.model_tier) ||
    currentEngineModels.value.find((m) => !m.disabled) ||
    currentEngineModels.value[0] ||
    null
);

const currentModelEfforts = computed(() => currentModelObj.value?.efforts || []);
const dispatchModelId = computed(() =>
  currentModelObj.value?.effort_models?.[aiForm.reasoning_effort] || aiForm.model_tier
);

const outlineCheckText = computed(() => {
  const c = outlineCheckInfo.value;
  if (!c) return "";
  const start = Number(c.start_chapter || 1);
  const end = start + Math.max(1, Number(c.target_count || 1)) - 1;
  if (c.ready) {
    return `✓ 第 ${start} 至 ${end} 章细纲均已齐备，可直接开写`;
  }
  const missing = Array.isArray(c.missing_chapters) ? c.missing_chapters : [];
  if (missing.length > 0) {
    const minM = Math.min(...missing);
    const maxM = Math.max(...missing);
    return `⚠ 检测到第 ${minM}${maxM > minM ? ` 至 ${maxM}` : ""} 章缺细纲，开启自动补全即可联动生成`;
  }
  return "⚠ 部分章节缺细纲，开启自动补全即可联动生成";
});



const filteredVolumes = computed(() => {
  const q = chapterFilter.value.trim().toLowerCase();
  if (!q) return volumes.value;
  return volumes.value
    .map((v) => ({
      volume: v.volume,
      chapters: v.chapters.filter((c) => (c.title || c.filename).toLowerCase().includes(q))
    }))
    .filter((v) => v.chapters.length > 0);
});

const chapterParagraphs = computed(() =>
  String(chapterDraft.value || "")
    .split(/\n+/)
    .map((l) => l.replace(/^#+\s*/, "").trim())
    .filter(Boolean)
);

function novelTypeLabel(t) {
  return { million_long: "百万字长篇", mid_short: "中短篇精品", short_story: "短篇故事" }[t] || "连载作品";
}

function parseTags(genre) {
  return String(genre || "网文 · 创作")
    .split(/[/·、,]/)
    .map((s) => s.trim())
    .filter(Boolean)
    .slice(0, 3);
}

function formatWords(w) {
  if (!w) return "";
  return w >= 10000 ? (w / 10000).toFixed(1) + "万字" : w + "字";
}

function coverSrc(b) {
  return novelApiUrl(`/cover?book=${encodeURIComponent(b.id || b.title)}&size=thumb&v=${coverVersion.value}`);
}

function hideBrokenCover(ev) {
  if (ev?.currentTarget) {
    ev.currentTarget.hidden = true;
  }
}

function formatNovelHttpError(res, data, fallback) {
  if (res?.status === 503 && data?.code === "LOCAL_DB_UNAVAILABLE") {
    return data?.detail || "本机数据库暂不可用，写操作已被保护性拦截，请稍后重试";
  }
  return data?.detail || data?.error || fallback;
}

function getChapterComicLink(ch) {
  if (!ch) return null;
  if (ch.comic_map) return ch.comic_map;
  const cmap = activeBook.value?.chapter_comic_map || activeCatalogEntry.value?.chapter_comic_map || {};
  return cmap[ch.filename] || null;
}

function openChapterComic(ch) {
  const link = getChapterComicLink(ch);
  if (!link) return;
  emit("open-comic-reader", {
    seriesId: link.series_id,
    volumeNumber: link.volume_number || 1,
    pageNumber: link.page_start || 1
  });
}

function toggleActiveBookShelf() {
  const bid = activeBook.value?.id || activeBook.value?.title || selectedBookId.value;
  if (bid) emit("toggle-novel-bookshelf", bid);
}

function illustrationSrc(name) {
  return novelApiUrl(
    `/illustration?book=${encodeURIComponent(selectedBookId.value)}&file=${encodeURIComponent(extrasTargetFile.value)}&name=${encodeURIComponent(name)}`
  );
}

function clearActiveBookSubPanels({ clearSelectedId = false } = {}) {
  ++catalogRequest;
  ++chapterRequest;
  settingDocReq.invalidate();
  tomatoAuditReq.invalidate();
  extrasReq.invalidate();
  outlineReq.invalidate();

  if (clearSelectedId) {
    selectedBookId.value = "";
    safeStorage.remove("nrh_active_book");
  }
  readingChapter.value = null;
  chapters.value = [];
  volumes.value = [];
  loadingChapters.value = false;
  catalogError.value = "";
  chapterProgress.value = Object.create(null);
  lastReadFile.value = "";
  chapterDraft.value = "";
  tomatoAudit.value = null;
  settingDocs.value = [];
  activeSettingFile.value = "";
  activeSettingContent.value = "";
  tomatoTargetFile.value = "";
  standaloneAudit.value = null;
  standaloneTomatoText.value = "";
  extrasTargetFile.value = "";
  extrasData.value = null;
  extrasForm.author_note = "";
  extrasForm.comments_text = "";
  outlineCheckInfo.value = null;
}

async function loadBooks() {
  return booksReq.run(async (ctx) => {
    try {
      const res = await novelApiFetch("/books", { signal: ctx.signal });
      if (!ctx.isCurrent()) return;
      if (res.status === 401) { emit("auth-required"); return; }
      if (!res.ok) return;
      const data = await res.json();
      if (!ctx.isCurrent()) return;
      books.value = Array.isArray(data.books) ? data.books : [];
      if (books.value.length > 0) {
        const exists = books.value.some((b) => (b.id || b.title) === selectedBookId.value);
        if (!exists) {
          selectedBookId.value = books.value[0].id || books.value[0].title;
          safeStorage.set("nrh_active_book", selectedBookId.value);
        }
        await loadChapters();
        if (!ctx.isCurrent()) return;
        if (subPanel.value === "ai") await checkOutlines();
        if (subPanel.value === "settings") await loadSettings();
        if (subPanel.value === "tomato") await initTomatoPanel();
        if (subPanel.value === "extras") await initExtrasPanel();
      } else {
        clearActiveBookSubPanels({ clearSelectedId: true });
      }
    } catch {}
  });
}

async function onBookChange() {
  if (selectedBookId.value) safeStorage.set("nrh_active_book", selectedBookId.value);
  await flushReadingProgress();
  clearActiveBookSubPanels({ clearSelectedId: false });
  await loadChapters();
  if (subPanel.value === "ai") await checkOutlines();
  if (subPanel.value === "settings") await loadSettings();
  if (subPanel.value === "tomato") await initTomatoPanel();
  if (subPanel.value === "extras") await initExtrasPanel();
}

async function loadChapters() {
  if (!selectedBookId.value) return;
  const bookId = selectedBookId.value;
  const request = ++catalogRequest;
  loadingChapters.value = true;
  catalogError.value = "";
  try {
    const data = await requestChapterJson(novelApiFetch, `/chapters?book=${encodeURIComponent(bookId)}`);
    if (request !== catalogRequest || bookId !== selectedBookId.value) return;
    if (!Array.isArray(data?.chapters) || data.ok === false) throw new Error("目录数据异常");
    chapterProgress.value = Object.assign(Object.create(null), data.chapter_progress_map);
    lastReadFile.value = data.last_read_chapter || "";
    const dedup = (arr) => {
      const seen = new Set();
      return (arr || []).filter((c) => {
        const key = c?.filename || String(c);
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      });
    };
    if (Array.isArray(data.volumes) && data.volumes.length > 0) {
      volumes.value = data.volumes.map((v) => ({
        volume: v.volume,
        chapters: dedup(v.chapters)
      }));
      chapters.value = dedup(data.chapters);
    } else {
      const mapped = dedup(
        (data.chapters || []).map((item) =>
          typeof item === "string"
            ? { filename: item, title: item.replace(/\.md$/i, "").replace(/_/g, " "), volume: "第一卷" }
            : item
        )
      );
      chapters.value = mapped;
      volumes.value = mapped.length ? [{ volume: "正文章节目录", chapters: mapped }] : [];
    }
  } catch {
    if (request === catalogRequest && bookId === selectedBookId.value) catalogError.value = "章节目录加载失败。";
  } finally {
    if (request === catalogRequest) loadingChapters.value = false;
  }
}

function toggleVolume(name) {
  expandedVols[name] = expandedVols[name] === false ? true : false;
}

function fetchChapterContent(ch) {
  return requestChapter(novelApiFetch, selectedBookId.value, ch.filename);
}

function onReaderChapterChange(ch) {
  if (!ch?.filename) return;
  readingChapter.value = ch;
}

function saveReadingPosition(position) {
  if (!position?.chapter_file) return;
  const bookId = position.book_id || selectedBookId.value;
  const file = position.chapter_file;
  const normalized = { ...position, book_id: bookId };
  if (bookId === selectedBookId.value) {
    const previous = chapterProgress.value[file];
    const pct = Math.max(previous?.read_percent || 0, Number(position.read_percent) || 0);
    chapterProgress.value[file] = {
      ...normalized,
      read_percent: pct
    };
    lastReadFile.value = file;
  }
  emit("novel-progress-saved", normalized);
  progressQueue.enqueue(normalized);
}

function closeNovelReader() {
  void flushReadingProgress();
  readingChapter.value = null;
}

async function resumeReading() {
  await flushReadingProgress();
  const chapter = chapters.value.find(ch => ch.filename === lastReadFile.value) || chapters.value[0];
  if (chapter) await openChapter(chapter);
}

async function onReaderSaveChapter({ chapter, content } = {}) {
  const targetBook = selectedBookId.value;
  const targetCh = chapter || readingChapter.value;
  const nextContent = typeof content === "string" ? content : chapterDraft.value;
  if (!targetBook || !targetCh?.filename) return { ok: false };
  return saveChapterToBackend(targetBook, targetCh, nextContent);
}

async function onReaderRunAudit(ch) {
  const targetCh = ch || readingChapter.value;
  if (!targetCh?.filename) return;
  await runTomatoAuditInReader(targetCh);
}

async function onReaderAutoFix({ chapter, content } = {}) {
  const targetCh = chapter || readingChapter.value;
  const nextContent = typeof content === "string" ? content : chapterDraft.value;
  if (!targetCh?.filename) return;
  await runTomatoAutoFixInReader(targetCh, nextContent);
}

async function openChapter(ch) {
  if (!ch?.filename) return;
  const request = ++chapterRequest;
  const bookId = selectedBookId.value;
  try {
    const data = await fetchChapterContent(ch);
    if (request !== chapterRequest || bookId !== selectedBookId.value) return;
    readerSession.value++;
    readingChapter.value = ch;
    chapterDraft.value = data.content;
    tomatoAudit.value = data.audit;
    editingChapter.value = false;
    showTomatoPanel.value = false;
  } catch (err) {
    if (request === chapterRequest && bookId === selectedBookId.value) emit("toast", err.message || "读取章节失败，请重试");
  }
}

async function saveChapterToBackend(targetBook, targetCh, contentText) {
  if (savingChapter.value) return { ok: false };
  savingChapter.value = true;
  try {
    const res = await novelApiFetch("/save_chapter", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: targetBook,
        file: targetCh.filename,
        content: contentText,
        volume: targetCh.volume || "第一卷"
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      if (res.status === 401) emit("auth-required");
      emit("toast", formatNovelHttpError(res, data, "章节保存失败，草稿已保留"));
      return { ok: false };
    }
    if (selectedBookId.value === targetBook) {
      if (readingChapter.value?.filename === targetCh.filename) {
        chapterDraft.value = contentText;
        tomatoAudit.value = data.audit || tomatoAudit.value;
      }
      await loadChapters();
    }
    emit("toast", "章节正文已保存并同步至统一库");
    return { ok: true, audit: data.audit ?? null };
  } catch {
    emit("toast", "网络异常，章节尚未保存，编辑草稿已保留");
    return { ok: false };
  } finally {
    savingChapter.value = false;
  }
}

async function runTomatoAuditInReader(targetCh = readingChapter.value) {
  const targetBook = selectedBookId.value;
  const targetFile = targetCh?.filename;
  if (!targetBook || !targetFile) return;
  try {
    const res = await novelApiFetch(
      `/tomato_clean?book=${encodeURIComponent(targetBook)}&file=${encodeURIComponent(targetFile)}`
    );
    if (!res.ok) {
      emit("toast", "番茄智审请求失败，请稍后重试");
      return;
    }
    const data = await res.json();
    if (selectedBookId.value !== targetBook) return;
    if (readingChapter.value?.filename === targetFile) {
      tomatoAudit.value = data.audit || null;
      showTomatoPanel.value = true;
    }
  } catch {
    emit("toast", "网络异常，未能完成番茄智审");
  }
}

async function runTomatoAutoFixInReader(targetCh = readingChapter.value, sourceContent = chapterDraft.value) {
  const targetBook = selectedBookId.value;
  const targetFile = targetCh?.filename;
  if (!targetBook || !targetFile) return;
  try {
    const res = await novelApiFetch("/tomato_autofix", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: targetBook,
        file: targetFile,
        content: sourceContent,
        save: true
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatNovelHttpError(res, data, "一键修复保存失败"));
      return;
    }
    if (selectedBookId.value !== targetBook) return;
    const fixedText = typeof data.content === "string" ? data.content : sourceContent;
    tomatoReaderRef.value?.applyChapterContent?.(targetFile, fixedText, data.audit ?? null);
    if (readingChapter.value?.filename === targetFile) {
      chapterDraft.value = fixedText;
      tomatoAudit.value = data.audit || tomatoAudit.value;
    }
    emit("toast", `已修复 ${data.replaced_count || 0} 处排版/错别字并保存`);
  } catch {
    emit("toast", "网络异常，未能执行一键修复");
  }
}

// Standalone Tomato Panel
async function initTomatoPanel() {
  if (!chapters.value.length) {
    tomatoTargetFile.value = "";
    standaloneAudit.value = null;
    standaloneTomatoText.value = "";
    return;
  }
  if (!tomatoTargetFile.value || !chapters.value.some((c) => c.filename === tomatoTargetFile.value)) {
    tomatoTargetFile.value = chapters.value[chapters.value.length - 1].filename;
  }
  await runStandaloneTomatoAudit();
}

async function runStandaloneTomatoAudit() {
  const targetBook = selectedBookId.value;
  const targetFile = tomatoTargetFile.value;
  standaloneAudit.value = null;
  standaloneTomatoText.value = "";
  if (!targetBook || !targetFile) return;
  return tomatoAuditReq.run(async (ctx) => {
    try {
      const res = await novelApiFetch(
        `/tomato_clean?book=${encodeURIComponent(targetBook)}&file=${encodeURIComponent(targetFile)}`,
        { signal: ctx.signal }
      );
      if (!ctx.isCurrent() || selectedBookId.value !== targetBook || tomatoTargetFile.value !== targetFile) return;
      if (res.ok) {
        const data = await res.json();
        if (!ctx.isCurrent() || selectedBookId.value !== targetBook || tomatoTargetFile.value !== targetFile) return;
        standaloneAudit.value = data;
        standaloneTomatoText.value = data.content || "";
      }
    } catch {}
  });
}

async function runStandaloneTomatoFix() {
  if (loadingTomatoAudit.value || fixingTomato.value || !tomatoTargetFile.value) return;
  const targetBook = selectedBookId.value;
  const targetFile = tomatoTargetFile.value;
  const snapshotText = standaloneTomatoText.value;
  fixingTomato.value = true;
  try {
    const res = await novelApiFetch("/tomato_autofix", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: targetBook,
        file: targetFile,
        content: snapshotText,
        save: true
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatNovelHttpError(res, data, "番茄规范修复保存失败"));
      return;
    }
    const nextText = typeof data.content === "string" ? data.content : snapshotText;
    if (IS_CLOUD_WEB) {
      const saveRes = await novelApiFetch("/save_chapter", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ book: targetBook, file: targetFile, content: nextText })
      });
      if (!saveRes.ok) {
        const saveData = await saveRes.json().catch(() => ({}));
        emit("toast", formatNovelHttpError(saveRes, saveData, "番茄修复结果写盘失败"));
        return;
      }
    }
    if (selectedBookId.value === targetBook && tomatoTargetFile.value === targetFile) {
      standaloneAudit.value = data;
      standaloneTomatoText.value = nextText;
    }
    tomatoReaderRef.value?.applyChapterContent?.(targetFile, nextText, data.audit ?? null);
    emit("toast", `番茄规范已修复 ${data.replaced_count || 0} 处并写盘保存`);
  } catch {
    emit("toast", "网络异常，未能保存番茄修复结果");
  } finally {
    fixingTomato.value = false;
  }
}

async function replaceSingleTypo(wrong, correct) {
  if (loadingTomatoAudit.value || fixingTomato.value || !tomatoTargetFile.value) return;
  const targetBook = selectedBookId.value;
  const targetFile = tomatoTargetFile.value;
  const snapshotText = standaloneTomatoText.value;
  fixingTomato.value = true;
  try {
    const res = await novelApiFetch("/tomato_autofix", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: targetBook,
        file: targetFile,
        content: snapshotText,
        wrong_word: wrong,
        correct_word: correct,
        save: true
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatNovelHttpError(res, data, "替换错别字失败"));
      return;
    }
    const nextText = typeof data.content === "string" ? data.content : snapshotText;
    if (selectedBookId.value === targetBook && tomatoTargetFile.value === targetFile) {
      standaloneAudit.value = data;
      standaloneTomatoText.value = nextText;
    }
    tomatoReaderRef.value?.applyChapterContent?.(targetFile, nextText, data.audit ?? null);
    emit("toast", `已将「${wrong}」替换为「${correct}」`);
  } catch {
    emit("toast", "网络异常，未能替换错别字");
  } finally {
    fixingTomato.value = false;
  }
}

async function repairChapterWithAi() {
  const prefix = IS_CLOUD_WEB ? "" : "/cloud";
  const res = await novelApiFetch(`${prefix}/dispatch_task`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      book_id: selectedBookId.value,
      action: "repair_chapter",
      engine_mode: aiForm.engine_mode,
      chapter_file: tomatoTargetFile.value,
      extra_data: {
        model_tier: dispatchModelId.value,
        reasoning_effort: aiForm.reasoning_effort
      },
      prompt: `对章节 ${tomatoTargetFile.value} 进行错别字纠偏、番茄审稿违禁词规避及节奏润色。`
    })
  });
  const data = await res.json().catch(() => ({}));
  emit("toast", res.ok ? "已派发 AI 深度精修回炉任务" : data.error || data.detail || "精修任务派发失败");
}

function downloadTomatoZip() {
  window.open(novelApiUrl(`/export_tomato_zip?book=${encodeURIComponent(selectedBookId.value)}`), "_blank");
}

function openFanqieModal() {
  showFanqieModal.value = true;
}

// Chapter Extras & Illustrations
async function initExtrasPanel() {
  if (!chapters.value.length) {
    extrasTargetFile.value = "";
    extrasData.value = null;
    extrasForm.author_note = "";
    extrasForm.comments_text = "";
    return;
  }
  if (!extrasTargetFile.value || !chapters.value.some((c) => c.filename === extrasTargetFile.value)) {
    extrasTargetFile.value = chapters.value[chapters.value.length - 1].filename;
  }
  await loadChapterExtras();
}

async function loadChapterExtras() {
  const targetBook = selectedBookId.value;
  const targetFile = extrasTargetFile.value;
  extrasData.value = null;
  extrasForm.author_note = "";
  extrasForm.comments_text = "";
  if (!targetBook || !targetFile) return;
  return extrasReq.run(async (ctx) => {
    try {
      const res = await novelApiFetch(
        `/chapter_extras?book=${encodeURIComponent(targetBook)}&file=${encodeURIComponent(targetFile)}`,
        { signal: ctx.signal }
      );
      if (!ctx.isCurrent() || selectedBookId.value !== targetBook || extrasTargetFile.value !== targetFile) return;
      if (res.ok) {
        const data = await res.json();
        if (!ctx.isCurrent() || selectedBookId.value !== targetBook || extrasTargetFile.value !== targetFile) return;
        extrasData.value = data.meta || data;
        extrasForm.author_note = data.meta?.author_note || "";
        extrasForm.comments_text = (data.meta?.chapter_comments || []).join("\n");
      }
    } catch {}
  });
}

async function saveChapterExtras() {
  if (loadingExtras.value || savingExtras.value || !extrasTargetFile.value) return;
  const targetBook = selectedBookId.value;
  const targetFile = extrasTargetFile.value;
  const noteSnapshot = extrasForm.author_note;
  const comments = extrasForm.comments_text
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
  savingExtras.value = true;
  try {
    const res = await novelApiFetch("/save_chapter_notes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: targetBook,
        file: targetFile,
        author_note: noteSnapshot,
        chapter_comments: comments
      })
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok) emit("toast", "作者有话说与互动章评已保存");
    else emit("toast", formatNovelHttpError(res, data, "保存互动文案失败"));
  } catch {
    emit("toast", "网络异常，未能保存互动文案");
  } finally {
    savingExtras.value = false;
  }
}

async function dispatchIllustTask() {
  const prefix = IS_CLOUD_WEB ? "" : "/cloud";
  const res = await novelApiFetch(`${prefix}/dispatch_task`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      book_id: selectedBookId.value,
      action: "generate_chapter_illustrations",
      engine_mode: aiForm.engine_mode,
      chapter_file: extrasTargetFile.value,
      image_count: 4,
      extra_data: {
        model_tier: dispatchModelId.value,
        reasoning_effort: aiForm.reasoning_effort
      }
    })
  });
  const data = await res.json().catch(() => ({}));
  emit("toast", res.ok ? "已下发 AI 章节插图绘制任务" : data.error || data.detail || "下发失败");
}

// Settings Docs
async function loadSettings() {
  const targetBook = selectedBookId.value;
  if (!targetBook) return;
  try {
    const res = await novelApiFetch(`/settings?book=${encodeURIComponent(targetBook)}`);
    if (selectedBookId.value !== targetBook) return;
    if (res.ok) {
      const data = await res.json();
      if (selectedBookId.value !== targetBook) return;
      settingDocs.value = data.settings || data.files || [];
      if (settingDocs.value.length > 0 && !activeSettingFile.value) {
        await openSettingDoc(settingDocs.value[0].filename || settingDocs.value[0]);
      } else if (settingDocs.value.length === 0) {
        activeSettingFile.value = "";
        activeSettingContent.value = "";
      }
    }
  } catch {}
}

async function openSettingDoc(fname) {
  const targetBook = selectedBookId.value;
  if (!targetBook || !fname) return;
  activeSettingFile.value = fname;
  activeSettingContent.value = "";
  return settingDocReq.run(async (ctx) => {
    try {
      const res = await novelApiFetch(
        `/setting?book=${encodeURIComponent(targetBook)}&file=${encodeURIComponent(fname)}`,
        { signal: ctx.signal }
      );
      if (!ctx.isCurrent() || selectedBookId.value !== targetBook || activeSettingFile.value !== fname) return;
      if (res.ok) {
        const data = await res.json();
        if (!ctx.isCurrent() || selectedBookId.value !== targetBook || activeSettingFile.value !== fname) return;
        activeSettingContent.value = data.content || "";
      }
    } catch {}
  });
}

async function saveSettingDoc() {
  if (!activeSettingFile.value || loadingSettingDoc.value || savingSetting.value) return;
  const targetBook = selectedBookId.value;
  const targetFile = activeSettingFile.value;
  const snapshotContent = activeSettingContent.value;
  savingSetting.value = true;
  try {
    const res = await novelApiFetch("/save_setting", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ book: targetBook, file: targetFile, content: snapshotContent })
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok) emit("toast", "设定文档已保存");
    else emit("toast", formatNovelHttpError(res, data, "保存设定文档失败"));
  } catch {
    emit("toast", "网络异常，未能保存设定文档");
  } finally {
    savingSetting.value = false;
  }
}

async function createNewSettingDoc() {
  const fname = await requestDialog({ title: "新建设定文档", message: "输入 Markdown 文件名", input: "设定文件名", initial: "02_新增设定.md", action: "创建" });
  if (!fname) return;
  settingDocReq.invalidate();
  activeSettingFile.value = fname.endsWith(".md") ? fname : fname + ".md";
  activeSettingContent.value = `# ${activeSettingFile.value.replace(".md", "")}\n\n`;
  await saveSettingDoc();
  await loadSettings();
}

// AI & Queue & Modals
function loadSavedAgentPrefs() {
  try {
    return JSON.parse(safeStorage.get("nrh_agent_prefs") || "{}");
  } catch {
    return {};
  }
}

function saveAgentPrefs() {
  try {
    const prefs = loadSavedAgentPrefs();
    prefs._engine = aiForm.engine_mode;
    prefs[aiForm.engine_mode] = {
      model: aiForm.model_tier,
      effort: aiForm.reasoning_effort
    };
    safeStorage.set("nrh_agent_prefs", JSON.stringify(prefs));
  } catch {}
}

function applyAgentSelection() {
  const prefs = loadSavedAgentPrefs();
  if (prefs._engine && enginesList.value.some((e) => e.id === prefs._engine) && !aiForm.model_tier) {
    aiForm.engine_mode = prefs._engine;
  } else if (!enginesList.value.some((e) => e.id === aiForm.engine_mode) && enginesList.value.length > 0) {
    aiForm.engine_mode = enginesList.value[0].id;
  }

  const models = currentEngineModels.value;
  const saved = prefs[aiForm.engine_mode] || {};
  const currentModel = modelForId(models, aiForm.model_tier);
  const savedModel = modelForId(models, saved.model);
  const active = [currentModel, savedModel, models.find(m => m.is_default && !m.disabled), models.find(m => !m.disabled)]
    .find(m => m && !m.disabled) || models[0];
  aiForm.model_tier = active?.id || "";
  aiForm.reasoning_effort = chosenEffort(active, active === currentModel ? aiForm.reasoning_effort : active === savedModel ? saved.effort : "");
}

async function loadAiPanelData() {
  const prefix = IS_CLOUD_WEB ? "" : "/cloud";
  const applyEngines = (ed) => {
    if (ed?.engines?.length) {
      enginesList.value = ed.engines;
      applyAgentSelection();
      if (!IS_CLOUD_WEB && ed.engines.some((e) => e.available)) {
        aiStatus.online = true;
      }
    }
  };
  await Promise.allSettled([
    novelApiFetch(`${prefix}/engines`)
      .then(async (r) => (r.ok ? applyEngines(await r.json()) : null))
      .catch(() => null),
    novelApiFetch(`${prefix}/status`)
      .then(async (r) => (r.ok ? Object.assign(aiStatus, await r.json()) : null))
      .catch(() => null),
    novelApiFetch(`${prefix}/active_tasks`)
      .then(async (r) => {
        if (r.ok) activeTasks.value = (await r.json()).active_tasks || [];
      })
      .catch(() => null),
    novelApiFetch(`${prefix}/auto_write_status`)
      .then(async (r) => {
        if (r.ok) autoWriteStatus.value = await r.json();
      })
      .catch(() => null)
  ]);
  if (selectedBookId.value && subPanel.value === "ai") {
    await checkOutlines();
  }
}

async function refreshAgentsCatalog() {
  const prefix = IS_CLOUD_WEB ? "" : "/cloud";
  try {
    await novelApiFetch(`${prefix}/refresh_agents`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
  } catch {}
  await loadAiPanelData();
  emit("toast", "已刷新执行引擎与实时模型目录");
}

function onEngineChange() {
  aiForm.model_tier = "";
  aiForm.reasoning_effort = "";
  applyAgentSelection();
  saveAgentPrefs();
}

function onModelChange() {
  aiForm.reasoning_effort = chosenEffort(currentModelObj.value);
  saveAgentPrefs();
}

async function checkOutlines() {
  const targetBook = selectedBookId.value;
  if (!targetBook) return;
  const count = aiForm.chapter_count || 1;
  return outlineReq.run(async (ctx) => {
    try {
      const res = await novelApiFetch(
        `/outline_check?book=${encodeURIComponent(targetBook)}&count=${count}`,
        { signal: ctx.signal }
      );
      if (!ctx.isCurrent() || selectedBookId.value !== targetBook) return;
      if (res.ok) outlineCheckInfo.value = (await res.json()).check;
    } catch {}
  });
}

async function submitAiTask() {
  dispatching.value = true;
  aiMessage.value = "";
  const prefix = IS_CLOUD_WEB ? "" : "/cloud";
  const actionMap = { outline: "evolve_settings" };
  try {
    const res = await novelApiFetch(`${prefix}/dispatch_task`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book_id: selectedBookId.value,
        action: actionMap[aiForm.workflow] || "creative_instruction",
        engine_mode: aiForm.engine_mode,
        prompt: aiForm.prompt || "严格依循00_设定集推进剧情并留章节钩子。",
        extra_data: {
          workflow: aiForm.workflow,
          model_tier: dispatchModelId.value,
          reasoning_effort: aiForm.reasoning_effort,
          chapter_count: aiForm.chapter_count,
          auto_ensure_outline: true
        }
      })
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok) {
      aiMessage.value = "✓ 任务已派发入列！";
      aiForm.prompt = "";
      await loadAiPanelData();
    } else {
      aiMessage.value = data.error || data.detail || "下发失败";
    }
  } finally {
    dispatching.value = false;
  }
}

async function cancelTask(tid) {
  const prefix = IS_CLOUD_WEB ? "" : "/cloud";
  await novelApiFetch(`${prefix}/cancel_task`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id: tid })
  });
  await loadAiPanelData();
}

async function wakeClient() {
  const prefix = IS_CLOUD_WEB ? "" : "/cloud";
  await novelApiFetch(`${prefix}/dispatch_task`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action: "wake_antigravity", book_id: selectedBookId.value, engine_mode: aiForm.engine_mode })
  });
  emit("toast", "已发送唤醒电脑端工作区信号");
}

function openCreateBook() {
  showCreateBook.value = true;
}

function openEditBook() {
  if (!activeBook.value) return;
  Object.assign(editBookForm, {
    title: activeBook.value.title || "",
    author: activeBook.value.author || "",
    genre: activeBook.value.genre || "",
    novel_type: activeBook.value.novel_type || "million_long",
    description: activeBook.value.description || "",
    cover_base64: ""
  });
  showEditBook.value = true;
}

function onCoverFilePicked(e) {
  const f = e.target.files?.[0];
  if (!f) return;
  const reader = new FileReader();
  reader.onload = () => {
    editBookForm.cover_base64 = String(reader.result || "");
  };
  reader.readAsDataURL(f);
}

async function submitEditBook() {
  if (submittingMeta.value) return;
  submittingMeta.value = true;
  try {
    const res = await novelApiFetch("/book_meta", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ book_id: selectedBookId.value, ...editBookForm })
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok) {
      showEditBook.value = false;
      coverVersion.value++;
      await loadBooks();
      emit("refresh-novels");
      emit("toast", "作品资料与封面已更新");
    } else {
      emit("toast", formatNovelHttpError(res, data, "保存作品资料失败"));
    }
  } catch {
    emit("toast", "网络异常，未能保存作品资料");
  } finally {
    submittingMeta.value = false;
  }
}

async function confirmDeleteCurrentBook() {
  if (submittingMeta.value) return;
  const targetBook = selectedBookId.value;
  const t = activeBook.value?.title;
  const ans = await requestDialog({ title: "删除小说", message: `输入完整书名「${t}」确认移入回收站`, input: "完整书名", action: "移入回收站", danger: true });
  if (!ans || selectedBookId.value !== targetBook) return;
  submittingMeta.value = true;
  try {
    const res = await novelApiFetch("/delete_book", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ book_id: targetBook, confirm_title: ans })
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok) {
      showEditBook.value = false;
      clearActiveBookSubPanels({ clearSelectedId: true });
      await loadBooks();
      emit("refresh-novels");
      emit("refresh-series");
      emit("toast", data.message || "已安全移入回收站");
    } else {
      emit("toast", formatNovelHttpError(res, data, "删除失败"));
    }
  } catch {
    emit("toast", "网络异常，删除请求未完成");
  } finally {
    submittingMeta.value = false;
  }
}

async function deleteChapter(ch) {
  if (!ch?.filename) return;
  const ok = await requestDialog({ title: "删除章节", message: `将「${ch.title || ch.filename}」移入回收站？`, action: "移入回收站", danger: true });
  if (!ok) return;
  const res = await novelApiFetch("/delete_chapter", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ book_id: selectedBookId.value, file: ch.filename })
  });
  const data = await res.json().catch(() => ({}));
  if (res.ok) {
    if (readingChapter.value?.filename === ch.filename) readingChapter.value = null;
    await loadChapters();
    await loadBooks();
    emit("refresh-novels");
    emit("toast", data.message || "章节已安全移入回收站");
  } else {
    emit("toast", data.detail || data.error || "删除章节失败");
  }
}

async function openSettingsModal() {
  const res = await novelApiFetch("/app_settings");
  if (res.ok) Object.assign(sysSettings, (await res.json()).settings || {});
  showSettingsModal.value = true;
}

async function saveSysSettings() {
  const res = await novelApiFetch("/app_settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(sysSettings)
  });
  const data = await res.json().catch(() => ({}));
  if (res.ok) {
    showSettingsModal.value = false;
    await loadAiPanelData();
    emit("toast", "系统全局设置已保存");
  } else {
    emit("toast", data.detail || data.error || "保存系统设置失败");
  }
}

async function testDeepSeek() {
  const res = await novelApiFetch("/test_deepseek", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      api_key: sysSettings.deepseek_api_key,
      use_saved_key: sysSettings.deepseek_api_key === "********",
      base_url: sysSettings.deepseek_base_url
    })
  });
  const data = await res.json().catch(() => ({}));
  emit("toast", data.message || (data.ok ? "DeepSeek 连通成功" : "测试失败"));
}

async function openAutoWriteModal() {
  await loadAiPanelData();
  showAutoWriteModal.value = true;
}

async function triggerAutoWriteNow() {
  const prefix = IS_CLOUD_WEB ? "" : "/cloud";
  const res = await novelApiFetch(`${prefix}/trigger_auto_write`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ force: true })
  });
  const data = await res.json().catch(() => ({}));
  emit("toast", data.message || "已触发自动连更");
}

async function openTasksModal() {
  await loadAiPanelData();
  showTasksModal.value = true;
}

async function triggerSyncNow() {
  syncingNow.value = true;
  try {
    if (!IS_CLOUD_WEB) {
      await apiFetch("/api/sync/db-now", { method: "POST" });
    } else {
      await novelApiFetch("/request_sync", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    }
    await loadBooks();
    emit("toast", "本地 ↔ 云端统一数据库已同步");
  } finally {
    syncingNow.value = false;
  }
}

async function submitCreateBook() {
  if (!newBookForm.title) {
    emit("toast", "请填写作品名称");
    return;
  }
  const res = await novelApiFetch("/books/create", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(newBookForm)
  });
  const data = await res.json().catch(() => ({}));
  if (res.ok) {
    showCreateBook.value = false;
    selectedBookId.value = data.book_id;
    newBookForm.title = "";
    newBookForm.description = "";
    await loadBooks();
    emit("refresh-novels");
    emit("toast", `新小说《${selectedBookId.value}》已写入统一库`);
  } else {
    emit("toast", data.detail || data.error || "新建小说失败");
  }
}

async function submitNewChapter() {
  if (!newChapForm.file || !newChapForm.content) {
    emit("toast", "请填写章节文件名和正文内容");
    return;
  }
  const fname = newChapForm.file.endsWith(".md") ? newChapForm.file : `${newChapForm.file}.md`;
  const res = await novelApiFetch("/save_chapter", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      book: selectedBookId.value,
      volume: newChapForm.volume || "第一卷",
      file: fname,
      content: newChapForm.content
    })
  });
  const data = await res.json().catch(() => ({}));
  if (res.ok) {
    showCreateChapter.value = false;
    newChapForm.file = "";
    newChapForm.content = "";
    await loadChapters();
    if (subPanel.value === "ai") await checkOutlines();
    emit("toast", `章节 ${fname} 已保存`);
  } else {
    emit("toast", data.detail || data.error || "章节保存失败");
  }
}

function openLinkedComic() {
  if (linkedComicForBook.value) {
    emit("open-comic-reader", {
      seriesId: linkedComicForBook.value.series_id,
      volumeNumber: linkedComicForBook.value.volume_number || 1,
      pageNumber: 1
    });
  }
}

async function adaptBookToComic() {
  if (!activeBook.value) return;
  if (linkedComicForBook.value) {
    emit("open-studio", linkedComicForBook.value.series_id);
    return;
  }
  adapting.value = true;
  const bid = activeBook.value.id || activeBook.value.title;
  const safeId = "novel_" + Math.abs(Array.from(String(bid)).reduce((a, c) => ((a << 5) - a + c.charCodeAt(0)) | 0, 0));
  try {
    const res = await apiFetch("/api/series/create", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        series_id: safeId,
        title: `${activeBook.value.title}·漫改版`,
        subtitle: `由统一小说库《${activeBook.value.title}》外键联动漫改`,
        era: parseTags(activeBook.value.genre)[0] || "国风奇幻",
        tags: ["小说漫改", "统一库联动", "动态漫"],
        first_vol_title: "第一卷：初章漫改",
        first_vol_summary: activeBook.value.description || `基于《${activeBook.value.title}》开篇改编。`,
        planned_pages: 22,
        source_book_id: bid,
        chapter_file: chapters.value[0]?.filename || ""
      })
    });
    if (res.ok) {
      await loadBooks();
      emit("toast", `《${activeBook.value.title}》已建立数据库外键关联并导入唐漫阁`);
    }
    emit("open-studio", safeId);
  } finally {
    adapting.value = false;
  }
}

watch(
  () => [aiForm.chapter_count, subPanel.value],
  ([, panel]) => {
    if (panel === "ai" && selectedBookId.value) {
      checkOutlines();
    }
  }
);

async function applyExternalNovelNavigation(bid, chFile) {
  if (bid && books.value.some((b) => (b.id || b.title) === bid) && selectedBookId.value !== bid) {
    selectedBookId.value = bid;
    await onBookChange();
  }
  if (catalogError.value || (bid && bid !== selectedBookId.value)) return;
  if (chFile) {
    const match = chapters.value.find((c) => c.filename === chFile || c.filename.startsWith(chFile.replace(/\.md$/i, "")));
    if (match) return openChapter(match);
    emit("toast", "目录中未找到指定章节");
    return;
  }
  if (bid === selectedBookId.value) await resumeReading();
}

watch(
  () => [props.initialBookId, props.initialChapterFile, props.navigationId],
  ([bid, chFile]) => {
    if (bid) applyExternalNovelNavigation(bid, chFile);
  }
);

function handleBack() {
  if (readingChapter.value) {
    if (tomatoReaderRef.value?.handleBack) {
      return tomatoReaderRef.value.handleBack();
    }
    readingChapter.value = null;
    return true;
  }
  if (lightboxImg.value) { lightboxImg.value = ""; return true; }
  if (showCreateChapter.value) { showCreateChapter.value = false; return true; }
  if (showCreateBook.value) { showCreateBook.value = false; return true; }
  if (showGuideModal.value) { showGuideModal.value = false; return true; }
  if (showFanqieModal.value) { showFanqieModal.value = false; return true; }
  if (showTasksModal.value) { showTasksModal.value = false; return true; }
  if (showAutoWriteModal.value) { showAutoWriteModal.value = false; return true; }
  if (showSettingsModal.value) { showSettingsModal.value = false; return true; }
  if (showEditBook.value) { showEditBook.value = false; return true; }
  if (showBookHall.value) { showBookHall.value = false; return true; }
  return false;
}

function flushReadingProgress() {
  tomatoReaderRef.value?.flushReadingProgress?.();
  return progressQueue.flush({ keepalive: true });
}

function isReading() {
  return Boolean(readingChapter.value);
}

function onPageHideFlush() {
  void flushReadingProgress();
}

defineExpose({ handleBack, flushReadingProgress, isReading });

onMounted(async () => {
  if (typeof window !== "undefined") {
    window.addEventListener("pagehide", onPageHideFlush);
  }
  await loadBooks();
  if (props.initialBookId) {
    await applyExternalNovelNavigation(props.initialBookId, props.initialChapterFile);
  }
  if (props.isAdmin) loadAiPanelData();
});

onBeforeUnmount(() => {
  unmounted = true;
  if (typeof window !== "undefined") {
    window.removeEventListener("pagehide", onPageHideFlush);
  }
  tomatoReaderRef.value?.flushReadingProgress?.();
  void progressQueue.flush({ keepalive: true });
  booksReq.invalidate();
  settingDocReq.invalidate();
  tomatoAuditReq.invalidate();
  extrasReq.invalidate();
  outlineReq.invalidate();
});
</script>

<style scoped>
.novel-hub-view {
  padding: 18px 24px 40px;
  overflow-y: auto;
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.novel-hero-card {
  background: linear-gradient(145deg, #211912 0%, #14100d 100%);
  border: 1px solid rgba(216, 177, 110, 0.36);
  border-radius: 18px;
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  box-shadow: 0 14px 36px rgba(0, 0, 0, 0.52);
}

.nh-book-select-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.nh-badge {
  font-size: 12.5px;
  color: #f5dda9;
  font-weight: 700;
}
.nh-select {
  flex: 1;
  min-width: 180px;
  max-width: 100%;
  padding: 6px 12px;
  border-radius: 999px;
  background: #120e0b;
  border: 1px solid rgba(216, 177, 110, 0.4);
  color: #f7ebd6;
  font-size: 12.5px;
}
.nh-quick-pills {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.nh-icon-pill {
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 6px 11px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.05);
  border: 1px solid rgba(216, 177, 110, 0.32);
  color: #efe1c6;
  font-size: 11.5px;
  white-space: nowrap;
}
.nh-icon-pill.gold {
  background: linear-gradient(135deg, #f3d8a0, #c49245);
  color: #191107;
  font-weight: 700;
}
.nh-icon-pill.danger {
  border-color: rgba(239, 68, 68, 0.48);
  color: #fca5a5;
}

.nh-hero-body {
  display: flex;
  gap: 16px;
  align-items: flex-start;
}
/* FIXED: Strict 3:4 aspect-ratio book cover with book-cloth fallback */
.nh-book-cloth {
  position: relative;
  display: grid;
  place-items: center;
  background: repeating-linear-gradient(90deg, #2b231a 0 2px, #30271d 2px 3px);
  color: #dac193;
}
.nh-cloth-name {
  writing-mode: vertical-rl;
  max-height: 78%;
  max-width: 66%;
  overflow: hidden;
  border-block: 1px solid #8d764f;
  padding: 5px;
  letter-spacing: 0.1em;
  font-size: 13px;
}
.nh-cover-wrap {
  width: 114px;
  aspect-ratio: 3 / 4;
  flex-shrink: 0;
  align-self: flex-start;
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid rgba(242, 206, 138, 0.48);
  box-shadow: 0 8px 22px rgba(0, 0, 0, 0.55);
}
.nh-cover-wrap img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.nh-cover-wrap img[hidden],
.nh-hall-card img[hidden] {
  display: none;
}

.nh-book-meta {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.nh-title-line {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.nh-title-line h2 {
  margin: 0;
  font-size: 19px;
  color: #fff3da;
}
.nh-linked-tag {
  cursor: pointer;
  font-size: 11px;
  padding: 3px 9px;
  border-radius: 999px;
  background: rgba(94, 214, 144, 0.14);
  border: 1px solid rgba(94, 214, 144, 0.42);
  color: #82ecac;
}
.nh-tags-row {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.nh-tag {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 6px;
  background: rgba(216, 177, 110, 0.12);
  border: 1px solid rgba(216, 177, 110, 0.25);
  color: #ebd09b;
}
.nh-stats-line {
  display: flex;
  gap: 7px;
  font-size: 12px;
  color: #b7a48a;
  flex-wrap: wrap;
}
.nh-desc {
  margin: 0;
  font-size: 12.5px;
  color: #cab9a1;
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.nh-progress-wrap {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.nh-progress-label {
  display: flex;
  justify-content: space-between;
  font-size: 11.5px;
  color: #e5cb9a;
}
.nh-progress-track {
  height: 6px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.08);
  overflow: hidden;
}
.nh-progress-fill {
  height: 100%;
  background: linear-gradient(90deg, #c68e38, #f7dfaa);
  border-radius: 999px;
}
.nh-cta-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.btn-adapt-gold {
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 9px 18px;
  border-radius: 999px;
  border: 1px solid #fff0cf;
  background: linear-gradient(135deg, #f7dfad 0%, #c68e38 100%);
  color: #191107;
  font-size: 13px;
  font-weight: 800;
  box-shadow: 0 6px 20px rgba(216, 177, 110, 0.32);
}
.btn-read-outline {
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 8px 14px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.05);
  border: 1px solid rgba(216, 177, 110, 0.36);
  color: #f4e2be;
  font-size: 12.5px;
}

.nh-tiles-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
}
.nh-tile {
  cursor: pointer;
  background: rgba(15, 12, 9, 0.72);
  border: 1px solid rgba(216, 177, 110, 0.24);
  border-radius: 12px;
  padding: 9px 4px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 5px;
  color: #dfd0b8;
  font-size: 11.5px;
}
.nh-tile.active,
.nh-tile:hover {
  background: rgba(216, 177, 110, 0.14);
  border-color: rgba(242, 206, 138, 0.65);
  color: #fff2d6;
}
.nh-tile-ico {
  color: #e7c07b;
}

.nh-panel {
  background: #17130f;
  border: 1px solid rgba(216, 177, 110, 0.22);
  border-radius: 16px;
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.nh-panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.nh-panel-head h3 {
  margin: 0;
  font-size: 16px;
  color: #f5dda9;
}
.nh-panel-sub {
  font-size: 12px;
  color: #9e8e78;
}
.nh-head-right {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}
.nh-search-mini {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 11px;
  border-radius: 999px;
  background: #0f0d0b;
  border: 1px solid rgba(216, 177, 110, 0.28);
  color: #b7a48a;
}
.nh-search-mini input {
  background: transparent;
  border: none;
  outline: none;
  color: #f5ecdc;
  font-size: 12px;
  width: 110px;
}

.nh-vol-group {
  border: 1px solid rgba(216, 177, 110, 0.2);
  border-radius: 12px;
  overflow: hidden;
  margin-bottom: 10px;
}
.nh-vol-header {
  cursor: pointer;
  padding: 10px 14px;
  background: rgba(216, 177, 110, 0.08);
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: #f4e2c1;
}
.nh-vol-left,
.nh-vol-right {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}
.nh-vol-right .rotated {
  transform: rotate(90deg);
}
.gold-ico {
  color: #d8b16e;
}
.nh-chapters-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 8px;
  padding: 10px;
  background: #120f0c;
}
.nh-ch-card {
  cursor: pointer;
  padding: 10px 12px;
  border-radius: 10px;
  background: #1b1611;
  border: 1px solid rgba(216, 177, 110, 0.18);
}
.nh-ch-card:hover {
  border-color: rgba(242, 206, 138, 0.56);
}
.nh-ch-title {
  font-size: 13px;
  color: #f3e4ca;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.nh-ch-meta {
  display: flex;
  justify-content: space-between;
  font-size: 11px;
  color: #9e8d76;
  margin-top: 4px;
}

.ai-status-row,
.ai-wf-tabs,
.nh-tomato-picker {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}
.ai-chip {
  font-size: 11.5px;
  padding: 4px 10px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.05);
  border: 1px solid rgba(216, 177, 110, 0.25);
  color: #b8a78f;
}
.ai-chip.online {
  border-color: rgba(94, 214, 144, 0.45);
  color: #84eca9;
}
.ai-form-grid,
.nh-extras-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.nh-outline-check {
  padding: 9px 12px;
  border-radius: 10px;
  background: rgba(216, 177, 110, 0.08);
  border: 1px solid rgba(216, 177, 110, 0.28);
  font-size: 12.5px;
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.nh-lbl {
  display: block;
  font-size: 12px;
  color: #d4b98d;
  margin-bottom: 4px;
}
.nh-input,
.nh-editor-area {
  width: 100%;
  padding: 9px 11px;
  border-radius: 10px;
  background: #0f0c09;
  border: 1px solid rgba(216, 177, 110, 0.28);
  color: #f6ebd9;
  font-size: 13px;
  outline: none;
}
.nh-editor-area.full {
  flex: 1;
  min-height: 360px;
  line-height: 1.8;
}
.ai-dispatch-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.ai-msg {
  font-size: 12.5px;
  color: #f5dda9;
}
.ai-task-item {
  padding: 10px 12px;
  border-radius: 10px;
  background: #120e0b;
  border: 1px solid rgba(216, 177, 110, 0.2);
}
.ai-task-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: #f3dfb8;
}
.ai-task-log {
  font-size: 11.5px;
  color: #9e8d76;
  margin-top: 4px;
}

.nh-settings-layout {
  display: grid;
  grid-template-columns: 190px 1fr;
  gap: 12px;
}
.nh-setting-files {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.nh-setting-item {
  cursor: pointer;
  text-align: left;
  padding: 8px 10px;
  border-radius: 8px;
  background: #120e0b;
  border: 1px solid rgba(216, 177, 110, 0.2);
  color: #dccab0;
  font-size: 12px;
}
.nh-setting-item.active {
  border-color: #f5dda9;
  color: #fff2d6;
  background: rgba(216, 177, 110, 0.14);
}
.nh-se-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
  color: #f3d79e;
  font-size: 13px;
}

.nh-audit-summary {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  font-size: 12.5px;
  color: #e4d4b9;
  padding: 10px 12px;
  border-radius: 10px;
  background: rgba(216, 177, 110, 0.08);
}
.nh-tomato-list {
  display: flex;
  gap: 7px;
  flex-wrap: wrap;
}
.t-hit.warn {
  padding: 3px 9px;
  border-radius: 6px;
  background: rgba(239, 68, 68, 0.2);
  color: #fca5a5;
  font-size: 12px;
}

.nh-illust-imgs {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 8px;
}
.nh-illust-imgs img {
  cursor: pointer;
  width: 100%;
  aspect-ratio: 16 / 9;
  object-fit: cover;
  border-radius: 10px;
  border: 1px solid rgba(216, 177, 110, 0.3);
}

.nh-ch-comic-pill {
  margin-top: 6px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 11px;
  color: #f3d8a0;
  background: rgba(216, 177, 110, 0.14);
  border: 1px solid rgba(216, 177, 110, 0.36);
}
.nh-ch-del-btn {
  cursor: pointer;
  background: transparent;
  border: none;
  font-size: 12px;
  opacity: 0.72;
  padding: 0 2px;
}
.nh-ch-del-btn:hover {
  opacity: 1;
}

/* Modals */
.nh-modal-mask {
  position: fixed;
  inset: 0;
  z-index: 220;
  background: rgba(8, 6, 4, 0.84);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 14px;
}
.nh-modal-box {
  width: 100%;
  max-width: 460px;
  max-height: 88vh;
  overflow-y: auto;
  background: #19140f;
  border: 1px solid rgba(216, 177, 110, 0.48);
  border-radius: 16px;
  padding: 18px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.nh-modal-box.wide {
  max-width: 660px;
}
.nh-modal-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
}
.nh-modal-top h3,
.nh-modal-box h3 {
  margin: 0;
  color: #ffeac2;
}
.nh-hall-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
  gap: 12px;
}
.nh-hall-card {
  cursor: pointer;
  background: #120e0b;
  border: 1px solid rgba(216, 177, 110, 0.25);
  border-radius: 12px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.nh-hall-card.active {
  border-color: #f7dfaa;
  box-shadow: 0 0 18px rgba(216, 177, 110, 0.28);
}
.nh-hall-cover {
  width: 100%;
  aspect-ratio: 3 / 4;
  overflow: hidden;
}
.nh-hall-card img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.nh-hall-info {
  padding: 9px 10px;
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 11.5px;
  color: #b7a48a;
}
.nh-hall-info strong {
  color: #f6e6c2;
  font-size: 13px;
}
.nh-switch-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.04);
  font-size: 12.5px;
}
.nh-sub-box {
  padding: 10px;
  border-radius: 10px;
  background: #120e0b;
  border: 1px solid rgba(216, 177, 110, 0.2);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.nh-settings-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.nh-guide-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
  font-size: 13px;
  line-height: 1.7;
  color: #dfcfb5;
}
.nh-modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 6px;
}
.nh-lightbox-img {
  max-width: 92vw;
  max-height: 86vh;
  border-radius: 12px;
}
.nh-empty {
  text-align: center;
  color: #9e8d76;
  padding: 20px 10px;
  font-size: 13px;
}

@media (max-width: 768px) {
  .novel-hub-view {
    padding: 12px 12px 92px;
    gap: 12px;
  }
  .nh-hero-body {
    flex-direction: row;
    align-items: flex-start;
    gap: 12px;
  }
  .nh-cover-wrap {
    width: 88px;
    aspect-ratio: 3 / 4;
  }
  .nh-title-line h2 {
    font-size: 16px;
  }
  .nh-tiles-grid {
    grid-template-columns: repeat(5, minmax(0, 1fr));
    gap: 5px;
  }
  .nh-tile {
    padding: 7px 2px;
    font-size: 10px;
  }
  .nh-settings-layout,
  .ai-form-grid,
  .nh-extras-grid {
    grid-template-columns: 1fr;
  }
}
</style>
