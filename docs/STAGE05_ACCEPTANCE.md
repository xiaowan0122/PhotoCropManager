# 阶段 5 验收与交付 · 2026-11-28

阶段 5 实现真实相机 RAW 读取、独立解码参数、同源裁剪预览与安全导出、真实 RGB16 TIFF，以及 RAW 任务快照和项目恢复。原环境无需重新安装：Windows x64、PySide6 6.10.2、Pillow 12.3.0、rawpy 0.27.1 / LibRaw 0.22.1、NumPy 2.5.5、tifffile 2026.11.26。

| 模块或能力 | 交付 |
| --- | --- |
| 成像 | `imaging/raw_decoder.py`、`raw_tags.py`、`high_depth.py`；扩展照片信息、读取入口、EXIF/ICC 和安全导出 |
| 原生界面 | `ui/raw_panel.py`、主窗口、批量筛选与独立 RAW 参数；原裁剪算法、主题系统与撤销逻辑继续使用 |
| 任务 | 复用阶段 4 的队列、预检、文件身份、持久化和恢复收据；提交时冻结参数与后端版本 |
| 项目 | v2 保存 RAW 信息、裁剪与配置；v1 向前迁移并保留原有效备份；源 RAW 可根据已有身份规则重新定位 |
| 安全 | 原文件只读、输出目录分离、临时文件验证、不覆盖；输出前再次核对已冻结源身份；不写 XMP 伴随文件 |
| 实测样本 | 14 张 CC0 1.0 真实源文件，12 种请求中的扩展名均至少有一张；参见 [兼容矩阵](RAW_COMPATIBILITY.md)和[来源及哈希](../tests/fixtures/raw/public-samples.json) |

相机白平衡、自动白平衡和日光回退已用真实 DNG 和回退注入检查；曝光 –1 EV 降低平均像素值，自动白平衡与自动亮度改变渲染。真实 Samsung NX200 方向修正与 LibRaw 的同设置自动旋转逐像素相同；所有 8 个方向另与 Pillow 参考几何进行模拟对照。精确预览以同一方向校正数组缩小；同参数导出 PNG、TIFF8 的裁剪区与 RGB8 参考像素全等。JPEG 使用 4:4:4 与默认 300 DPI，以有损误差检查验证。Qt 显示与导出使用相同的 sRGB 编码；没有启用广色域或显示器软打样。

RGB16 TIFF 通过压缩和无压缩两条路径、原像素与重采样路径。实际导出样片 1500×1000、`uint16`、`BitsPerSample=(16,16,16)`、RGB 三通道、方向 1、300 DPI、Deflate、嵌入 sRGB ICC，与独立重新解码并裁剪缩放的参考像素逐个相等；样本存在不能表示为 8 位 × 257 的值。RAW EXIF 在导出时只重建安全字段；GPS/XMP/MakerNote 不传递，移除隐私及清除策略经验证。测试中发现 LibRaw 可能会接受并补零截断的 DNG，已增加 CFA 文件数据范围校验；同时屏蔽该 Windows 构建的原生缩略图调用，避免 DNG 访问异常。

| Windows 性能采样 | 实测时间 / 结果 |
| --- | --- |
| 6024×4024 Sony ARW | 缩略图 0.035 s；完整 16 位解码 1.218 s（11.203 CPU 秒）；首个 2048 预览 1.542 s；内存缓存命中约 6 µs |
| 9568×6376 Sony ARW | 缩略图 0.024 s；完整 16 位解码 2.219 s（16.594 CPU 秒）；首个 2048 预览 2.845 s；缓存命中约 3 µs |
| 同一 ARW 导出 2400×1800 | JPEG 1.330 s / 5,201,065 B；PNG 1.853 s / 6,195,886 B；RGB16 TIFF 2.421 s / 24,891,639 B |
| 真实 RAW 后台批量队列 | 完整解码、输出长边约 800 像素；14 完成、0 失败，17.310 s（平均 1.236 s/张，115.469 CPU 秒） |
| RAW+JPEG 混合队列 | 3 RAW + 1 普通 JPEG；4 完成、0 失败，3.276 s（22.609 CPU 秒） |
| 内存和 CPU | Windows 峰值工作集 1021.49 MiB，预览缓存 22,461,744 B；整个基准 34.501 s / 223.859 CPU 秒（24 逻辑处理器） |

以上为此工作区的一次 Windows 采样。尤其要区分真实 6100 万像素完整解码与批次输出长边约 800 像素；后台批次不是 14 张全尺寸 TIFF 连续落盘。内存预约用于避免同时解码高像素文件，并非原生库的硬上限。逐项 ID、像素、时间与文件大小见 [性能 JSON](stage05-samples/raw-performance.json)。

Windows GUI 通过 `run.bat --smoke-test` 显示原生窗口，随后用原生 Qt 测试驱动导入、RAW 过滤与缩略图、三/四/五寸、遮罩、移动与缩放、白平衡和亮度、JPEG、RGB16、混合队列控制、项目保存/恢复及主题。关闭原窗口后由新 Windows 进程读取正式项目，核对恢复的裁剪、RAW 设置和编辑版本。快速连续切换六次后最终预览稳定时间为 3.619 s。依次切换八套主题并使用自定义三色渐变；RAW 队列活动时继续编辑普通照片。注入输出目录权限失败后手动重试；有意取消的等待任务不算导出失败率。真实 GUI 输入与预置已有输出的 SHA-256 未变，输入句柄可独占重新打开。导入对话框选择结果由脚本提供；原生文件选择器交互、Windows 资源管理器真实拖放和 Windows 10 实机仍未验证。

原阶段 0–4 共 **241 项通过**；阶段 5 专项 **57 项通过**（27 个真实文件参与用例、30 个纯合约/几何/调度或故障模拟用例）；Windows 原生 Qt 既有 **49 项通过**，这 49 项是对既有集合的独立复跑。见 [pytest 记录](stage05-samples/pytest-results.txt)。

复现：

```powershell
.\run.bat --smoke-test --config-dir .tools/stage05-smoke
.\.venv\Scripts\python.exe -m scripts.fetch_stage05_samples
$env:QT_QPA_PLATFORM='offscreen'
.\.venv\Scripts\python.exe -m pytest -q --ignore=tests/test_stage05_raw.py
.\.venv\Scripts\python.exe -m pytest -q tests/test_stage05_raw.py
$env:QT_QPA_PLATFORM='windows'
.\.venv\Scripts\python.exe -m pytest -q tests/test_stage03_ui.py tests/test_stage04.py
.\.venv\Scripts\python.exe -m scripts.accept_stage05 benchmark
.\.venv\Scripts\python.exe -m scripts.accept_stage05 gui
```

验收产物： [9 张 Windows 实际截图](screenshots/stage05)、[导出样片](stage05-samples)、[RGB16 位深与像素证明](stage05-samples/rgb16-validation.json)、[原生窗口摘要](stage05-samples/windows-gui.json)、[RAW 项目示例](stage05-samples/RAW项目示例.cropjob)、[处理记录](stage05-samples/导出报告.json)。处理记录包含本次隔离目录下任务历史，保留的 JPEG/PNG/TIFF 在样片目录。项目示例引用此工作区真实样片；复制到其他路径后可重新定位。

阶段边界：快速预览尚未验证到可替代精确裁剪，因此选择快速仍会显式回退；缺 Sony 原生竖版与真实镜像方向样片；未启用 Adobe RGB、ProPhoto RGB、16 位 PNG，没有对全部机型作兼容承诺。阶段 6 的性能调优、文件安全强化、高 DPI 与视觉验收、Windows 10 补测未开始；未进行最终 EXE 打包。

