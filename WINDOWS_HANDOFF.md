# Windows Codex 接管说明

从本目录的 windows-native 分支继续，不需要重新克隆。基线为 e6ac268。目标是去掉 Windows 用户的 WSL 前置要求，维持原有 Python 业务流程、Obsidian UI 和存储格式。当前候选版本为 2.3.0，验收进度见 docs/testing-report.md。不要直接把现有发布包当作本分支测试。

## 当前目录

- .venv 为本机原生 Python 3.14 精简环境，可直接运行。根目录填当前目录的绝对盘符路径。plugins/obsidian/main.js 已构建，未跟踪。
- .win-test/full 是独立 Python 3.11 完整测试环境，依赖 .win-test/python 中的本机解释器。只用于本机验证，插件固定启动后端根目录中的 .venv。切换完整模式时可在单独的 git worktree 中使用 3.11 和 scripts/setup-windows.ps1 完整安装。不要直接重命名或复制虚拟环境。
- .win-test、.venv、node_modules、data 和构建产物不提交。没有复制原用户密钥、个人画像、数据库或笔记；未更改现有 Obsidian 实例。仅本地运行，不自动推送发布。
- 运行和验证命令见 README。脚本默认安装 OCR，-Lite 跳过图像识别，-CheckOnly 只检查当前安装。脚本中的安装分支尚未在全新 Windows 机器上独立验证。
- 关键代码在 plugins/obsidian/src/backend.ts、main.ts、seu_pulse/desktop.py、knowledge.py、model_client.py、setup.cfg。测试位于 tests/test_native.py 和 plugins/obsidian/test.cjs。

## 接下来优先验证

1. 使用独立测试笔记库，手动装入本分支构建的三个文件。填本机后端路径，点击同步，检查主页面、通知、待办、月历、窗口关闭和残留 python.exe。检查非管理员账户、路径含空格和中文、代理、首次安装、重启、睡眠恢复。确认原生模式不启动 wsl.exe。
2. 在无 WSL、无已有开发依赖的 Windows 机器上跑 README 的安装流程，特别检查 Python、pip、tzdata、OCR 的 DLL 依赖和错误提示。保留完整模式的 OCR。对比精简与完整模式的真实用户成本。
3. 经用户授权后用 Obsidian 密钥库测试 DeepSeek 调用、结构化分析、画像修改确认和 AI 重选。在测试库验证按权限读取网页、扫描件和待办写入。不把密钥写入源码、命令行、聊天记录或版本库。
4. 迁移旧数据属于独立操作。先停插件、确认用户选择、备份旧库。保留 SQLite 和个人资料的原件，核对数量后再切换。不要覆盖已有配置或运行库。
5. 新版发布前完成 Windows 实机回归、WSL 向后兼容、隐私扫描和版本号一致性检查。不要覆写已发布的 2.1.0。

## 2026-12-26 增量验收

基于 d9e6171 的隔离副本。新增 health 导入检查、延迟导入、路径暂存及无画像时的本地日期提取。实机完成部分 Obsidian 验收，关闭采集存在一组未结束记录。具体边界见 [测试报告](docs/testing-report.md) 和 [迁移方案](docs/windows-migration.md)。不要将开发副本或测试库直接发布。

## 便携包补充

已完成 Windows x64 基础版和完整版便携预览。详见 docs/installation.md 和 docs/windows-migration.md。新增脚本 scripts/build-windows.py、scripts/verify-windows.py 和两份依赖锁文件。请使用最终 bundle 目录下带「预览插件」的 ZIP，勿分发中间构建。原仓库及公开版未更新。

## 2026-12-27 便携版复验

独立 Git 工作区保留 windows-native 历史。新增嵌套下载目录识别、非模型请求的环境密钥过滤、退出采集统一限时和模拟 HTTP 验收。两套 Python 全量通过，两个便携包分别通过插件套件和隔离验收，详情见 docs/testing-report.md。尚未授权发布。
实机复验见 docs/testing-report.md。完整版初版已验证接入、采集和插件重载，退出时出现未结束记录。rev2 按栏目事务保存退出采集结果，实测关闭时完成的 3 个栏目均有结束记录。优先使用 dist/rev2。月历跳转及正文覆盖仍待处理。

最新试装包在 dist/rev4。用户已手测月历跳转正常。新增内嵌 PDF 和教务处同文 HTTPS 解析。详见 docs/testing-report.md、docs/installation.md 和 docs/release-checklist.md。未发布。

## 2026-12-29 接续说明（优先阅读）

在现有 windows-native 分支继续，工作区基于 dc87ce4。先执行 git status -sb、git diff 和 git ls-files --others --exclude-standard。尤其保留未跟踪的 seu_pulse/portable.py 和 tests/test_portable.py。不要用公开版覆盖工作区。上一轮云端增量包尚未与本地版本逐项对照，请勿直接运行覆盖脚本。

- 当前内部试装包在 dist/rev6。rev5 的换版指南已过时。版本仍为 2.1.0，未发布，禁止推送、打标签或替换公开版。
- 先读 docs/installation.md。连接流程经过环境检查、prepareStorage、feed 试读再保存配置。desktop.py 先读程序目录的 config.toml，再切换工作目录并替换数据库路径。旧版没有 storage 标记，沿用原位置。旧库导入仅支持本地 Windows 目录。严禁对正式库测试。
- 若插件测试提示无法启动后端，先检查 SEU_TEST_ROOT。当前开发副本没有 .venv，指向隔离解压的旧预览包测试目录，不能指向正式库。SEU_PORTABLE_TEST 指向同一旧测试包，SEU_MIGRATION_TEST 指向新版测试包。测试会在旧测试包创建空数据库。先构建插件再运行测试，确认无跳过。
- 剩余验收先用独立测试库检查旧配置升级、断电或保存配置失败后恢复、重启、切换 lite/full、定时和退出采集。注意迁移后若插件配置未保存，可能留下未关联的数据副本。请保留备份。用户已手测月历跳转，不要求全新 Windows。真实 DeepSeek 密钥由用户填入设置，禁止写入文件或日志。
- 后续按反馈推进正文抽样与故障恢复、本地全文检索、日简报和每周待办、回答依据检查、临时需求与长期偏好区分、可撤销推荐反馈。跨通知关联先确认产品形态。不要以云端模拟结果替代本地验收。

## 2026-12-29 校园助手更新

优先检查 dist/rev8。rev6 未包含对话和历史汇总更新，rev7 为中间包。未发布。保留 exchange.py 和 test_exchange.py 两个新增文件，和之前的 portable.py、test_portable.py 一起纳入后续代码审查。工作区尚未提交。

用独立测试库及配套插件验证。若原来已经连接 rev6，停用插件并备份配置，替换插件三件套，保留 data.json，将后端改为新解压目录。不要导入第二次。测试问题及限制见 docs/installation.md。验证消息部分选择、整段复制、清空、画像菜单、短窗口和深色主题，再核对官网翻页及校内日期。模型验证需用户自行通过密钥库提供可用密钥，不能向聊天索取明文。
