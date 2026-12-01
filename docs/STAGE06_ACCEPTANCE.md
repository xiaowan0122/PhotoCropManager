# PhotoCropManager V1.0.0 候选版验收

日期：2026-11-28。Windows 11 10.0.26200 x64，现有的项目内 Python 3.12.16。**阶段 7 未开始；未打包 EXE。**

| 项目 | 交付与证据 |
| --- | --- |
| 模式与设置 | `preferences.py` 和 `ui/release_ui.py`；保留原编辑和队列，默认简洁、有专业模式及高级参数提示。六页设置、侧栏/胶片带、预览专注、屏外位置修正、主题和快捷键。现有窗口代码负责交互，配置延续 `stage4-settings.json`。 |
| 正式资源 | 同一版本源；[原创 SVG](../photocropmanager/assets/app.svg) 和 [Windows ICO](../photocropmanager/assets/app.ico)；[第三方资源](third-party/)与[打包准备](PACKAGING_PLAN.md)。 |
| RAW 与文件安全 | 方向和像素结果回归；应用侧减少中间整图复制。Pillow 13.0.0 与实际 LibRaw 0.22.3，旧 RAW 后端无法解码。安全提交、原图和已有输出 SHA‑256、并发不覆盖、故障和项目恢复见[安全检查](SECURITY_CHECKLIST.md)。 |
| 原生 Windows | 综合流程输出 **4 张**：裁剪真实 PNG/JPEG/TIFF 和 ARW，以 PNG 逐像素比对实际裁剪；暂停、继续、权限故障后重试；独立 Windows 进程重启打开项目后，裁剪坐标完全一致、历史任务没有重新执行。 [原生结果](stage06-samples/native.json) · [输出样片](stage06-samples/native-exports/) · [12 张截图](screenshots/stage06/) |
| DPI | 两个物理显示器上将已打开窗口在 DPR 1.5 与 1.0 间移动并实测裁剪；680×460 窗口、最大化及恢复通过。模拟 100%、125%、150%、175%、200% 各过窗口、布局、裁剪、设置验证。物理桌面不足以实现完整 1080p、2K、4K 请求，实际可用尺寸已记录。 [物理屏](stage06-samples/dpi-actual.json) · [模拟缩放记录](stage06-samples/dpi-console.log) |
| 自动化 | [全量 319 通过](stage06-samples/pytest-full.xml) · [Windows 原生 70 通过](stage06-samples/pytest-native.xml)。 |
| 性能 | [性能报告](PERFORMANCE_REPORT.md)。1,000 张普通 JPEG、5,000 张小 JPEG、20 张高清 JPEG，全量实际写出；14 张真实 RAW 的性能组与 4 张含 JPEG 混合验证也全部完成；另补验 [Sony 原生竖版 ARW 的预览、PNG8、TIFF16 像素](stage06-samples/sony-portrait.json)。RAW 合规后端的冷预览较慢，进程峰值未下降。 |
| 稳定性 | 通过：[3,606.86 秒](stage06-samples/stability-summary.md)，581 轮、774 张实际导出、194 轮重试、388 项取消，零崩溃、零未处理异常，源文件与早期输出 SHA‑256 不变。峰值工作集 522.39 MiB，结束空闲后台线程归零。私有内存增长及样本限制见 [稳定性报告](STABILITY_REPORT.md)。 |
| 人工设备 | Windows 10 实机、Windows 资源管理器直接拖放、原生文件选择器操作、指定物理分辨率尚未覆盖。真实镜像 RAW 因缺少确认来源样片留待验证。 |

阶段 6 已完成候选版自动化、Windows 11 原生流程和 60 分钟稳定性验收。具备候选工程进入阶段 7 打包验证的条件，须待用户授权后才开始。RAW 冷预览／解码回退和表中的人工实机、样片限制仍列入 [发布检查](RELEASE_CHECKLIST.md)，不能视为正式发布通过。运行资源收集、开源许可证及重新链接材料、实际安装产物与干净系统验证仍属阶段 7；本阶段未开始构建。

