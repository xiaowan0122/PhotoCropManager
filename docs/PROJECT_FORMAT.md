# .cropjob 项目格式

Windows 文件为 UTF-8 JSON，当前 schema_version 为 2。project_store 中集中执行解析、版本入口和写入。超限、无法解析、未知版本、关联 ID 不匹配、越界路径或非法业务参数拒绝加载；V1 按无 RAW 参数迁移，未知版本拒绝加载。单文件读取上限 96 MiB、照片和任务各最多 100000 条。

| 区域 | 字段 |
| -- | -- |
| 项目 | project_id、name、created／modified（Unix 秒）、clean_shutdown、file、destination、sources、default_preset、default_options |
| 照片 | id、path、root、relative、文件身份、导入时图片尺寸及 EXIF 方向、归一化裁剪、规格、方向、输出参数、编辑／确认／导出版本、最近结果 |
| 任务 | 冻结 job（含整数裁剪框、选项、源与目标）、status、submitted／started／finished、attempts、category、error、output、details |
| 界面 | current、filters（搜索／格式／规格／状态／方向、排序、模式、范围、滚动位置） |

Ctrl+S 手动保存，Ctrl+Shift+S 另存为。Ctrl+O 或「项目→最近打开」打开。原图不会写入 JSON，撤销栈和 Qt 对象也不写入。应用以原路径和真实文件身份定位；如果移动项目或素材，请在项目菜单重新定位当前原图或整个源目录。不能确认同一个文件时要求手动认可，并取消原确认；尺寸或方向改变时重算初始框。

普通项目文件和自动保存文件可各自保留最近一份通过格式校验的 .cropjob.bak；原子写入使用同目录临时文件、flush、fsync 和替换。正式文件与恢复副本可以分别打开。同一个编辑版本可能有多次历史导出，真实成功/失败仍由任务记录决定。

[项目示例](stage04-samples/项目示例.cropjob) 使用相邻文件夹中的合成照片；原始绝对路径和工作站身份供本机重开验证。移动到其他机器时重新定位对应目录。


V2 增加 `photo.info.raw`（传感器、有图区、内嵌 JPEG、相机信息和解码器标识）、`edit.raw`（不可变设置与配置版本）和 `task.job.raw_backend`（当前提交使用的后端构建）。原 v1 文件首次改写前依旧保留有效的 .cropjob.bak。项目不保存 RAW 像素、预览或缩略图。后端版本变化，旧任务必须重新预览和确认后提交。
