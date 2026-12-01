# 阶段 2：高清输出、颜色和文件保护

`export_photo(source, output_dir, *, preset=None, target_ratio=None, orientation="auto", crop=None, options=ExportOptions(), source_dir=None, filename=None)` 返回 `ExportResult`。输出目录需预先存在。crop 接受 `PixelCrop` 或 `NormalizedCrop`，省略时使用目标居中框，未指定目标则保留全图。引擎重新打开源文件，先统一方向，再用原始高清像素切裁；接口没有预览图输入。

| 模式 | 行为 |
| --- | --- |
| ORIGINAL | 默认，仅裁剪，不重采样 |
| PRINT | 用实体预设与 DPI 得到比例一致的整数像素；默认 300 DPI，可随预设或参数修改 |
| CUSTOM | 指定宽和高，必须与实际裁剪框严格同率；不兼容时拒绝写出 |

缩减使用 LANCZOS。像素不足时返回警告和失败；只有显式设定 `allow_upscale=True` 才能放大，仍会报告放大。近似自定义比例也是独立的显式选项，不会拉伸到不匹配的宽高。

JPEG 默认质量 100、4:4:4，可调质量；这仍是有损编码。透明输入合成到指定 RGB 背景（默认白色）。背景值在输出 ICC 颜色空间解释。PNG 和 TIFF 支持无损 8 位 RGB/RGBA 和灰度。PNG 索引色展开到 RGB(A)，低位深灰度可展开为 8 位显示；多页 TIFF、动图、CMYK、每样本超过 8 位和未知模式当前明确拒绝像素导出。可识别的高位深仍在读取结果中报告真实位深，完整 16 位 RGB TIFF 编处理留到阶段 5。

默认校验并保留与像素模式兼容的 ICC。未嵌入 ICC 的 RGB 视为 sRGB，输出记录该假设；灰度可保留样本。选 `ColorPolicy.SRGB` 时通过 ImageCms 转换颜色通道，透明度单独保留。损坏或不匹配的 ICC 明确失败，不贴新标签冒充转换。

元数据策略：

- `PRESERVE` 尽量保留白名单拍摄信息、描述、合法 GPS 和部分相机标识。未知 EXIF、缩略图、MakerNote、XMP 和源 PNG 文本不携带。
- `REMOVE_PRIVATE` 默认移除 GPS、序列号、用户标识和部分自由文本字段，保留白名单拍摄信息。
- `STRIP` 只保留图像结构、色彩和 DPI 所需信息，不携带可选 EXIF。

输出不携带旋转标记，图像尺寸和保留的 EXIF 尺寸更新为实际像素。普通 TIFF 使用无损 Deflate；当前 Pillow 的压缩写入器不能可靠写嵌套 EXIF/GPS，需保留时走无损未压缩路径并在结果中告知。

源文件始终只用读取句柄。源目录默认使用照片父目录，或由调用方提供完整源根目录；输出目录不能相同或互相包含。先解析真实路径和目录身份，拒绝经符号链接或目录联接的输出路径。输出文件名必须是单一 Windows 合法名称。写出时使用目标目录内独占临时文件，写完刷盘，验证编码、尺寸、方向和可解码性（PNG 另验证数据块），最后通过 Windows 不覆盖的重命名提交；已存在或其他任务先一步提交则改用 `_001` 等编号。此路径不使用 `os.replace`。失败仅尝试清理当前任务、身份一致的临时文件。

结果包含原始和修正后的尺寸、裁剪框、裁剪/输出尺寸、请求/实际比例、保留率、耗时、警告和错误信息。失败时不会返回一个假定存在的输出路径。阶段 3 将其用于交互反馈；阶段 4 调度器应限制大图并发，不将多张原始高清图常驻内存。

## 阶段 5：相机 RAW 输入

RAW 导出使用任务快照从原始文件解码，在完整方向修正的 RGB 上应用现有几何。默认 RAW 的 JPEG、PNG 和 TIFF 为 8 位 sRGB；TIFF 可选择真实 RGB16。RGB16 使用 tifffile 且每个发布前验证所有条带像素与关键标签，保留阶段 4 的防覆盖与恢复凭据。见 [RAW 解码](RAW_DECODER.md)、[色彩](COLOR_MANAGEMENT.md)和 [RGB16 TIFF](HIGH_BIT_DEPTH_EXPORT.md)。
