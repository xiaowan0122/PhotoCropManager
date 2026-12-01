# 长时间稳定性

`scripts/accept_stage06.py stability` 默认使用 Windows 原生 Qt，一次运行默认 3600 秒。循环包含重新导入、有意清冷预览缓存并重解真实 Sony ARW、换图、拖动缩放、换主题、重复打开和关闭主题/设置、暂停/继续、取消、注入失败并重试、保存正式项目并重开。输出写隔离目录；完成时复核原图及早期输出散列并测试源文件句柄已释放。任务工人数量为 Qt 工作池活动线程，不是系统进程的线程总数。

候选版连续运行 **3,606.86 秒**，共 **581 轮、774 张实际输出、194 轮重试、388 项取消**；崩溃和未处理异常均为 **0**。原图与早期输出 SHA‑256 不变，源文件在结束时可独占读取。完整指标见[最终摘要](stage06-samples/stability-summary.md)、[原始最终记录](stage06-samples/stability.json)和[逐轮样本](stage06-samples/stability-progress.json)。仅本次 Windows 原生 Qt、Pillow 13.0.0、rawpy 0.28.0／LibRaw 0.22.3 运行计入验收；之前的试跑及旧依赖中断记录不计入。长跑开始后修正了设置页深色背景，此视觉修正另有原生测试和实拍验证。

累计峰值工作集 **522.39 MiB**，结束空闲工作集 **159.23 MiB**，私有内存 **900.70 MiB**。Qt 对象在循环中保持 **743**，测得的进程句柄共 501–522 个，退出前空闲 **502** 个，活跃后台线程回到 **0**。同为 2 个活跃线程时，预热段和末段私有内存中位数相差 +37.63 MiB；末段零活跃线程样本只有 1 次，无法做匹配的空闲中位数比较。本负载反复重开一个不断累积任务历史的项目。句柄、对象和缓存没有持续增加的迹象；私有内存增长已记录，本轮不能单独证明泄漏或宣称无限时长无增长。软件只访问测试夹具。


复现（保留不足 60 分钟的尝试或中断记录，不覆盖其它正运行的测试）：

```powershell
$env:QT_QPA_PLATFORM = 'windows'
.\.venv\Scripts\python.exe -m scripts.accept_stage06 stability
.\.venv\Scripts\python.exe -m scripts.summarize_stage06_stability
```
