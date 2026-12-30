# Windows 原生迁移决策记录

基线为 windows-native 分支 d9e6171。保留单请求 JSON 子进程、原有 Python 业务逻辑、SQLite、工具权限和 WSL 兼容入口。已选定独立运行时、uv 构建与可选 OCR。

## 安装方案

| 方案 | 用户步骤、体积与性能 | 兼容性及维护成本 |
| --- | --- | --- |
| A 已有 Python | 手动运行脚本，自动创建 .venv 和安装包。复用解释器，无解压启动开销 | 维护成本低，用户版本、pip、代理及脚本策略差异大。保留为开发入口 |
| B 独立运行目录 | 用户自行下载解压，包含解释器和依赖。直接启动，免系统 Python | 首选原型。需维护可迁移路径、DLL、时区、证书、模型、授权清单及补丁版本 |
| C uv | 构建机固定解释器、生成锁文件和安装依赖。安装快，运行时仍需同样的库 | 不要求用户安装 uv。若改成用户端下载，需处理缓存、网络及解释器版本 |
| D PyInstaller | 优先测试 onedir。单文件每次解包不利于短请求 | 需验证动态导入、包元数据、PDFium、ONNX 和资源定位。构建成本中高 |
| E Nuitka | standalone 可免用户 Python。编译收益对网络等待及原生推理有限 | 需要编译工具链、平台构建和资源收集，成本高，暂缓 |
| F OCR 可选 | 保留基础和含 OCR 的完整包，用户在插件外选择一次。基础版仍支持文本 PDF | 两套包使用同一解释器版本，避免混装。增加两套离线回归 |
| G TypeScript | 保留日期排序、日历、Markdown 和设置。减少不必要的子进程调用 | 渐进迁移，禁止复制权限判断、事实校验和数据库写逻辑 |

## 依赖与启动

两套现有环境的 site-packages 一级子目录文件之和约 92.3 / 321.3 MiB。包含缓存和部分开发工具，不含解释器；不能将差额全部归因于 OCR。完整环境 cv2 126.2、ONNX Runtime 48.2、NumPy 及其 DLL 41.8、RapidOCR 15.6、Pillow 14.5 MiB。先测试去掉分发包中的 pip、构建工具和测试资源，保留许可证和运行所需元数据。仅在验证依赖解析和中文识别后考虑 headless OpenCV，不能同时安装两套 cv2。

保留 Pydantic AI 的 OpenAI 适配、Pydantic、OpenAI SDK、httpx2、PDFium、lxml 和 Windows tzdata。Python 3.10 才需 tomli。crawl4ai 仅有可选声明，默认不安装，删除不会缩小默认包。Office 解析使用 OOXML，不能承诺旧版二进制格式。扫描识别仅在 PDF 页文本少于 24 字符时进入，最多处理前十页。现有安装脚本对 OCR 限制为 3.10–3.12，优先用已测 3.11 x64，不能据此断定其他版本永远无法支持。

空队列 next 和本地 feed 不应加载模型库。推荐缓存读取与在线重选分离。后续测量大库每分钟提醒查询的全表扫描成本，再决定索引、分页或增量计算。

## 拟实施顺序

1. 固定 3.11 x64 发行来源及 SHA-256，在 CI 以锁定依赖构建基础和完整运行目录。不要搬运现成 venv。未验证前不要改变现有路径解析。新布局需要专用入口、协议版本和能力清单。
2. 用户独立获取已签名或可校验的包。插件显示说明和路径建议，仅在明确选择可信目录后执行检查。禁止静默下载、执行安装器、调用 pip 或 uv 更新。README 公开网络目标、付费账户、库外文件用途和第三方许可证。政策复核见 [Obsidian](https://docs.obsidian.md/community-directory/developer-policies)。
3. 升级时程序目录按版本并列，用户数据与程序分开。停插件并备份 SQLite、画像和推荐文件，先在副本验迁移、行数和回滚。卸载默认保留数据、笔记及密钥，清理单独确认。当前版本仍使用相对 data 目录，直接换目录不会自动继承旧数据。
4. 在无 Python、无 WSL、非管理员的干净 Windows 上检查离线启动、中文空格路径、代理、重载、异常退出、升级和卸载。另跑 Linux 与 WSL 回归。通过后再讨论发版。

参考 [Python Windows](https://docs.python.org/3/using/windows.html)、[Python Build Standalone](https://docs.astral.sh/python-build-standalone/)、[PyInstaller](https://pyinstaller.org/en/stable/operating-mode.html)、[Nuitka](https://nuitka.net/user-documentation/user-manual.html)、[Obsidian Git 安装说明](https://github.com/Vinzent03/obsidian-git/blob/master/docs/Installation.md)。其他插件的做法仅供参考。

## 已实现的预览构建

用户确认采用 B、C 和 F。构建机使用独立 CPython 3.11.18 x64（Python Build Standalone 20261215）和 uv 0.14.0。先在干净副本完成 npm ci 和插件构建。以下命令中的路径变量指向构建机自行校验过的解释器及 uv。请使用全新的输出目录。

```powershell
& $Python -X utf8 scripts/build-windows.py --python $Python --uv $Uv --out dist/bundle
& $Python -X utf8 scripts/verify-windows.py dist/bundle
```

已有完整缓存可加 --offline。锁文件由 uv pip compile 从 setup.cfg 的核心依赖和 OCR extra 分别解析，在 3.11 x64 下使用已验证版本约束、--only-binary :all: 与 --generate-hashes 生成。更新时应重新核对来源和许可证。构建按模块清单复制业务代码，通过 uv 校验 wheel 哈希，使用 python311._pth 限制导入范围。包内没有虚拟环境或命令行安装程序。仅附带本地试装所需的三个插件文件。正式版上线前须重新审查授权、签名、版本号和分发渠道。

插件只读取标识文件中的版本及版本类型，按固定相对路径启动程序。文件名和标识不能证明真实性。连接前由用户核对目录。便携版仍在解压根目录写 data，升级不自动搬迁。程序和用户目录彻底分离仍待完成。
