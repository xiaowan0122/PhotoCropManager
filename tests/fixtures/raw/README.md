# 阶段 5 真实 RAW 测试样片

本目录仅使用 raw.pixls.us 公共数据集中逐个标明 CC0 1.0 的样片。型号、原始下载地址与 SHA-256 全部见 [public-samples.json](public-samples.json)。输入文件直接由公开数据集下载，校验哈希后使用；没有改名为 RAW 的 JPEG 用作正样例，也没有扫描个人目录。

基线包括 Sony ARW、iPhone / Pixel DNG、Canon CR2 / CR3、Nikon NEF、Fujifilm RAF、Panasonic RW2、Olympus ORF、Pentax PEF、Samsung SRW。包含实际带相机方向的 RAW、不同曝光及尺寸、高分辨率源文件。单元测试中的无效字节、伪装扩展名、测试过程中从真实文件创建的截断副本，以及故障注入全部是负样例或模拟验证，不记作相机兼容性。

复现下载：`python -m scripts.fetch_stage05_samples`。真实文件不存在时，依赖它的 pytest 用例会明确跳过。不要用私人照片填充测试目录；如需补测机型，可把明确授权的样片另放，并用 `python -m scripts.accept_stage05 gui --fixtures ...` 或 `benchmark` 指定路径（性能模式还需要同目录样片清单）。

