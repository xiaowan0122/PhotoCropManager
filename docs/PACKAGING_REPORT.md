# Windows V1.0.0 打包报告

基线：Windows 11 10.0.26200 x64，Python 3.12.16，PyInstaller 6.22.3，PySide6 6.10.2，Pillow 13.0.0、NumPy 2.5.5、tifffile 2026.11.26、rawpy 0.28.0／LibRaw 0.22.3。未重装环境，`pip check` 正常。构建实际执行 `build.ps1 -Mode all -SkipTests`；319 项全量及 70 项原生回归单独运行并存档。

源码入口保留 `python -m photocropmanager`，冻结入口为 `scripts/frozen_main.py`。Windows spawn 入口有标准主模块保护与 `freeze_support()`。RAW 与普通导出均继续使用 Qt 工作线程，源码核查未发现 RAW IPC、子进程序列化或需要开发机 Python 的 RAW 调用。单文件的父引导进程和 GUI 子进程是 PyInstaller 正常模型。无需常驻旁路进程。

资源通过包内 `resources.py` 查找，与启动工作目录无关。主题八份 JSON、原始 SVG、ICO、PNG 及控件 SVG 跟随程序，sRGB 在 Pillow/Little CMS 运行时生成。应用配置和恢复仍默认写 `%LOCALAPPDATA%\\PhotoCropManager`，不是程序目录或单文件的临时解包目录。版本统一来自 `photocropmanager/__init__.py`，Windows GUI PE 文件资源写入版本、产品、描述与原图标，未声明开发公司或签名。程序启用 Windows GUI 子系统，不是控制台程序。

PyInstaller hooks 推导基础 Qt、Pyside、NumPy 与 Pillow 原生依赖；实际保留 qwindows、qjpeg、qico、qsvg、SVG 图标引擎、Windows 样式插件、Core/Gui/Widgets/Svg。移除了未使用的 Qt PDF、QML、Quick 和触摸／虚拟键盘插件链；PE 直接依赖和 Windows 实际加载需独立测试。没有整包打入 venv、Qt 开发工具、测试照片、pytest、开发缓存或用户配置。未使用 UPX。已处理 wheel 中携带本机路径的 direct_url.json，并从新构建清单排除。

产物 SHA‑256、PE 元数据、启动解包内存与体积见 [EXE 验收报告](EXE_TEST_REPORT.md) 和候选目录的 `SHA256SUMS.txt`。签名未购买。本地 Defender 状态查询拒绝访问；没有更改系统防护或把构建上传到任何第三方。

最终构建：`20261128-224100-6a462e09`。初始构建的 QtCore 在原生 Windows 加载失败，诊断控制台返回 WinError 127：宿主 PATH 中 Poppler 的 app-local ICU 覆盖了 Windows API 所需的导出。仅移去试验目录的外来 ICU 后即能启动；最终收集时隔离构建 PATH、限制 DLL 来源，并排除这类打包内的 ICU 副本。最终两种精确产物均通过真实 Qt 和 RAW 运行；旧失败构建未保留在交付目录。[诊断日志](stage07-samples/bootloader-diagnostic.log) · [最终构建日志](stage07-samples/build-20261128-224100-6a462e09/stage.log)。

Windows PE 的 FileVersion 和 ProductVersion 为 1.0.0.0，产品显示 PhotoCropManager V1.0.0。两种均以 Windows GUI 子系统构建，实际验证窗口暴露、系统级快捷方式启动及退出。[单文件证据](stage07-samples/onefile.json) · [便携证据](stage07-samples/portable.json)。源代码未移除路径保护、快照校验或输出原子提交步骤。
