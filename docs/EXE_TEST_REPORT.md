# V1.0.0 EXE 验收与阶段 7 交付

2026-11-28：**两个 Windows x64 本地候选版通过本机冻结包回归；正式发布未通过。** 最终构建编号 `20261128-224100-6a462e09`，产物均在 [release 候选目录](../release/20261128-224100-6a462e09_Candidate/)。

| 产物 | 字节数 | SHA-256 |
| --- | ---: | --- |
| `PhotoCropManager_V1.0.0_OneFile_Candidate.exe` | 54,627,220 | `bee418d3cd869e134cba2caa99b1e73f8583df972d0170ba96aee0cd6fa897dd` |
| `PhotoCropManager_V1.0.0_Portable_Candidate.zip` | 56,586,465 | `d34bd95067c1a965f0382d7581779b5e1bf24cb9e0e899df7e792ed922c37866` |
| `PhotoCropManager_V1.0.0_Portable_Candidate/` | 138,789,071 | [逐文件校验](../release/20261128-224100-6a462e09_Candidate/SHA256SUMS.txt) |
| 便携目录内 `PhotoCropManager.exe` | 5,926,499 | `1f6b52290033c2771e8be1376bb44afc60e7ada01869ebfcde3deb0bb0ee4e08` |

优先使用便携版：完整解压 ZIP，双击其中的 `PhotoCropManager.exe`，将 `_internal` 保留在同级目录。单文件版直接运行。重建入口：[`build.bat`](../build.bat)，命令和配置见 [构建指南](BUILD_GUIDE.md)。两个 EXE 的 [Authenticode 状态](stage07-samples/windows-signature-final.log) 均为 `NotSigned`。本机会话无法读取 Defender 状态或启动自定义扫描，结果未验证。没有关闭防护或上传文件。

| 检查 | 实测范围和结果 |
| --- | --- |
| Windows 11 原生启动 | 普通用户、中文和空格路径、独立工作目录及应用数据目录，PATH 仅含 Windows 系统目录，不传开发用 Python、Qt 或 PyInstaller 环境变量。两种 EXE 加载 Windows 原生 Qt 界面和八套主题并正常退出；Windows [快捷方式](stage07-samples/shortcuts.log) 启动通过。便携 ZIP [实际解压](stage07-samples/zip-extracted.log)，284 个成员逐一核对，并运行解压所得 EXE。 |
| Qt、RAW 与进程 | 两种实际构建的 Qt 资源校验通过，均载入 LibRaw 0.22.3 并处理真实 Sony ARW 与 iPhone DNG；两包所带原生 RAW DLL 与已核对的 DLL 摘要相同。冻结入口使用标准主模块保护和 `freeze_support()`；RAW 与导出继续使用 Qt 线程。未观察到 RAW 重复启动 GUI，单文件解包在正常退出后清理。 |
| EXE 真实功能回归 | 通过实际程序窗口和导出队列覆盖单张、多张及目录导入，JPG/JPEG/PNG/TIFF，真实 ARW/DNG，简洁／专业模式、多规格裁剪、不同预览、混合导出、队列暂停／继续、模拟写入拒绝后重试、项目保存／重开、八主题与自定义渐变。另起 EXE 进程确认主题、设置和项目恢复，已完成任务未重复导出。[单文件](stage07-samples/onefile.json) · [便携版](stage07-samples/portable.json) |
| 源码与 EXE 像素 | 同一夹具的七份实际输出对比裁剪框、尺寸、格式、位深、解码像素 SHA-256 和 JPEG 采样，源码及两个 EXE 完全相同。普通 PNG 另与方向修正后的源像素裁剪逐像素比较；RGB TIFF 确认每通道 16 位、sRGB，两包与源码像素一致。ICC 不同的字节只落在创建时间内，规范化该字段后三者散列相同；整个编码文件的散列无须相同。[像素证据](stage07-samples/pixel-comparison.json) |
| 原图与已有输出保护 | 两种 EXE 的完整流程和重开验证均比对原图、既有输出及首次提交输出的 SHA-256。权限故障后安全重试，已成功提交文件未被覆盖。取消和崩溃节点是源码专项覆盖，未冒充实际冻结 EXE 故障注入。 |
| 自动化 | [319 项全量](stage07-samples/pytest-final.xml)，另有 [3 项打包专项](stage07-samples/pytest-packaging.xml)；[70 项 Windows 原生 Qt](stage07-samples/pytest-native.xml) 是原全量的重复验证，不计入新增总数。三个运行均无失败、错误或跳过。 |

性能为同一主机、同一固定照片集的本次实测。启动数据含等待真实窗口可见及 0.5 秒观察后退出，不代表纯启动延迟。

| 项目（秒） | 源码 | 便携版 | 单文件版 |
| --- | ---: | ---: | ---: |
| 三次窗口启动至正常退出 | — | 1.92 / 1.92 / 1.61 | 3.44 / 3.33 / 3.33 |
| 普通 JPEG 预览 | 0.084 | 0.490 | 0.361 |
| 48 MP JPEG 预览 | 0.698 | 0.847 | 0.708 |
| 61 MP Sony ARW 冷预览 | 8.613 | 8.575 | 8.437 |
| 混合队列，含模拟失败和重试 | 14.810 | 15.307 | 14.529 |
| ARW 高清 PNG | 17.867 | 18.236 | 17.907 |

单文件的临时解包峰值为 132,211,507 字节，三次均清理；便携版不产生这份解包开销。RAW 的三次精确预览为 8.23–8.97 秒，LibRaw `postprocess` 占主要时间（7.34–7.96 秒）。本次打包未引入额外的 RAW 冷解码回退，但阶段 6 较旧运行库的冷解码更快；本次沿用已核验的安全依赖。固定两张照片的 12 轮源码 RAW 循环中，早晚私有内存中位数由 854.16 增至 854.43 MiB，工作集中位数由 161.36 降至 161.28 MiB，Qt 对象均为 742、应用缓存均为 19,327,320 字节，每轮确认可独占重新打开 RAW。这个工作负载未复现持续增长，不能覆盖所有用法，也不抵消阶段 6 带任务历史长跑的内存观测。[分段及资源原始记录](stage07-samples/raw-and-memory-profile.json)

[20 张实际 Windows 窗口截图](screenshots/stage07/) · [单文件导出样片](stage07-samples/onefile-outputs/) · [便携导出样片](stage07-samples/portable-outputs/)。为控制磁盘使用，样片目录仅保留两组小体积 PNG/JPEG；高清及 RGB16 TIFF 实际生成并验证，保留像素、文件摘要和截图。

仍待验证：实际完全没有 Python 的干净 Windows、Windows 10 实机、真实镜像方向 RAW、资源管理器物理拖放和双击、原生文件选择器实操、约定物理分辨率／DPI，及冻结包真进程强制中止、真实磁盘和权限故障、冻结包取消流程。当前 Windows 11 已安装 Python，独立环境变量／工作目录和冻结应用不是干净机器证明。阶段 6 的长跑和 DPI 结果是源码原生运行证据，冻结包未复跑完整一小时测试。

正式外发前还须完成 [第三方分发义务核查](DEPENDENCY_LICENSES.md)，包括 Qt 对应源码与库替换方式、LibRaw 对应材料及运行库许可链，单文件尤其要明确可替换或重新链接的发行方案。候选版供本地验收；没有上传或对外发布。

冻结包未单独计时拖动、遮罩、主题切换、RGB16 TIFF 或 JPEG 编码；表内自动回归也未独立驱动鼠标拖动／四角、遮罩／九宫格、自定义尺寸与每项队列安全故障。源码既有自动化覆盖对应的裁剪和安全机制。离线工作流没有使用网络；未在断网／原项目物理不可访问的主机复测。
