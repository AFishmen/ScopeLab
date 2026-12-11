"""Qt viewport switching and paint telemetry (always on the GUI thread)."""
import time

import pyqtgraph as pg
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtOpenGLWidgets import QOpenGLWidget


def probe_opengl():
    """Check the Qt platform and driver before installing a GPU viewport."""
    platform = W.QApplication.platformName()
    if platform in {"offscreen", "minimal", "vnc", "linuxfb"}:
        raise RuntimeError(f"Qt 平台 {platform} 无可用的 OpenGL 窗口")
    surface = G.QOffscreenSurface()
    context = G.QOpenGLContext()
    if not context.create():
        raise RuntimeError("无法创建 OpenGL 上下文")
    surface.setFormat(context.format())
    surface.create()
    try:
        if not surface.isValid() or not context.makeCurrent(surface):
            raise RuntimeError("驱动无法绑定 OpenGL 上下文")
        if context.format().version() < (2, 1):
            raise RuntimeError("OpenGL 版本过低")
    finally:
        context.doneCurrent()
        surface.destroy()


class WaveformPlot(pg.PlotWidget):
    backendChanged = C.Signal(str, str)
    failed = C.Signal(str)

    def __init__(self):
        self.paint_ms = None
        self.frames = 0
        self.pending = False
        self.check = None
        super().__init__()
        self.check = C.QTimer(self)
        self.check.setSingleShot(True)
        self.check.timeout.connect(self.verify)
        self.driver = ""
        self.setViewportUpdateMode(W.QGraphicsView.ViewportUpdateMode.FullViewportUpdate)

    @property
    def using_gl(self):
        return isinstance(self.viewport(), QOpenGLWidget)

    def paintEvent(self, event):
        start = time.perf_counter()
        super().paintEvent(event)
        if self.pending:
            self.paint_ms = (time.perf_counter() - start) * 1e3
            self.frames += 1
            self.pending = False

    def _cpu(self):
        self.check.stop()
        if self.using_gl:
            # pyqtgraph 0.14 caches VAO/VBO state parented to the *old* viewport.
            # Never reuse it after Qt has deleted the GL widget on a mode switch.
            for item in self.getPlotItem().listDataItems():
                curve = item.curve
                state = getattr(curve, "glstate", None)
                if state is not None:
                    curve.sigPlotChanged.disconnect(state.verticesChanged)
                    curve.glstate = None
            self.useOpenGL(False)
        self.driver = ""
        self.backendChanged.emit("CPU", "Qt 光栅绘图")
        self.viewport().update()

    def switch(self, enabled):
        if not enabled:
            self._cpu()
            return
        try:
            probe_opengl()
            self.useOpenGL(True)
            if not self.using_gl:
                raise RuntimeError("PyQtGraph 未创建 OpenGL 视口")
            self.backendChanged.emit("检测中", "等待 OpenGL 视口初始化")
            self.viewport().update()
            self.check.start(300)
        except Exception as exc:
            self._fallback(str(exc))

    def _fallback(self, reason):
        self._cpu()
        self.failed.emit(f"OpenGL 启用失败，已回退 CPU。{reason}")

    def showEvent(self, event):
        super().showEvent(event)
        if self.check and self.using_gl:
            self.check.start(300)

    def verify(self):
        vp = self.viewport()
        if not self.using_gl or not self.isVisible() or self.window().isMinimized():
            return
        if not vp.isValid():
            self._fallback("视口无效，请检查显卡驱动或远程桌面设置")
            return
        try:
            vp.makeCurrent()
            try:
                context = vp.context()
                if not context or G.QOpenGLContext.currentContext() != context:
                    raise RuntimeError("无法激活显示上下文")
                renderer = context.functions().glGetString(0x1F01)  # GL_RENDERER
                if not renderer:
                    raise RuntimeError("未取得 OpenGL 渲染器名称")
                self.driver = str(renderer)
            finally:
                vp.doneCurrent()
            software = ("llvmpipe", "softpipe", "swiftshader", "software rasterizer",
                        "microsoft basic render", "gdi generic", "swrast", "warp renderer")
            name = "OpenGL 软件" if any(x in self.driver.lower() for x in software) else "OpenGL"
            self.backendChanged.emit(name, self.driver)
        except Exception as exc:
            self._fallback(str(exc))
