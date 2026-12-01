# 阶段 7 打包准备（阶段 6 不构建 EXE）

版本源为 `photocropmanager/__init__.py`：`__version__` 提供数值版本 1.0.0，`RELEASE_LABEL` 提供标题栏和关于页的候选版名称。阶段 7 应从同一来源生成 Windows 版本资源。原创资源：`photocropmanager/assets/app.svg`、`app.ico`（16、20、24、32、40、48、64、96、128、256 像素）。

| 加入包 | 发布前核验 |
| --- | --- |
| Python 3.12 x64 运行时、应用模块、原始 SVG/ICO 和八套主题 JSON | 仅读加载资源；运行目录不充当设置目录 |
| PySide6 Qt Core/Gui/Widgets/Svg 和实际使用的 Windows 平台及图像插件 | 真实启动；Qt 许可证、对应源码获取方式与重新链接义务单独核对 |
| Pillow 13.0.0、NumPy、tifffile | 确认 ICC、JPEG、PNG、TIFF 与本机 DLL；剔除测试依赖 |
| rawpy 0.28.0，官方 LibRaw 0.22.3 DLL | 以包内实际加载版本为准。rawpy wheel 自带 0.22.2，不可原样收集 |
| 对应第三方许可证、运行说明、兼容性表 | 安装目录内可访问；Qt、Python、原生编解码和 VC 运行时的许可单独补齐 |

不要收集 `.venv` 整目录、`.tools`、用户配置、日志、缓存、回归截图、原始 RAW 样片、测试文件、开发脚本及 pytest。依赖锁中的 PyInstaller 只用于构建。建议先验证目录版，再决定是否提供单文件版；用没有开发 Python 的独立 Win 10/11 x64 环境验证启动和完整离线流程。阶段 6 未构建或签名任何 EXE。

## Windows RAW 安全依赖

固定安装 `requirements-lock.txt`；关闭正在运行的应用后，从项目目录运行：

```powershell
.\.venv\Scripts\python.exe -m scripts.prepare_stage06_libraw
.\.venv\Scripts\python.exe -m scripts.check_env
```

第一次准备可从官方源下载；已有核验 ZIP 时可加 `--archive <文件>` 完全离线安装。脚本只修改本项目 `.venv` 中身份吻合的 rawpy DLL 及 RECORD，校验归档 SHA‑256、DLL SHA‑256 和子进程加载版本。固定依赖重新安装后须重跑准备脚本。应用运行不下载 DLL，旧后端只禁用 RAW，普通图像仍能处理。开发用归档留在 `.tools/stage06-wheels`，不应直接作为产品资源。

- rawpy Windows wheel SHA‑256：`52174204641ef54bb5ad139d0a7032e72f71e256ed85b1de4c8853116fe23eb4`
- Pillow Windows wheel SHA‑256：`ff3fe9eb621fbb9db4c4be33ab946f6bac5f98ab50ca8d3260503653656c961b`
- [官方 LibRaw 下载说明](https://www.libraw.org/download)；0.22.3 官方 Win64 ZIP SHA‑256：`4e2213a0b10e32199a30b9114a61376cdb40f94df861262b4a6dca659701276b`，其中 DLL SHA‑256：`2c4df36d9011267fd3ffd5c23e80d69d5f42c3d503f03ac02448f5c8a7fe0fa2`
- [Pillow 13.0.0 更新说明](https://pillow.readthedocs.io/en/stable/releasenotes/13.0.0.html)

官方 DLL 与 wheel 的编译时头文件版本不同；应用进程已验证实际加载 0.22.3，真实样片和像素级回归已跑，阶段 7 仍须对实际打包出来的 DLL 验证同一散列、加载版本、架构和功能。


[已核验的第三方许可文本](third-party/)包括 Pillow、NumPy 顶层、rawpy、实际官方 LibRaw 的 LGPL/CDDL、tifffile 与仅作构建参考的 PyInstaller。阶段 7 仍须依据实际收集清单补齐 Qt、NumPy 内带组件、Python 和 VC 原生依赖对应的分发材料。
