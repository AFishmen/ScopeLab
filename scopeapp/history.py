from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
import statistics

import pyqtgraph as pg
from PySide6 import QtCore as C, QtWidgets as W
from .storage import COLORS, export_history, iter_results, query_events


class History(W.QWidget):
    def __init__(self, root_field):
        super().__init__()
        self.root_field = root_field
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="scope-history")
        self.task = None
        self.events = []
        self.curves = {}
        self.timer = C.QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._completed)
        layout = W.QVBoxLayout(self)
        bar = W.QHBoxLayout()
        self.start_date = W.QDateEdit(C.QDate.currentDate())
        self.end_date = W.QDateEdit(C.QDate.currentDate())
        self.alarm_only = W.QCheckBox("仅报警")
        self.refresh_button = W.QPushButton("查询")
        self.export_button = W.QPushButton("导出 CSV")
        self.limit = W.QSpinBox()
        self.limit.setRange(1, 20000)
        self.limit.setValue(1000)
        for label, control in [("起始", self.start_date), ("截止", self.end_date), ("事件上限", self.limit)]:
            bar.addWidget(W.QLabel(label))
            bar.addWidget(control)
        for control in (self.start_date, self.end_date):
            control.setCalendarPopup(True)
            control.setDisplayFormat("yyyy-MM-dd")
        for control in (self.alarm_only, self.refresh_button, self.export_button):
            bar.addWidget(control)
        bar.addStretch()
        layout.addLayout(bar)
        self.trend = pg.PlotWidget()
        self.trend.addLegend()
        self.trend.setLabel("bottom", "事件顺序")
        self.trend.setLabel("left", "积分显示值")
        self.trend.showGrid(x=True, y=True, alpha=0.15)
        layout.addWidget(self.trend, 2)
        self.stats = W.QLabel()
        self.stats.setWordWrap(True)
        layout.addWidget(self.stats)
        self.table = W.QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(["时间", "事件编号", "型号", "通道", "积分", "峰值",
                                             "峰峰值", "有效值", "状态"])
        self.table.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table, 3)
        self.refresh_button.clicked.connect(self.refresh)
        self.export_button.clicked.connect(self.export)
        self.label = W.QLabel()
        layout.addWidget(self.label)

    def shutdown(self):
        self.timer.stop()
        self.executor.shutdown(wait=False, cancel_futures=True)

    def refresh(self):
        if self.task:
            return
        start = self.start_date.date().toPython()
        end = self.end_date.date().toPython()
        if end < start:
            self.label.setText("截止日期不能早于起始日期")
            return
        self.query_limit = self.limit.value()
        self.task = self.executor.submit(query_events, Path(self.root_field.text()).expanduser().resolve(),
                                         date.isoformat(start), date.isoformat(end + timedelta(days=1)),
                                         self.alarm_only.isChecked(), self.query_limit)
        self.action = "read"
        self.timer.start()
        self.label.setText("查询中")

    def export(self):
        if self.task or not self.events:
            return
        path, _ = W.QFileDialog.getSaveFileName(self, "导出当前历史结果", "measurements.csv", "CSV (*.csv)")
        if path:
            self.task = self.executor.submit(export_history, path, self.events)
            self.action = "export"
            self.timer.start()

    def _completed(self):
        if not self.task or not self.task.done():
            return
        self.timer.stop()
        task, self.task = self.task, None
        try:
            value = task.result()
            if self.action == "read":
                self.events = value
                self.render()
            else:
                self.label.setText("导出完成")
        except Exception as exc:
            self.label.setText(f"操作失败：{exc}")

    def render(self):
        rows = list(iter_results(self.events))
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(rows))
        for index, (event, ch, result) in enumerate(rows):
            unit = result.get("unit", "")
            def metric(key, suffix):
                return f"{result[key]:.7g} {suffix}" if key in result else "—"
            values = [event["timestamp"], event["id"], event["instrument"]["model"], f"CH{ch}",
                      metric("area", result.get("area_unit", "")), metric("peak", unit),
                      metric("pp", unit), metric("rms", unit),
                      result.get("error") or ("超限" if result.get("alarm") else "正常")]
            for column, value in enumerate(values):
                self.table.setItem(index, column, W.QTableWidgetItem(value))
        self.table.setUpdatesEnabled(True)
        self.trend.clear()
        self.trend.getPlotItem().legend.clear()
        groups = {}
        for index, event in enumerate(reversed(self.events), 1):
            for ch, result in event["results"].items():
                if "area" in result:
                    inst = event["instrument"]
                    cfg = event["measurements"][ch]
                    key = (ch, inst["model"], inst["serial"], result["mode"], result["area_unit"],
                           event["window_mode"], event["trigger"]["channel"], event["trigger"]["slope"],
                           event["trigger"]["level"], cfg["start"], cfg["end"],
                           cfg["baseline"], cfg["baseline_start"], cfg["baseline_end"], cfg["offset"],
                           cfg["scale"], cfg["probe"] if cfg["apply_probe"] else 1, cfg["unit"], cfg["time_unit"])
                    groups.setdefault(key, []).append((index, result["area"]))
        summaries = []
        for key, points in list(groups.items())[:12]:
            ch, model, serial, mode, unit, *_ = key
            x, y = zip(*points)
            label = f"CH{ch} {model}/{serial} {mode} {unit} #{len(summaries)+1}"
            color = COLORS[int(ch)]
            self.trend.plot(x, y, pen=pg.mkPen(color, width=1.5), symbol="o", symbolSize=3,
                            symbolBrush=color, name=label)
            avg = statistics.mean(y)
            std = statistics.stdev(y) if len(y) > 1 else None
            deviation = f"{std:.6g}" if std is not None else "—"
            rsd = f"{std/abs(avg)*100:.3g}%" if std is not None and avg else "—"
            summaries.append(f"{label}   n={len(y)}  均值 {avg:.6g}  s {deviation}  "
                             f"最小 {min(y):.6g}  最大 {max(y):.6g}  RSD {rsd}")
        extra = "\n趋势与统计显示前 12 组，表格和导出保留全部查询结果。" if len(groups) > 12 else ""
        self.stats.setText("\n".join(summaries) + extra)
        limit = " · 已达到查询上限" if len(self.events) >= self.query_limit else ""
        self.label.setText(f"{len(self.events)} 个事件 · {len(rows)} 条通道记录{limit}")
