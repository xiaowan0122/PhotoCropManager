# V1.0.0 候选 · 第三方与分发条件

本构建用于本地验收；不声明已满足对外分发条件。未购买 Qt 商业授权，也未购买签名证书。

| 实际组件 | 许可证及对应材料 |
| --- | --- |
| Python 3.12.16 与嵌入标准库 | 实际基础解释器的 `Python-LICENSE.txt`；包含 PSF 和其中列出的第三方条款；还要核查构建提供方的运行时和扩展清单 |
| PySide6 Essentials 6.10.2、shiboken6 6.10.2、Qt Core/Gui/Widgets/SVG及所用插件 | wheel 随附 LGPLv3/GPL/其他备选文本；本项目未声明商业许可。可从 Qt 官方公开代码树查找同版本 Qt 和 qt-for-python 对应代码，仍须核实每个实际 DLL 的匹配源码、Qt 各内嵌第三方声明、构建与安装替换方式 |
| Pillow 13.0.0 | HPND 系列声明和 wheel 实际内嵌的 JPEG、PNG、TIFF、Little CMS 等声明；见 Pillow wheel 许可 |
| rawpy 0.28.0 与实际 Windows LibRaw 0.22.3 | rawpy MIT；独立 LibRaw 的 LGPL/CDDL 备选文本。须采用可满足的明确许可路径并保留官方 Windows DLL 与准确对应源及获取方式 |
| NumPy 2.5.5、OpenBLAS 及实际所带代码 | NumPy BSD 及 wheel 中的完整附带第三方 notices；注意 OpenBLAS、F2C、pocketfft 等 |
| tifffile 2026.11.26 | BSD；RGB16 的 Deflate 使用 zlib 后端，无外加 imagecodecs |
| PyInstaller 6.22.3 | GPL 及其分发例外；只分发 bootloader 产物和必要运行时钩子，不分发构建程序 |
| Windows ICU、OpenSSL、FFI、运行时随附组件 | Qt 使用 Windows 系统 ICU，包内不分发 ICU。OpenSSL、FFI 等仍须核查实际 PE、准确来源、版本和许可文本 |
| Microsoft Visual C++、UCRT | 仅使用对应 wheel/Python 与 Qt 所需文件；尚需核查实际来源、可再分发文件表及授权链，不假定开发环境文件可以任意分发 |
| 应用图标及 ICC | 应用 SVG / PNG / ICO 为本项目原创；sRGB 由 Little CMS 创建，未分发额外的第三方 ICC 文件；项目未声明虚构公司或证书 |

目录版保留位于 `_internal` 的独立 DLL，目前无主动防改机制。外发前仍需核实 Qt / LibRaw 必要通知、准确对应源、兼容库替换后的实际启动、适用的安装信息以及不限制法定调试或修改的条款。单文件版会把 DLL 解包到临时目录，用户不能像目录版一样直接保留替换；未验证可行的替换或重新链接方案，因此该构建不作为正式可分享产物。

官方核验入口：Qt LGPL 条件（https://www.qt.io/licensing/open-source-lgpl-obligations）、Qt 源码（https://download.qt.io/archive/qt/6.10/6.10.2/）、Qt for Python 源码（https://code.qt.io/cgit/pyside/pyside-setup.git/）、LibRaw 对应源（https://www.libraw.org/download）、PyInstaller 分发例外（https://pyinstaller.org/en/stable/license.html）。列出入口不代表完成了对应源归档或独立合规复核。

