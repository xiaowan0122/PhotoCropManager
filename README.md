# PhotoCropManager 照片裁剪助手

PhotoCropManager 是面向 Windows 的中文离线照片裁剪工具。适合把单张照片或整批照片裁成指定的冲印规格，也可以按自定义比例或像素尺寸处理。

当前版本为 **V1.0.0（GitHub 初版）**。这个版本的任务表、进度和结果报告按当前勾选照片统计，每张只采用当前编辑版本最后提交的任务。

[版本历史](版本历史.txt)记录修改日期、修改说明及前后版本。

## 功能

| 功能 | 可以做什么 |
| --- | --- |
| 裁剪 | 三寸到七寸及自定义比例，自动居中，拖动裁剪框，切换原图、裁剪与结果预览 |
| 批量处理 | 递归导入目录，搜索、筛选、勾选照片，批量设置尺寸和方向，确认后后台导出 |
| 格式与画质 | 导入 JPEG、PNG、受支持的 TIFF、JPEG 封装的 MPO 主图及受支持的相机 RAW，导出 JPEG、PNG 和 TIFF，支持 RAW 转 RGB16 TIFF |
| 文件管理 | 刷新照片列表，右键移到回收站，或另行确认后备份并替换已确认照片 |
| 项目与界面 | 保存和恢复 `.cropjob` 项目，设置性能、快捷键、主题和窗口布局 |

## 系统和配置

| 使用方式 | 条件 |
| --- | --- |
| Windows 单文件 EXE | Windows x64，已在 Windows 11 实测。Windows 10 和干净无 Python 主机待独立实测。程序随包包含 Python 和 Qt 组件，运行时离线 |
| 从源码运行或构建 | Windows x64，Python 3.12 x64，已验收版本为 3.12.16。打包用 PyInstaller 6.22.3，界面用 PySide6 6.10.2 |
| 图像与 RAW | Pillow 13.0.0、NumPy 2.5.5、rawpy 0.28.0 和 tifffile 2026.11.26。Windows RAW 后端使用经核验的 LibRaw 0.22.3 |
| 权限与空间 | 需要读照片、写输出目录及本机配置和临时目录的权限。原地替换还需要写源目录，备份和高位深输出需要额外磁盘空间 |

Windows EXE 默认在同级自动创建 `PhotoCropManager_Data`。在「设置 → 存储路径」可分别调整配置、主题、日志、缓存、恢复、项目、报告、处理中间文件和照片输出。EXE 同级无法写入时，数据目录使用 `%LOCALAPPDATA%\PhotoCropManager-V1`。正式保存的旧项目可用 Ctrl+O 手动打开。安装依赖和补充测试样片可能需要联网。完整固定版本见 [requirements-lock.txt](requirements-lock.txt)，RAW 可打开的相机见 [兼容性记录](docs/RAW_COMPATIBILITY.md)。

## 快速开始

1. 使用配套的 Windows ZIP 时，先完整解压，再运行其中的 EXE。从源码运行时，完成下面的环境配置后双击 `run.bat`。
2. 点击「导入照片」或「导入文件夹」。选择尺寸，拖动裁剪框，可以在「结果」中检查裁剪效果。
3. 点击「输出文件夹」，选择一个与源目录分开且互不包含的目录，再点「确认并保存」。
4. 多张照片可进入「批量管理／导出」，勾选所需照片，将范围设为「当前所选」，确认后批量导出。
5. 需要原地覆盖时，使用顶部「替换已确认的照片」。程序会先将原件备份到同目录的 `.photocrop-originals-*`。

从导入到批量冲印、备份恢复和排错的完整操作见 [详细使用手册](docs/USER_GUIDE.md)。

## 从源码运行和构建

在源码根目录打开 PowerShell。装好 64 位 Python 3.12，并确保 `py -3.12` 可用。

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements-lock.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m scripts.prepare_stage06_libraw
.\.venv\Scripts\python.exe -m scripts.check_env
.\run.bat
~~~

运行 `.\build.bat` 可构建两种 Windows 包。仅构建单文件版可用 `.\build.ps1 -Mode onefile`。两套 PyInstaller 配置和测试源码随源代码分发。缺少真实 RAW 夹具时，对应测试会跳过，按 [夹具说明](tests/fixtures/raw/README.md) 可补齐。详见 [构建指南](docs/BUILD_GUIDE.md) 和 [测试报告](docs/TEST_REPORT.md)。

## 上传至目标仓库

目标仓库是 [xiaowan0122/PhotoCropManager](https://github.com/xiaowan0122/PhotoCropManager.git)。将源码 ZIP 解压后，提交其内部项目目录中的文件，确保 `README.md` 位于仓库根目录。若目标仓库已有提交，先克隆到单独目录，再把源码文件复制进去并检查差异。构建产物和本机环境已被忽略。

Windows 二进制文件未签名。对外分发前需完成 Qt、LibRaw 等组件的分发核查。项目尚未设置自有源码的开源许可证。如计划以开源方式提供，请先选择并明确源码许可证。见 [第三方依赖和分发状态](docs/DEPENDENCY_LICENSES.md)。

[GitHub 提交与发布流程](docs/GITHUB_RELEASE.md) · [发布说明](CHANGELOG.md)
