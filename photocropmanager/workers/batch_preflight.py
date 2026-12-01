from collections import Counter
from shutil import disk_usage

from ..imaging.export_engine import EXTENSIONS, ExportFormat, expected_output_size
from ..imaging.safety_manager import SafetyManager
from ..projects.file_identity import SourceChanged


def preflight(records, destination, allow_unconfirmed=False):
    counts, sizes, formats, modes, names = map(lambda _: Counter(), range(5))
    counts.update({status: 0 for status in ("待检查", "未确认", "同名冲突", "分辨率不足",
                  "不可处理", "源文件丢失", "源文件变化", "路径不可用", "其他检查失败")})
    eligible, warnings, low, required = [], [], set(), 0
    for key, revision, path, root, stamp, size, pixels, edit, confirmed, read_error in records:
        counts["待检查"] += 1
        counts["未确认"] += not confirmed
        try:
            if stamp:
                stamp.check(path)
            elif not path.is_file():
                raise FileNotFoundError
            if read_error or edit is None:
                counts["不可处理"] += 1
                continue
            if not confirmed and not allow_unconfirmed:
                continue
            directory = SafetyManager.prepare(path, destination, source_dir=root).directory
            size_out = expected_output_size(size, pixels, edit.preset, edit.orientation, edit.options)
            fmt = ExportFormat(edit.options.format)
            name = SafetyManager.filename(path, EXTENSIONS[fmt], label=edit.preset.id)
            names[name.casefold()] += 1
            if (directory / name).exists() or names[name.casefold()] > 1:
                counts["同名冲突"] += 1
            if size_out[0] > pixels.crop_width or size_out[1] > pixels.crop_height:
                counts["分辨率不足"] += 1
                low.add(key)
            eligible.append((key, revision))
            sizes[edit.preset.name] += 1
            high = bool(edit.raw and edit.raw.depth == 16 and fmt is ExportFormat.TIFF)
            formats["TIFF RGB16" if high else fmt.value] += 1
            modes[edit.options.mode] += 1
            required += size_out[0] * size_out[1] * (6 if high else 2 if fmt == ExportFormat.JPEG else 4)
        except FileNotFoundError:
            counts["源文件丢失" if not path.is_file() else "路径不可用"] += 1
        except SourceChanged:
            counts["源文件变化"] += 1
        except (OSError, ValueError) as exc:
            counts["其他检查失败"] += 1
            if len(warnings) < 5:
                warnings.append(f"{path.name}：{exc}")
    try:
        free = disk_usage(destination).free
    except OSError:
        free = None
    return dict(counts=counts, sizes=sizes, formats=formats, modes=modes, eligible=eligible,
                low=low, required=required, free=free, warnings=warnings, destination=destination,
                allow_unconfirmed=allow_unconfirmed)

