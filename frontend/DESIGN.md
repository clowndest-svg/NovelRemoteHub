# 墨枢书阁（MoShu ShuGe）前端视觉规范（DESIGN.md）

> 参照番茄小说网页与移动端阅读/作家后台的清爽排版、轻盈留白与微边界，确立**温润纸白 / 米灰浅色高质感主调**，兼顾桌面创作效率与移动/APK 阅览体验。

## 1. 技术栈、视口与原生契约
- **技术栈**：Vue `3.5.13` + Vite `6.0.3` + 原生 CSS Tokens + `lucide-vue-next` `0.460.0`（无 UI 库、无 Tailwind、禁 Emoji 图标）。
- **视口**：桌面 `1440×900` & `1280×720`（最小 `1120×700`）；移动 H5 & Android APK 2.5.1 `375×812` & `430×932`（`viewport-fit=cover`、`env(safe-area-inset-*)`）。
- **原生与 APK 契约**：保留 `window.__handleNativeBack`、`window.__onNativeVolumeKey`、`window.TangManGeNative`、`window.showToast`；全本/插图 ZIP 保持真实 `<a href>` HTTP GET URL，**禁 `blob:`**。

## 2. 温润纸白浅色 Tokens（`src/style.css` / `src/dialogs.css`）
全站 `color-scheme: light`，`theme_mode` 默认 `"light-paper"`（后端兼容旧值），禁裸写魔法色或旧暗黑覆盖：
- **表面层阶**：`--bg-deep: #F6F4EF` · `--bg-panel: #FBF9F5` · `--bg-card: #FFFFFF` · `--bg-elevated: #EFECE4` · `--dialog-surface: #FFFFFF`（`--dialog-field: #F7F5F0` / `--dialog-border: #D8D1C4` / `--dialog-mask: rgba(26, 22, 18, 0.42)`）。
- **朱砂与书卷金**：`--accent: #D64B32` / hover `--accent-hover: #BF3B24` / soft `--accent-soft: rgba(214, 75, 50, 0.08)`；`--gold: #B8862D` / `--gold-bright: #966A1B` / `--gold-soft: rgba(184, 134, 45, 0.10)`。
- **墨线边框**：`--ink-border: #E5E0D5` / `--border-strong: #D0C9BA`。
- **4 级墨色字阶（AA ≥ 4.5:1）**：`--text-main: #1F1B16` / `--text-secondary: #544D44` / `--text-muted: #7C7367` / `--text-dim: #9C9386`。
- **语义色**：`--status-ok: #1E7E4C`（`#EBF7F0`）· `--status-warn: #A8640A`（`#FDF4E6`）· `--status-danger: #C53030`（`#FDECEC`）· `--status-info: #1E649B`（`#EDF5FC`）。
- **阅读器默认主题**：首次默认 `ivory`（`#F8F5EE`），`storageMigration.js` 与 `TomatoNovelReader.vue` 同步；保留 6 主题与日夜切换，旧偏好无损保留。

## 3. 字体、4 级字阶与 4/8px 网格
- **字体**：正文 `"PingFang SC", "Microsoft YaHei", "Noto Sans SC", system-ui, sans-serif`；标题 `.font-serif-tang`（`"STZhongsong", "Songti SC", "Noto Serif SC", serif`）；数字/章号/进度开 `.tabular-nums`。
- **4 级字阶**：主标题 `22–26px` · 区块/弹窗 `16–18px` · 正文/控件 `13–15px`（移动输入框 `>= 16px`） · 元数据 `11–12.5px`。
- **网格与热区**：间距 `4/8/12/16/20/24/32px`，圆角 `6/10/14/18px`；触控热区移动 `>= 44×44px`（桌面 `>= 36px`）；动态文本子项设 `min-width: 0` + 省略/折行。

## 4. 单滚动容器、千章性能与层级
- **单滚动**：`html, body, #app` 锁高 `100dvh` + `overflow: hidden`，顶栏/标签栏 `flex-shrink: 0`，仅当前视图区滚动，**0 双滚动条、0 横向溢出（`scrollWidth <= clientWidth`）**。
- **千章门禁**：书库 `24` 本/页；分卷 `v-if` 懒挂载，`> 120` 章切 `56px` 定高虚拟窗口（激活 DOM `<= 48`）。
- **Z-index**：sticky `10` · dropdown `100` · reader `260` · 原生 `<dialog>` Top Layer（`--z-modal: 1000`） · toast `2000`。

## 5. 反 AI 味与五态完备铁律
- **禁卡片套卡片**（最多 1 层 `#FFFFFF` 轻框，内部分隔用留白、`1px` 线或 `--bg-elevated`）；**禁霓虹/蓝紫渐变、厚重黑影、呼吸动画、Emoji**。
- **唯一主按钮**：每视口/工具栏/弹窗最多 **1 个** `.ms-btn-primary`（朱砂实心），其余用 `.ms-btn` / `.ms-btn-ghost` / `.ms-btn-danger`。
- **五态与封面**：Loading（骨架屏）/ Empty / Error（重试）/ Normal / Overflow 完备；空值 `—`；缺省封面用浅色 `.book-cloth` 织锦（`@error` 仅 `hidden = true` 不改 `src`）。

## 6. 核心页面信息架构（IA）与锚点
- **顶栏（`App.vue`）**：宣纸白底，朱砂印章、在线状态、SOP 指南入口、任务队列徽章、回收站、设置。
- **书库（`NovelLibraryView`）**：顶部“上次读到”横幅（单 Primary“继续阅读” + “进入工作台”）+ 筛选胶囊 + NFKC 搜索 + 排序 + 24 本/页竖封卡（`article[data-book-id]`）。
- **工作台（`NovelWorkspaceView`）**：纸面概览条（“返回书阁”、迷你封面、字数章数）+ 5 Tabs（`.ws-subtabs`）。
- **目录（`ChapterCatalogPanel`）**：单 Primary“新建章节” + 分卷/搜索/“最新章”；`v-if` 折叠 + `56px` 虚拟窗口（`VIRTUAL_THRESHOLD: 120`、`"虚拟窗口"`、`.cat-row`）。
- **编辑器（`ChapterEditorView`）**：米白写作区 + 500ms 机审 `<mark>` + 右侧浅砂抽屉（角色 `{ name, detail, source }`、上章 800 字、Diff“一键回退至此版本”、采纳传 `draft_id` 与无体 `DELETE /api/novel/pending_draft`）。
- **AI 中枢（`AiCreationPanel`）**：4 工作流 + 三联动（`wakeEngine` + `待写第 XXX 章`）+ **上章悬念钩子折叠卡** + **策略快捷胶囊** + 批量筹码（`"50 章"`）+ “一键补纲” + `.story-memory` 4 账本 + 单书锁 + SSE 终端 + 指南入口。
- **设定大典（`WorldSettingsPanel`）**：6 分类（世界观/人物/细纲/伏笔/简介/其他）+ 纯文本预览/Markdown 编辑切换（**禁 `v-html` 与第三方 Markdown 库**）+ 单 Primary“保存设定” + 新建/扩写/冲突排查一键采纳。
- **智审发布（`PublishAuditPanel`）**：三平台（含七猫 20 字纯标题）+ 5 类缺陷筛选 + `<mark>` 单条替换/“一键修复并保存”/“保存微调正文” + **“驳回重构修复”弹窗** + 建档复制/JSON 包/油猴指引 + `notes_only` 互动文案 + 1–4 张水墨插图与真 GET ZIP。
- **阅读器（`TomatoNovelReader`）**：`.tnr-root` 默认 `ivory` + 6 主题日夜切换 + 仿真/平滑/连滚 + 二分分页 + TTS/自动滚屏 + 快编 + `progressEntryFor(c)` + 章末“作者有话说与互动话题”卡片（不增 `fetchChapterContent` 调用）。
- **弹窗体系**：原生 `<dialog>`；`GlobalSettingsDialog` 对齐 `deepseek-flash`/`deepseek-v4-pro` 与“自动连更巡检看板”（`probe_reports` + `novel_reports`）；`BookMetaDialog` 按体量注提示；新增 `WorkflowGuideDialog`（3 档 SOP）。
