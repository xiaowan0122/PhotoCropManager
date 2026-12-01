# 提交源码与发布版本

目标仓库为 xiaowan0122/PhotoCropManager。源码目录以 README.md 为入口，photocropmanager 存放程序，tests 存放测试，scripts 存放构建脚本，docs 存放使用与构建文档。GitHub Actions 的配置位于 .github/workflows。

1. 将源码目录内的文件作为仓库根目录内容提交到 main，保留隐藏的 .github 和 .gitignore。可在本地检查并提交，再推送到目标仓库。
2. 在 Actions 查看 Windows 构建验证。它使用锁定依赖，在 Windows 上运行测试并构建单文件 EXE。工作流仅具有读取仓库内容的权限。
3. 为验收通过的提交建立 v1.0.0 标签，并在 Releases 建立同名版本。GitHub 会按标签提供源码 ZIP 和 tarball。版本说明可采用根目录 CHANGELOG.md 的 v1.0.0 条目。
4. 软件的 Windows 文件可作为独立附件准备。公开上传前按 DEPENDENCY_LICENSES.md 核实 Qt、LibRaw 和运行时组件的分发要求。可分发时，将 Windows ZIP 和对应 SHA-256 清单挂到 Release 页面。

Nextcloud Desktop 的源码仓库同时提供版本标签和 Windows 构建工作流。其 README 将安装包下载指向单独的官方分发入口。此工程采用相同的源码提交与安装包分发结构。
