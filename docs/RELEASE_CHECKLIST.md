# V1.0.0 候选发布检查

| 类别 | 检查 | 证据 / 条件 |
| --- | --- | --- |
| 自动化 | 全量回归、文件安全与故障点、项目迁移、像素一致性、日志和设置 | `stage06-samples/pytest-full.xml` |
| 原生自动化 | Windows Qt、独立进程、实际项目重开、批量导出、失败重试、主题、布局 | `stage06-samples/pytest-native.xml`、`native.json` 和原生截图 |
| 原生实测 | 两屏 DPR 1.5 ↔ 1.0；其余进程级 DPI 测试 | `dpi-actual.json`、`dpi-effective-*.json` |
| 原生压力 | JPEG / RAW、1,000 / 5,000 张和混合批量 | [性能报告](PERFORMANCE_REPORT.md) |
| 原生稳定性 | 候选依赖下至少 3600 秒，文件安全与资源释放检查 | [已完成 3,606.86 秒](stage06-samples/stability-summary.md)，581 轮，零崩溃、零未处理异常，散列不变 |
| 人工实机 | Windows 10、资源管理器真实拖放、原生文件选择器、更多物理分辨率 | 待验证 |
| 真实 RAW 样片 | Sony 原生竖版与镜像 RAW | [Sony EXIF 8 已通过](stage06-samples/sony-portrait.json)；真实镜像待样片。见 [RAW 兼容性](RAW_COMPATIBILITY.md) |
| 发布产物 | 打包清单、第三方许可证交付、实际安装产物、干净机器离线回归 | [本地候选与未通过的正式发布门槛](EXE_TEST_REPORT.md) |

阶段 6 候选验收已完成；人工实机与真实镜像样片仍未验证。正式发布前应结合用户场景评估候选版 RAW 冷解码变慢的影响，并对实际交付包补验清单所列项目。阶段 7 候选结果见下文。


## 阶段 7 门槛

- 本地候选的冻结包执行、验收证据与 SHA‑256 见 [EXE 验收](EXE_TEST_REPORT.md)。
- 当前未达到正式可分享版本的验收条件：独立无 Python 主机、Windows 10（仍未验证）、Qt 与 LibRaw 等组件对应源码／可替换义务及运行库许可链均需完成核查。单文件尤其需要明确可替换或重新链接的发行方案。
- 未签名状态应告知用户；不修改系统防护，不以未知扫描结果冒充通过。

Windows 11 两种本地候选已实际启动并运行，RAW、RGB16 TIFF、样片像素、原图及既有输出散列、重开恢复均通过。两者签名均为 NotSigned；本机 Defender 检查无权执行。交付结论：本地 V1.0.0 候选，正式发布未通过。
