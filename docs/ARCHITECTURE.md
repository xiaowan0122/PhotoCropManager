# 软件架构

入口为 `run.bat` → `python -m photocropmanager` → `app.main` → `ThemeManager` + `MainWindow`。Qt Signal 传递主题和后台结果；业务状态由界面线程集中修改。

| 模块 | 职责 |
| --- | --- |
| `ui/main_window.py` | 六区窗口、导入与选中协调、参数与状态、快捷键、导出交互 |
| `ui/crop_canvas.py` | QGraphicsView 坐标映射、预览与独立辅助图层、视口与手势 |
| `themes` | 八套主题、校验、配色、样式、编辑和持久化；不参与图像处理 |
| `imaging` | 栅格读取、尺寸预设、坐标模型、裁剪、色彩、安全导出及 RAW 识别；不依赖 Qt |
| `projects/edit_session.py` | 会话内每张照片的不可变编辑值、版本、确认/导出状态和独立历史 |
| `workers/photo_jobs.py` | 后台目录扫描、解码和导出；版本消息与有限预览缓存 |
| `assets` | 随程序发布的只读主题和图标资源 |

扫描归并 Windows 规范路径，不循子目录链接和 junction，跳过所选输出子树。元数据与全图解码均在线程池中。扫描、解码、导出各一条工作通道；解码只保留一个在跑的任务以及一个最新的预览请求，缩略图让位于选择的照片。请求标识变化后，旧结果可进入缓存但不能覆盖当前画布。默认预览最长边 2048，可改为 3072 或 4096；完整预览 LRU 上限 5 项及 64 MiB，胶片带保留最多 96 个近期缩略图。后台返回脱离解码缓冲区的 QImage；界面线程才构造 QPixmap。

编辑统一使用方向修正后的原图像素；每张照片保存归一化裁剪框、预设、方向和输出设置。移动拖动中只更新显示框，松开再记入历史。确认标记绑定该版；导出提交时固定源路径、安全根目录、目的目录和编辑参数。用户可继续切换与编辑，旧任务成功只报告旧版已保存。每次单张导出重读源图、核对路径、编码到任务专用临时文件、读回验证，并不覆盖地提交。源码不处理预览像素做输出。详见[画布](CROP_CANVAS.md)、[裁剪引擎](CROP_ENGINE.md)与[导出引擎](EXPORT_ENGINE.md)。

自定义尺寸沿用校验和原子存储，保存至 `%LOCALAPPDATA%\PhotoCropManager\size-presets.json`。会话只留在内存中；关闭时提醒未导出的编辑。本阶段没有完整批量队列、自动恢复或 RAW 解码。



## 阶段 4：同一编辑状态，多种界面

原有 projects/edit_session.PhotoEntry 保存每张照片的编辑数据、当前版本与确认版本。照片的 UUID 与真实路径去重键分开。裁剪页和 ui/batch_manager 的虚拟列表共享这些条目；稳定 ID 连接排序筛选、缩略图、任务和持久化项目。批量流程控制放在 ui/stage4，窗口主题切换沿用 theme_manager / theme_generator。

| 区域 | 实现 |
| -- | -- |
| 扫描与元数据 | workers/photo_jobs 逐批探测并发送记录，不提前解码所有原图 |
| 虚拟表与操作 | ui/batch_manager、ui/stage4、projects/edit_session |
| 缓存与解码 | workers/image_cache、workers/decode_budget、原有 PreviewCache |
| 安全导出 | workers/batch_preflight、workers/export_queue 共享原有 imaging/export_engine 与 safety_manager |
| 任务日志与恢复 | projects/task_model、file_identity、project_store、recovery |

GUI 持有业务状态；线程交换稳定 ID 和参数快照。缩略图、全图预览及导出各有并发限制，同时共享像素内存预算。项目/收据打开、保存和输出检查走后台工作通道。写入以不可变任务和受核验的任务收据为准，不从 Qt 截图或预览导出。详见 [队列](EXPORT_QUEUE.md)、[项目格式](PROJECT_FORMAT.md)、[恢复策略](RECOVERY_STRATEGY.md)和[缓存策略](CACHE_STRATEGY.md)。

## 阶段 5：同一 RAW 几何与任务快照

`imaging/raw_decoder.py` 用 LibRaw 读与渲染；`raw_tags.py` 限定 TIFF 元数据和缩略图读取并检查可验证的 CFA 负载边界；`high_depth.py` 负责 RGB16 重采样、TIFF 写入及逐条带验证。原有 `Edit` 增加不可变 RAW 参数，`ExportJob` 记录提交时的构建版本，`PhotoInfo` 区分传感器、有效区域与最终裁剪坐标。右侧 `ui/raw_panel.py` 共用于单张和批量。共享队列与缓存仍由阶段 4 的 worker 模块管理。

## 阶段 6 候选版收尾

`preferences` 验证应用偏好；`ui/release_ui` 在现有窗口内管理模式、设置、布局、关于与诊断入口。仍用阶段 4 设置文件的原子写入，逐张照片、已提交任务与恢复格式不变。`diagnostics` 保持本地容量上限及路径检查。RAW 8 位输出只将裁剪出来的数组区域传入 Pillow；有步长的方向视图分带转换，RGB16 小裁剪可提前释放整个传感器数组。呈现精确全画幅坐标、最终分辨率和 uint16 编码不变。
