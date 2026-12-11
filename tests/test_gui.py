import os
import time
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from scopeapp.gui import MainWindow


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    # QSettings caches native paths. Avoid stale instruments and the user's settings.
    from PySide6.QtCore import QSettings
    monkeypatch.setattr("scopeapp.gui.application_settings",
                        lambda: QSettings(str(tmp_path / "gui.ini"), QSettings.Format.IniFormat))


def pump(app, condition, seconds=8):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        app.processEvents()
        if condition():
            return
        time.sleep(0.025)
    raise AssertionError("界面没有进入预期状态")


def test_simulation_from_desktop_through_history_and_shutdown(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    win.show()
    try:
        pump(app, lambda: win.connected)
        win.controls.root.setText(str(tmp_path / "data"))
        win.controls.forms[2].fields["high"].setText("10")
        win.start_button.click()
        pump(app, lambda: win.stop_button.isEnabled())
        pump(app, lambda: win.last is not None)
        assert win.running and not win.controls.isEnabled()
        assert win.last[0].alarms
        win.stop_button.click()
        pump(app, lambda: not win.running)
        win.cursor_button.setChecked(True)
        assert "Δt" in win.cursor_info.text()
        win.theme.setCurrentIndex(1)
        win.regions[2].setRegion((30, 350))
        pump(app, lambda: "预览" in win.result_cards[0][0].text())
        assert float(win.controls.forms[2].fields["start"].text()) == 30
        win.tabs.setCurrentWidget(win.history)
        pump(app, lambda: list((tmp_path / "data").glob("*/*/measurement.json")))
        win.history.refresh()
        pump(app, lambda: win.history.table.rowCount() >= 3)
        assert "RSD" in win.history.stats.text()
        win.history.alarm_only.setChecked(True)
        win.history.refresh()
        pump(app, lambda: win.history.task is None)
        assert win.history.events and win.history.events[0]["alarms"]
    finally:
        win.close()
        pump(app, lambda: win.closed)


def test_dsox_mode_disconnects_simulation_and_displays_acquisition(tmp_path, monkeypatch):
    from scopeapp.instruments import open_scope
    from scopeapp.simulator import Simulator
    from test_infiniivision import Bench
    app = QApplication.instance() or QApplication([])
    fake = Bench()

    def factory(config):
        if config.kind == "sim":
            return Simulator("pulse")
        assert config.kind == "dsox" and config.address == "192.168.10.20"
        return open_scope(config.address, manager=fake)

    win = MainWindow(factory=factory)
    win.show()
    try:
        if win.kind.currentData() != "sim":
            win.kind.setCurrentIndex(0)
            win.connect_button.click()
        pump(app, lambda: win.connected)
        win.kind.setCurrentIndex(win.kind.findData("dsox"))
        pump(app, lambda: not win.connected and win.identity.text() == "未连接")
        assert not win.single_button.isEnabled() and win.drive.isHidden()
        win.address.setEditText("192.168.10.20")
        win.connect_button.click()
        pump(app, lambda: win.connected and "DSO-X" in win.identity.text())
        win.controls.root.setText(str(tmp_path / "results"))
        win.controls.window.setCurrentIndex(1)
        win.controls.shared_start.setText("0")
        win.controls.shared_end.setText("2")
        win.controls.screen.setChecked(True)
        win.manual_button.click()
        pump(app, lambda: win.last is not None)
        assert "2.5 " in win.result_cards[0][1].text()
        assert not win.screen_label.pixmap().isNull()
        assert "DSO-X" in win.record_info.text()
    finally:
        win.close()
        pump(app, lambda: win.closed)


def new_sim(app, tmp_path, monkeypatch):
    win = MainWindow()
    win.show()
    win.controls.root.setText(str(tmp_path / "records"))
    return win


def test_slow_display_does_not_stall_acquisition(tmp_path, monkeypatch):
    import threading
    from scopeapp import performance
    app = QApplication.instance() or QApplication([])
    original = performance.display_data
    release = threading.Event()
    threads = []

    def blocked(*args):
        threads.append(threading.current_thread().name)
        release.wait(6)
        return original(*args)

    monkeypatch.setattr(performance, "display_data", blocked)
    win = new_sim(app, tmp_path, monkeypatch)
    try:
        pump(app, lambda: win.connected)
        win.display.target.setValue(2)
        win.start_button.click()
        pump(app, lambda: win.controller.published >= 5)
        assert win.last is None and len(threads) == 1 and threads[0].startswith("scope-view")
        win.stop_button.click()
        pump(app, lambda: not win.running)
        release.set()
        pump(app, lambda: win.shown_sequence == win.controller.published and win.waveform.paint_ms)
        assert win.skipped >= 3 and win.save_button.isEnabled()
        assert win.last[0].compute_ms > 0
        total = win.shown_sequence
        pump(app, lambda: len(list((tmp_path / "records").glob("*/*/measurement.json"))) == total)
        win.display.target.setValue(60)
        win.waveform.setXRange(10.1, 21.1, padding=0)
        pump(app, lambda: len(win.curves[1].getData()[0]) < 30)
        win.auto_range()
        pump(app, lambda: win.curves[1].getData()[0][0] < -900)
        assert win.shown_sequence == total
    finally:
        release.set()
        win.close()
        pump(app, lambda: win.closed)


def test_opengl_failure_cpu_recovery_and_rate_control(tmp_path, monkeypatch):
    from scopeapp import rendering
    app = QApplication.instance() or QApplication([])
    win = new_sim(app, tmp_path, monkeypatch)
    try:
        def unavailable():
            raise RuntimeError("test driver unavailable")

        monkeypatch.setattr(rendering, "probe_opengl", unavailable)
        win.display.mode.setCurrentIndex(1)
        assert not win.waveform.using_gl and win.display.mode.currentData() == "cpu"
        assert "回退 CPU" in win.logs.toPlainText()
        win.display.target.setValue(48)
        monkeypatch.setattr(win.display, "_sample_cpu", lambda: 98)
        win.display.tick()
        win.display.tick()
        assert win.frames.fps == 12
        win.display.auto.setChecked(False)
        assert win.frames.fps == 48
        pump(app, lambda: win.connected)
        win.single_button.click()
        pump(app, lambda: win.waveform.frames >= 1)
        assert win.waveform.paint_ms > 0
    finally:
        win.close()
        pump(app, lambda: win.closed)
    assert win.settings.value("display/fps", type=int) == 48
    assert not win.settings.value("display/auto", type=bool)


def test_load_reduces_updates_but_keeps_every_integral(tmp_path, monkeypatch):
    import json
    import numpy as np
    from scopeapp.simulator import Simulator
    from scopeapp.alarms import analyze

    class Fast(Simulator):
        def ready(self):
            self.force()
            return super().ready()

    app = QApplication.instance() or QApplication([])
    win = MainWindow(factory=lambda _: Fast("noise"))
    win.show()
    win.controls.root.setText(str(tmp_path / "captures"))
    win.controls.format.setCurrentIndex(win.controls.format.findData("npz"))
    monkeypatch.setattr(win.display, "_sample_cpu", lambda: 98)
    win.display.target.setValue(8)
    win.display.tick()
    win.display.tick()
    assert win.frames.fps == 2
    try:
        pump(app, lambda: win.connected)
        win.start_button.click()
        pump(app, lambda: win.controller.published >= 18)
        win.stop_button.click()
        pump(app, lambda: not win.running and win.shown_sequence == win.controller.published)
        assert win.skipped > 0
        expected_count = win.shown_sequence
        run = win.last[1]
    finally:
        win.close()
        pump(app, lambda: win.closed)
    reference = Fast("noise")
    reference.configure(run.trigger)
    files = sorted(run.root.glob("*/*/measurement.json"))
    assert len(files) == expected_count
    for file in files:
        reference.arm()
        assert reference.ready()
        waves = reference.read_record()
        expected, _ = analyze(waves, run)
        record = json.loads(file.read_text(encoding="utf-8"))
        with np.load(file.with_name("waveforms.npz")) as raw:
            for ch, wave in waves.items():
                np.testing.assert_array_equal(raw[f"ch{ch}_voltage_v"], wave.voltage)
                np.testing.assert_array_equal(raw[f"ch{ch}_time_s"], wave.time)
        for ch, result in expected.items():
            assert record["results"][str(ch)]["area"] == pytest.approx(result["area"], rel=1e-12)
