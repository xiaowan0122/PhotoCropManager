# 阶段 0 测试报告

日期：2026-11-27。环境：Windows 11 25H2 x64，构建 26200.7171，PowerShell 7.6.9，项目专用 CPython 3.12.16 x64 与 pip 26.3。父目录原先为空，系统 Python Launcher 原本只列出 3.11 和 3.10。

| 验证项 | 实际结果 |
| --- | --- |
| `python -m scripts.check_env`（用项目 `.venv`） | 退出码 0；Windows x64、Python 3.12 虚拟环境及七项主要依赖导入均通过 |
| 从父目录执行 `PhotoCropManager\run.bat --smoke-test` | 原生 Qt Windows 平台窗口成功显示并曝光，自动退出，退出码 0 |
| `python -m pytest -q`（用项目 `.venv`） | 1 passed in 0.84s；在独立子进程验证 Qt 离屏启动、事件循环与退出 |
| `python -m pip check`（用项目 `.venv`） | 退出码 0；No broken requirements found |
| 需求归档 | 原附件和 docs/REQUIREMENTS.md 的 SHA-256 一致 |

已导入版本：PySide6 6.10.2、Pillow 12.3.0、rawpy 0.27.1、NumPy 2.5.5、tifffile 2026.11.26、pytest 9.2.0、PyInstaller 6.22.3。完整的 20 个直接与传递依赖由 `pip freeze` 锁定在 requirements-lock.txt；pip 是环境工具，不包含在应用依赖中。

环境搭建记录：安装器尝试注册项目内 Python 时，系统拒绝写注册表；通过绝对路径创建虚拟环境成功，无需注册。第一次依赖安装遇到沙箱写入限制，从原工作区进入项目目录后重试成功。最终启动、自检和测试不需要管理员权限。

未做验证：Windows 10、不同 DPI 档位、RAW 实际解码、裁剪与导出、1000 张任务压力测试和独立 EXE。依赖导入通过不代表这些能力已经实现或验收。

结论：阶段 0 实测通过，等待用户验收。

# 阶段 1 测试报告

2026-11-27；复用原 Windows 11 25H2 x64、CPython 3.12.16 和 PySide6 6.10.2 虚拟环境。未新增、更新或重装依赖，未写入真实用户配置。阶段 1 前运行阶段 0 自检和原测试，均通过。

| 检查 | 实际结果 |
| --- | --- |
| `run.bat --smoke-test --config-dir .tools\stage1-smoke` | Windows 原生 Qt 后端通过，窗口曝光并正常退出；默认 `mint_forest` |
| `python -m pytest -q`（项目虚拟环境） | 46 passed in 5.64s，包含阶段 0 启动测试及独立进程恢复主题测试 |
| `python -m scripts.check_theme_ui --capture` | 原生 GUI：八套切换、QColorDialog、键入 HEX、RGB、三色渐变、角度、圆角、不透明度、动画关闭、主题库保存、应用、取消及重开全部通过 |
| 导入／导出 | GUI 检查由脚本提供文件对话框选中的路径，实际执行文件写入、读取和校验；原生文件对话框的人工导航未测 |
| 渐变方向 | pytest 校验 0°、90°、135°、360°坐标，并在 QPainter 输出上取样验证 0°、90°、135°的首、中、尾颜色 |
| JSON 与持久化 | 自动测试覆盖 32 KiB 上限、非法值/重复键、迁移、路径、内置保护、损坏回退、原子替换失败和取消不落盘 |

连续切换：原生 Windows Qt 窗口绕八套主题切换 **120 次，4.025 秒**；窗口子控件始终 97 个，无 Qt 警告或异常。内存为该 GUI 进程在完成界面验收和八次预热后取样，Windows API 的全进程工作集峰值为 **116.64 MiB**。

| 切换次数 | 工作集 MiB | 私有内存 MiB |
| ---: | ---: | ---: |
| 0 | 97.61 | 56.08 |
| 40 | 100.84 | 58.86 |
| 80 | 105.21 | 63.44 |
| 120 | 105.23 | 63.44 |

本轮后 40 次私有内存未继续增长；它是一次短程稳定性测试，不能据此推断任意运行时长的内存上限。

| 实测 Qt DPR | Windows 后端逻辑工作区 | 主窗口和编辑器最小布局 |
| ---: | --- | --- |
| 1.00 | 2560 × 1528 | 通过 |
| 1.25 | 2048 × 1222 | 通过 |
| 1.50 | 1707 × 1019 | 通过 |
| 2.00 | 1280 × 764 | 通过 |

150% 使用本机缩放；100%、125%、200% 使用进程内 `QT_SCALE_FACTOR` 相对因子，在 Windows 原生后端得到表中实际像素比。每档实际显示窗口、缩到最小尺寸、打开编辑器，验证画布和主题入口可见、编辑器各列无横向溢出、两窗口均在屏幕范围内。未修改系统缩放，未测 Windows 10、物理多屏或跨屏 DPI 切换。

复现（在项目根目录执行）：

```powershell
$env:QT_QPA_PLATFORM = 'windows'
.\run.bat --smoke-test --config-dir .tools\stage1-smoke
.\.venv\Scripts\python.exe -m scripts.check_theme_ui --capture
.\.venv\Scripts\python.exe -m scripts.check_theme_ui --dpi-only
```

`--capture` 使用正在运行的 Qt 控件窗口抓取客户区；150% 原生缩放下生成五张 PNG：
[默认](screenshots/stage01/01_main_mint.png)、
[编辑器](screenshots/stage01/02_theme_editor.png)、
[樱花](screenshots/stage01/03_sakura_theme.png)、
[三色](screenshots/stage01/04_custom_gradient.png)、
[深色](screenshots/stage01/05_dark_theme.png)。

结论：阶段 1 实测通过，等待用户验收。阶段 2 未开始。

# 阶段 2 测试报告

2026-11-27，Windows 11 25H2 x64，使用原 CPython 3.12.16、Pillow 12.3.0、tifffile 2026.11.26 和 pytest 9.2.0 虚拟环境。未更新依赖、未读取用户照片或写入真实用户配置。

| 验证项 | 实际结果 |
| --- | --- |
| 全量 `python -m pytest -q` | **192 passed in 8.50s**，46 项既有测试、146 项阶段 2 测试，无跳过 |
| 比例、预设和坐标 | 54 组原图/目标组合覆盖横竖、正方形、超长宽与五套预设及自定义比例；测得五寸 6000×4000 最大整数裁剪为 5710×3997；验证极小图拒绝、归一化往返、四角锚点和移动边界 |
| EXIF | 32 组 JPEG、PNG、未压缩 TIFF、Deflate TIFF × 8 方向；逐像素比较映射和实际导出，验证方向标记无残留旋转 |
| 高清导出 | 验证原像素、300 DPI、无拉伸自定义像素、放大保护、JPEG 质量与 4:4:4、RGBA 无损与 JPEG 背景合成；把预览涂黑后仍能得到与原图切片完全相等的高清 PNG |
| 颜色和元数据 | 合成线性 RGB ICC 转 sRGB，验证像素真正变化及 Alpha 保留；保留/去隐私/剥离策略分别检查 JPEG、PNG、TIFF 的 GPS、相机序列号、输出尺寸 |
| 不支持输入 | 损坏与截断文件、Pillow 像素保护、RAW 未实现、CMYK、16 位灰度/RGB PNG 和 RGB TIFF 明确拒绝导出，不降位深 |
| 源文件与输出保护 | 真正的 Windows 目录联接、硬链接、路径大小写、相对路径、超长中文和空格文件名；6 路同名竞争无覆盖；模拟磁盘满、权限拒绝、编码失败和验收尺寸不符，只清除本任务临时文件；SHA-256 不变 |
| 原生阶段 1 回归 | `run.bat --smoke-test` Windows 原生后端通过；主题编辑流程、应用/取消和重开通过；120 次切换 4.088 秒，子控件始终 97，无 Qt 警告 |
| 模块独立性 | 将引擎放入独立 Python 进程，实际预览及导出成功，未加载任何 Qt、主题或窗口模块 |

## 性能

每档由独立 Python 进程处理一张合成 RGB JPEG，以五寸比例输出原始像素 JPEG；未在同一进程堆叠原图。Windows 工作集峰值包含解释器及引擎，生成测试图的进程不计入。输出耗时包括重新解码、编码、刷盘、解码验收和安全提交；数字是本机单次合成数据测量，非硬件或真实照片的性能承诺。

| 输入像素 | 元数据 ms | 高清解码 ms | 预览 ms | 裁剪计算 ms | 高清导出 ms | 峰值工作集 MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1920×1080 | 7.419 | 8.542 | 11.315 | 0.122 | 33.459 | 41.16 |
| 4000×3000 | 9.107 | 46.176 | 227.361 | 0.110 | 143.366 | 114.25 |
| 6000×4000 | 7.084 | 75.113 | 351.138 | 0.118 | 280.071 | 204.38 |
| 8000×6000 | 8.187 | 170.173 | 663.585 | 0.119 | 554.544 | 379.99 |

四档源／输出均通过 Windows 排他读取探测，源 SHA-256 全部不变，结束工作集约 26 MiB。原始结果见 [stage02-benchmark.jsonl](stage02-benchmark.jsonl)。8000×6000 的峰值表明后续批量调度需限制同时驻留的大图。

## 演示与范围

在项目根目录使用 `.\.venv\Scripts\python.exe -m scripts.demo_stage02` 复现，首次写到 [docs/screenshots/stage02](screenshots/stage02)，重复运行使用独立子目录。目录包括 16:9、9:16 原图，三/四/五寸、平移、四角锚定缩放、5710×3997 高清裁剪、1500×1050 冲印以及[带遮罩的对照图](screenshots/stage02/10_comparison.png)。遮罩和边框只在对照画板中绘制，测试图自身的网格、指示文字和图形原本就是源图像素。另有 `.\.venv\Scripts\python.exe -m scripts.stage02_fixtures --name synthetic.png` 生成单张测试图。

本阶段未验证 Windows 10 或网络/特殊文件系统，也未填满实际磁盘或更改系统 ACL（异常由隔离测试注入）。未实现正式 GUI 裁剪、RAW 像素解码、完整 16 位 RGB TIFF 写出或最终 EXE。

阶段 2 当时的结论：核心引擎实测通过；当时尚未接入 GUI。下文记录后续阶段 3 的验收结果。


# 阶段 3：Windows 主窗口与交互式裁剪

环境：Windows 11 x64（build 26200）、Python 3.12.16、PySide6 6.10.2、Pillow 12.3.0、pytest 9.2.0。沿用已有虚拟环境与锁定依赖。实际桌面为 150% 缩放；Windows 后端下用 Qt 进程级缩放补测其余三档。源图、配置及输出全部是隔离测试文件。

在项目根目录复现：

```powershell
.\run.bat --smoke-test --config-dir .tools\stage3-smoke
.\.venv\Scripts\python.exe -m pytest -q
$env:QT_QPA_PLATFORM = "windows"
.\.venv\Scripts\python.exe -m scripts.check_theme_ui
.\.venv\Scripts\python.exe -m scripts.check_stage03_ui --prepare
.\.venv\Scripts\python.exe -m scripts.check_stage03_ui
.\.venv\Scripts\python.exe -m scripts.check_stage03_ui --dpi-only
```

如临时目录受沙盒限制，可把本进程的 `TEMP` 和 `TMP` 指到项目内已创建的 `.tools\tmp`。在实际 150% 桌面上，设置 `QT_SCALE_FACTOR` 为 0.6666666666666666、0.8333333333333334、1、1.3333333333333333，按顺序运行 `--dpi-only`，得到 DPR 1.0、1.25、1.5、2.0；其他桌面需按其本机 DPR 换算。测试根据同一档的 Qt 逻辑坐标计算预期原图位移，允许一次整数取整误差，并检查最终边界往返映射；不要求不同视口里拖相同逻辑距离对应同样多的原图像素。结果见 [stage03-dpi.jsonl](stage03-dpi.jsonl)。

| 验收项 | 实测 |
| --- | --- |
| 启动和布局 | `run.bat` 确认真实 Windows 窗口已曝光；原生 150% 下主窗口 650×440、主题编辑器 730×450 可用 |
| 导入 | QtTest 点文件与目录入口，替换系统对话框返回值；Qt 拖放事件导入新文件和新目录，复测重复路径、扩展名大小写、中文、空格、假 DNG、损坏 PNG、TIFF |
| 交互与历史 | 真实 viewport 鼠标事件：四向平移、边界限制、四角固定对角、一次拖动仅一条历史；滚轮锚点、中键和空格加左键平移、双击适应、撤销重做、每图状态与快捷键焦点 |
| 遮罩与三模式 | 抓真实控件的像素，验证 0/25/65/90% 白色叠加、四面一致、未溢出照片、框内不变；九宫格显隐、原图无辅助层、结果仅保留区域 |
| 预览和输出 | 14 组非对称图用例覆盖居中、四方向、四角、强制横竖、放大后拖动、窗口调整后拖动和换主题后拖动。逐组核对 GUI 场景边界映射到的原图框，并将高清 PNG 的尺寸、模式、像素字节与方向修正后原图 `crop(box)` 逐一比较 |
| 异步和状态 | 异步切换丢弃过期预览，最新请求可见；分辨率升级等拖动完成后换图；确认只记状态，自动保存后切换；导出中再次编辑不改变已提交参数 |
| 安全与异常 | 导出目录冲突拦截；注入输出读回权限失败，验证仅清理本任务临时文件且可重试；旧输出保留，同名另存，检查源 SHA-256 |
| 主题 | 八套预设、主题编辑器和重开回归；另在载入照片后的窗口连续换主题 120 次，核对编辑、确认/导出状态、撤销长度、预览请求及当前缩放 |
| 回归 | 原有 192 项，新增阶段 3 测试 24 项；全量 216 项通过 |

原生 Windows 验收打开 16:9、9:16、4:3、3:4、3:2、2:3、正方形、EXIF 旋转、6000×4000 和 8000×6000 共 10 张图。用实际窗口截图与样片保存证据：[八张运行截图](screenshots/stage03)、[实际导出样片](screenshots/stage03/exports)。三张无损样片做了逐像素比对；两张高清 JPG 核对真实输出尺寸。十张输入图的 SHA-256 均未变化。

本轮使用 QtTest 与 Windows Qt 后端进行操作，尚未在资源管理器中人工拖放，也未人工核验 Windows 原生文件选择器；系统对话框的返回值由测试注入。其他实机显示器缩放、Windows 10、网络盘和真实 ACL/满磁盘没有在阶段 3 中进行人工验收。批量导出队列、项目保存恢复、进一步的缩略图缓存、RAW 解码及 EXE 不在本阶段。



## 本机性能采样

| 任务 | 实测 |
| --- | --- |
| 8000×6000 JPEG 选择到预览可编辑 | 1211.85 ms；10 ms 计时器最大回调间隔 18.16 ms |
| 8000×6000 JPEG 点击保存到完成 | 2061.85 ms；计时器最大间隔 31.39 ms；导出过程中成功切换并裁剪另一张照片 |
| 120 次裁剪拖动（每次 4 个移动事件，并重绘） | P95 4.69 ms，最大 9.91 ms |
| 120 次遮罩不透明度调整并重绘 | P95 4.22 ms，最大 5.34 ms |
| 内存 | 进程工作集峰值 498.29 MiB；拖动三批之后依次 147.50、147.53、147.53 MiB（私有内存均为 105.75 MiB）；预览缓存 5 项 / 37.91 MiB |
| 连续切换 | 60 次快速选片后末次预览正确；120 次主题切换均保留照片编辑与缩放 |

原始数据：[stage03-benchmark.json](stage03-benchmark.json)。以上是本机合成照片与原生窗口的一轮采样，工作集峰值包含整次应用会话，并非缓存容量或其他机器的性能保证。

## 2026-11-27 自动验收复跑

- 环境自检与 `pip check` 通过；最终[完整回归](screenshots/stage03-acceptance/full-pytest.xml) **216 项通过**（73.28 秒），[Windows 原生 Qt 专项](screenshots/stage03-acceptance/native-pytest.xml) **24 项通过**（70.92 秒）。专项是全量测试中的阶段 3 用例，改用 Windows 后端再次执行。
- `run.bat` 在 Windows 后端通过曝光检查。原生主题编辑器、重开、最小窗口尺寸和 120 次主题切换通过，无 Qt 警告。DPR 1.00、1.25、1.50、2.00 均通过拖动及坐标往返核对；150% 为实际桌面，其余由 Qt 进程缩放模拟。
- 复验十种输入、五份真实导出；三个 PNG 样片逐像素与裁剪结果相等，两个高清 JPEG 的尺寸符合预期，输入 SHA-256 全部不变。60 次快速选片和带照片的 120 次主题切换通过。
- 8000×6000 JPEG 预览 1271.31 ms、导出 2051.87 ms，导出期间成功裁剪另一张照片。拖动与遮罩调节 P95 为 4.27/3.57 ms；整次进程工作集峰值 496.70 MiB。

复跑产物独立保存在[验收截图与样片目录](screenshots/stage03-acceptance)，包括 [DPI 数据](screenshots/stage03-acceptance/dpi.jsonl)、[主题回归](screenshots/stage03-acceptance/theme-regression.json)和[性能原始数据](screenshots/stage03-acceptance/stage03-benchmark.json)。命令：`.\.venv\Scripts\python.exe -m scripts.check_stage03_ui --evidence-dir docs/screenshots/stage03-acceptance`。

桌面自动化工具未列出由测试进程启动的应用窗口，未能完成 Windows 原生文件选择器以及从资源管理器发起的端到端拖放。已通过 Qt 的文件/文件夹对话框入口（注入返回值）与拖放处理器（投递 Qt 事件）；Windows 10 同样未覆盖。

Windows 原生专项首轮有一个九宫格断言失败：150% 缩放下的固定点采样未捕捉到实际绘制的细虚线。修正后的测试比较预测线附近的窄带，要求关闭时全为底色、开启后出现网格像素；遮罩的颜色和边界断言保持原精度。应用绘制代码无需修改。阶段 3 在上述自动化范围内通过，阶段 4 未开始。



# 阶段 4：批量任务、缓存和项目恢复

2026-11-28，Windows 11 x64（10.0.26200），现有项目虚拟环境，未重装依赖。原有 216 项与新增 25 项合计 **241 项通过**（139.55 秒），[JUnit 全量记录](stage04-full-pytest.xml)。同一项目改用 Windows 原生 Qt 后端再次运行阶段 3 和阶段 4 GUI／流程测试，**49 项通过**（141.38 秒），[JUnit 原生记录](stage04-native-pytest.xml)。原有用例保留。run.bat 的 [Windows 启动自检](stage04-startup.txt) 和 pip check 均通过。

从项目目录复现（临时和生成文件只使用项目隔离测试目录）：

```powershell
$env:PYTHONUTF8 = '1'
$env:TEMP = (Resolve-Path '.tools/tmp').Path
$env:TMP = $env:TEMP
$env:QT_QPA_PLATFORM = 'offscreen'
.\.venv\Scripts\python.exe -m pytest -q --junitxml=docs/stage04-full-pytest.xml
$env:QT_QPA_PLATFORM = 'windows'
.
un.bat --smoke-test --config-dir .tools\stage4-smoke
.\.venv\Scripts\python.exe -m pytest tests/test_stage03_ui.py tests/test_stage04.py -q --junitxml=docs/stage04-native-pytest.xml
.\.venv\Scripts\python.exe -m scripts.accept_stage04 GUI A B C D E
```

新增检查包括渐进扫描、取消及目录联接、旋转与排序对照、模糊查找和筛选、缓存命中/淘汰/失效/过期丢弃、批量保护与撤销、并发安全、在途编辑版本、占用退避、异常结束前后、损坏项目、恢复期间明确授权、丢失源定位、权限和磁盘故障注入、实际输出像素和原图/已有文件摘要。大规模场景、截图、可重开的项目示例及尚未验证事项见 [阶段 4 交付验收](STAGE04_ACCEPTANCE.md)。

## 阶段 5：RAW 与 RGB16 TIFF

[阶段 5 实测报告](STAGE05_ACCEPTANCE.md)区分原回归、Windows 原生窗口操作、真实 CC0 相机样片的解码/导出以及模拟边界和故障测试。图像及机器可读报告见 [阶段 5 样片](stage05-samples)。

## 阶段 6：候选版综合回归

- `pytest -q` 在 Windows 11 开发机以 Qt offscreen 执行 319 项通过；Junit 见 [全量](stage06-samples/pytest-full.xml)。
- Windows 原生 Qt 复跑阶段 3、4、6 的 70 项通过；Junit 见 [Windows](stage06-samples/pytest-native.xml)。无测试项因失败而删除。
- 原生综合流程、两屏移动和进程缩放、真实 RAW 性能及样片、批量压力与长时间稳定性分开记录。参见 [候选版交付](STAGE06_ACCEPTANCE.md)。补充的 [Sony ILCE-7 EXIF 8 竖版 ARW 像素实测](stage06-samples/sony-portrait.json) 与 [3,606.86 秒长跑](stage06-samples/stability-summary.md) 为独立检查，不计入 319 项。长跑实际导出 774 张、581 轮、零异常和崩溃，源文件与早期输出散列一致。

## 阶段 7：冻结包

源码、Windows 原生 Qt、两种独立 EXE、运行环境隔离与干净系统的状态分开记录。见 [EXE 验收](EXE_TEST_REPORT.md)。

最终构建源码回归 319 项、额外打包测试 3 项、Windows 原生复跑 70 项（与原 319 重合），两种冻结包七份输出像素均一致。JPEG 与 PNG 样片和 RGB16 的数组证据见 [EXE 验收](EXE_TEST_REPORT.md)。

## 2026-11-30 JPEG 与 MPO 导入兼容修复

在用户授权的目录上执行只读排查。修复前有 51 张 JPEG 因 EXIF 方向为 0 被拒绝，另有 25 张以 .jpg 命名的 MPO 被拒绝。JPEG 和 MPO 的方向 0 按不旋转处理，MPO 只读取第一张主图。修复后 Windows 原生窗口导入 100 张，100 张均可用；逐张预览解码通过，原件 SHA-256 逐一一致。原片仅用于本地只读核验，导出与故障回归使用隔离夹具。

Windows x64 项目环境以 Qt offscreen 跑 tests/test_image_export.py 和 tests/test_stage04.py，81 项通过。新增回归覆盖 JPEG 方向 0、MPO 第一帧、MPO 方向 0/6/8、无损导出像素与原图散列。单文件构建 release/20261130-174007-6e16a454_Candidate 在 Windows 原生 Qt 用隔离夹具验证 JPEG 方向 0、MPO 主图及混合导出，共生成七份输出，进程返回 0。此构建单独存放，原封存文件未参与构建。

## 2026-11-30 照片列表、批量选择、替换和退出

Windows 原生 Qt 运行 tests/test_stage03_ui.py、tests/test_stage04.py 和 tests/test_stage06.py，75 项通过。最终修改后复跑五个专项，验证刷新新增、删除和变更的照片并保留未变更的确认状态，按确认筛选并通过行或勾选列选择，原地替换仅应用于勾选且已确认的文件，删除同步三个列表，以及点击「不保存并退出」后清理当前恢复副本并保留正式文件。单独用隔离目录生成的虚拟照片验证了回收站不可用时的可恢复移动。

新构建 release/20261130-180627-697d5019_Candidate 的单文件 EXE 在隔离配置目录通过 Windows 原生窗口启动及退出，核对 SHA-256 与候选内的清单一致。界面流程回归运行于源码，冻结包另做启动检查。替换和删除测试使用隔离创建的照片。

## 2026-11-30 批量管理的当前任务统计

任务表、进度和结果报告只取当前勾选照片的当前编辑版本，每张采用最后提交的一条任务。旧任务继续供后台恢复使用。回归测试以 97 张当前照片及 17 条历史失败复现，核对 97 / 97、切换单选、最新任务失败和仅重试当前任务。Windows 原生阶段 4 自动化 34 项通过。单文件候选 release/20261130-203443-8dc39148_Candidate 通过真实 Windows Qt 窗口、勾选后重试和七份测试输出的验收，EXE SHA-256 与清单一致。

## 2026-11-30 V1.0.0 定版首开

Windows 11 原生 EXE 在临时用户目录启动。目录中预置了有效的候选版恢复文件，定版标题显示 V1.0.0，照片、任务和定版恢复记录均为 0，旧恢复文件保持原字节。Windows 原生主题和打包回归 49 项通过。

## 2026-11-30 自定义存储路径

Windows 原生主题、设置和打包回归 67 项通过，随后批量流程及更新后的打包回归 39 项通过。将实际单文件 EXE 复制到含中文和空格的临时文件夹，验证首次启动使用 EXE 同级数据目录。写入新的配置路径后再启动，确认配置目录切换成功。测试使用独立临时用户目录。
