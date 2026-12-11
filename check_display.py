"""Local rendering self-test. No VISA access, settings changes or output files."""
import argparse
import sys
import time

import numpy as np
import pyqtgraph as pg
from PySide6.QtWidgets import QApplication

from scopeapp.models import CHANNELS, Wave
from scopeapp.performance import RatePolicy
from scopeapp.plotdata import display_data
from scopeapp.rendering import WaveformPlot
from scopeapp.storage import COLORS


def wait(app, predicate, seconds=4):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return
        time.sleep(.002)
    raise TimeoutError("未完成绘制。请保持检测窗口可见，并检查驱动。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", action="store_true", help="只测 CPU")
    args = parser.parse_args()
    app = QApplication([sys.argv[0]])
    plot = WaveformPlot()
    plot.resize(1280, 680)
    plot.setWindowTitle("ScopeLab · 本机绘图检测 · 仅模拟数据")
    plot.setLabel("bottom", "Time", units="μs")
    plot.setLabel("left", "Voltage", units="V")
    plot.setXRange(0, 1000, padding=0)
    plot.setYRange(-.8, 4.8, padding=0)
    plots = {ch: plot.plot(pen=pg.mkPen(COLORS[ch], width=1)) for ch in CHANNELS}
    plot.backendChanged.connect(lambda name, detail: print(f"{name} · {detail}", flush=True))
    errors = []
    plot.failed.connect(errors.append)
    plot.show()
    app.processEvents()
    bins = RatePolicy().bins(plot.getViewBox().width(), plot.devicePixelRatioF())
    rng = np.random.default_rng(3034)
    x = np.arange(1_000_000) * 1e-9
    waves = {ch: Wave(x, ch - .5 + .4*np.sin(x*ch*45000) + rng.normal(0, .025, x.size))
             for ch in CHANNELS}
    packets = []
    for _ in range(2):
        for w in waves.values():
            w.voltage[500001:500003] = (4.65, -.65)
        packets.append(display_data(waves, bins=bins))
        # Shift every channel without mutating existing display packets.
        waves = {ch: Wave(x, np.roll(w.voltage, 3000)) for ch, w in waves.items()}
    n = sum(len(t) for t, _ in packets[0].values())
    print(f"四通道各 1,000,000 点，首帧合计绘制 {n:,} 点。仅计 Qt 绘制调用，不含抽点、GPU 等待和屏幕扫描。")
    try:
        for gl in ([False] if args.cpu else [False, True, False]):
            plot.switch(gl)
            if gl:
                wait(app, lambda: bool(plot.driver or errors))
                if errors:
                    print(errors[-1])
                    continue
            samples = []
            for i in range(24):
                packet = packets[i % 2]
                for ch, pair in packet.items():
                    plots[ch].setData(*pair)
                plot.pending = True
                plot.viewport().update()
                wait(app, lambda: not plot.pending)
                if i >= 4:
                    samples.append(plot.paint_ms)
            if gl and not plot.viewport().retrieveProgram("PlotCurveItem"):
                raise RuntimeError("OpenGL 波形着色程序未初始化")
            print(f"20 帧绘图中位数 {np.median(samples):.2f} ms，P95 {np.percentile(samples, 95):.2f} ms",
                  flush=True)
    finally:
        plot.close()
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
