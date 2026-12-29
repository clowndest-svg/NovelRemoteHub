# 墨枢书阁（MoShu ShuGe）番茄小说 App 原生视觉规范（DESIGN.md）

> 完全对标 **番茄小说 App** 与 **番茄作家助手 App** 的原生客户端界面语言：纯白通透表面、极浅冷灰画布、正统番茄橙（`#FF5F00`）视觉锚点、极细发丝分割、3 列拟真书墙与移动端原生底部导航栏，彻底告别“网页套壳 / 后台表单”观感；桌面端（PyWebView）同步演进为原生左栏桌面客户端。

## 1. 端型、视口与原生契约
- **技术栈**：Vue `3.5.13` + Vite `6.0.3` + 原生 CSS Tokens + `lucide-vue-next` `0.460.0`（无重型 UI 库、无 Tailwind、禁 Emoji 图标）。
- **基准视口**：
  - **移动原生 App（Android WebView / H5）**：`375×812` & `430×932`（兼容 `360px` 窄屏、`viewport-fit=cover`、`100dvh`、`env(safe-area-inset-*)`）；
  - **Windows 桌面客户端（PyWebView）**：`1440×900` & `1280×720`（最小 `1120×700`）。
- **原生与 APK 契约**：保留 `window.__handleNativeBack`、`window.__onNativeVolumeKey`、`window.TangManGeNative` / `window.MoShuNative`（新增 `setSystemBarTheme(isDark, bgHex)` 联动阅读器日夜状态栏）、`window.showToast`；全本/插图 ZIP 与安装包下载保持真实 `<a href>` HTTP GET URL，**禁 `blob:`**。

## 2. 番茄小说原生浅色 Tokens（`src/style.css` / `src/dialogs.css`）
全站 `color-scheme: light`，`theme_mode` 默认 `"light-paper"`（后端兼容旧值），禁裸写魔法色：
- **通透表面层阶**：`--bg-deep: #F6F7F9`（主画布） · `--bg-panel: #FFFFFF`（导航/底栏） · `--bg-card: #FFFFFF`（无框分组白卡） · `--bg-elevated: #F2F3F5`（搜索丸/软灰按钮） · `--bg-soft-orange: #FFF5EE`（轻暖橙续读条）。
- **番茄橙主色与辅助金**：`--accent: #FF5F00` / `--accent-hover: #E65500` / `--accent-soft: rgba(255, 95, 0, 0.08)` / `--accent-grad: linear-gradient(135deg, #FF7A18 0%, #FF5500 100%)`；辅助金 `--gold: #F59E0B` / `--gold-bright: #D97706` / `--gold-soft: rgba(245, 158, 11, 0.12)`。
- **极细发丝分割（消灭重边框）**：`--ink-border: #EFEFF2` / `--border-strong: #E2E5EC`。
- **4 级清晰墨色（WCAG AA ≥ 4.5:1）**：`--text-main: #1A1A1A` / `--text-secondary: #525866` / `--text-muted: #8A919F` / `--text-dim: #B2B8C2`。
- **语义状态色**：`--status-ok: #00A854`（`#EBF9F1`）· `--status-warn: #D97706`（`#FFF6E6`）· `--status-danger: #E53935`（`#FFECEB`）· `--status-info: #165DFF`（`#EAF2FF`）。
- **阅读器默认主题**：默认 `ivory`（`#F8F5EE`），保留 6 主题（象牙/宣纸/护眼绿/暖羊皮/淡青/深夜黑）与日夜一键切换，夜间态同步切换 Android 系统状态栏与导航栏为深色。

## 3. 原生排版、间距与微交互
- **无衬线原生 UI 字体**：全站控件与标题使用 `"PingFang SC", "HarmonyOS Sans SC", "Microsoft YaHei", "Noto Sans SC", system-ui, -apple-system, sans-serif`；`.font-serif-tang` 仅用于阅读器可选书卷字体与缺省封面竖排题签；数字/章号/字数统一 `.tabular-nums`。
- **4/8px 网格与触控热区**：间距 `4/8/12/16/20/24/32px`，圆角 `8/12/16/20px/999px`；移动端可点击热区 ≥ `44×44px`，输入框 `>= 16px` 防缩放；动态文本 Flex/Grid 子项必设 `min-width: 0`。
- **单滚动容器与层级**：`html, body, #app` 锁高 `100dvh` + `overflow: hidden`；仅当前内容区滚动（`scroll-padding-bottom` 避让底栏），**0 双滚动条、0 横向溢出**；Z-index：`sticky 10` · `tabbar 80` · `dropdown 100` · `reader 260` · 原生 `<dialog>` Top Layer（`1000`） · `popover` Toast（`2000`）。

## 4. 番茄小说 App 原生壳层与信息架构（IA）
- **彻底告别网页顶栏**：
  - **移动端（`< 900px`）**：采用真实番茄小说 **4-Tab 底部毛玻璃原生导航栏**（`书架` / `创作` / `任务` / `我的`，高 `56px + env(safe-area-inset-bottom)`），进入单书详情/工作台或阅读器时自动隐藏底栏；
  - **桌面端（`>= 900px`）**：左侧原生客户端导航栏（`书架` / `创作` / `任务` / `我的` + 底部服务在线与版本胶囊），右侧全宽主舞台。
- **书架（`NovelLibraryView`）**：纯白顶栏 + 丸形搜索框 + 宫格/列表视图切换 + 轻盈暖橙「最近在读」续读条（单 Primary 番茄橙胶囊「继续阅读」）+ 轻下划线筛选条 + **默认 3 列拟真 3:4 书墙封面宫格**（柔和书脊立体阴影、简洁角标、书名下置、右上/右下 `···` 呼出原生底部 Action Sheet、末尾 `+ 新建小说` 虚线书格；支持一键切列表视图与 24 本/页分页）。
- **创作（`StudioHubView`）**：番茄作家助手风格——暖橙柔光数据总览卡（作品数/总字数/总章数/活跃任务）+ 4 快捷动作 + 作品直达列表（一键进入写新章 / AI 创作 / 设定 / 发布）。
- **任务（`TaskHubView`）**：原生 AI 创作流水线页——实时 SSE 连接态、任务进度条、终端日志、取消与跳转书籍。
- **我的（`MineProfileView`）**：番茄「我的」个人中心——书房名片与统计卡 + 极简分组纯白列表（AI 引擎与 DeepSeek 配置 / 自动连更与全局设置 / 创作 SOP 指南 / 回收站 / 软件版本与在线更新）。
- **单书工作台（`NovelWorkspaceView`）**：单层 `48px` 无框返回顶栏（`<` + 书名 + 番茄橙胶囊「继续阅读」+ 收藏/资料）无缝衔接 **番茄橙短下划线 5-Tab**（`目录` / `写作` / `创作` / `设定` / `发布`），彻底消除多层套娃头部。
- **五大工作台面板与弹窗**：全部采用 `#F6F7F9` 轻画布 + 无重边框 `#FFFFFF` 分组卡片 + 番茄橙主 CTA 胶囊；移动端原生 `<dialog>` 自动贴底弹出为 **Bottom Sheet（顶部圆角 `20px` + 抓手条）**，并配置 `overscroll-behavior: contain` 阻断背景滚动穿透。
- **反 AI 味与五态完备**：禁卡片套卡片、禁蓝紫霓虹渐变与 Emoji 图标、每视口最多 1 个 `.ms-btn-primary`；骨架屏 / 空态 / 错误重试 / 裂图兜底 / 空值 `—` 全覆盖；千章目录保持 `v-if` 折叠与 `56px` 虚拟窗口（激活 DOM `<= 48`）。
