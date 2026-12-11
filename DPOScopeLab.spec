from PyInstaller.utils.hooks import collect_submodules, copy_metadata

hidden = collect_submodules("pyvisa_py") + [
    "matplotlib.backends.backend_agg", "usb.backend.libusb1", "zeroconf", "psutil",
    "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets", "pyqtgraph.Qt.OpenGLHelpers",
]
analysis = Analysis(
    ["main.py"],
    datas=copy_metadata("PyVISA-py") + copy_metadata("PyVISA"),
    hiddenimports=hidden,
    excludes=["PyQt5", "PyQt6", "PySide2", "tkinter"],
    hooksconfig={"matplotlib": {"backends": ["Agg"]}},
)
bundle = PYZ(analysis.pure)
executable = EXE(bundle, analysis.scripts, [], exclude_binaries=True, name="DPOScopeLab",
                 console=False)
collection = COLLECT(executable, analysis.binaries, analysis.datas, name="DPOScopeLab")
