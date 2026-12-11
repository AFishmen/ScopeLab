from dataclasses import asdict
import json
import math
from pathlib import Path

from PySide6 import QtWidgets as W
from .models import CHANNELS, Measurement, Run, Trigger
from .settings import default_data


def combo(entries):
    widget = W.QComboBox()
    for label, value in entries:
        widget.addItem(label, value)
    return widget


def set_choice(widget, value):
    index = widget.findData(value)
    if index >= 0:
        widget.setCurrentIndex(index)


def finite(text, label, blank=False):
    if blank and not text.strip():
        return None
    try:
        value = float(text)
        if not math.isfinite(value):
            raise ValueError
        return value
    except ValueError:
        raise ValueError(f"{label}需要有限数值") from None


class IntegrationForm(W.QWidget):
    def __init__(self):
        super().__init__()
        layout = W.QFormLayout(self)
        self.fields = {}
        entries = [
            ("enabled", "参与测量", W.QCheckBox()),
            ("start", "积分起点 (μs)", W.QLineEdit()),
            ("end", "积分终点 (μs)", W.QLineEdit()),
            ("baseline", "基线方式", combo([("关闭", "off"), ("触发前平均", "auto"),
                                         ("手动偏移", "manual"), ("前置平均 + 手动", "both")])),
            ("baseline_start", "基线起点 (μs)", W.QLineEdit()),
            ("baseline_end", "基线终点 (μs)", W.QLineEdit()),
            ("offset", "手动扣除 (V)", W.QLineEdit()),
            ("mode", "积分模式", combo([("有符号", "signed"), ("绝对值", "absolute"),
                                    ("正向", "positive"), ("负向（带负号）", "negative")])),
            ("probe", "外部探头倍率", W.QLineEdit()),
            ("apply_probe", "另乘外部探头倍率", W.QCheckBox()),
            ("scale", "传感器系数 (物理量/V)", W.QLineEdit()),
            ("unit", "物理量单位", W.QLineEdit()),
            ("time_unit", "积分时间单位", combo([(item, item) for item in ("s", "ms", "μs")])),
            ("integral_unit", "积分单位标签（可选）", W.QLineEdit()),
            ("alarm_metric", "报警参数", combo([("选定模式积分", "area"), ("绝对峰值", "peak_abs"),
                                            ("带符号峰值", "peak"), ("峰峰值", "pp"), ("有效值", "rms"),
                                            ("最大值", "max"), ("最小值", "min")])),
            ("low", "报警下限（可空）", W.QLineEdit()),
            ("high", "报警上限（可空）", W.QLineEdit()),
        ]
        for key, label, widget in entries:
            self.fields[key] = widget
            layout.addRow(label, widget)
        self.fields["apply_probe"].setToolTip("仅在示波器波形尚未计入此外部倍率时启用")
        self.fields["integral_unit"].setToolTip("改写显示标签，数值按传感器系数和积分时间单位计算")
        self.fields["low"].setToolTip("阈值使用当前参数的显示单位")
        self.fields["high"].setToolTip("阈值使用当前参数的显示单位")
        self.restore(asdict(Measurement()))

    def snapshot(self):
        fields = {}
        for key, widget in self.fields.items():
            if isinstance(widget, W.QCheckBox):
                fields[key] = widget.isChecked()
            elif isinstance(widget, W.QComboBox):
                fields[key] = widget.currentData()
            else:
                fields[key] = widget.text()
        return fields

    def restore(self, values, stored=False):
        for key, value in values.items():
            widget = self.fields.get(key)
            if isinstance(widget, W.QCheckBox):
                widget.setChecked(bool(value))
            elif isinstance(widget, W.QComboBox):
                set_choice(widget, value)
            elif widget is not None:
                if not stored and key in {"start", "end", "baseline_start", "baseline_end"}:
                    value = f"{value*1e6:g}"
                widget.setText("" if value is None else str(value))

    def interval(self, start, end):
        self.fields["start"].setText(f"{start:.9g}")
        self.fields["end"].setText(f"{end:.9g}")

    def measurement(self):
        values = self.snapshot()
        for key in ("start", "end", "baseline_start", "baseline_end", "offset", "probe", "scale", "low", "high"):
            values[key] = finite(values[key], key, blank=key in {"low", "high"})
        for key in ("start", "end", "baseline_start", "baseline_end"):
            values[key] *= 1e-6
        values["unit"] = values["unit"].strip() or "V"
        values["integral_unit"] = values["integral_unit"].strip()
        cfg = Measurement(**values)
        if cfg.probe <= 0 or cfg.scale == 0:
            raise ValueError("探头倍率需大于零，传感器系数需非零")
        if cfg.high is not None and cfg.low is not None and cfg.low > cfg.high:
            raise ValueError("报警下限超过上限")
        return cfg


class Controls(W.QTabWidget):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.trigger = combo([(f"CH{ch}", ch) for ch in CHANNELS])
        self.slope = combo([("上升沿", "RISE"), ("下降沿", "FALL")])
        self.level = W.QLineEdit("0.5")
        self.window = combo([("各通道独立", "independent"), ("三通道共用", "shared"), ("触发脉冲宽度", "pulse")])
        self.shared_start, self.shared_end = W.QLineEdit("0"), W.QLineEdit("500")
        self.root = W.QLineEdit(str(default_data()))
        self.format = combo([("仅测量结果", "none"), ("NPZ", "npz"), ("CSV", "csv"), ("CSV + NPZ", "both")])
        self.screen, self.plot = W.QCheckBox(), W.QCheckBox()
        self.screen.setToolTip("DSO-X 3034A 直接传输 PNG，泰克需要可写介质")
        page = W.QWidget()
        form = W.QFormLayout(page)
        for label, widget in [
            ("触发源", self.trigger), ("触发边沿", self.slope), ("触发电平 (V)", self.level),
            ("积分窗口", self.window), ("共用起点 (μs)", self.shared_start), ("共用终点 (μs)", self.shared_end),
            ("保存目录", self.root), ("自动保存波形", self.format),
            ("每次保存仪器 PNG", self.screen), ("每次保存上位机波形图", self.plot),
        ]:
            form.addRow(label, widget)
        browse = W.QPushButton("选择保存目录")
        browse.clicked.connect(self._directory)
        form.addRow(browse)
        self.addTab(page, "触发与保存")
        measure_page = W.QTabWidget()
        self.forms = {}
        for ch in CHANNELS:
            channel_form = IntegrationForm()
            scroll = W.QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(W.QFrame.Shape.NoFrame)
            scroll.setWidget(channel_form)
            measure_page.addTab(scroll, f"CH{ch}")
            self.forms[ch] = channel_form
        self.addTab(measure_page, "积分与报警")
        self.measure_page = measure_page
        self.trigger.currentIndexChanged.connect(self._state)
        self.window.currentIndexChanged.connect(self._state)
        self._restore()
        self._state()

    def _state(self):
        source = self.trigger.currentData()
        use_shared = self.window.currentData() == "shared"
        self.shared_start.setEnabled(use_shared)
        self.shared_end.setEnabled(use_shared)
        for ch, form in self.forms.items():
            self.measure_page.setTabEnabled(ch-1, ch != source)
            for key in ("start", "end"):
                form.fields[key].setEnabled(self.window.currentData() == "independent")

    def _directory(self):
        path = W.QFileDialog.getExistingDirectory(self, "选择保存位置", self.root.text())
        if path:
            self.root.setText(path)

    def _restore(self):
        try:
            saved = json.loads(self.settings.value("measurement_config", "{}"))
            for key in ("trigger", "slope", "window", "format"):
                set_choice(getattr(self, key), saved.get(key))
            for key in ("level", "root", "shared_start", "shared_end"):
                if key in saved:
                    getattr(self, key).setText(saved[key])
            self.screen.setChecked(saved.get("screen", False))
            self.plot.setChecked(saved.get("plot", False))
            for ch, form in self.forms.items():
                form.restore(saved.get(str(ch), {}), stored=True)
        except (ValueError, TypeError, AttributeError):
            pass

    def save(self):
        saved = {key: getattr(self, key).currentData() for key in ("trigger", "slope", "window", "format")}
        saved.update({key: getattr(self, key).text() for key in ("level", "root", "shared_start", "shared_end")})
        saved.update(screen=self.screen.isChecked(), plot=self.plot.isChecked())
        saved.update({str(ch): form.snapshot() for ch, form in self.forms.items()})
        self.settings.setValue("measurement_config", json.dumps(saved, ensure_ascii=False))

    def run(self):
        from dataclasses import replace
        trigger = Trigger(self.trigger.currentData(), self.slope.currentData(), finite(self.level.text(), "触发电平"))
        choice = self.window.currentData()
        root = self.root.text().strip()
        if not root:
            raise ValueError("请指定数据保存目录")
        channels = {}
        for ch, form in self.forms.items():
            if ch == trigger.channel:
                continue
            try:
                cfg = form.measurement()
                if choice == "shared":
                    cfg = replace(cfg, start=finite(self.shared_start.text(), "共用起点")*1e-6,
                                  end=finite(self.shared_end.text(), "共用终点")*1e-6)
                if cfg.enabled and choice != "pulse" and cfg.start >= cfg.end:
                    raise ValueError("积分终点必须大于起点")
                if cfg.enabled and cfg.baseline in {"auto", "both"} and not cfg.baseline_start < cfg.baseline_end <= 0:
                    raise ValueError("基线起终点应递增且终点不晚于触发时刻")
            except ValueError as exc:
                raise ValueError(f"CH{ch} {exc}") from exc
            channels[ch] = cfg
        self.save()
        return Run(trigger, channels, choice, Path(root).expanduser().resolve(), self.format.currentData(),
                   self.screen.isChecked(), self.plot.isChecked())
