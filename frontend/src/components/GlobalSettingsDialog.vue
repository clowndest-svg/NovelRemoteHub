<template>
  <Teleport to="body">
    <dialog
      ref="dialogRef"
      class="ms-dialog wide"
      aria-label="全局设置与回收站"
      @cancel.prevent="close"
      @click.self="close"
    >
      <div class="ms-dialog-shell">
        <header class="ms-dialog-head">
          <div class="gs-head-left">
            <h2 class="font-serif-tang">全局设置与回收站</h2>
            <div class="gs-tabs" role="tablist" aria-label="设置分区">
              <button
                type="button"
                role="tab"
                class="gs-tab"
                :aria-selected="activeTab === 'settings'"
                :class="{ active: activeTab === 'settings' }"
                @click="activeTab = 'settings'"
              >
                <SlidersHorizontal :size="14" aria-hidden="true" />
                <span>全局创作与引擎</span>
              </button>
              <button
                type="button"
                role="tab"
                class="gs-tab"
                :aria-selected="activeTab === 'trash'"
                :class="{ active: activeTab === 'trash' }"
                @click="switchToTrash"
              >
                <Trash2 :size="14" aria-hidden="true" />
                <span>回收站 ({{ trashItems.length }})</span>
              </button>
            </div>
          </div>
          <button type="button" class="tm-dialog-close" aria-label="关闭" @click="close">
            <X :size="18" aria-hidden="true" />
          </button>
        </header>

        <!-- Tab 1: 全局创作 / DeepSeek / 自动连更与巡检看板 -->
        <div v-if="activeTab === 'settings'" class="ms-dialog-body">
          <div v-if="loadingSettings" class="gs-state" role="status">正在读取全局设置…</div>
          <div v-else-if="settingsError" class="gs-state error" role="alert">
            <span>{{ settingsError }}</span>
            <button type="button" class="ms-btn" @click="loadSettings">重试</button>
          </div>
          <template v-else>
            <!-- 分区 1：写作规范与上下文预算 -->
            <section class="gs-section">
              <h3 class="gs-sec-title">写作规范与记忆上下文</h3>
              <div class="gs-grid-2">
                <div class="gs-field">
                  <span class="gs-label">默认执行引擎</span>
                  <ThemeChoice v-model="settings.default_engine" label="默认执行引擎" :options="engineChoices" />
                </div>
                <div class="gs-field">
                  <label class="gs-label" for="gs-default-model">默认模型标识</label>
                  <input id="gs-default-model" v-model.trim="settings.default_model" class="ms-input" />
                </div>
                <div class="gs-field">
                  <span class="gs-label">默认思考深度</span>
                  <ThemeChoice v-model="settings.default_effort" label="默认思考深度" :options="effortChoices" />
                </div>
                <div class="gs-field">
                  <label class="gs-label" for="gs-words">目标单章字数区间</label>
                  <input id="gs-words" v-model.trim="settings.default_chapter_words" class="ms-input tabular-nums" placeholder="4000-5000" />
                </div>
                <div class="gs-field">
                  <label class="gs-label" for="gs-batch">默认批量连更章数（1–100）</label>
                  <input id="gs-batch" v-model.number="settings.batch_count" type="number" min="1" max="100" class="ms-input tabular-nums" />
                </div>
                <div class="gs-field">
                  <span class="gs-label">上下文注入模式</span>
                  <ThemeChoice v-model="settings.writing_context_mode" label="上下文注入模式" :options="contextModeChoices" />
                </div>
                <div class="gs-field">
                  <label class="gs-label" for="gs-ctx-chars">上下文字符预算（24000–800000）</label>
                  <input id="gs-ctx-chars" v-model.number="settings.writing_context_chars" type="number" min="24000" max="800000" step="4000" class="ms-input tabular-nums" />
                </div>
                <div class="gs-field">
                  <label class="gs-label" for="gs-font-size">默认阅读器字号（14–32）</label>
                  <input id="gs-font-size" v-model.number="settings.reader_font_size" type="number" min="14" max="32" class="ms-input tabular-nums" />
                </div>
              </div>

              <div class="gs-toggles">
                <label class="gs-check"><input v-model="settings.auto_read_previous" type="checkbox" /><span>续写前自动回读上一章末尾上下文</span></label>
                <label class="gs-check"><input v-model="settings.auto_check_ledger" type="checkbox" /><span>写作前自动核对角色状态与未回收伏笔账本</span></label>
                <label class="gs-check"><input v-model="settings.strict_tomato_layout" type="checkbox" /><span>落盘前自动按番茄规范缩进与全角标点清洗</span></label>
                <label class="gs-check"><input v-model="settings.auto_ensure_outline" type="checkbox" /><span>检测到细纲缺失时自动触发补纲联动</span></label>
              </div>
            </section>

            <!-- 分区 2：电脑端远程引擎桥接 -->
            <section id="gs-bridge-section" ref="bridgeSectionRef" class="gs-section">
              <div class="gs-sec-head">
                <div class="gs-bridge-title-wrap">
                  <Laptop :size="16" aria-hidden="true" />
                  <h3 class="gs-sec-title">电脑端远程引擎桥接</h3>
                </div>
                <span class="gs-aw-pill" :class="bridgeBadgeClass">{{ bridgeStatusLabel }}</span>
              </div>

              <!-- 云端 / 手机端视图：配对码生成与在线状态 -->
              <template v-if="isCloudMode">
                <div class="gs-aw-status">
                  <div class="gs-aw-meta">
                    <div class="gs-aw-head-row">
                      <span>已配对电脑：<strong>{{ bridgeState.desktop_name || "尚未绑定" }}</strong></span>
                      <span class="tabular-nums">· 最近心跳：{{ bridgeLastSeenText }}</span>
                      <span v-if="bridgeState.active_remote_tasks > 0" class="tabular-nums">· 运行中远程任务 {{ bridgeState.active_remote_tasks }}</span>
                    </div>
                    <p class="gs-aw-msg">
                      {{
                        bridgeState.online
                          ? "电脑端桥接在线，可在手机端直接遥控 Antigravity 与 Codex 进行创作与章节同步。"
                          : bridgeState.paired
                            ? "电脑端当前离线，请在 Windows 电脑打开「墨枢书阁」客户端保持桥接在线。"
                            : "尚未配对电脑端。生成 8 位配对码并在电脑端「全局设置」中输入即可一键连通。"
                      }}
                    </p>
                  </div>
                  <div class="gs-aw-actions">
                    <button
                      type="button"
                      class="ms-btn"
                      :disabled="bridgeBusy"
                      @click="handleCreatePairCode"
                    >
                      <Link2 :size="14" aria-hidden="true" />
                      <span>{{ bridgeBusy ? "生成中…" : "生成电脑配对码" }}</span>
                    </button>
                    <button
                      v-if="bridgeState.paired"
                      type="button"
                      class="ms-btn ms-btn-danger"
                      :disabled="bridgeBusy"
                      @click="handleDisconnectBridge"
                    >
                      <Unlink :size="14" aria-hidden="true" />
                      <span>断开当前电脑配对</span>
                    </button>
                  </div>
                </div>

                <div v-if="pairCode.code" class="gs-pair-card">
                  <div class="gs-pair-main">
                    <span class="gs-label">一次性配对码</span>
                    <div class="gs-pair-code-row">
                      <strong class="gs-pair-code tabular-nums">{{ pairCode.code }}</strong>
                      <span class="gs-pair-ttl tabular-nums">{{ pairCodeCountdownText }}</span>
                    </div>
                  </div>
                  <button type="button" class="ms-btn" @click="copyPairCode">
                    <Copy :size="14" aria-hidden="true" />
                    <span>复制配对码</span>
                  </button>
                  <p class="gs-pair-guide">
                    1. 在电脑端打开墨枢书阁 → 全局设置；2. 输入此配对码连接，即可在手机端遥控 Antigravity / Codex。
                  </p>
                </div>
              </template>

              <!-- Windows 桌面端视图：输入配对码/通行密钥接入云端 -->
              <template v-else>
                <div class="gs-aw-status">
                  <div class="gs-aw-meta">
                    <div class="gs-aw-head-row">
                      <span>云端地址：{{ bridgeState.cloud_url || bridgeForm.cloudUrl }}</span>
                      <span v-if="bridgeState.last_seen_at > 0" class="tabular-nums">· 最近连通：{{ bridgeLastSeenText }}</span>
                    </div>
                    <p class="gs-aw-msg">
                      {{
                        bridgeState.last_error
                          ? `异常：${bridgeState.last_error}`
                          : bridgeState.connected
                            ? "已接入云端桥接，手机端可实时遥控本机 Antigravity 与 Codex 并同步章节。"
                            : "输入手机端生成的 8 位配对码或个人设备通行密钥，即可让手机端安全遥控本机引擎。"
                      }}
                    </p>
                  </div>
                  <div v-if="bridgeState.paired || bridgeState.enabled || bridgeState.connected" class="gs-aw-actions">
                    <button type="button" class="ms-btn" :disabled="bridgeBusy" @click="handleReconnectBridge">
                      <RefreshCw :size="14" aria-hidden="true" />
                      <span>立即重连</span>
                    </button>
                    <button type="button" class="ms-btn ms-btn-danger" :disabled="bridgeBusy" @click="handleDisconnectBridge">
                      <Unlink :size="14" aria-hidden="true" />
                      <span>断开云端桥接</span>
                    </button>
                  </div>
                </div>

                <div class="gs-grid-2">
                  <div class="gs-field span-2">
                    <label class="gs-label" for="gs-bridge-code">云端配对码（8位）或设备通行密钥</label>
                    <div class="gs-inline-group">
                      <input
                        id="gs-bridge-code"
                        ref="bridgeCodeInputRef"
                        v-model.trim="bridgeForm.codeOrKey"
                        type="text"
                        autocomplete="off"
                        class="ms-input"
                        placeholder="输入 8 位配对码（如 K7M9P2QR）或设备通行密钥"
                      />
                      <button
                        type="button"
                        class="ms-btn"
                        :disabled="bridgeBusy || !bridgeForm.codeOrKey"
                        @click="handleConnectBridge"
                      >
                        <Link2 :size="14" aria-hidden="true" />
                        <span>{{ bridgeBusy ? "连接中…" : "配对并连接云端" }}</span>
                      </button>
                    </div>
                  </div>
                </div>

                <div class="gs-bridge-url-wrap">
                  <button type="button" class="gs-link-toggle" @click="showBridgeUrl = !showBridgeUrl">
                    {{ showBridgeUrl ? "收起云端服务器地址" : "修改云端服务器地址（默认 scientificexploration.art/novel）" }}
                  </button>
                  <div v-if="showBridgeUrl" class="gs-field">
                    <label class="gs-label" for="gs-bridge-url">云端服务器地址</label>
                    <input
                      id="gs-bridge-url"
                      v-model.trim="bridgeForm.cloudUrl"
                      type="url"
                      class="ms-input"
                      placeholder="https://scientificexploration.art/novel"
                    />
                  </div>
                </div>
              </template>

              <p
                v-if="bridgeFeedback.text"
                class="gs-inline-feedback"
                :class="bridgeFeedback.tone"
                role="status"
              >
                {{ bridgeFeedback.text }}
              </p>
            </section>

            <!-- 分区 3：DeepSeek 直连配置 -->
            <section id="gs-deepseek-section" ref="deepseekSectionRef" class="gs-section">
              <div class="gs-sec-head">
                <h3 class="gs-sec-title">DeepSeek 官方 API 直连</h3>
                <label class="gs-check inline"><input v-model="settings.deepseek_enabled" type="checkbox" /><span>启用</span></label>
              </div>
              <div class="gs-grid-2">
                <div class="gs-field span-2">
                  <label class="gs-label" for="gs-ds-key">DeepSeek API Key（云端/手机端 AI 创作需开启并填写）</label>
                  <div class="gs-inline-group">
                    <input
                      id="gs-ds-key"
                      ref="deepseekKeyInputRef"
                      v-model="settings.deepseek_api_key"
                      type="password"
                      autocomplete="off"
                      class="ms-input"
                      placeholder="sk-..."
                      @input="onDeepSeekKeyInput"
                    />
                    <button type="button" class="ms-btn" :disabled="testingDeepSeek" @click="testDeepSeek">
                      <Zap :size="14" aria-hidden="true" />
                      <span>{{ testingDeepSeek ? "检测中…" : "测试连通" }}</span>
                    </button>
                  </div>
                  <p
                    v-if="deepSeekFeedback.text"
                    class="gs-inline-feedback"
                    :class="deepSeekFeedback.tone"
                    role="status"
                  >
                    {{ deepSeekFeedback.text }}
                  </p>
                </div>
                <div class="gs-field">
                  <label class="gs-label" for="gs-ds-url">API Base URL</label>
                  <input
                    id="gs-ds-url"
                    v-model.trim="settings.deepseek_base_url"
                    class="ms-input"
                    placeholder="https://api.deepseek.com"
                    @input="clearDeepSeekFeedback"
                  />
                </div>
                <div class="gs-field">
                  <span class="gs-label">DeepSeek 默认模型</span>
                  <ThemeChoice v-model="settings.deepseek_default_model" label="DeepSeek 默认模型" :options="deepseekModelChoices" />
                </div>
              </div>
            </section>

            <!-- 分区 3：每日自动连更与巡检看板 -->
            <section class="gs-section">
              <div class="gs-sec-head">
                <h3 class="gs-sec-title">自动连更调度与巡检看板</h3>
                <label class="gs-check inline"><input v-model="settings.auto_write_enabled" type="checkbox" /><span>启用定时连更</span></label>
              </div>
              <div class="gs-grid-2">
                <div class="gs-field">
                  <label class="gs-label" for="gs-aw-time">每日触发时间（HH:MM）</label>
                  <input id="gs-aw-time" v-model.trim="settings.auto_write_time" class="ms-input tabular-nums" placeholder="06:00" />
                </div>
                <div class="gs-field">
                  <label class="gs-label" for="gs-aw-count">单次连更章数（1–100）</label>
                  <input id="gs-aw-count" v-model.number="settings.auto_write_chapters" type="number" min="1" max="100" class="ms-input tabular-nums" />
                </div>
              </div>

              <div class="gs-order-row">
                <span class="gs-label">引擎优先级梯队：</span>
                <div class="gs-order-chips">
                  <button
                    v-for="(eng, idx) in settings.auto_write_engine_order"
                    :key="eng"
                    type="button"
                    class="ms-btn gs-order-btn"
                    title="点击与前一位交换顺序"
                    @click="promoteEngine(idx)"
                  >
                    <span class="tabular-nums">{{ idx + 1 }}.</span>
                    <span>{{ engineLabel(eng) }}</span>
                  </button>
                </div>
              </div>

              <div class="gs-toggles">
                <label class="gs-check"><input v-model="settings.auto_write_fallback" type="checkbox" /><span>主引擎不可用时自动按梯队降级兜底</span></label>
              </div>

              <!-- 自动连更巡检概览条 -->
              <div class="gs-aw-status">
                <div class="gs-aw-meta">
                  <div class="gs-aw-head-row">
                    <span class="gs-aw-pill" :class="autoWriteBadgeClass">{{ autoWriteStatusText }}</span>
                    <span class="tabular-nums">计划时间：{{ scheduledTimeDisplay }}</span>
                    <span v-if="autoWriteStatus?.active_engine">· 主力引擎：{{ engineLabel(autoWriteStatus.active_engine) }}</span>
                    <span class="tabular-nums">· 上次巡检：{{ lastRunDisplay }}</span>
                  </div>
                  <p class="gs-aw-msg">{{ autoWriteStatus?.message || "尚未产生自动连更记录，可点击右侧按钮触发巡检。" }}</p>
                </div>
                <div class="gs-aw-actions">
                  <button type="button" class="ms-btn" :disabled="refreshingAutoWrite" @click="refreshAutoWriteStatus">
                    <RefreshCw :size="14" aria-hidden="true" />
                    <span>{{ refreshingAutoWrite ? "刷新中…" : "刷新" }}</span>
                  </button>
                  <button type="button" class="ms-btn" :disabled="triggeringAutoWrite" @click="triggerAutoWrite">
                    <Play :size="14" aria-hidden="true" />
                    <span>{{ triggeringAutoWrite ? "触发中…" : "立即执行一次连更" }}</span>
                  </button>
                </div>
              </div>

              <!-- 三引擎健康探针矩阵（probe_reports） -->
              <div class="gs-board-block">
                <div class="gs-board-title">
                  <Activity :size="14" aria-hidden="true" />
                  <span>三引擎健康探针矩阵</span>
                </div>
                <div class="gs-probe-grid">
                  <div v-for="probe in probeMatrix" :key="probe.id" class="gs-probe-item" :class="probe.stateClass">
                    <div class="gs-probe-top">
                      <strong>{{ probe.label }}</strong>
                      <span class="gs-probe-tag">{{ probe.stateLabel }}</span>
                    </div>
                    <p class="gs-probe-msg">{{ probe.message }}</p>
                  </div>
                </div>
              </div>

              <!-- 分书连更与大纲完备诊断列表（novel_reports） -->
              <div class="gs-board-block">
                <div class="gs-board-title">
                  <BookCheck :size="14" aria-hidden="true" />
                  <span>分书连更与大纲完备诊断（{{ novelReportRows.length }}）</span>
                </div>
                <div v-if="novelReportRows.length === 0" class="gs-board-empty">
                  暂无分书巡检明细，执行一次连更或等待定时调度后将展示每本书的大纲齐备度与派发进度。
                </div>
                <ul v-else class="gs-report-list">
                  <li v-for="row in novelReportRows" :key="row.bookId" class="gs-report-row">
                    <div class="gs-report-left">
                      <strong>《{{ row.bookId }}》</strong>
                      <span class="gs-report-sub tabular-nums">
                        {{ row.chapterRange }}
                        <template v-if="row.progressText"> · {{ row.progressText }}</template>
                      </span>
                      <p v-if="row.detail" class="gs-report-detail">{{ row.detail }}</p>
                    </div>
                    <span class="gs-report-pill" :class="row.stateClass">{{ row.stepLabel }}</span>
                  </li>
                </ul>
              </div>
            </section>

            <!-- 分区 4：软件版本与服务器安装包自动更新 -->
            <section class="gs-section">
              <div class="gs-sec-head">
                <h3 class="gs-sec-title">软件版本与在线更新</h3>
                <span class="gs-ver-pill tabular-nums">
                  {{ nativeAppVersion ? `Android v${nativeAppVersion}` : `v${updateState?.current_version || "3.3.0"}` }}
                </span>
              </div>
              <div class="gs-aw-status">
                <div class="gs-aw-meta">
                  <p class="gs-aw-msg">
                    {{ updateState?.message || "支持自动解析服务器最新安装包，发现新版本即提示下载与校验更新。" }}
                  </p>
                  <p v-if="latestInstaller" class="gs-report-sub tabular-nums">
                    PC 桌面版：{{ latestInstaller.filename }} · v{{ latestInstaller.version }} · {{ (Number(latestInstaller.size || 0) / (1024 * 1024)).toFixed(1) }} MB
                  </p>
                  <p v-if="latestAndroidPkg" class="gs-report-sub tabular-nums">
                    Android 手机版：{{ latestAndroidPkg.filename }} · v{{ latestAndroidPkg.version }} · {{ formatPkgSize(latestAndroidPkg.size) }}
                  </p>
                </div>
                <div class="gs-aw-actions">
                  <button
                    v-if="hasNativeAndroidUpdater"
                    type="button"
                    class="ms-btn"
                    @click="triggerNativeAndroidUpdate"
                  >
                    <RefreshCw :size="14" aria-hidden="true" />
                    <span>检查手机 App 更新</span>
                  </button>
                  <button
                    v-if="!updateState?.is_cloud && !hasNativeAndroidUpdater"
                    type="button"
                    class="ms-btn"
                    :disabled="checkingUpdate || updateState?.status === 'checking'"
                    @click="emit('check-update')"
                  >
                    <RefreshCw :size="14" aria-hidden="true" />
                    <span>{{ checkingUpdate || updateState?.status === "checking" ? "检查中…" : "检查更新" }}</span>
                  </button>
                  <button
                    v-if="updateState?.update && !updateState?.is_cloud"
                    type="button"
                    class="ms-btn"
                    @click="emit('open-update')"
                  >
                    <Download :size="14" aria-hidden="true" />
                    <span>{{ updateState?.status === "ready" ? "立即重启更新" : "下载新版" }}</span>
                  </button>
                  <a
                    v-if="installerHref && !hasNativeAndroidUpdater"
                    class="ms-btn"
                    :href="installerHref"
                    target="_blank"
                    rel="noopener"
                  >
                    <Download :size="14" aria-hidden="true" />
                    <span>下载 PC 桌面版</span>
                  </a>
                  <a
                    v-if="androidInstallerHref"
                    class="ms-btn"
                    :href="androidInstallerHref"
                    target="_blank"
                    rel="noopener"
                  >
                    <Download :size="14" aria-hidden="true" />
                    <span>下载手机 APK</span>
                  </a>
                </div>
              </div>
              <div v-if="!updateState?.is_cloud && !hasNativeAndroidUpdater" class="gs-toggles">
                <label class="gs-check">
                  <input
                    type="checkbox"
                    :checked="Boolean(updateState?.auto_check ?? true)"
                    @change="emit('toggle-auto-update', $event.target.checked)"
                  />
                  <span>启动时自动检测服务器安装包更新</span>
                </label>
              </div>
            </section>
          </template>
        </div>

        <!-- Tab 2: .trash 回收站查看与一键还原 -->
        <div v-else class="ms-dialog-body">
          <div class="gs-trash-bar">
            <span class="gs-label">软删的作品、章节与设定会安全暂存于 .trash，可随时无损还原。</span>
            <button type="button" class="ms-btn" :disabled="loadingTrash" @click="loadTrash">
              <RefreshCw :size="14" aria-hidden="true" />
              <span>刷新</span>
            </button>
          </div>

          <div v-if="loadingTrash" class="gs-state" role="status">正在读取回收站…</div>
          <div v-else-if="trashError" class="gs-state error" role="alert">
            <span>{{ trashError }}</span>
            <button type="button" class="ms-btn" @click="loadTrash">重试</button>
          </div>
          <div v-else-if="trashItems.length === 0" class="gs-state">回收站空空如也。</div>
          <ul v-else class="gs-trash-list">
            <li v-for="item in trashItems" :key="item.trash_id" class="gs-trash-row">
              <div class="gs-trash-info">
                <div class="gs-trash-title">
                  <span class="gs-entity-tag">{{ entityTypeLabel(item.entity_type) }}</span>
                  <strong>{{ item.title || item.rel_path || item.book_id }}</strong>
                </div>
                <div class="gs-trash-sub">
                  <span>所属作品：{{ item.book_id || "—" }}</span>
                  <span v-if="item.rel_path">· {{ item.rel_path }}</span>
                  <span class="tabular-nums">· {{ formatRelativeTime(item.deleted_at) }}</span>
                </div>
              </div>
              <button
                type="button"
                class="ms-btn"
                :disabled="restoringId === item.trash_id"
                @click="restoreItem(item)"
              >
                <RotateCcw :size="14" aria-hidden="true" />
                <span>{{ restoringId === item.trash_id ? "还原中…" : "一键还原" }}</span>
              </button>
            </li>
          </ul>
        </div>

        <footer class="ms-dialog-foot">
          <button v-if="activeTab === 'settings'" type="button" class="ms-btn" @click="close">关闭</button>
          <button
            v-if="activeTab === 'settings'"
            type="button"
            class="ms-btn ms-btn-primary"
            :disabled="savingSettings || loadingSettings"
            @click="saveSettings"
          >
            <Save :size="15" aria-hidden="true" />
            <span>{{ savingSettings ? "保存中…" : "保存全局设置" }}</span>
          </button>
          <button v-else type="button" class="ms-btn ms-btn-primary" @click="close">关闭</button>
        </footer>
      </div>
    </dialog>
  </Teleport>
</template>

<script setup>
import { Activity, BookCheck, Copy, Download, Laptop, Link2, Play, RefreshCw, RotateCcw, Save, SlidersHorizontal, Trash2, Unlink, X, Zap } from "lucide-vue-next";
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from "vue";
import {
  connectDesktopBridge,
  createBridgePairCode,
  disconnectDesktopBridge,
  fetchBridgeStatus,
  formatApiError,
  novelApiFetch,
  reconnectDesktopBridge,
  updateDownloadUrl
} from "../utils/api.js";
import { formatRelativeTime } from "../utils/novelLibrary.js";
import ThemeChoice from "./ThemeChoice.vue";

const props = defineProps({
  open: { type: Boolean, default: false },
  initialTab: { type: String, default: "settings" }, // 'settings' | 'trash'
  focusSection: { type: String, default: "" },
  isCloud: { type: Boolean, default: false },
  bridge: { type: Object, default: null },
  updateState: { type: Object, default: null },
  checkingUpdate: { type: Boolean, default: false }
});

const emit = defineEmits(["close", "saved", "restored", "bridge-updated", "toast", "check-update", "open-update", "toggle-auto-update"]);

const latestInstaller = computed(() => props.updateState?.update || props.updateState?.server_package || null);
const latestAndroidPkg = computed(() => props.updateState?.android_package || null);
const installerHref = computed(() => updateDownloadUrl(latestInstaller.value));
const androidInstallerHref = computed(() => updateDownloadUrl(latestAndroidPkg.value));

const hasNativeAndroidUpdater = computed(() => {
  if (typeof window === "undefined") return false;
  return typeof window.MoShuNative?.checkUpdate === "function";
});

const nativeAppVersion = computed(() => {
  if (typeof window === "undefined") return "";
  try {
    return typeof window.MoShuNative?.getVersionName === "function"
      ? String(window.MoShuNative.getVersionName() || "")
      : "";
  } catch {
    return "";
  }
});

function formatPkgSize(bytes) {
  const n = Number(bytes || 0);
  if (!Number.isFinite(n) || n <= 0) return "—";
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function triggerNativeAndroidUpdate() {
  try {
    window.MoShuNative?.checkUpdate?.();
  } catch {
    emit("toast", "调用手机端检查更新失败");
  }
}

const dialogRef = ref(null);
const bridgeSectionRef = ref(null);
const bridgeCodeInputRef = ref(null);
const deepseekSectionRef = ref(null);
const deepseekKeyInputRef = ref(null);
const activeTab = ref("settings");
const loadingSettings = ref(false);
const savingSettings = ref(false);
const settingsError = ref("");
const testingDeepSeek = ref(false);
const deepSeekFeedback = reactive({ tone: "", text: "" });
const bridgeBusy = ref(false);
const showBridgeUrl = ref(false);
const bridgeFeedback = reactive({ tone: "", text: "" });
const bridgeForm = reactive({
  codeOrKey: "",
  cloudUrl: "https://scientificexploration.art/novel"
});
const bridgeState = reactive({
  online: false,
  paired: false,
  desktop_name: "",
  app_version: "",
  last_seen_at: 0,
  status: "unconfigured",
  enabled: false,
  connected: false,
  cloud_url: "https://scientificexploration.art/novel",
  last_error: "",
  active_remote_tasks: 0
});
const pairCode = reactive({ code: "", expiresAt: 0, remainingSeconds: 0 });
let pairCountdownTimer = null;
const triggeringAutoWrite = ref(false);
const refreshingAutoWrite = ref(false);
const autoWriteStatus = ref(null);

const trashItems = ref([]);
const loadingTrash = ref(false);
const trashError = ref("");
const restoringId = ref("");

// 仅同步与回传规范配置键，避免把接口兼容只读别名（deepseek_model / default_batch_count 等）原样回写覆盖用户修改
const CANONICAL_SETTING_KEYS = [
  "default_engine",
  "default_model",
  "default_effort",
  "default_chapter_words",
  "batch_count",
  "writing_context_mode",
  "writing_context_chars",
  "auto_read_previous",
  "auto_check_ledger",
  "strict_tomato_layout",
  "theme_mode",
  "reader_font_size",
  "deepseek_enabled",
  "deepseek_api_key",
  "deepseek_base_url",
  "deepseek_default_model",
  "auto_write_enabled",
  "auto_write_chapters",
  "auto_write_time",
  "auto_write_engine_order",
  "auto_write_fallback",
  "auto_ensure_outline"
];

const settings = reactive({
  default_engine: "antigravity",
  default_model: "Gemini 3.8 Flash (High)",
  default_effort: "high",
  default_chapter_words: "4000-5000",
  batch_count: 1,
  writing_context_mode: "layered",
  writing_context_chars: 64000,
  auto_read_previous: true,
  auto_check_ledger: true,
  strict_tomato_layout: true,
  theme_mode: "light-paper",
  reader_font_size: 20,
  deepseek_enabled: false,
  deepseek_api_key: "",
  deepseek_base_url: "https://api.deepseek.com",
  deepseek_default_model: "deepseek-flash",
  auto_write_enabled: false,
  auto_write_chapters: 10,
  auto_write_time: "06:00",
  auto_write_engine_order: ["antigravity", "codex", "deepseek"],
  auto_write_fallback: true,
  auto_ensure_outline: false
});

const isCloudMode = computed(() => Boolean(props.isCloud || props.updateState?.is_cloud));

const engineChoices = computed(() => [
  {
    value: "antigravity",
    label: isCloudMode.value
      ? bridgeState.online
        ? "Antigravity（电脑端在线）"
        : "Antigravity（电脑端离线）"
      : "Antigravity（本地 RPC）"
  },
  {
    value: "codex",
    label: isCloudMode.value
      ? bridgeState.online
        ? "Codex（电脑端在线）"
        : "Codex（电脑端离线）"
      : "Codex（本地 Desktop）"
  },
  { value: "deepseek", label: "DeepSeek API" }
]);
const effortChoices = [
  { value: "high", label: "高（深度推演）" },
  { value: "max", label: "极限思考（Max）" },
  { value: "medium", label: "中（均衡思考）" },
  { value: "low", label: "低（快速响应）" },
  { value: "none", label: "极速 / 不思考（关闭 Thinking）" },
  { value: "xhigh", label: "超高（极限推演）" }
];
const contextModeChoices = [
  { value: "layered", label: "分层金字塔记忆（推荐千章长篇）" },
  { value: "full", label: "全量原文直灌（适合中短篇）" }
];
const deepseekModelChoices = [
  { value: "deepseek-flash", label: "deepseek-flash（DeepSeek-V4.1-Flash 官方主力 · 1M）" },
  { value: "deepseek-v4-pro", label: "deepseek-v4-pro（DeepSeek-V4-Pro 旗舰推演）" }
];

function engineLabel(id) {
  return { antigravity: "Antigravity", codex: "Codex", deepseek: "DeepSeek" }[id] || id;
}

function entityTypeLabel(t) {
  return { book: "作品", chapter: "章节", setting: "设定" }[t] || "文件";
}

function normalizeDeepSeekModel(raw) {
  const m = String(raw || "").trim().toLowerCase();
  if (m === "deepseek-v4-pro" || m === "deepseek-reasoner") return "deepseek-v4-pro";
  return "deepseek-flash";
}

function normalizeEffort(raw) {
  const v = String(raw || "").trim().toLowerCase();
  const map = {
    高: "high",
    中: "medium",
    低: "low",
    极限: "max",
    超高: "xhigh",
    无: "none",
    关闭: "none"
  };
  if (map[v]) return map[v];
  if (["high", "max", "medium", "low", "none", "xhigh"].includes(v)) return v;
  return "high";
}

function clearDeepSeekFeedback() {
  deepSeekFeedback.tone = "";
  deepSeekFeedback.text = "";
}

function applyBridgeStatus(payload) {
  if (!payload || typeof payload !== "object") return;
  if (typeof payload.online === "boolean") bridgeState.online = payload.online;
  if (typeof payload.paired === "boolean") bridgeState.paired = payload.paired;
  if (typeof payload.desktop_name === "string") bridgeState.desktop_name = payload.desktop_name;
  if (typeof payload.app_version === "string") bridgeState.app_version = payload.app_version;
  if (payload.last_seen_at !== undefined && Number.isFinite(Number(payload.last_seen_at))) {
    bridgeState.last_seen_at = Number(payload.last_seen_at);
  }
  if (typeof payload.status === "string" && payload.status) bridgeState.status = payload.status;
  if (typeof payload.enabled === "boolean") bridgeState.enabled = payload.enabled;
  if (typeof payload.connected === "boolean") bridgeState.connected = payload.connected;
  if (typeof payload.cloud_url === "string" && payload.cloud_url) {
    bridgeState.cloud_url = payload.cloud_url;
    if (!bridgeForm.cloudUrl) bridgeForm.cloudUrl = payload.cloud_url;
  }
  if (typeof payload.last_error === "string") bridgeState.last_error = payload.last_error;
  if (payload.active_remote_tasks !== undefined && Number.isFinite(Number(payload.active_remote_tasks))) {
    bridgeState.active_remote_tasks = Number(payload.active_remote_tasks);
  }
}

watch(
  () => props.bridge,
  (next) => {
    if (next && typeof next === "object") applyBridgeStatus(next);
  },
  { immediate: true, deep: true }
);

const bridgeStatusLabel = computed(() => {
  if (isCloudMode.value) {
    if (bridgeState.online) return "电脑端已在线";
    if (bridgeState.paired) return "电脑端离线";
    return "未配对电脑";
  }
  if (bridgeState.connected || bridgeState.status === "connected") return "已连接云端";
  if (bridgeState.status === "connecting") return "连接中…";
  if (bridgeState.status === "error") return "连接异常";
  if (bridgeState.status === "paused") return "已暂停";
  return "未配置";
});

const bridgeBadgeClass = computed(() => {
  if (isCloudMode.value) {
    if (bridgeState.online) return "ok";
    if (bridgeState.paired) return "warn";
    return "neutral";
  }
  if (bridgeState.connected || bridgeState.status === "connected") return "ok";
  if (bridgeState.status === "error") return "danger";
  if (bridgeState.status === "connecting" || bridgeState.status === "paused") return "warn";
  return "neutral";
});

const bridgeLastSeenText = computed(() => {
  const ts = Number(bridgeState.last_seen_at || 0);
  return ts > 0 ? formatRelativeTime(ts) : "暂无心跳";
});

const pairCodeCountdownText = computed(() => {
  if (!pairCode.code) return "";
  if (pairCode.remainingSeconds <= 0) return "已过期，请重新生成";
  const mins = Math.floor(pairCode.remainingSeconds / 60);
  const secs = pairCode.remainingSeconds % 60;
  return `${mins}分${String(secs).padStart(2, "0")}秒内有效`;
});

function stopPairCountdown() {
  clearInterval(pairCountdownTimer);
  pairCountdownTimer = null;
}

function startPairCountdown(ttlSeconds = 300) {
  stopPairCountdown();
  const ttl = Math.max(1, Number(ttlSeconds) || 300);
  pairCode.expiresAt = Math.floor(Date.now() / 1000) + ttl;
  pairCode.remainingSeconds = ttl;
  pairCountdownTimer = setInterval(() => {
    const left = Math.max(0, pairCode.expiresAt - Math.floor(Date.now() / 1000));
    pairCode.remainingSeconds = left;
    if (left <= 0) stopPairCountdown();
  }, 1000);
}

async function loadBridgeStatus() {
  try {
    const data = await fetchBridgeStatus();
    if (
      data &&
      (data.online !== undefined ||
        data.connected !== undefined ||
        data.paired !== undefined ||
        data.status !== undefined)
    ) {
      applyBridgeStatus(data);
    }
  } catch {
    // 单测或旧后端未挂载 bridge/status 时静默忽略
  }
}

async function handleCreatePairCode() {
  if (bridgeBusy.value) return;
  bridgeBusy.value = true;
  bridgeFeedback.tone = "";
  bridgeFeedback.text = "";
  try {
    const data = await createBridgePairCode();
    pairCode.code = String(data.code || "");
    startPairCountdown(Number(data.ttl_seconds || 300));
    emit("toast", "已生成 8 位电脑配对码");
  } catch (err) {
    bridgeFeedback.tone = "error";
    bridgeFeedback.text = err?.message || "生成配对码失败";
    emit("toast", bridgeFeedback.text);
  } finally {
    bridgeBusy.value = false;
  }
}

async function copyPairCode() {
  if (!pairCode.code) return;
  try {
    await navigator.clipboard?.writeText(pairCode.code);
    emit("toast", `已复制配对码 ${pairCode.code}`);
  } catch {
    emit("toast", "剪贴板受限，请手动复制配对码");
  }
}

async function handleConnectBridge() {
  if (bridgeBusy.value || !bridgeForm.codeOrKey) return;
  bridgeBusy.value = true;
  bridgeFeedback.tone = "";
  bridgeFeedback.text = "";
  try {
    const data = await connectDesktopBridge({
      code_or_key: bridgeForm.codeOrKey,
      cloud_url: bridgeForm.cloudUrl || "https://scientificexploration.art/novel",
      auth_mode: "auto"
    });
    applyBridgeStatus(data);
    bridgeForm.codeOrKey = "";
    bridgeFeedback.tone = "ok";
    bridgeFeedback.text = data.message || "已配对并连接云端桥接";
    emit("bridge-updated", data);
    emit("toast", bridgeFeedback.text);
  } catch (err) {
    bridgeFeedback.tone = "error";
    bridgeFeedback.text = err?.message || "连接云端桥接失败";
    emit("toast", bridgeFeedback.text);
  } finally {
    bridgeBusy.value = false;
  }
}

async function handleReconnectBridge() {
  if (bridgeBusy.value) return;
  bridgeBusy.value = true;
  bridgeFeedback.tone = "";
  bridgeFeedback.text = "";
  try {
    const data = await reconnectDesktopBridge();
    applyBridgeStatus(data);
    bridgeFeedback.tone = "ok";
    bridgeFeedback.text = data.message || "已触发云端桥接重连";
    emit("bridge-updated", data);
    emit("toast", bridgeFeedback.text);
  } catch (err) {
    bridgeFeedback.tone = "error";
    bridgeFeedback.text = err?.message || "触发桥接重连失败";
    emit("toast", bridgeFeedback.text);
  } finally {
    bridgeBusy.value = false;
  }
}

async function handleDisconnectBridge() {
  if (bridgeBusy.value) return;
  bridgeBusy.value = true;
  bridgeFeedback.tone = "";
  bridgeFeedback.text = "";
  try {
    const data = await disconnectDesktopBridge();
    applyBridgeStatus({
      online: false,
      paired: false,
      connected: false,
      enabled: false,
      status: "unconfigured",
      desktop_name: "",
      last_error: "",
      ...(data && typeof data === "object" ? data : {})
    });
    pairCode.code = "";
    stopPairCountdown();
    bridgeFeedback.tone = "ok";
    bridgeFeedback.text = isCloudMode.value ? "已断开当前电脑配对" : "已断开云端桥接";
    emit("bridge-updated", data);
    emit("toast", bridgeFeedback.text);
  } catch (err) {
    bridgeFeedback.tone = "error";
    bridgeFeedback.text = err?.message || "断开桥接失败";
    emit("toast", bridgeFeedback.text);
  } finally {
    bridgeBusy.value = false;
  }
}

function onDeepSeekKeyInput() {
  clearDeepSeekFeedback();
  const val = String(settings.deepseek_api_key || "").trim();
  if (val && val !== "********" && !settings.deepseek_enabled) {
    settings.deepseek_enabled = true;
  }
}

function promoteEngine(idx) {
  if (idx <= 0) return;
  const arr = [...settings.auto_write_engine_order];
  [arr[idx - 1], arr[idx]] = [arr[idx], arr[idx - 1]];
  settings.auto_write_engine_order = arr;
}

const scheduledTimeDisplay = computed(
  () => autoWriteStatus.value?.settings?.auto_write_time || settings.auto_write_time || "06:00"
);

const lastRunDisplay = computed(() => {
  const ts = Number(autoWriteStatus.value?.last_run_time || 0);
  if (ts > 0) return formatRelativeTime(ts);
  if (autoWriteStatus.value?.last_run_date) return autoWriteStatus.value.last_run_date;
  return "从未";
});

const autoWriteStatusText = computed(() => {
  const st = autoWriteStatus.value;
  if (!st || !st.enabled) return "未启用";
  const map = {
    running: "连更运行中",
    dispatched: "今日已派发",
    completed: "今日已完成",
    ready: "巡检就绪",
    blocked: "全梯队熔断暂停",
    partial_failed: "部分受阻",
    disabled: "未启用"
  };
  return map[st.status] || "守护中";
});

const autoWriteBadgeClass = computed(() => {
  const s = autoWriteStatus.value?.status;
  if (!autoWriteStatus.value?.enabled) return "neutral";
  if (s === "completed" || s === "dispatched" || s === "ready") return "ok";
  if (s === "blocked" || s === "partial_failed") return "danger";
  return "warn";
});

const probeMatrix = computed(() => {
  const reports = autoWriteStatus.value?.probe_reports || {};
  const defs = [
    { id: "antigravity", label: "Antigravity 本地端" },
    { id: "codex", label: "Codex 工作区端" },
    { id: "deepseek", label: "DeepSeek API" }
  ];
  return defs.map((d) => {
    const r = reports[d.id];
    if (!r) {
      return {
        id: d.id,
        label: d.label,
        stateLabel: "待探测",
        stateClass: "pending",
        message: "尚未触发探针，可执行一次连更或等待定时巡检"
      };
    }
    const ok = Boolean(r.ok);
    return {
      id: d.id,
      label: d.label,
      stateLabel: ok ? "在线可用" : "暂不可用",
      stateClass: ok ? "ok" : "bad",
      message: String(r.message || (ok ? "探测正常" : "不可用"))
    };
  });
});

const novelReportRows = computed(() => {
  const reports = autoWriteStatus.value?.novel_reports || {};
  const stepMap = {
    writing_dispatched: "已派发连更",
    outline_dispatched: "补纲中",
    outline_missing: "细纲缺失",
    outline: "补纲失败",
    ready: "细纲齐备"
  };
  return Object.entries(reports).map(([bookId, nr]) => {
    const item = nr || {};
    const tStatus = item.task_status;
    let stepLabel = stepMap[item.step] || (item.ok === false ? "受阻" : "待巡检");
    let stateClass = "neutral";
    if (tStatus === "completed" || item.step === "ready") {
      stepLabel = tStatus === "completed" ? "已完成" : stepLabel;
      stateClass = "ok";
    } else if (tStatus === "running" || tStatus === "queued" || tStatus === "pending") {
      stepLabel = tStatus === "running" ? "写作中" : "队列中";
      stateClass = "warn";
    } else if (item.ok === false || tStatus === "failed") {
      stateClass = "danger";
    } else if (item.step === "writing_dispatched") {
      stateClass = "ok";
    }
    const targetCount = Number(item.target_count || 0);
    const doneCount = Number(item.completed_chapters || 0);
    const progressText = targetCount > 0 ? `${doneCount}/${targetCount} 章` : "";
    return {
      bookId,
      chapterRange: item.chapter_range || "待计算章节",
      progressText,
      stepLabel,
      stateClass,
      detail: item.error || item.latest_log || ""
    };
  });
});

async function refreshAutoWriteStatus() {
  if (refreshingAutoWrite.value) return;
  refreshingAutoWrite.value = true;
  try {
    const awRes = await novelApiFetch("/auto_write/status");
    if (awRes.ok) {
      autoWriteStatus.value = await awRes.json().catch(() => null);
    }
  } catch {
    emit("toast", "刷新自动连更巡检状态失败");
  } finally {
    refreshingAutoWrite.value = false;
  }
}

async function loadSettings() {
  loadingSettings.value = true;
  settingsError.value = "";
  try {
    const [setRes, awRes] = await Promise.all([
      novelApiFetch("/app_settings"),
      novelApiFetch("/auto_write/status").catch(() => null)
    ]);
    const data = await setRes.json().catch(() => ({}));
    if (!setRes.ok || data?.ok === false) {
      settingsError.value = formatApiError(setRes, data, "读取全局设置失败");
      return;
    }
    const payload = data.settings || data;
    if (payload && typeof payload === "object") {
      for (const key of CANONICAL_SETTING_KEYS) {
        if (Object.prototype.hasOwnProperty.call(payload, key) && payload[key] !== undefined) {
          settings[key] = payload[key];
        }
      }
      settings.deepseek_default_model = normalizeDeepSeekModel(payload.deepseek_default_model ?? payload.deepseek_model);
      settings.default_effort = normalizeEffort(payload.default_effort);
      if (!payload.theme_mode || payload.theme_mode === "dark-gold") {
        settings.theme_mode = "light-paper";
      }
      if (!Array.isArray(settings.auto_write_engine_order) || !settings.auto_write_engine_order.length) {
        settings.auto_write_engine_order = ["antigravity", "codex", "deepseek"];
      }
    }
    if (awRes?.ok) {
      autoWriteStatus.value = await awRes.json().catch(() => null);
    }
  } catch {
    settingsError.value = "网络连接异常，未能读取全局设置";
  } finally {
    loadingSettings.value = false;
  }
}

function buildCanonicalPayload() {
  const out = {};
  for (const key of CANONICAL_SETTING_KEYS) {
    out[key] = Array.isArray(settings[key]) ? [...settings[key]] : settings[key];
  }
  return out;
}

async function saveSettings() {
  if (savingSettings.value) return;
  savingSettings.value = true;
  const canonicalPayload = buildCanonicalPayload();
  try {
    const res = await novelApiFetch("/app_settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(canonicalPayload)
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "保存全局设置失败"));
      return;
    }
    emit("saved", canonicalPayload);
    emit("toast", "全局设置已保存");
    close();
  } catch {
    emit("toast", "网络连接异常，未能保存全局设置");
  } finally {
    savingSettings.value = false;
  }
}

async function testDeepSeek() {
  if (testingDeepSeek.value) return;
  testingDeepSeek.value = true;
  clearDeepSeekFeedback();
  try {
    const res = await novelApiFetch("/test_deepseek", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        api_key: settings.deepseek_api_key,
        use_saved_key: settings.deepseek_api_key === "********" || !settings.deepseek_api_key,
        base_url: settings.deepseek_base_url,
        model: settings.deepseek_default_model
      })
    });
    const data = await res.json().catch(() => ({}));
    const ok = Boolean(res.ok && data?.ok !== false);
    const msg = data.message || (ok ? "DeepSeek 接口连通正常" : formatApiError(res, data, "连通测试失败"));
    deepSeekFeedback.tone = ok ? "ok" : "error";
    deepSeekFeedback.text = msg;
    emit("toast", msg);
  } catch {
    deepSeekFeedback.tone = "error";
    deepSeekFeedback.text = "网络异常，DeepSeek 连通测试失败";
    emit("toast", deepSeekFeedback.text);
  } finally {
    testingDeepSeek.value = false;
  }
}

async function triggerAutoWrite() {
  if (triggeringAutoWrite.value) return;
  triggeringAutoWrite.value = true;
  try {
    const res = await novelApiFetch("/auto_write/trigger", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force: true })
    });
    const data = await res.json().catch(() => ({}));
    emit("toast", data.message || (res.ok ? "已触发自动连更调度" : formatApiError(res, data, "触发自动连更失败")));
    await refreshAutoWriteStatus();
  } catch {
    emit("toast", "网络异常，未能触发自动连更");
  } finally {
    triggeringAutoWrite.value = false;
  }
}

async function loadTrash() {
  loadingTrash.value = true;
  trashError.value = "";
  try {
    const res = await novelApiFetch("/trash");
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      trashError.value = formatApiError(res, data, "读取回收站失败");
      return;
    }
    trashItems.value = Array.isArray(data.items) ? data.items : [];
  } catch {
    trashError.value = "网络异常，未能加载回收站";
  } finally {
    loadingTrash.value = false;
  }
}

async function restoreItem(item) {
  if (!item?.trash_id || restoringId.value) return;
  restoringId.value = item.trash_id;
  try {
    const res = await novelApiFetch("/trash/restore", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ trash_id: item.trash_id })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "还原失败"));
      return;
    }
    trashItems.value = trashItems.value.filter((x) => x.trash_id !== item.trash_id);
    emit("restored", item);
    emit("toast", data.message || `已还原「${item.title || item.rel_path || item.book_id}」`);
  } catch {
    emit("toast", "网络异常，未能完成还原");
  } finally {
    restoringId.value = "";
  }
}

function switchToTrash() {
  activeTab.value = "trash";
  loadTrash();
}

function close() {
  stopPairCountdown();
  if (dialogRef.value?.open) dialogRef.value.close();
  emit("close");
}

watch(
  () => [props.open, props.initialTab, props.focusSection],
  async ([isOpen, tab, focusSec]) => {
    if (isOpen) {
      clearDeepSeekFeedback();
      bridgeFeedback.tone = "";
      bridgeFeedback.text = "";
      activeTab.value = tab === "trash" ? "trash" : "settings";
      await nextTick();
      if (dialogRef.value && !dialogRef.value.open) {
        dialogRef.value.showModal();
      }
      await Promise.all([loadSettings(), loadTrash(), loadBridgeStatus()]);
      if (activeTab.value === "settings" && focusSec === "bridge") {
        await nextTick();
        bridgeSectionRef.value?.scrollIntoView?.({ block: "center", behavior: "smooth" });
        bridgeCodeInputRef.value?.focus?.({ preventScroll: true });
      } else if (activeTab.value === "settings" && focusSec === "deepseek") {
        await nextTick();
        deepseekSectionRef.value?.scrollIntoView?.({ block: "center", behavior: "smooth" });
        deepseekKeyInputRef.value?.focus?.({ preventScroll: true });
      }
    } else if (dialogRef.value?.open) {
      stopPairCountdown();
      dialogRef.value.close();
    }
  },
  { immediate: true }
);

onBeforeUnmount(() => {
  stopPairCountdown();
});
</script>

<style scoped>
.gs-head-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  min-width: 0;
}
.gs-tabs {
  display: inline-flex;
  flex-wrap: wrap;
  max-width: 100%;
  gap: 4px;
  padding: 3px;
  border-radius: 10px;
  background: var(--bg-elevated);
  border: 1px solid var(--ink-border);
}
.gs-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 32px;
  padding: 4px 10px;
  border-radius: 7px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  font: inherit;
  font-size: 12.5px;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
}
.gs-tab.active {
  background: var(--bg-card);
  border-color: var(--border-strong);
  color: var(--accent);
  font-weight: 600;
}
.gs-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-bottom: 18px;
  border-bottom: 1px solid var(--ink-border);
}
.gs-section:last-child {
  border-bottom: none;
  padding-bottom: 0;
}
.gs-sec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.gs-bridge-title-wrap {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}
.gs-pair-card {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 12px;
  padding: 12px 14px;
  border-radius: 12px;
  background: var(--bg-soft-orange);
  border: 1px solid rgba(255, 95, 0, 0.18);
}
.gs-pair-main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.gs-pair-code-row {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 10px;
}
.gs-pair-code {
  font-size: 22px;
  font-weight: 800;
  letter-spacing: 0.12em;
  color: var(--accent);
}
.gs-pair-ttl {
  font-size: 12px;
  color: var(--status-warn);
  font-weight: 600;
}
.gs-pair-guide {
  flex: 1 0 100%;
  font-size: 12px;
  line-height: 1.5;
  color: var(--text-secondary);
}
.gs-bridge-url-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.gs-link-toggle {
  align-self: flex-start;
  padding: 2px 0;
  border: 0;
  background: transparent;
  color: var(--accent);
  font: inherit;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
}
.gs-ver-pill {
  font-size: 12px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: 999px;
  background: var(--gold-soft);
  color: var(--gold-bright);
  border: 1px solid var(--gold-dim);
}
.gs-sec-title {
  font-size: 15px;
  color: var(--text-main);
  font-weight: 700;
}
.gs-grid-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.gs-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
.gs-field.span-2 {
  grid-column: 1 / -1;
}
.gs-label {
  font-size: 12.5px;
  color: var(--text-secondary);
  font-weight: 500;
}
.gs-inline-group {
  display: flex;
  gap: 8px;
  align-items: center;
}
.gs-inline-group .ms-input {
  flex: 1;
  min-width: 0;
}
.gs-inline-feedback {
  margin-top: 4px;
  padding: 6px 10px;
  border-radius: 8px;
  font-size: 12.5px;
  line-height: 1.45;
  word-break: break-word;
}
.gs-inline-feedback.ok {
  background: var(--status-ok-bg);
  color: var(--status-ok);
  border: 1px solid rgba(30, 126, 76, 0.25);
}
.gs-inline-feedback.error {
  background: var(--status-danger-bg);
  color: var(--status-danger);
  border: 1px solid rgba(197, 48, 48, 0.28);
}
.gs-toggles {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 16px;
}
.gs-check {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 13px;
  color: var(--text-main);
  line-height: 1.45;
  cursor: pointer;
}
.gs-check.inline {
  align-items: center;
}
.gs-check input {
  margin-top: 2px;
  accent-color: var(--accent);
}
.gs-order-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.gs-order-chips {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.gs-order-btn {
  min-height: 32px;
  padding: 4px 10px;
  font-size: 12.5px;
}
.gs-aw-status {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 12px 14px;
  border-radius: 10px;
  background: var(--bg-panel);
  border: 1px solid var(--ink-border);
}
.gs-aw-meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12.5px;
  color: var(--text-secondary);
  min-width: 0;
  flex: 1;
}
.gs-aw-head-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.gs-aw-pill {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  background: var(--bg-elevated);
  color: var(--text-secondary);
}
.gs-aw-pill.ok {
  background: var(--status-ok-bg);
  color: var(--status-ok);
}
.gs-aw-pill.warn {
  background: var(--status-warn-bg);
  color: var(--status-warn);
}
.gs-aw-pill.danger {
  background: var(--status-danger-bg);
  color: var(--status-danger);
}
.gs-aw-msg {
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--text-muted);
  word-break: break-word;
}
.gs-aw-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  flex-shrink: 0;
}
.gs-board-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.gs-board-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-secondary);
}
.gs-probe-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}
.gs-probe-item {
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--ink-border);
  background: var(--bg-panel);
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
.gs-probe-item.ok {
  border-color: rgba(30, 126, 76, 0.3);
  background: var(--status-ok-bg);
}
.gs-probe-item.bad {
  border-color: rgba(197, 48, 48, 0.28);
  background: var(--status-danger-bg);
}
.gs-probe-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  min-width: 0;
}
.gs-probe-top strong {
  font-size: 12.5px;
  color: var(--text-main);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.gs-probe-tag {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.72);
  color: var(--text-secondary);
}
.gs-probe-item.ok .gs-probe-tag {
  color: var(--status-ok);
}
.gs-probe-item.bad .gs-probe-tag {
  color: var(--status-danger);
}
.gs-probe-msg {
  font-size: 12px;
  line-height: 1.45;
  color: var(--text-secondary);
  word-break: break-word;
}
.gs-board-empty {
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px dashed var(--border-strong);
  background: var(--bg-panel);
  font-size: 12.5px;
  color: var(--text-muted);
}
.gs-report-list {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.gs-report-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--ink-border);
  background: var(--bg-panel);
}
.gs-report-left {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.gs-report-left strong {
  font-size: 13.5px;
  color: var(--text-main);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.gs-report-sub {
  font-size: 12px;
  color: var(--text-muted);
}
.gs-report-detail {
  font-size: 12px;
  color: var(--text-secondary);
  line-height: 1.4;
  word-break: break-word;
}
.gs-report-pill {
  flex-shrink: 0;
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-secondary);
}
.gs-report-pill.ok {
  background: var(--status-ok-bg);
  color: var(--status-ok);
}
.gs-report-pill.warn {
  background: var(--status-warn-bg);
  color: var(--status-warn);
}
.gs-report-pill.danger {
  background: var(--status-danger-bg);
  color: var(--status-danger);
}
.gs-state {
  padding: 28px 16px;
  text-align: center;
  color: var(--text-muted);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  font-size: 13.5px;
}
.gs-state.error {
  color: var(--status-danger);
}
.gs-trash-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.gs-trash-list {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.gs-trash-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--bg-panel);
  border: 1px solid var(--ink-border);
}
.gs-trash-info {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.gs-trash-title {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.gs-trash-title strong {
  font-size: 14px;
  color: var(--text-main);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.gs-entity-tag {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 5px;
  background: var(--gold-soft);
  color: var(--gold-bright);
  border: 1px solid var(--gold-dim);
}
.gs-trash-sub {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
  color: var(--text-muted);
}
@media (max-width: 680px) {
  .gs-grid-2,
  .gs-toggles,
  .gs-probe-grid {
    grid-template-columns: 1fr;
  }
  .gs-trash-row,
  .gs-report-row {
    flex-direction: column;
    align-items: stretch;
  }
}
@media (max-width: 600px) {
  .ms-dialog-head {
    flex-wrap: wrap;
    padding: 12px 14px;
    gap: 10px;
  }
  .gs-head-left {
    display: contents;
  }
  .gs-head-left h2 {
    order: 1;
    flex: 1 1 auto;
    min-width: 0;
  }
  .ms-dialog-head .tm-dialog-close {
    order: 2;
  }
  .gs-tabs {
    order: 3;
    width: 100%;
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .gs-tab {
    justify-content: center;
    min-height: 40px;
    padding: 6px 8px;
    font-size: 13px;
  }
  .ms-dialog-body {
    padding: 14px;
  }
  .ms-dialog-foot {
    padding: 10px 14px;
  }
  .gs-inline-group {
    flex-wrap: wrap;
  }
  .gs-inline-group .ms-input {
    flex: 1 1 200px;
  }
  .gs-inline-group .ms-btn,
  .gs-aw-actions .ms-btn,
  .gs-pair-card .ms-btn {
    min-height: 44px;
  }
}
</style>
