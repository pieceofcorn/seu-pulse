# SEU Pulse

Find public Southeast University notices, read campus policies and manage tasks in Obsidian. This is an independent desktop project for students across disciplines and degree programs. **A local Python backend is required.** Version 2.3.0 supports native Windows, Linux and Windows with WSL Ubuntu. The published 2.1.0 Windows release still requires WSL. AI is optional. DeepSeek is the default. Compatible Chat Completions endpoints require your own key and may charge fees. This project is unaffiliated with Southeast University and Obsidian.

## 第一次使用

SEU Pulse 把东南大学多个公开栏目的通知集中到 Obsidian。想找报名信息时，先看“所有通知”，核实原文后点“转为待办”，再在月历里安排日期。想查政策、找导师主页或筛选自己关心的机会时，可选用校园助手。它是非官方学生项目，不能保证覆盖所有院系，关闭笔记库后不会持续推送。

**Windows x64 请直接看[新手安装和使用指南](docs/installation.md)**。只需要一个配套 ZIP，默认推荐基础版。使用社区公开版 2.1.0 请看下方对应章节，不能混用。后面的 PowerShell 命令供源码开发使用。

## 功能

- 校园通知按发布时间降序排列。重要通知在最后一个有效截止或活动时间过去后退出，仍可在所有通知查询。
- 校园助手可检索校内院系、教师目录、教务处和研究生院，阅读公开页面、PDF 扫描件和常用 Office 附件。回答附来源，可复制或确认保存到 `SEU-Pulse/输出`。
- 我的待办提供列表和月历。手动点击“转为待办”直接生成 Markdown 待办，保存在 `SEU-Pulse/待办`。
- 新用户没有预设专业、学历、兴趣或密钥。可以直接查资料，或与助手讨论长期偏好。画像修改须确认，模型重选需单独授权。

## Windows 便携版

只需一个 x64 压缩包，任选基础版或含中文扫描识别的完整版。完整解压后按 [安装说明](docs/installation.md) 操作。安装社区插件 2.3.0 后，从 [GitHub Release](https://github.com/pieceofcorn/seu-pulse/releases/tag/2.3.0) 选择对应后端。包内另附手动安装用的插件。首次连接会运行所选文件夹内的解释器，只有确认来源可信后才连接。插件仅检查下载目录下约定的直接解压和嵌套解压文件夹中的标识文件，用来建议路径，不会自动下载安装组件。新版便携后端在笔记库外的 %LOCALAPPDATA%\SEU-Pulse\<storageKey> 保存数据，插件 data.json 记录对应编号。旧预览版和源码版默认使用后端目录。首次导入会读取你指定的旧 Windows 目录并复制数据库、画像及推荐，保留原件。换版前请先备份，按指南操作。

## Windows 原生开发分支

以下步骤供从源码运行的开发者使用。Obsidian 仍使用本地 Python 子进程。使用独立 Windows 工作目录，不要让 Windows 与 WSL 共用一个 .venv。

在可信源码目录中打开 PowerShell，执行以下命令。完整功能推荐 64 位 Python 3.11，包含扫描件 OCR。若 python 指向其他版本，可给脚本传入 -Python 和 3.11 的 python.exe 绝对路径。脚本不会替换已有虚拟环境。

```powershell
.\scripts\setup-windows.ps1
```

仅需要网页、文本 PDF、Office 附件、AI 和通知管理时，可以在新目录执行以下命令。精简版在 Windows Python 3.14 上验证过。它无法从图片中识别文字。若需恢复完整功能，请用 3.11 在单独目录运行上面的完整安装命令。

```powershell
.\scripts\setup-windows.ps1 -Lite
.\scripts\setup-windows.ps1 -Lite -CheckOnly
```

配置 Obsidian 的后端目录时填写项目文件夹的完整盘符路径，不填 python.exe。以斜杠开头的 Linux 路径在 Windows 仍使用 WSL。Windows 原生模式使用 Obsidian 密钥库或 DEEPSEEK_API_KEY 环境变量，不读取 .env。请勿把密钥贴进聊天、控制台命令或提交记录。

本分支的插件需先构建。开发者在项目根目录运行下列命令。测试时插件将以真实子进程读取测试目录的 feed，请使用独立工作区。

```powershell
npm.cmd --prefix plugins/obsidian ci
npm.cmd --prefix plugins/obsidian run build
.\.venv\Scripts\python.exe -X utf8 -m unittest discover
$env:SEU_TEST_ROOT = $PWD.Path
npm.cmd --prefix plugins/obsidian test
```

将 plugins/obsidian 下的 main.js、manifest.json、styles.css 放入独立测试笔记库的 .obsidian/plugins/seu-pulse 文件夹。启用插件，填写后端目录，点击“应用并同步”。已有笔记库升级前先备份。不要覆盖插件的 data.json。若要保留原有通知和画像，需在后端停止后单独迁移数据，本分支没有自动搬迁旧数据。

### 检查本地后端

在设置顶部粘贴可信的后端根目录。可直接使用 Windows “复制文件地址”得到的带引号路径。点击“检查环境”会运行该目录的 Python，解析配置并检查组件导入，不会替你下载、修复或更新组件。此检查不验证模型账户、网站可达性、OCR 识别质量或数据库写权限。请在离开设置前点击“应用并同步”保存目录并开始访问公开栏目。清空目录后应用可停止后续定时请求。请勿选择来源不明或其他人可写的目录。

开发分支的测试范围和分发方案见 [Windows 迁移记录](docs/windows-migration.md)。公开版不提供上述检查。

## 已发布的 2.1.0 安装方式

需要桌面版 Obsidian 1.11.4 或以上，以及 Python 3.10 或 3.11。Windows 用户请在 WSL Ubuntu 中安装后端。当前不支持手机或直接使用 Windows Python。每位用户使用独立的后端目录，不要共用数据库。

1. 在 Linux 或 WSL 终端执行下列命令。若系统缺少 venv，请先安装对应版本的 python3-venv。
2. 从 [GitHub Release](https://github.com/pieceofcorn/seu-pulse/releases/latest) 下载 `main.js`、`manifest.json`、`styles.css` 至笔记库中的 `.obsidian/plugins/seu-pulse/`，在第三方插件设置中启用 SEU Pulse。社区安装也需要第 1 步。
3. 在插件设置填写最后一行打印的后端路径。Windows 用户核对 WSL 发行版名称。点击“应用并同步”，左侧工具栏打开校园通知、校园助手或我的待办。
4. 使用聊天、AI 重选或自动分析时，在设置中保存自己的模型 API 密钥。浏览已采集通知和管理待办无需密钥。

```sh
git clone --branch 2.1.0 https://github.com/pieceofcorn/seu-pulse.git
cd seu-pulse
python3 -m venv .venv
.venv/bin/python -m pip install -e .
pwd
```

## 检索范围与隐私

- 插件通过子进程启动所配置目录中的 Python，Windows 原生模式直接运行虚拟环境中的 python.exe，使用 Linux 路径时通过 wsl.exe 启动。只选择自己信任的后端目录。关闭插件后无常驻服务。
- 配置后，打开、每 30 分钟和正常退出时访问教务处、研究生院的公开栏目。间隔可调整。正常退出时仅检查列表，所有主机共用 3 秒网络预算，未完成的栏目留待下次打开。其余院系在查询时按需访问。默认允许发现东大公开站点，在“检索范围”可关闭。校园模式下校外网页需单独授权或预设入口。开放互联网模式允许自动读取公开 HTTPS 跨站链接及附件，允许将本轮问题中的搜索词发送至 Crossref 和用户配置的 SearXNG 服务。未配置搜索地址时无全网关键词检索。无网页文字时，采集可能读取同站内嵌 PDF 的文字层，提取的内容随通知保存在本地。检索不绕过登录、验证码或 robots 限制。结果受站点可达性和查询次数限制，不能保证覆盖每条公告。
- 使用助手会将问题、最近三轮对话及按需检索的材料交给所选模型服务，可能产生费用。默认 DeepSeek，可在设置填写兼容接口，关键词检索及模型调用的隐私条款请向对应服务商核对。模型可按需读取学籍、兴趣、目标等画像信息。画像修改和自动分析默认关闭。开启自动分析后会发送新通知内容。确认 AI 重选会发送个人画像及候选节选。不要输入密码、身份证号或学号。重要日期、资格与 OCR 结果请核对官网。
- 密钥通过 Obsidian 密钥库管理，也可由后端环境变量 DEEPSEEK_API_KEY 提供。插件配置及路径保存在插件 data.json。通知数据库、网页快照、推荐结果和确认后的 profile.json 在对应数据目录的 data/runtime 下，运行日志在 data/logs 下。附件原件在内存中处理，开启快照后部分学校 PDF 的提取文字可保留。请检查自己的同步与备份设置。
- 重置个人偏好时，先关闭插件，清除对应数据目录的 data/runtime 下的 profile.json 与 recommendations.json，再清空插件的关注词、屏蔽词和已报名项目。重新打开插件。卸载不会自动删除笔记或后端目录。
- 例如可以提问“查一下建筑学院官网的研究生通知入口”或“请找研究生院近期的学位论文评选通知”。只在确认后保存笔记或调整偏好。

## Build and test

Use Node.js 20 and npm in the checkout with the Python environment above. The plugin source is under plugins/obsidian/src. The build emits plugins/obsidian/main.js. The repository root manifest must match plugins/obsidian/manifest.json.

```sh
npm --prefix plugins/obsidian ci
npm --prefix plugins/obsidian run build
.venv/bin/python -m unittest discover
SEU_TEST_ROOT="$PWD" npm --prefix plugins/obsidian test
```

The tests use synthetic profiles and fixtures. They do not require a model key. Report issues without sharing personal data, keys, logs or private vault content. AI tools assisted development.

## License

[MIT License](LICENSE) © 2026 SEU Pulse contributors.
