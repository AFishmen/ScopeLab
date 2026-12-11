"""Live display controls. No dependency on VISA or the acquisition state machine."""
import sys
import time

import psutil
from PySide6 import QtCore as C, QtWidgets as W

from .controls import combo, set_choice
from .performance import RatePolicy, View


class DisplayBar(W.QWidget):
    changed = C.Signal()
    message = C.Signal(str)

    def __init__(self, plot, settings):
        super().__init__()
        self.setObjectName("displayBar")
        self.setAttribute(C.Qt.WidgetAttribute.WA_StyledBackground, True)
        self.detail = W.QLabel("等待波形")
        self.detail.setToolTip("绘制点数为四通道合计。已采按本次程序运行累计，跳显只统计界面合并的记录，不代表仪器漏触发或保存状态")
        self.plot, self.settings = plot, settings
        self.mode = combo([("CPU", "cpu"), ("GPU · OpenGL", "gl")])
        self.mode.setToolTip("切换实时波形绘图方式，积分和存储始终使用原始数据")
        self.target = W.QSpinBox()
        self.target.setRange(1, 120)
        self.target.setValue(settings.value("display/fps", 30, type=int))
        self.target.setSuffix(" FPS")
        self.target.setKeyboardTracking(False)
        self.target.setToolTip("波形更新上限。没有新记录时不会重复绘制，触发频率由示波器决定")
        self.auto = W.QCheckBox("高负载降帧")
        self.auto.setChecked(settings.value("display/auto", True, type=bool))
        self.auto.setToolTip("系统 CPU 连续两次达 85% 后限为一半，达 95% 时限为四分之一。连续三次不高于 70% 后恢复")
        self.policy = RatePolicy(self.target.value(), self.auto.isChecked())
        self.engine = W.QLabel("Qt 光栅")
        self.engine.setToolTip("Qt 光栅绘图")
        self.load = W.QLabel()
        self.speed = W.QLabel()
        self.speed.setToolTip("每秒完成绘制的新波形帧数，含缩放重新抽点。绘图时间是 Qt paintEvent 耗时，不含 GPU 异步执行与屏幕扫描")
        self.timing = W.QLabel("积分 —  ·  绘图 —")
        self.timing.setToolTip("积分含窗口处理、统计和报警判定。绘图取最近一次新波形的 Qt 绘制耗时")
        row = W.QHBoxLayout(self)
        row.setContentsMargins(9, 5, 9, 5)
        row.setSpacing(10)
        for item in (W.QLabel("绘图"), self.mode, W.QLabel("刷新上限"), self.target, self.auto):
            row.addWidget(item)
        row.addStretch(1)
        for item in (self.engine, self.load, self.speed, self.timing):
            row.addWidget(item)
        self.cpu = self.compute_ms = None
        self.fps = 0.
        self.last_frames = 0
        self.last_tick = time.perf_counter()
        self._sample_cpu()  # prime psutil's nonblocking, per-thread counter
        self.stats = C.QTimer(self)
        self.stats.timeout.connect(self.tick)
        self.stats.start(1000)
        self.target.valueChanged.connect(self.update_settings)
        self.auto.toggled.connect(self.update_settings)
        self.mode.currentIndexChanged.connect(self.switch)
        plot.backendChanged.connect(self.backend_changed)
        plot.failed.connect(self.fallback)
        self.refresh()

    def restore(self):
        if "--cpu" not in sys.argv:
            set_choice(self.mode, self.settings.value("display/mode", "cpu"))

    def switch(self):
        self.plot.switch(self.mode.currentData() == "gl")

    def backend_changed(self, name, renderer):
        self.engine.setText("Qt 光栅" if name == "CPU" else name)
        self.mode.setItemText(1, "OpenGL 软件" if name == "OpenGL 软件" else "GPU · OpenGL")
        self.engine.setToolTip(renderer)
        if name != "检测中":
            self.message.emit(f"绘图模式 {name} · {renderer}")

    def fallback(self, message):
        with C.QSignalBlocker(self.mode):
            self.mode.setCurrentIndex(0)
        self.settings.setValue("display/mode", "cpu")
        self.message.emit(message)

    def update_settings(self):
        self.policy.target = self.target.value()
        self.policy.automatic = self.auto.isChecked()
        if not self.policy.automatic:
            self.policy.observe(None)
        self.refresh()
        self.changed.emit()

    def view(self):
        box = self.plot.getViewBox()
        span = None if box.autoRangeEnabled()[0] else tuple(box.viewRange()[0])
        return View(span, self.policy.bins(box.width(), self.plot.devicePixelRatioF()))

    @staticmethod
    def _sample_cpu():
        try:
            return psutil.cpu_percent(interval=None)
        except (OSError, psutil.Error, NotImplementedError):
            return None

    def tick(self):
        now = time.perf_counter()
        self.fps = (self.plot.frames - self.last_frames) / max(1e-6, now - self.last_tick)
        self.last_tick, self.last_frames = now, self.plot.frames
        self.cpu = self._sample_cpu()
        previous = self.policy.level
        self.policy.observe(self.cpu)
        if previous != self.policy.level:
            self.changed.emit()
        self.refresh()

    def refresh(self):
        load = "—" if self.cpu is None else f"{self.cpu:.0f}%"
        self.load.setText(f"CPU {load}")
        cap = "降至" if self.policy.level else "限"
        self.speed.setText(f"{self.fps:.1f} FPS · {cap} {self.policy.limit}")
        color = "#e89232" if self.policy.level else ""
        style = f"color:{color}; font-weight:600" if color else ""
        if self.speed.styleSheet() != style:
            self.speed.setStyleSheet(style)
        calc = "—" if self.compute_ms is None else f"{self.compute_ms:.2f} ms"
        paint = "—" if self.plot.paint_ms is None else f"{self.plot.paint_ms:.2f} ms"
        self.timing.setText(f"积分 {calc}  ·  绘图 {paint}")

    def shutdown(self):
        self.stats.stop()
        self.plot.check.stop()
        self.settings.setValue("display/mode", self.mode.currentData())
        self.settings.setValue("display/auto", self.auto.isChecked())
        self.settings.setValue("display/fps", self.target.value())
