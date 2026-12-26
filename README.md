# SEU Pulse

Find public Southeast University notices, read campus policies and manage tasks in Obsidian. This is an independent desktop project for students across disciplines and degree programs. **A local Python backend is required.** Works on Linux and Windows with WSL Ubuntu. DeepSeek is optional and requires your own paid API access. This project is unaffiliated with Southeast University and Obsidian.

## 功能

- 校园通知按发布时间降序排列。重要通知在最后一个有效截止或活动时间过去后退出，仍可在所有通知查询。
- 校园助手可检索校内院系、教师目录、教务处和研究生院，阅读公开页面、PDF 扫描件和常用 Office 附件。回答附来源，可复制或确认保存到 `SEU-Pulse/输出`。
- 我的待办提供列表和月历。确认后从通知生成 Markdown 待办，保存在 `SEU-Pulse/待办`。
- 新用户没有预设专业、学历、兴趣或密钥。可以直接查资料，或与助手讨论长期偏好。画像修改须确认，模型重选需单独授权。

## 安装

需要桌面版 Obsidian 1.11.4 或以上，以及 Python 3.10 或 3.11。Windows 用户请在 WSL Ubuntu 中安装后端。当前不支持手机或直接使用 Windows Python。每位用户使用独立的后端目录，不要共用数据库。

1. 在 Linux 或 WSL 终端执行下列命令。若系统缺少 venv，请先安装对应版本的 python3-venv。
2. 从 [GitHub Release](https://github.com/pieceofcorn/seu-pulse/releases/latest) 下载 `main.js`、`manifest.json`、`styles.css` 至笔记库中的 `.obsidian/plugins/seu-pulse/`，在第三方插件设置中启用 SEU Pulse。社区安装也需要第 1 步。
3. 在插件设置填写最后一行打印的后端路径。Windows 用户核对 WSL 发行版名称。点击“应用并同步”，左侧工具栏打开校园通知、校园助手或我的待办。
4. 使用聊天、AI 重选或自动分析时，在设置中保存自己的 DeepSeek API 密钥。浏览已采集通知和管理待办无需密钥。

```sh
git clone --branch 2.1.0 https://github.com/pieceofcorn/seu-pulse.git
cd seu-pulse
python3 -m venv .venv
.venv/bin/python -m pip install -e .
pwd
```

## 检索范围与隐私

- 插件通过子进程启动所配置目录中的 Python，Windows 通过 wsl.exe 启动。只选择自己信任的后端目录。关闭插件后无常驻服务。
- 配置后，打开、每 30 分钟和正常退出时访问教务处、研究生院的公开栏目。间隔可调整。其余院系在查询时按需访问。默认允许发现东大公开站点，在“检索范围”可关闭。外部网页需单独授权。检索不绕过登录、验证码或 robots 限制。结果受站点可达性和查询次数限制，不能保证覆盖每条公告。
- 使用助手会将问题、最近三轮对话及按需检索的材料交给 DeepSeek，可能产生费用。关闭网站联网仍会调用模型。自动分析和共享画像默认关闭。开启自动分析后会发送新通知内容。确认 AI 重选会发送个人画像及候选节选。不要输入密码、身份证号或学号。重要日期、资格与 OCR 结果请核对官网。
- 密钥通过 Obsidian 密钥库管理，也可由后端环境变量 DEEPSEEK_API_KEY 提供。插件配置及路径保存在插件 data.json。通知数据库、网页快照、推荐结果和确认后的 profile.json 在后端 data/runtime 下，运行日志在 data/logs 下。附件原件在内存中处理，开启快照后部分学校 PDF 的提取文字可保留。请检查自己的同步与备份设置。
- 重置个人偏好时，先关闭插件，清除后端 data/runtime 下的 profile.json 与 recommendations.json，再清空插件的关注词、屏蔽词和已报名项目。重新打开插件。卸载不会自动删除笔记或后端目录。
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
