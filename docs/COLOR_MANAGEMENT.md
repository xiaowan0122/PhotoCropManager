# 色彩管理

普通 JPEG/PNG/TIFF 继续使用 Pillow ImageCms（LittleCMS）验证 ICC、保留有效 ICC 或实际转换到 sRGB；无 RGB ICC 时按已有约定解释为 sRGB。普通图片的位深限制没有被绕过。

RAW 解码由 LibRaw 转到 sRGB 原色，并显式用 sRGB 传递参数 `gamma=(2.4, 12.92)`，避免把默认 BT.709 传递函数或线性数组标为 sRGB。预览向 Qt 提供 sRGB 图像，导出 JPEG、PNG、TIFF 嵌入 LittleCMS sRGB ICC。8 位及 16 位的嵌入配置一致，TIFF 回读时校验配置字节。当前按 sRGB 界面输出，未做显示器 ICC 标定或软打样。Adobe RGB 和 ProPhoto RGB 未启用。

RAW EXIF 由公开相机/曝光字段重建：品牌、型号、可用时的拍摄时间、ISO、光圈、快门、焦距。作者及版权只在「保留」并能可靠读取时写入。RAW 的「保留」也不会复制 GPS、厂商注释、XMP、缩略图或容器指针；「移除隐私」额外排除作者和版权；「清除」只留必需的尺寸、编码、颜色等结构信息。8 位写标准 EXIF；16 位 TIFF 的安全拍摄标签写在主 IFD，部分相册软件可能不显示。缺失信息留空。

