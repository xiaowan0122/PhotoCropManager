# Windows 构建指南

在项目根目录使用现有项目专用 `.venv`，Windows x64、Python 3.12.16、PyInstaller 6.22.3。先用 `scripts.check_env` 和 `pip check` 检查，不需要重新安装正常依赖。RAW 以实际加载的 0.22.3 DLL 为准；若核验失败，按 [当前后端准备](PACKAGING_PLAN.md) 操作。

```powershell
.\build.bat
.\build.ps1 -Mode portable
.\build.ps1 -Mode onefile
```

默认重跑全量和 Windows 原生 pytest，再构建两个 spec。逐步日志与 JUnit 写入 `docs/stage07-samples/build-*`。构建中间文件用系统临时目录中的独立 PCM7 目录，磁盘预算另算；产物、校验文件与指南写入唯一 `release/<构建号>`。构建目录已存在时失败，原版本保留。只有在已有同版本独立回归证据时才使用 `-SkipTests`。

`-LocalWork` 可显式把中间文件放进项目 `.tools/stage07-build`。确认没有正在运行的构建再使用 `clean_build.bat` 清理该固定私有子目录；脚本检查真实路径及联接，遇 reparse point 停止。它不删除正式输出、源代码、测试文档或任何用户项目，不遍历系统临时目录。

留意构建结束只是生成本地构建；启动、像素、持久化、安全和分发义务是独立检查。两个规范文件分别为 `PhotoCropManager_OneFile.spec`、`PhotoCropManager_Portable.spec`。

