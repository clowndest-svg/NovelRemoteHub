# 唐漫阁

漫画、小说和个人书架的 Vue 3 + FastAPI 应用，支持 Windows WebView2 桌面版与 Linux 网页版。界面与数据修复见 [本轮优化说明](docs/reader-library-release.md)。

漫画创作在 Windows 版「创作工坊」交给官方 Codex 桌面端。程序打开同一 `JuQingChuangZuo` 工作区并预填本卷候选路径。作者在 Codex 中发送任务后创作，在唐漫阁逐页审核静态画页和滚动分镜。已发布卷可建立独立重制稿。手机阅读网页随服务器部署更新。详见[动态漫画实现方案与验收](docs/dynamic-comic.md)。

## 本地构建与测试

需要 Python 3.11+、Node.js 22+。本仓库的 `main` 是唐漫阁；小说运行时仍来自[固定的配套源码版本 `75fd0e9`](https://github.com/clowndest-svg/NovelRemoteHub/tree/75fd0e90e82a4d5c31e1b419710d28f60a04af40)，不是当前 `main`。只开发前端不需要这个依赖。

首次在 Windows 从源码运行后端测试或打包时，在本项目根目录执行以下命令。配套源码检出到**新的同级目录**，不要覆盖已有的小说工作目录。如果已经有匹配的配套源码，直接把 `NOVEL_HUB_TEST_LIB` 设为其路径即可。

```powershell
git clone --no-checkout --single-branch --branch codex/desktop-agent-workspaces https://github.com/clowndest-svg/NovelRemoteHub.git ..\NovelRemoteHub-compat
git -C ..\NovelRemoteHub-compat checkout --detach 75fd0e90e82a4d5c31e1b419710d28f60a04af40
$env:NOVEL_HUB_TEST_LIB = (Resolve-Path ..\NovelRemoteHub-compat).Path
```

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-desktop.txt
npm ci --prefix frontend
npm test --prefix frontend
npm run build --prefix frontend
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
```

使用虚构书目验证前端：先 build，然后运行 `.\.venv\Scripts\python.exe -I tests/preview_ui.py`，在本机浏览器打开 `http://127.0.0.1:18744`。这个预览只监听回环地址，不启动 Redis、作品同步或外部创作工具，不验证生产登录流程。

Windows 桌面构建使用同一份配套源码：

```powershell
.\build_exe.ps1 -OutDir .\release -NovelHubSource $env:NOVEL_HUB_TEST_LIB
```

脚本先构建 Vue，再生成 EXE。独立分发时，EXE 旁还要放置实际部署需要的 `design_refs`、创作工作区和外部依赖；不要把其他读者的数据放入分发包。新安装若未配置管理员口令，使用运行目录 `data/access_password` 中单独生成的初始口令，或配置 `NOVEL_HUB_PASSWORD`；不会重置已有账户。

## 生产发布与回滚

`ops/deploy-comic.sh` 是当前漫画服务的受控增量发布入口，不是新机器安装脚本。将改动的后端模块、构建后的 `frontend/dist`、新制品 SHA-256 清单 `release.sha256` 和当前生产基线清单 `baseline.sha256` 放到服务器的新私有目录，确认服务及数据路径匹配后，在目录内运行脚本。

脚本锁定发布、拒绝覆盖不匹配的基线、验证代码和在线 SQLite 备份、新增带哈希资源、原子替换入口并只重启 `comic-hub`。如公网 HTML、资源或服务健康验证失败，恢复发布前的代码。手动回滚同一版本可执行该发布目录内的 `deploy-comic.sh --rollback`；不会恢复 SQLite 或覆盖发布后的读者记录。不要照搬旧版本号脚本，也不要向 Git 提交备份。
