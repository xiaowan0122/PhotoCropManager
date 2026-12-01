# RAW 兼容性（阶段 5）

验证构建：Windows x64，rawpy 0.27.1 / LibRaw 0.22.1。使用 raw.pixls.us 的 14 张 CC0 1.0 相机源文件，通过完整解码及真实后台 JPEG 导出。每张输入的型号、许可证、来源和 SHA-256 见 [样片清单](../tests/fixtures/raw/public-samples.json)。结果只适用于验证过的相机和编码组合，不能从扩展名推断同系列所有模式都可处理。

| 格式 | 实测机型 | 说明 |
| --- | --- | --- |
| ARW | Sony ILCE-6000、ILCE-7RM4 | 横版、约 2424 万及 6101 万 LibRaw 渲染像素；缺 Sony 原生竖版 |
| DNG | Apple iPhone SE、Google Pixel 4 XL | 移动设备真 RAW；iPhone 另经 JPEG/PNG/TIFF8/TIFF16 对照 |
| CR2 | Canon EOS 7D | sRAW2 模式 |
| CR3 | Canon PowerShot SX70 HS | 该相机文件的完整解码及导出通过 |
| NEF | Nikon D40X | 该相机文件通过 |
| NRW | Nikon Coolpix P330 | 该相机文件通过 |
| RAF | Fujifilm X-E2S | 该相机文件通过 |
| RW2 | Panasonic DMC-GF6 | 该相机文件通过 |
| ORF | Olympus E-P3 | 该相机文件通过 |
| PEF | Pentax K-7 | 该相机文件通过 |
| SRW | Samsung NX200 | 真实方向 6；原生 LibRaw 自动转向与本程序像素逐个相等 |
| RAW | GITUP GIT2 | 此厂商的 .raw 可读；.raw 没有统一布局 |

理论候选但未实测的额外扩展名：RWL、3FR。尚未验证其他相机、每款机型的所有压缩档、高分辨率合成及多帧特殊 RAW、真实相机镜像方向、没有相机白平衡的真实文件。若导入被当前后端拒绝，将显示不支持或无法识别；已经识别但发现文件截断或解包失败则显示损坏或解码失败。有范围可靠的 TIFF 容器会先检查 CFA / 线性 RAW 像素范围，不能把被悄悄补零的截断文件当成成功。仅能解出嵌入 JPEG 不构成可解 RAW。

负例使用 JPEG/PNG 伪扩展名、无格式文本、真实 iPhone DNG 的截断副本和模拟后端缺失；没有把这些计入机型兼容性。真实镜像方向由 8 项合成几何检查覆盖数学变换，尚缺真实相机样片。后续优先补 Sony 带 EXIF 6/8 的原生竖版 ARW，以及经明确授权的相机罕见编码或破损样片；不需要私人照片才能完成已有机型验收。

## 阶段 6 候选后端

实际加载 rawpy 0.28.0 / LibRaw 0.22.3。手机已使用既有 iPhone SE 和 Google Pixel 4 XL 真实 DNG 重新跑阶段 5 的完整 RAW 验收程序。Sony 高分辨率仍为 9568×6376；Sony a6000 及高分辨率 ARW、多品牌压缩和非压缩 RAW 的实际报告见 [阶段 6 RAW 实测](stage06-samples/raw-performance.json)。Samsung NX200 原生竖版方向继续覆盖。阶段 6 另用 Matti Koski 授权 RawDigger 链接的 [Sony ILCE-7 原始 ARW](https://www.rawdigger.com/howtouse/SonyTest) 补验原生竖版 EXIF 8：6024×4024 正确旋转为 4024×6024，2048 边长精确预览、480×360 PNG8 与 TIFF16 裁剪均和 LibRaw 自带方向渲染逐像素一致，原始 SHA‑256 未变。仅交付 [验证数据](stage06-samples/sony-portrait.json)，不重新分发原图或衍生图；可用 `python -m scripts.check_stage06_sony_portrait <原始 ARW 路径>` 复现。真实镜像方向 RAW 尚缺，合成方向不算作实机。
