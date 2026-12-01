"""Turn the completed Windows soak record into a checked acceptance summary."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import median
from time import monotonic, sleep

SAMPLES = Path(__file__).resolve().parents[1] / "docs" / "stage06-samples"


def bounds(rows, key):
    values = [row[key] for row in rows]
    return f"{min(values):,}–{max(values):,}"


def render(result, pid):
    build = result.get("build")
    rows = result.get("samples")
    final_fields = {
        "requested_seconds", "elapsed_s", "cycles", "outputs", "retries",
        "cancellations", "unhandled_exceptions", "crashes", "hashes_unchanged",
        "initial", "idle",
    }
    if not build or not rows or final_fields - result.keys():
        raise ValueError("记录缺少候选版本、连续运行样本或最终结果")
    evidence = (
        result["requested_seconds"] >= 3600
        and result["elapsed_s"] >= result["requested_seconds"]
        # Persisting/printing the last row can straddle the loop deadline.
        and rows[-1]["elapsed_s"] >= result["requested_seconds"] - 0.5
        and build["platform"] == "windows"
        and build["backend"] == "rawpy 0.28.0 / LibRaw 0.22.3"
        and build["pillow"] == "13.0.0"
        and (pid is None or build["pid"] == pid)
        and result["unhandled_exceptions"] == result["crashes"] == 0
        and result["hashes_unchanged"] is True
        and result["cycles"] == len(rows)
        and not any(row["exceptions"] for row in rows)
        and all(result[key] == rows[-1][key] for key in ("cycles", "outputs", "retries", "cancellations"))
        and all(result[key] > 0 for key in ("cycles", "outputs", "retries", "cancellations"))
    )
    if not evidence:
        raise ValueError("最终记录未满足 Windows 候选版 3600 秒、任务、版本、异常或文件散列条件")
    first, last, idle = result["initial"], rows[-1], result["idle"]
    # Compare warmed windows in a fixed worker state; history grows in this workload.
    early = [r for r in rows if 90 <= r["elapsed_s"] <= 600]
    late = [r for r in rows if r["elapsed_s"] >= rows[-1]["elapsed_s"] - 510]
    comparisons = []
    for threads in (0, 2):
        before = [r["private_mib"] for r in early if r["qt_active_threads"] == threads]
        after = [r["private_mib"] for r in late if r["qt_active_threads"] == threads]
        label = f"{threads} 个 Qt 活跃后台线程"
        if min(len(before), len(after)) < 3:
            comparisons.append(f"{label}：早段／末段仅有 {len(before)}／{len(after)} 个样本，未计算中位数趋势。")
        else:
            m1, m2 = median(before), median(after)
            comparisons.append(
                f"{label}：早段／末段共 {len(before)}／{len(after)} 个样本，"
                f"私有内存中位数为 {m1:.2f}／{m2:.2f} MiB，变化 {m2 - m1:+.2f} MiB。"
            )
    lines = [
        "# 阶段 6 · Windows 连续运行结果",
        "",
        f"在 Windows 原生 Qt、{build['backend']}、Pillow {build['pillow']} 下，"
        f"连续运行 **{result['elapsed_s']:.2f} 秒**，完成 **{result['cycles']} 轮**，"
        f"真实写出 **{result['outputs']} 张**，执行 **{result['retries']} 轮重试**，"
        f"成功取消 **{result['cancellations']} 项**。崩溃、未处理异常均为 **0**。"
        "原图和早期输出 SHA-256 检查通过，结束时源文件可独占读取。",
        "",
        "| 指标 | 开始 | 循环内范围 | 最后一轮 | 结束空闲 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    metrics = (
        ("工作集（MiB）", "working_mib"),
        ("私有内存（MiB）", "private_mib"),
        ("累计峰值工作集（MiB）", "peak_working_mib"),
        ("Windows 进程句柄", "handles"),
        ("Qt 对象", "qt_objects"),
        ("Qt 活跃后台线程", "qt_active_threads"),
        ("图片内存缓存（字节）", "cache_bytes"),
        ("缩略图磁盘缓存（字节）", "disk_cache_bytes"),
    )
    for label, key in metrics:
        lines.append(f"| {label} | {first[key]:,} | {bounds(rows, key)} | {last[key]:,} | {idle[key]:,} |")
    lines += [
        "",
        "同状态对照（预热后第 90–600 秒与末尾 510 秒）：",
        "",
        *("- " + item for item in comparisons),
        "",
        "本负载反复重开同一个不断累积历史记录的项目。私有内存变化不单独证明泄漏，也不能据此保证无限时长无增长。"
        "结合上表的空闲线程、句柄、Qt 对象与缓存判断。",
        "",
        "[原始最终记录](stability.json) · [逐轮进度](stability-progress.json)",
        "",
    ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int)
    parser.add_argument("--wait-seconds", type=int, default=0)
    args = parser.parse_args()
    evidence = SAMPLES / "stability.json"
    deadline = monotonic() + args.wait_seconds
    while True:
        try:
            result = json.loads(evidence.read_text(encoding="utf-8"))
            break
        except (FileNotFoundError, json.JSONDecodeError) as error:
            if monotonic() >= deadline:
                parser.exit(2, f"没有可读取的最终稳定性记录：{error}\n")
            sleep(5)
    final_path = SAMPLES / "stability-summary.md"
    try:
        rendered = render(result, args.pid)
    except ValueError as error:
        parser.exit(2, f"{error}\n")
    temporary = final_path.with_suffix(".md.tmp")
    temporary.write_text(rendered, encoding="utf-8")
    temporary.replace(final_path)
    print(rendered)


if __name__ == "__main__":
    main()

