# 墨枢书阁（MoShu ShuGe）项目工程指南（AGENTS.md）

## 1. 仓库定位与双端架构

- **项目**：墨枢书阁 —— 个人专属纯小说阅读与本地多引擎 AI 创作一体化工作台，单仓内聚后端引擎、前端工作台与云端/桌面发布脚本（彻底解耦旧漫画模块与外部 `NovelRemoteHub` 依赖）。
- **交付形态**：
  - **Windows 桌面端**：PyWebView（WebView2）+ PyInstaller 独立单文件 `墨枢书阁.exe`（根目录与 `release/墨枢书阁.exe`），零登录直进，默认优先监听 `127.0.0.1:18666`（冲突回退 `18667-18670`）。
  - **Linux 云端网页 / 手机 H5（方案 A）**：FastAPI + 静态 `frontend/dist`，挂载于 `/novel/`（Docker `qingsu-tls` Nginx 将旧 `/comic/` 302 跳转至 `/novel/`，保持 Android APK 2.5.1 零重签可用）。

## 2. 技术栈与关键环境差异红线

- **后端**：Python + FastAPI `0.165.0` + Pydantic `2.14.4` + Uvicorn `0.54.0` + SQLite（WAL 模式，单用户 `data/novel_studio.db`）+ Redis `8.1.0`（桌面端默认带 TTL 内存缓存）+ Pillow `13.0.0`；桌面端附加 `pywebview==6.2.1`、`pyinstaller==6.22.3`（无 `python-multipart` 依赖，封面 multipart 上传由标准库解析）。
- **⚠️ 本机 vs 生产 Python 版本差异红线**：
  - 本机开发常见 **Python 3.14**（PEP 649 延迟求值注解），云端生产运行 **Python 3.11.6**（模块加载时立即求值注解）。
  - 修改任何 `backend/*.py` 或 `backend/novel/**/*.py` 必须保证全部类型注解符号已在模块作用域导入，并必跑 `tests/test_security_and_sync.py` 中的 `test_backend_annotations_eagerly_resolvable_for_python311`。
- **前端**：Vue `3.5.13` + Vite `6.0.3` + `lucide-vue-next` `0.460.0` + 原生 CSS Tokens（无重型 UI 组件库，无 Tailwind），测试使用 Node 22+ `node --test` 与 `playwright-core`。
  - 前端视觉、玄黑鎏金 Tokens、单滚动容器与多视口验收严格遵循 [frontend/DESIGN.md](frontend/DESIGN.md)。
  - Windows 路径盘符大小写（`d:\` vs `D:\`）会影响单测与 Vite 匹配，相关测试须使用 `fs.realpathSync.native` 规范化。

## 3. 目录分层与安全边界

- `backend/`：
  - 平台层：`config.py`（双端路径、版本号真源与 Host/DeviceKey/OTA 源配置）、`db.py`（单用户 7 核心表 + `meta_kv` + 只读迁入旧 `unified_hub.db` + `(mtime_ns, size)` 增量章节索引 + `chapter_revisions` Diff/恢复）、`updater.py`（服务端安装包自动解析：PyInstaller CArchive `build-info.json` + PE `VS_FIXEDFILEINFO` + APK 清单 + 文件名语义版本与 SHA-256 增量缓存，及桌面端 HTTPS 白名单检查/流式下载/SHA-256+PE 强校验/单文件 EXE 备份替换重启）、`app.py`（ASGI 自适应 `/novel` 前缀剥离 + 桌面三道护栏 + 云端方案 A 设备通行证 + 公开只读 `/api/updates/*` + 全部 `/api/novel/*` 与 SSE 任务流）、`redis_mgr.py`、`desktop_launcher.py`（桌面专属，不上云端）。
  - 创作内核 `backend/novel/`：`storage.py`、`manager.py`、`story_memory.py`（含 `.story-memory/writer.lock` 跨进程排他锁）、`task_runner.py`（多书并发池 + SSE + 旧 `local_bridge.py` 冲突探测）、`auto_writer.py`、`tomato.py`（三平台智审/纠错/ZIP 导出/HMAC 只读令牌/油猴模板 `fanqie_publisher.user.js`）、`illustrations.py`、`sync.py`、`engines/`（`deepseek.py`、`antigravity.py`、`codex.py`、`desktop_app_bridge.mjs`）。
- `frontend/`：Vue 3 纯小说工作台（`App.vue`、`NovelLibraryView`、`NovelWorkspaceView`、`ChapterCatalogPanel`、`ChapterEditorView`、`AiCreationPanel`、`WorldSettingsPanel`、`PublishAuditPanel`、`BookMetaDialog`、`GlobalSettingsDialog`、`TomatoNovelReader`、`utils/storageMigration.js`、`utils/api.js`）。
- `tests/`：后端全量单测（`test_novel_engine.py`、`test_security_and_sync.py`、`test_library_state.py`、`support_unified_hub.py`）与隔离虚构纯小说 UI 预览 `preview_ui.py`。
- `ops/` & `build_exe.ps1`：`ops/prepare_novel_release.py`、`ops/deploy-novel.sh`、`ops/upload_installer.ps1`、`build_exe.ps1`（零外部仓依赖一键出带 PE 版本资源与 `build-info.json` 的独立 `墨枢书阁.exe` 及 OTA 上传包）。
- **白名单 `.gitignore` 与零密钥红线**：根 `.gitignore` 首行 `/*` 默认拒绝，隔离 `data/`、`release/`、`*.db`、`*.pem`、`.user_settings.json` 与日志；**严禁在源码、测试或脚本中硬编码私钥路径、凭据、个人盘符路径或生产公网 IP**（主机白名单通过 `NOVEL_HUB_ALLOWED_HOSTS` 注入）。
- **旧库与 APK 兼容契约**：
  - 旧 `unified_hub.db` 仅在首次启动时以严格只读 URI（`?mode=ro`）迁入 `admin` 书架与阅读进度，绝不原地修改或 `DROP TABLE`；
  - 保留 `/api/version`、`/novel/api/version`、`/api/fanqie_*`、`/api/novel_synopsis` 兼容路由，全本 ZIP 导出必须保持真实 HTTP GET 下载 URL（勿改 `blob:`，保 Android APK 2.5.1 `DownloadManager` 兼容）。

## 4. 常用验证与打包命令（Windows PowerShell 5.1）

```powershell
# 前端单测与正式构建
npm test --prefix frontend
npm run build --prefix frontend

# 后端全量单测（含 Python 3.11 注解立即求值、安全护栏、云端方案 A 与引擎测试）
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v

# 隔离虚构纯小说 UI 预览（先 build，监听 http://127.0.0.1:18744）
.\.venv\Scripts\python.exe -I tests/preview_ui.py

# 独立 Windows 桌面 EXE 打包（无需外部仓，输出根目录与 release\墨枢书阁.exe）
.\build_exe.ps1
```

## 5. 云端发布与回滚红线

- 云端更新经 `ops/prepare_novel_release.py` 组装发布包后，在服务器新建私有目录（`0700`）运行 `ops/deploy-novel.sh`；脚本自动校验 `release.sha256`、`py_compile`、SQLite 在线热备、冷备并清理旧漫画原图、只读迁入 `novel_studio.db`、原地覆写 Docker `qingsu-tls` Nginx 配置（保持 inode）、切换 `novel-studio.service` 并接管每日定时热备，探活失败自动回滚。
- 线上手动回滚执行对应发布目录内的 `bash deploy-novel.sh --rollback`（仅回滚代码与代理配置，不覆盖线上 SQLite 读者数据）。
- 任何线上写入、服务重启或备份脚本修改均须先经用户明确确认。
