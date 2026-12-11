import sys
from PySide6 import QtWidgets
from scopeapp.gui import MainWindow
from scopeapp.settings import configure_logging


def main():
    app = QtWidgets.QApplication(sys.argv)
    app.setOrganizationName("ScopeLab")
    app.setApplicationName("DPO ScopeLab")
    app.setStyle("Fusion")
    logger = configure_logging()
    logger.info("DPO ScopeLab 启动")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
