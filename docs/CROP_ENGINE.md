# 阶段 2：读取、尺寸和裁剪坐标

`photocropmanager.imaging` 是独立的 Python 引擎，未导入 Qt、窗口或主题。读取、预览和导出是同步接口，阶段 3/4 负责从工作线程调用。

| 模块 | 接口 |
| --- | --- |
| `image_loader` | `read_metadata(path, validate_pixels=False)`、`open_oriented(path)`、`generate_preview(path, max_edge=2048)` |
| `photo_model` | `PhotoInfo` 保存真实格式、文件大小、编码/修正后尺寸、方向、ICC 存在情况、模式、每样本位深与帧数；`PreviewMap` 映射像素 |
| `size_presets` | 五套预设、`SizePreset`、`save_presets` / `load_presets` |
| `crop_model` | `PixelCrop` / `NormalizedCrop`，支持统一转换、面积、原始像素保留率和 JSON 字段转换 |
| `crop_engine` | `compute_center_crop`、`plan_center_crop`、`validate_crop`、`clamp_crop`、`move_crop`、`resize_crop`、`change_orientation`、`reset_center_crop` |
| `raw_decoder` | 文件后缀候选识别；`can_decode` 返回 False，其他解码入口明确报未实现 |

格式由 Pillow 读取文件内容识别。普通 JPEG/PNG 使用 ImageOps 的 EXIF 变换；当前锁定的 Pillow TIFF 解码器已在加载时完成变换，因此不会再旋转一遍。TIFF 标签提供编码时宽高和位深；PNG 用 IHDR 读取每样本位深，即使 Pillow 暴露的像素模式是 RGB，也能拦截 16 位 PNG。JPEG 使用解码器报告的采样精度。开启 `validate_pixels` 可检查像素体是否真能解码；默认的元数据快速读取不保证发现 JPEG 像素体截断。Pillow 的像素数保护保持启用。文件句柄随上下文退出释放，`open_oriented` 返回的源像素也在此时释放；需要在上下文外使用时应自行复制所需的派生图。

所有裁剪坐标以 **EXIF 修正后**的原图为准，像素边框是左/上闭、右/下开。原图 (W,H) 和已化简比例 (a:b) 产生 `k = min(W // a, H // b)`，宽高为 `k*a, k*b`，原点分别为两轴剩余像素除以二向下取整。奇数余量多的一像素留给右边或底边。6000×4000 的五寸框为 `(145, 1, 5855, 3998)`，实际 5710×3997。(k=0) 返回明确错误。AUTO 使用修正后的图像方向，正方形默认为横向；强制方向重新居中并取相应比例。

复杂自定义比例默认仍是严格整数。显式 `approximate=True` 时，只有比例组件超过 128 且严格框低于连续理想面积的 98% 才尝试近似。候选两分量不大于 128，误差不超过原比例 0.5%，优先最大保留面积，再选更小比例误差；只采用比严格方案面积更大的候选。`CropPlan` 记录请求和实际比例，导出有相应告知。没有可用近似且严格框也放不下时仍报错。

像素坐标归一化为 `x, y, width, height`。还原时分别把四条边乘原图尺寸，半像素向正方向取整，并容忍几 ULP 的浮点误差；禁止积累多次归一化与反归一化作为拖动状态。平移只改变原点并夹紧到合法区间；缩放以对角固定，把指针投影到目标比例射线，四舍五入到比例整数步长，并限制最小尺寸和图内最大尺寸。重置回到最大居中框。

三寸、四寸、五寸、六寸、七寸默认为 3×2、4×3、5×3.5、6×4、7×5 英寸；横向 300 DPI 分别是 900×600、1200×900、1500×1050、1800×1200、2100×1500。自定义可用毫米、厘米、英寸、像素和宽高比；预设支持稳定 ID 和版本化 JSON。单位换算以 `Fraction` 和精确 25.4 mm/in 计算，实体输出以较小轴的共同整数倍四舍五入来保持比例，需要对齐时由导出结果告知。纯比例无法单独推算物理输出像素。

阶段 3 接入：GUI 先把鼠标点从视图映射到 Qt 场景，再通过 `PreviewMap.scene_to_source(..., origin=...)` 转过来；预览像素取整后两轴映射比例可能略异。预览默认缩到最长边 2048、不放大、保留方向和近似到像素的宽高比例。画布缩放和主题只影响显示。保存项目标注时记录归一化框和裁剪目标比例；最终导出只传原图路径与坐标。
