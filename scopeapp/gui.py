import sys
import logging

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from .acquisition import Connection, Controller
from .controls import Controls, combo, set_choice
from .history import History
from .displaybar import DisplayBar
from .rendering import WaveformPlot
from .performance import FrameScheduler
from .models import CHANNELS
from .settings import application_settings
from .storage import COLORS

class Notifications(C.QObject):
    message = C.Signal(str, object)


class MainWindow(W.QMainWindow):
    def __init__(self, factory=None):
        super().__init__()
        self.setWindowTitle("ScopeLab 1.1.5 · Tektronix / Agilent / Keysight")
        self.resize(1420, 900)
        self.settings = application_settings()
        self.controls = Controls(self.settings)
        self.notifications = Notifications(self)
        self.notifications.message.connect(self.notice, C.Qt.ConnectionType.QueuedConnection)
        arguments = {} if factory is None else {"factory": factory}
        self.controller = Controller(self.notifications.message.emit, **arguments)
        self.last = None
        self.running = False
        self.connected = False
        self.closing = False
        self.closed = False
        self.drawing = False
        self.preview_token = 0
        self.result_cards = []
        self.curves, self.regions = {}, {}
        self.original_palette = W.QApplication.palette()
        central = W.QWidget()
        self.setCentralWidget(central)
        shell = W.QVBoxLayout(central)
        shell.setContentsMargins(14, 12, 14, 12)
        shell.setSpacing(9)
        shell.addLayout(self._connection_bar())
        self.tabs = W.QTabWidget()
        shell.addWidget(self.tabs, 1)
        self._monitor()
        self.history = History(self.controls.root)
        self.tabs.addTab(self.history, "历史 · 趋势 · 报警")
        self.screen_label = W.QLabel("启用「每次保存仪器 PNG」后采集一条记录")
        self.screen_label.setAlignment(C.Qt.AlignmentFlag.AlignCenter)
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.screen_label)
        self.tabs.addTab(scroll, "仪器屏幕")
        self.logs = W.QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.document().setMaximumBlockCount(2500)
        self.tabs.addTab(self.logs, "运行日志")
        self.shown_sequence = self.skipped = 0
        self.frames = FrameScheduler(self, self.controller.take_latest, self.display.view,
                                     self.present, self.display_error)
        self.display.changed.connect(self.change_rate)
        self.display.message.connect(self.display_log)
        self.change_rate()
        box = self.waveform.getViewBox()
        box.sigXRangeChanged.connect(self.frames.request)
        box.sigResized.connect(self.frames.request)
        self.display.restore()
        self.theme.currentIndexChanged.connect(self.apply_theme)
        self.kind.currentIndexChanged.connect(self._connection_options)
        self.kind.currentIndexChanged.connect(lambda _: self.disconnect_scope())
        self.backend.currentIndexChanged.connect(lambda _: self.disconnect_scope())
        self._connection_options()
        self.controls.window.currentIndexChanged.connect(self._region_state)
        self.controls.trigger.currentIndexChanged.connect(self._region_state)
        self.apply_theme()
        self._buttons()
        full = G.QShortcut(G.QKeySequence("F11"), self)
        full.activated.connect(self.toggle_fullscreen)
        if self.kind.currentData() == "sim":
            self.connect_button.click()

    def _connection_bar(self):
        outer = W.QVBoxLayout()
        row = W.QHBoxLayout()
        self.kind = combo([("模拟示波器", "sim"), ("VISA · LAN / USB", "visa"),
                           ("DSO-X LAN · 5025", "dsox")])
        set_choice(self.kind, self.settings.value("kind", "sim"))
        self.shape = combo([("矩形脉冲", "pulse"), ("正弦波", "sine"), ("指数衰减", "exp"),
                            ("双极性脉冲", "bipolar"), ("带噪脉冲", "noise")])
        set_choice(self.shape, self.settings.value("shape", "pulse"))
        self.address = W.QComboBox()
        self.address.setEditable(True)
        self.address.setInsertPolicy(W.QComboBox.InsertPolicy.NoInsert)
        self.address.setMinimumWidth(230)
        self.address.lineEdit().setPlaceholderText("IP 地址或 VISA 资源")
        self.address.setEditText(self.settings.value("address", ""))
        self.backend = combo([("系统 VISA", ""), ("PyVISA-py", "@py")])
        set_choice(self.backend, self.settings.value("backend", "" if sys.platform == "win32" else "@py"))
        self.search = W.QPushButton("搜索")
        self.search.clicked.connect(lambda: self.controller.send("search", self.backend.currentData()))
        self.connect_button = W.QPushButton("连接")
        self.connect_button.clicked.connect(self.connect_scope)
        self.disconnect = W.QPushButton("断开")
        self.disconnect.clicked.connect(self.disconnect_scope)
        self.theme = combo([("深色", "dark"), ("浅色", "light")])
        set_choice(self.theme, self.settings.value("theme", "dark"))
        self.drive = W.QLineEdit(self.settings.value("drive", "E:/"))
        self.drive.setMaximumWidth(115)
        self.drive.setToolTip("仅泰克截图用，默认 U 盘 E:/。DSO-X 3034A 直接传回 PNG。")
        self.timeout = W.QSpinBox()
        self.timeout.setRange(1000, 120000)
        self.timeout.setSuffix(" ms")
        self.timeout.setValue(int(self.settings.value("timeout", 5000)))
        self.timeout.setToolTip("VISA I/O 超时")
        for widget in (self.kind, self.shape, self.address, self.backend, self.search, self.connect_button,
                       self.disconnect, self.drive, self.timeout):
            row.addWidget(widget)
        row.addStretch()
        row.addWidget(self.theme)
        outer.addLayout(row)
        row = W.QHBoxLayout()
        self.identity = W.QLabel("未连接")
        self.identity.setTextInteractionFlags(C.Qt.TextInteractionFlag.TextSelectableByMouse)
        self.status = W.QLabel("空闲")
        self.latency = W.QLabel("四通道读取 —  ·  重布防间隔下限 —")
        row.addWidget(self.identity)
        row.addWidget(self.status, 1)
        row.addWidget(self.latency)
        outer.addLayout(row)
        return outer

    def _monitor(self):
        page = W.QWidget()
        layout = W.QVBoxLayout(page)
        actions = W.QHBoxLayout()
        self.start_button = self._button(actions, "开始连续", lambda: self.start("repeat"))
        self.start_button.setObjectName("primary")
        self.stop_button = self._button(actions, "停止", self.stop)
        self.single_button = self._button(actions, "单次触发", lambda: self.start("single"))
        self.manual_button = self._button(actions, "手动强制", lambda: self.start("manual"))
        self.save_button = self._button(actions, "保存当前记录", self.save_current)
        actions.addStretch()
        self._button(actions, "图形自动范围", self.auto_range)
        self.autoset_button = self._button(actions, "示波器自动设置", self.autoset)
        self.cursor_button = W.QCheckBox("双时间游标")
        actions.addWidget(self.cursor_button)
        self.drag_channel = combo([(f"拖动 CH{channel} 窗口", channel) for channel in CHANNELS])
        self.drag_channel.setCurrentIndex(1)
        self.drag_channel.currentIndexChanged.connect(self._region_state)
        actions.addWidget(self.drag_channel)
        self._button(actions, "全屏 F11", self.toggle_fullscreen)
        layout.addLayout(actions)

        cards = W.QHBoxLayout()
        for _ in range(3):
            frame = W.QFrame()
            frame.setObjectName("measureCard")
            column = W.QVBoxLayout(frame)
            name, area, extras = W.QLabel("—"), W.QLabel("—"), W.QLabel("等待记录")
            area.setObjectName("area")
            extras.setWordWrap(True)
            for label in (name, area, extras):
                label.setTextFormat(C.Qt.TextFormat.PlainText)
                column.addWidget(label)
            cards.addWidget(frame, 1)
            self.result_cards.append((name, area, extras))
        layout.addLayout(cards)

        splitter = W.QSplitter()
        splitter.setChildrenCollapsible(False)
        graph = W.QWidget()
        graph_layout = W.QVBoxLayout(graph)
        graph_layout.setContentsMargins(0, 0, 0, 0)
        self.waveform = WaveformPlot()
        self.display = DisplayBar(self.waveform, self.settings)
        layout.insertWidget(1, self.display)
        self.waveform.setLabel("bottom", "相对触发时间", units="μs", **{"font-size": "11pt"})
        self.waveform.getAxis("bottom").enableAutoSIPrefix(False)
        self.waveform.setLabel("left", "示波器电压", units="V")
        self.waveform.getAxis("left").enableAutoSIPrefix(False)
        self.waveform.showGrid(x=True, y=True, alpha=0.22)
        self.waveform.addLegend(offset=(12, 8))
        for ch in CHANNELS:
            color = COLORS[ch]
            self.curves[ch] = self.waveform.plot(name=f"CH{ch}", pen=pg.mkPen(color, width=1), antialias=False)
            brush = G.QColor(color)
            brush.setAlpha(38)
            region = pg.LinearRegionItem(brush=brush, pen=pg.mkPen(color, width=1))
            region.setZValue(-5)
            region.hide()
            self.waveform.addItem(region, ignoreBounds=True)
            region.sigRegionChangeFinished.connect(lambda _, ch=ch: self.region_changed(ch))
            self.regions[ch] = region
        t0 = pg.InfiniteLine(pos=0, pen=pg.mkPen("#808790", style=C.Qt.PenStyle.DashLine))
        self.waveform.addItem(t0, ignoreBounds=True)
        self.cursors = [pg.InfiniteLine(pos=pos, movable=True, pen=pg.mkPen(color, width=2))
                        for pos, color in [(0, "#ca5630"), (500, "#4d9d9b")]]
        for cursor in self.cursors:
            self.waveform.addItem(cursor, ignoreBounds=True)
            cursor.hide()
            cursor.sigPositionChanged.connect(self.update_cursors)
        self.cursor_button.toggled.connect(self.toggle_cursors)
        graph_layout.addWidget(self.waveform, 1)
        self.record_info = W.QLabel("等待四通道记录")
        self.cursor_info = W.QLabel()
        self.cursor_info.setWordWrap(True)
        footer = W.QHBoxLayout()
        self.record_info.setSizePolicy(W.QSizePolicy.Policy.Ignored, W.QSizePolicy.Policy.Preferred)
        footer.addWidget(self.record_info, 1)
        footer.addWidget(self.display.detail)
        graph_layout.addLayout(footer)
        graph_layout.addWidget(self.cursor_info)
        splitter.addWidget(graph)
        self.controls.setMinimumWidth(300)
        splitter.addWidget(self.controls)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([1010, 350])
        layout.addWidget(splitter, 1)
        self.alert = W.QLabel("报警 · 无")
        self.alert.setObjectName("alarm")
        self.alert.setWordWrap(True)
        self.alert.setTextFormat(C.Qt.TextFormat.PlainText)
        layout.addWidget(self.alert)
        self.tabs.addTab(page, "实时波形与积分")

    @staticmethod
    def _button(layout, label, callback):
        button = W.QPushButton(label)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def _connection_options(self):
        kind = self.kind.currentData()
        for widget in (self.backend, self.search, self.drive):
            widget.setVisible(kind == "visa")
        self.address.setVisible(kind != "sim")
        self.timeout.setVisible(kind != "sim")
        self.address.lineEdit().setPlaceholderText("示波器 IP（端口 5025）" if kind == "dsox" else "IP 地址或 VISA 资源")
        self.shape.setVisible(kind == "sim")

    def _buttons(self):
        for button in (self.start_button, self.single_button, self.manual_button, self.autoset_button):
            button.setEnabled(self.connected and not self.running and not self.closing)
        self.stop_button.setEnabled(self.running and not self.closing)
        for widget in (self.search, self.kind, self.backend, self.address, self.timeout, self.connect_button):
            widget.setEnabled(not self.running and not self.closing)
        self.controls.setEnabled(not self.running and not self.closing)
        self.save_button.setEnabled(self.last is not None and not self.running and not self.closing
                                    and self.shown_sequence == self.controller.published)
        self._region_state()

    def _region_state(self):
        selected = self.drag_channel.currentData()
        source = self.controls.trigger.currentData()
        if selected == source:
            self.drag_channel.setCurrentIndex(next(ch - 1 for ch in CHANNELS if ch != source))
            return
        mode = self.controls.window.currentData()
        can_edit = (self.last is not None and not self.running and not self.closing and mode != "pulse"
                    and self.shown_sequence == self.controller.published)
        self.drag_channel.setEnabled(can_edit and mode == "independent")
        for ch, region in self.regions.items():
            active = ch == selected
            region.setZValue(-4 if active else -5)
            region.setMovable(can_edit and (active or mode == "shared"))

    def connect_scope(self):
        connection = Connection(self.kind.currentData(), self.address.currentText(), self.backend.currentData(),
                                self.shape.currentData(), self.timeout.value(), self.drive.text())
        if connection.kind != "sim" and not connection.address.strip():
            self.status.setText("请输入 IP 地址或选择 VISA 资源")
            return
        self.connected = False
        self.running = False
        self._buttons()
        self.status.setText("正在连接")
        self.controller.send("connect", connection)

    def disconnect_scope(self):
        self.running = self.connected = False
        self._buttons()
        self.controller.send("disconnect")

    def start(self, mode):
        try:
            run = self.controls.run()
        except (ValueError, RuntimeError) as exc:
            self.status.setText(str(exc))
            return
        self.running = True
        self.preview_token += 1
        self.alert.setText("报警 · 无")
        self._buttons()
        self.status.setText("配置采集")
        self.controller.send("start", (run, mode))

    def stop(self):
        self.status.setText("正在停止，等待当前读取完成")
        self.controller.send("stop")

    def autoset(self):
        if self.kind.currentData() != "sim":
            answer = W.QMessageBox.question(self, "示波器自动设置", "自动设置会改变仪器垂直、水平及触发设置。继续？")
            if answer != W.QMessageBox.StandardButton.Yes:
                return
        self.controller.send("autoscale")

    def change_rate(self):
        self.frames.set_rate(self.display.policy.limit)
        self.frames.request()

    def display_log(self, message):
        logging.getLogger("scopeapp").info(message)
        self.notice("log", message)

    def display_error(self, message):
        self.display_log(message)
        self.statusBar().showMessage(message, 15000)

    def auto_range(self):
        self.waveform.enableAutoRange()
        self.frames.request()

    def save_current(self):
        if self.last is not None:
            self.controller.send("save", self.last)
            self.statusBar().showMessage("已提交当前记录保存", 3500)

    def toggle_fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def notice(self, topic, value):
        if topic == "available":
            self.frames.request()
        elif topic == "status":
            self.status.setText(value)
            if value in {"停止", "采集完成", "写盘失败，采集已暂停", "等待连接"}:
                self.running = False
                self._buttons()
        elif topic == "identity":
            self.connected = value is not None
            self.drive.setEnabled(not value or value.vendor.upper().startswith("TEK"))
            self.identity.setText(f"{value.model}   SN {value.serial}   FW {value.firmware}" if value else "未连接")
            self._buttons()
        elif topic == "resources":
            self.address.addItems([item for item in value if self.address.findText(item) == -1])
            if value and not self.address.currentText().strip():
                self.address.setEditText(value[0])
            self.statusBar().showMessage(f"发现 {len(value)} 个 VISA 资源", 4000)
        elif topic == "preview":
            key, token, results, run = value
            if self.last and not self.running and key == self.last[0].key and token == self.preview_token:
                self.drawing = True
                try:
                    self.render_results(results, run, preview=True)
                finally:
                    self.drawing = False
        elif topic in ("log", "alarm"):
            from datetime import datetime
            self.logs.appendPlainText(f"{datetime.now():%H:%M:%S}  {value}")
            if topic == "log" and any(word in value for word in ("失败", "暂停", "重连成功，需", "仪器身份改变")):
                self.statusBar().showMessage(value, 15000)
            if topic == "alarm":
                self.alert.setText(value)
        elif topic == "closed":
            self.closed = True
            self.close()

    def present(self, event, run, sequence, curves, image):
        """Apply curves and cards from one event atomically in a single GUI turn."""
        if self.closing:
            return
        for channel, (time_us, voltage) in curves.items():
            self.curves[channel].setData(time_us, voltage)
        self.waveform.pending = True
        self.waveform.viewport().update()
        points = sum(len(x) for x, _ in curves.values())
        self.skipped += max(0, sequence - self.shown_sequence - 1)
        self.display.detail.setText(f"绘制 {points:,} 点  ·  已采 {sequence}  ·  跳显 {self.skipped}")
        if sequence == self.shown_sequence:
            return  # zoom/resize must not overwrite a dragged window preview
        first_record = self.last is None
        self.last = event, run
        self.shown_sequence = sequence
        self.display.compute_ms = event.compute_ms
        self.drawing = True
        try:
            self.render_results(event.results, run)
            dead = f"{event.dead_ms:.1f} ms" if event.dead_ms is not None else "—"
            self.latency.setText(f"四通道读取 {event.capture_ms:.1f} ms  ·  重布防间隔下限 {dead}")
            first = event.waves[run.trigger.channel]
            self.record_info.setText(f"{event.identity.model}  ·  {event.key}  ·  CH{run.trigger.channel} 触发  ·  "
                                     f"{first.time.size:,} 点（触发通道）  ·  "
                                     f"{first.metadata['sample_rate_hz']:.7g} Sa/s")
            self.record_info.setToolTip(self.record_info.text())
            self.update_cursors()
            if image is not None and not image.isNull():
                self.screen_label.setPixmap(G.QPixmap.fromImage(image))
            elif event.screen:
                self.screen_label.setText("本次仪器截图无法解码，请检查原始 PNG 文件")
            else:
                self.screen_label.setText(" · ".join(event.warnings) or "当前记录未请求仪器屏幕")
        finally:
            self.drawing = False
        if first_record or not self.running:
            self._buttons()

    def render_results(self, results, run, preview=False):
        for ch, region in self.regions.items():
            if "area" not in results.get(ch, {}):
                region.hide()
        for ch, (name, area, extras) in zip(run.channels, self.result_cards):
            name.setText(f"CH{ch}  积分" + (" · 预览" if preview else ""))
            style = f"font-weight: 700; color: {COLORS[ch]};"
            if name.styleSheet() != style:
                name.setStyleSheet(style)
            result = results.get(ch, {})
            if "area" in result:
                area.setText(f"{result['area']:.8g} {result['area_unit']}")
                unit = result["unit"]
                extras.setText(f"峰值 {result['peak']:.5g} {unit} · 峰峰值 {result['pp']:.5g} {unit}\n"
                               f"有效值 {result['rms']:.5g} {unit} · 基线 {result['baseline_v']:.5g} V")
                region = self.regions[ch]
                if self.last:
                    wave = self.last[0].waves[ch]
                    region.setBounds((wave.time[0]*1e6, wave.time[-1]*1e6))
                region.setRegion((result["start_s"]*1e6, result["end_s"]*1e6))
                region.show()
            else:
                area.setText("—")
                extras.setText(result.get("error", "测量已关闭"))

    def region_changed(self, ch):
        if self.drawing or self.running or not self.last or not self.regions[ch].isVisible():
            return
        event, previous = self.last
        if self.controls.trigger.currentData() != previous.trigger.channel:
            self.statusBar().showMessage("触发源已切换，请先采集新记录", 4000)
            return
        mode = self.controls.window.currentData()
        start, end = self.regions[ch].getRegion()
        if mode == "pulse":
            return
        if mode == "shared":
            self.controls.shared_start.setText(f"{start:.9g}")
            self.controls.shared_end.setText(f"{end:.9g}")
        else:
            self.controls.forms[ch].interval(start, end)
        try:
            run = self.controls.run()
        except ValueError as exc:
            self.statusBar().showMessage(str(exc), 4500)
            return
        self.preview_token += 1
        self.controller.send("preview", (event, run, self.preview_token))

    def toggle_cursors(self, enabled):
        for cursor in self.cursors:
            cursor.setVisible(enabled)
        self.update_cursors()

    def update_cursors(self):
        if not self.cursor_button.isChecked() or not self.last:
            self.cursor_info.clear()
            return
        a, b = [cursor.value() for cursor in self.cursors]
        parts = [f"A {a:.7g} μs", f"B {b:.7g} μs", f"Δt {b-a:.7g} μs"]
        for ch, wave in self.last[0].waves.items():
            va, vb = np.interp(np.array([a, b])*1e-6, wave.time, wave.voltage, left=np.nan, right=np.nan)
            if np.isfinite(va) and np.isfinite(vb):
                parts.append(f"CH{ch} ΔV {vb-va:.5g} V")
        self.cursor_info.setText("  ·  ".join(parts))

    def apply_theme(self):
        dark = self.theme.currentData() == "dark"
        palette = G.QPalette(self.original_palette)
        if dark:
            for role, color in {
                G.QPalette.ColorRole.Window: "#161d26", G.QPalette.ColorRole.Base: "#101720",
                G.QPalette.ColorRole.AlternateBase: "#1f2935", G.QPalette.ColorRole.Text: "#e6edf4",
                G.QPalette.ColorRole.WindowText: "#e6edf4", G.QPalette.ColorRole.Button: "#253243",
                G.QPalette.ColorRole.ButtonText: "#e6edf4", G.QPalette.ColorRole.Highlight: "#167bb6",
                G.QPalette.ColorRole.HighlightedText: "#ffffff", G.QPalette.ColorRole.PlaceholderText: "#9caebe",
            }.items():
                palette.setColor(role, G.QColor(color))
        W.QApplication.setPalette(palette)
        surface, border = ("#1d2733", "#344457") if dark else ("#f4f7fa", "#d4dce5")
        self.setStyleSheet(
            f"#displayBar {{background: {surface}; border-radius: 5px;}}"
            f"#measureCard {{background: {surface}; border: 1px solid {border}; border-radius: 8px;}}"
            "#area {font-size: 26px; font-weight: 650;}"
            "#alarm {color: #d66a39; font-weight: 650;}"
            "QPushButton {padding: 5px 10px;} #primary:enabled {background: #1276a8; color: white;}"
        )
        foreground = "#cad7e3" if dark else "#33485b"
        for graph in (self.waveform, self.history.trend):
            graph.setBackground("#101720" if dark else "#ffffff")
            for name in ("left", "bottom"):
                graph.getAxis(name).setPen(pg.mkPen(foreground))
                graph.getAxis(name).setTextPen(pg.mkPen(foreground))
            legend = graph.getPlotItem().legend
            legend.setLabelTextColor(foreground)

    def closeEvent(self, event):
        if self.closed:
            event.accept()
            return
        event.ignore()
        if self.closing:
            return
        self.closing = True
        self.controls.save()
        for key in ("kind", "shape", "backend", "theme"):
            self.settings.setValue(key, getattr(self, key).currentData())
        self.settings.setValue("address", self.address.currentText())
        self.settings.setValue("drive", self.drive.text())
        self.settings.setValue("timeout", self.timeout.value())
        self.history.shutdown()
        self.display.shutdown()
        self.frames.shutdown()
        self.status.setText("正在停止仪器并保存队列")
        self.centralWidget().setEnabled(False)
        self.controller.send("close")
