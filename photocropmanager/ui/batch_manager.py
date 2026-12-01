"""Virtual photo table and queue controls. The edit session remains the source of truth."""

from collections import Counter
from fractions import Fraction
from time import time

from PySide6.QtCore import (QAbstractTableModel, QItemSelection, QItemSelectionModel, QModelIndex,
                            QSize, QSortFilterProxyModel, Qt, QTimer, Signal)
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QHBoxLayout, QLineEdit, QPlainTextEdit,
                               QProgressBar, QSpinBox, QSplitter, QTableView, QVBoxLayout, QWidget)

from ..imaging.crop_engine import Orientation
from ..imaging.export_engine import ExportFormat, ExportMode
from ..projects.task_model import TaskStatus as S, TERMINAL
from .components import button, label, panel

ROLE = Qt.ItemDataRole
HEADERS = ("预览", "文件名", "格式", "大小", "分辨率", "比例", "规格", "方向", "编辑状态",
           "导出状态", "输出位置", "失败原因", "拍摄时间（缺失时以修改时间排序）", "选中")
CHECK_COLUMN = len(HEADERS) - 1


def box(values):
    widget = QComboBox()
    for name, value in values:
        widget.addItem(name, value)
    return widget


def row(*widgets):
    layout = QHBoxLayout()
    for widget in widgets:
        layout.addWidget(widget)
    layout.addStretch()
    return layout


def action(name, callback):
    widget = button(name)
    widget.clicked.connect(callback)
    return widget


class PhotoTable(QAbstractTableModel):
    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.window.entries)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section, orientation, role=ROLE.DisplayRole):
        if role == ROLE.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return HEADERS[section]

    def data(self, index, role=ROLE.DisplayRole):
        if not index.isValid():
            return None
        e = self.window.entries[index.row()]
        col = index.column()
        if role == ROLE.UserRole:
            return e.key
        if role == ROLE.DecorationRole and col == 0:
            return self.window.thumbnail_pixmaps.get(e.key)
        if role == ROLE.ToolTipRole:
            return "\n".join(filter(None, (str(e.path), str(e.output or ""), e.source_state, e.read_error, e.export_error)))
        if role not in (ROLE.DisplayRole, ROLE.UserRole + 1):
            return None
        w, h = e.size if e.info else (0, 0)
        size, modified = (e.stamp.size, e.stamp.modified_ns) if e.stamp else (0, 0)
        job = self.window.queue.latest.get((e.key, e.revision))
        if col == CHECK_COLUMN:
            return None
        if role == ROLE.UserRole + 1:
            if col == 0:
                return index.row()
            if col == 3:
                return size
            if col == 4:
                return w * h
        if col == 12:
            captured = e.info.captured_at if e.info else ""
            if modified and not captured:
                from datetime import datetime
                try:
                    alternative = datetime.fromtimestamp(modified / 1e9).strftime("%Y-%m-%d %H:%M:%S")
                except (OSError, ValueError, OverflowError):
                    alternative = ""
                return alternative if role == ROLE.UserRole + 1 else ("未知 · 修改 " + alternative)
            return captured if role == ROLE.UserRole + 1 else captured or "未知"
        return ("", e.path.name, e.info.format if e.info else e.path.suffix[1:].upper(),
                f"{size / 1024:,.1f} KiB", f"{w}×{h}" if w else "—",
                str(Fraction(w, h)) if h else "—", e.edit.preset.name if e.edit else
                (self.window.default_preset.name if e.info else "—"),
                direction(e), e.edit_status, str(job.status) if job else "未提交",
                (str(e.output) if e.exported == e.revision else f"历史版本 {e.exported} · {e.output}")
                if e.output else "", (job.error if job else "") or e.read_error or e.export_error, "未知")[col]

    def refresh(self, pos):
        if 0 <= pos < self.rowCount():
            self.dataChanged.emit(self.index(pos, 0), self.index(pos, len(HEADERS) - 1))


def direction(e):
    if e.edit:
        w, h = e.pixels.crop_width, e.pixels.crop_height
    else:
        w, h = e.size if e.info else (0, 0)
    return "—" if not w else ("横向" if w > h else "竖向" if w < h else "正方形")


class Filter(QSortFilterProxyModel):
    def __init__(self, pane):
        super().__init__(pane)
        self.pane = pane
        self.setSortRole(ROLE.UserRole + 1)
        self.setSortCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)

    def data(self, index, role=ROLE.DisplayRole):
        if index.isValid() and index.column() == CHECK_COLUMN and role == ROLE.CheckStateRole:
            return (Qt.CheckState.Checked if self.pane.table.selectionModel().isRowSelected(index.row(), QModelIndex())
                    else Qt.CheckState.Unchecked)
        return super().data(index, role)

    def filterAcceptsRow(self, pos, parent):
        p = self.pane
        e = p.window.entries[pos]
        get = lambda widget: widget.currentData()
        state = p.window.queue.latest.get((e.key, e.revision))
        selected_type = get(p.types)
        raw_match = ((e.info and e.info.raw is not None) or e.path.suffix.lower() in p.window.raw_suffixes)
        scope = get(p.scope)
        matches_scope = (scope != "untouched" or not e.protected) and (
            scope != "confirmed" or (not e.source_state and e.confirmed == e.revision)) and (
            scope != "unconfirmed" or e.confirmed != e.revision) and (
            scope != "failed" or (state is not None and state.status == S.FAILED))
        return (matches_scope and p.search.text().casefold().strip() in e.path.name.casefold()
                and (not selected_type or (raw_match if selected_type == "raw" else selected_type == e.path.suffix.lower()))
                and (not get(p.directions) or get(p.directions) == direction(e))
                and (not get(p.specs) or (e.edit.preset if e.edit else p.window.default_preset).id == get(p.specs))
                and (not get(p.states) or get(p.states) == (str(state.status) if state else "未提交")))


class QueueTable(QAbstractTableModel):
    columns = ("源照片", "规格", "编辑版本", "状态", "输出路径", "失败原因")
    def __init__(self, pane):
        super().__init__(pane)
        self.pane = pane
        self.tasks = ()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.tasks)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=ROLE.DisplayRole):
        if role == ROLE.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.columns[section]

    def data(self, idx, role=ROLE.DisplayRole):
        if idx.isValid() and 0 <= idx.row() < len(self.tasks):
            task = self.tasks[idx.row()]
            if role == ROLE.UserRole:
                return task.job.task_id
            if role == ROLE.ToolTipRole:
                return task.error or str(task.output or task.job.destination)
            if role == ROLE.DisplayRole:
                return (task.job.path.name, task.job.edit.preset.name, task.job.revision, str(task.status),
                        str(task.output or ""), task.error)[idx.column()]

    def update_rows(self, tasks):
        if tuple(t.job.task_id for t in self.tasks) != tuple(t.job.task_id for t in tasks):
            self.beginResetModel()
            self.tasks = tasks
            self.endResetModel()
        else:
            self.tasks = tasks
            if tasks:
                self.dataChanged.emit(self.index(0, 0), self.index(len(tasks) - 1, len(self.columns) - 1))


class PhotoSelectionTable(QTableView):
    def mousePressEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        if index.isValid() and index.column() == CHECK_COLUMN and event.button() == Qt.MouseButton.LeftButton:
            self.selectionModel().setCurrentIndex(index, QItemSelectionModel.SelectionFlag.NoUpdate)
            self.toggle_row(index)
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        index = self.currentIndex()
        if index.isValid() and index.column() == CHECK_COLUMN and event.key() == Qt.Key.Key_Space:
            self.toggle_row(index)
            event.accept()
            return
        super().keyPressEvent(event)

    def toggle_row(self, index):
        flags = QItemSelectionModel.SelectionFlag
        self.selectionModel().select(index, flags.Toggle | flags.Rows)


class BatchManager(QWidget):
    changed = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        filters = panel()
        f = QVBoxLayout(filters)
        self.stats = label("0 张照片")
        self.search = QLineEdit(placeholderText="搜索文件名")
        self.types = box([("全部格式", ""), ("全部 RAW", "raw")] + [(x.upper(), "." + x) for x in ("jpg", "jpeg", "png", "tif", "tiff", "dng", "cr2", "nef", "arw")])
        for raw in sorted(window.raw_suffixes - {".dng", ".cr2", ".nef", ".arw"}):
            self.types.addItem(raw[1:].upper(), raw)
        self.states = box([("全部任务状态", ""), ("未提交", "未提交")] + [(str(x), str(x)) for x in S])
        self.directions = box([("全部方向", "")] + [(x, x) for x in ("横向", "竖向", "正方形")])
        self.specs = box([])
        self.refresh_specs()
        self.sort = box([(x, v) for x, v in (("导入顺序", 0), ("文件名", 1), ("文件大小", 3),
                                              ("分辨率", 4), ("拍摄时间／修改时间", 12), ("任务状态", 9))])
        self.reverse = QCheckBox("降序")
        f.addWidget(self.stats)
        f.addLayout(row(self.search, self.types, self.specs, self.directions, self.states, self.sort, self.reverse))
        self.mode = box([(x, v) for x, v in (("人工审核", "review"), ("全部自动居中", "auto"),
                                              ("逐张快速导出", "fast"), ("自定义混合处理", "mixed"))])
        self.scope = box([(x, v) for x, v in (("当前所选", "selected"), ("筛选结果", "filtered"),
                 ("全部照片", "all"), ("尚未编辑", "untouched"), ("待确认", "unconfirmed"),
                 ("已确认", "confirmed"), ("导出失败", "failed"))])
        self.scope.setToolTip("选择批量操作范围。按确认或失败状态选择时，表格同步筛选。")
        f.addLayout(row(self.mode, self.scope, action("全选", lambda: self.table.selectAll()),
                        action("取消全选", lambda: self.table.clearSelection()), action("反选", self.invert),
                        action("批量设置", window.batch_settings), action("RAW 参数", window.batch_raw_settings), action("居中本范围", window.batch_center), action("确认", lambda: window.batch_confirm(True)),
                        action("取消确认", lambda: window.batch_confirm(False)), action("撤销批量编辑", window.batch_undo),
                        action("批量导出", lambda: window.batch_export())))
        layout.addWidget(filters)
        self.model, self.proxy = PhotoTable(window), Filter(self)
        self.proxy.setSourceModel(self.model)
        self.table = self._table(self.proxy, PhotoSelectionTable())
        header = self.table.horizontalHeader()
        header.moveSection(header.visualIndex(CHECK_COLUMN), 0)
        self.table.setColumnWidth(CHECK_COLUMN, 54)
        self.table.selectionModel().selectionChanged.connect(self.selection_changed)
        self.proxy.rowsInserted.connect(lambda *_: self.refresh_stats())
        self.proxy.rowsRemoved.connect(lambda *_: self.refresh_stats())
        self.table.setIconSize(QSize(52, 40))
        self.table.verticalHeader().setDefaultSectionSize(43)
        self.table.setColumnWidth(0, 62)
        self.table.setColumnWidth(1, 175)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.doubleClicked.connect(lambda idx: window.open_batch_photo(idx.data(ROLE.UserRole)))
        self.table.verticalScrollBar().valueChanged.connect(window.refresh_thumbnails)
        self.table.verticalScrollBar().valueChanged.connect(lambda _: self.changed.emit())
        self.search.textChanged.connect(self.update_filter)
        for widget in (self.types, self.states, self.specs, self.directions, self.sort):
            widget.currentIndexChanged.connect(self.update_filter)
        self.reverse.toggled.connect(self.update_filter)
        self.mode.currentIndexChanged.connect(lambda _: self.changed.emit())
        self.scope.currentIndexChanged.connect(self.update_filter)
        que = panel()
        q = QVBoxLayout(que)
        self.queue_status = label("导出队列")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.task_model = QueueTable(self)
        self.task_table = self._table(self.task_model)
        self.task_table.setMinimumHeight(75)
        self.task_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.task_table.setColumnWidth(4, 200)
        self.task_table.doubleClicked.connect(lambda idx: window.locate_output(idx.row()))
        self.stats.setMinimumHeight(18)
        q.addWidget(self.queue_status)
        q.addWidget(self.progress)
        q.addWidget(self.task_table)
        self.concurrency = QSpinBox(minimum=1, maximum=4, value=2, prefix="并发 ")
        self.concurrency.valueChanged.connect(window.set_export_concurrency)
        q.addLayout(row(action("暂停队列", window.pause_queue), action("继续／恢复队列", window.resume_queue),
                        action("取消整个队列", window.cancel_queue), action("取消所选", lambda: window.cancel_queue(True)),
                        action("重试所选", lambda: window.retry_queue(True)),
                        action("重试当前失败", lambda: window.retry_queue(False)),
                        action("核查后重试", lambda: window.retry_queue(True, True)),
                        action("结果报告", window.export_report), action("打开输出目录", window.open_output),
                        self.concurrency))
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.table)
        split.addWidget(que)
        split.setSizes([370, 200])
        layout.addWidget(split, 1)
        self.timer = QTimer(self, interval=500)
        self.timer.timeout.connect(self.refresh_queue)
        self.timer.start()

    def _table(self, model, table=None):
        t = table if table is not None else QTableView()
        t.setModel(model)
        t.setAlternatingRowColors(True)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerItem)
        return t

    def refresh_specs(self):
        previous = self.specs.currentData()
        self.specs.blockSignals(True)
        self.specs.clear()
        self.specs.addItem("全部规格", "")
        for p in self.window.batch_presets():
            self.specs.addItem(p.name, p.id)
        self.specs.setCurrentIndex(max(0, self.specs.findData(previous)))
        self.specs.blockSignals(False)

    def update_filter(self, *_):
        self.proxy.invalidate()
        self.proxy.sort(self.sort.currentData(), Qt.SortOrder.DescendingOrder if self.reverse.isChecked()
                        else Qt.SortOrder.AscendingOrder)
        self.refresh_stats()
        self.window.refresh_thumbnails()
        self.changed.emit()

    def selection_changed(self, selected, deselected):
        for selection in (selected, deselected):
            for span in selection:
                self.proxy.dataChanged.emit(self.proxy.index(span.top(), CHECK_COLUMN),
                                            self.proxy.index(span.bottom(), CHECK_COLUMN), [ROLE.CheckStateRole])
        self.refresh_stats()
        self.refresh_queue()

    def refresh_stats(self):
        self.stats.setText(f"共 {len(self.window.entries)} 张 · 显示 {self.proxy.rowCount()} 张"
                           f" · 已选 {len(self.selected())} 张"
                           f" · 缺失 {sum(e.source_state == '源文件丢失' for e in self.window.entries)} 张")

    def current_tasks(self):
        queue = self.window.queue
        rows = self.window.rows
        entries = self.window.entries
        return tuple(task for key in sorted(self.selected() & rows.keys(), key=rows.__getitem__)
                     if (task := queue.latest.get((key, entries[rows[key]].revision))) is not None)

    def refresh_queue(self):
        if not self.isVisible():
            return
        tasks = self.current_tasks()
        self.task_model.update_rows(tasks)
        counts = Counter(t.status for t in tasks)
        done = sum(counts[s] for s in TERMINAL)
        start = min((t.started for t in tasks if t.started), default=None)
        finished = [t.finished for t in tasks if t.finished]
        end = time() if counts[S.RUNNING] or counts[S.WAITING] else max(finished, default=start)
        elapsed = max(0, int(end - start)) if start else 0
        remaining = counts[S.WAITING] + counts[S.RUNNING]
        eta = f" · 剩余约 {round(elapsed / done * remaining)} 秒（估算）" if done and remaining else ""
        text = " / ".join(f"{str(s)} {counts[s]}" for s in S)
        selected = len(self.selected())
        if selected:
            self.queue_status.setText(f"当前选中 {selected} 张 · 当前任务 {len(tasks)} 项 · {text} · 已用 {elapsed} 秒{eta}")
        else:
            self.queue_status.setText("勾选照片后查看对应的当前导出任务。")
        self.queue_status.setToolTip(f"后台队列：{self.window.queue.state}")
        self.progress.setRange(0, max(1, len(tasks)))
        self.progress.setValue(done)
        self.progress.setFormat(f"{done} / {len(tasks)}")

    def selected(self):
        return {i.data(ROLE.UserRole) for i in self.table.selectionModel().selectedRows()}

    def filtered(self):
        return {self.proxy.index(i, 0).data(ROLE.UserRole) for i in range(self.proxy.rowCount())}

    def visible(self):
        top = max(0, self.table.rowAt(0))
        count = self.table.viewport().height() // 43 + 6
        for i in range(max(0, top - 3), min(self.proxy.rowCount(), top + count)):
            yield self.proxy.index(i, 0).data(ROLE.UserRole)

    def invert(self):
        selected = self.selected()
        selection = QItemSelection()
        for i in range(self.proxy.rowCount()):
            start = self.proxy.index(i, 0)
            if start.data(ROLE.UserRole) not in selected:
                selection.select(start, self.proxy.index(i, self.model.columnCount() - 1))
        self.table.selectionModel().select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect)

    def snapshot(self):
        return {"search": self.search.text(), "format": self.types.currentData(), "spec": self.specs.currentData(),
                "direction": self.directions.currentData(), "status": self.states.currentData(),
                "sort": self.sort.currentData(), "reverse": self.reverse.isChecked(),
                "mode": self.mode.currentData(), "scope": self.scope.currentData(),
                "scroll": self.table.verticalScrollBar().value()}

    def restore(self, data):
        self.search.setText(str(data.get("search", "")))
        for name, widget in (("format", self.types), ("spec", self.specs), ("direction", self.directions),
                             ("status", self.states), ("sort", self.sort), ("mode", self.mode), ("scope", self.scope)):
            widget.setCurrentIndex(max(0, widget.findData(data.get(name))))
        self.reverse.setChecked(bool(data.get("reverse")))
        QTimer.singleShot(0, lambda: self.table.verticalScrollBar().setValue(int(data.get("scroll", 0) or 0)
                                                                            if str(data.get("scroll", 0)).isdigit() else 0))


def settings_dialog(window, auto=False):
    dlg = QDialog(window, windowTitle="批量设置")
    layout = QFormLayout(dlg)
    preset = box([("各自保留", None)] + [(p.name, p) for p in window.batch_presets()])
    orientation = box([("各自保留", None), ("自动", Orientation.AUTO), ("横向", Orientation.LANDSCAPE),
                       ("竖向", Orientation.PORTRAIT)])
    center = QCheckBox("重新居中裁剪", checked=auto)
    fmt = box([("各自保留", None)] + [(x.value, x) for x in ExportFormat])
    dpi = QSpinBox(minimum=0, maximum=1200, specialValueText="各自保留")
    quality = QSpinBox(minimum=0, maximum=100, specialValueText="各自保留")
    mode = box([("各自保留", None)] + [(str(x), x) for x in ExportMode])
    width, height = QSpinBox(minimum=1, maximum=20000, value=1200), QSpinBox(minimum=1, maximum=20000, value=1800)
    protect = QCheckBox("也修改已经编辑、确认或导出的照片")
    for name, widget in (("照片尺寸", preset), ("横竖方向", orientation), ("裁剪", center), ("文件格式", fmt),
                         ("DPI", dpi), ("JPEG 画质", quality), ("输出分辨率模式", mode),
                         ("自定义宽", width), ("自定义高", height), ("保护范围", protect)):
        layout.addRow(name, widget)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dlg.accept)
    buttons.rejected.connect(dlg.reject)
    layout.addRow(buttons)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    options = {k: v for k, v in (("format", fmt.currentData()), ("dpi", dpi.value() or None),
                                  ("jpeg_quality", quality.value() or None), ("mode", mode.currentData())) if v is not None}
    if mode.currentData() in (ExportMode.CUSTOM, ExportMode.CUSTOM.value):
        options.update(width=width.value(), height=height.value())
    elif "mode" in options:
        options.update(width=None, height=None)
    return preset.currentData(), orientation.currentData(), center.isChecked(), options, protect.isChecked()


def summary_dialog(window, summary):
    d = QDialog(window, windowTitle="确认批量导出")
    d.resize(570, 430)
    v = QVBoxLayout(d)
    q = QPlainTextEdit(readOnly=True)
    strings = [f"输出目录：{summary['destination']}", f"预计输出：{len(summary['eligible'])} 张",
               f"空间需求约 {summary['required'] / (1024**2):.1f} MiB（仅估算）"]
    if summary["free"] is not None:
        strings.append(f"可用空间：{summary['free'] / (1024**2):.1f} MiB")
        if summary["free"] < summary["required"]:
            strings.append("可用空间低于估算值。建议释放空间，或分批导出。")
    strings += [f"{k}：{v}" for k, v in summary["counts"].items()]
    for field, name in (("sizes", "规格"), ("formats", "格式"), ("modes", "分辨率模式")):
        strings += [name + "：" + "，".join(f"{k} × {v}" for k, v in summary[field].items())]
    strings.extend(summary["warnings"])
    if summary["allow_unconfirmed"]:
        strings.append("自动模式：提交会确认符合条件的未确认照片。")
    strings.append("发生同名冲突时会另行编号；已有文件保留。")
    q.setPlainText("\n".join(strings))
    v.addWidget(q)
    upscale = QCheckBox(f"授权放大 {len(summary['low'])} 张低分辨率照片（否则跳过）")
    upscale.setVisible(bool(summary["low"]))
    v.addWidget(upscale)
    b = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    b.button(QDialogButtonBox.StandardButton.Ok).setText("提交导出")
    b.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    b.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(summary["eligible"]) and summary["free"] != 0)
    b.accepted.connect(d.accept)
    b.rejected.connect(d.reject)
    v.addWidget(b)
    return d.exec() == QDialog.DialogCode.Accepted, upscale.isChecked()

