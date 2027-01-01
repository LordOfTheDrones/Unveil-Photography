"""Change_version.bat's window: choose another version of Unveil without starting Unveil. For coming back
from a version that has no Updates in its Settings, or one that doesn't start."""
import getpass
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6 import QtCore, QtGui, QtNetwork, QtWidgets  # noqa: E402

from updater import versions as V  # noqa: E402
from updater.panel import VersionsPanel  # noqa: E402

STYLE = """
QWidget { background: #1e1f22; color: #d8dadf; font-size: 10pt; }
QLabel[hint="true"] { color: #8b9099; }
QLabel[strong="true"] { font-size: 13pt; font-weight: 600; color: #f0f1f3; }
QPushButton { background: #323339; border: 1px solid #383a40; border-radius: 5px; padding: 7px 14px; }
QPushButton:hover { background: #3f4148; }
QPushButton:focus { border-color: #e0bb45; }
QPushButton:disabled { color: #6b6f77; }
QPushButton[accent="true"] { background: #d4ac35; color: #17181a; border-color: #d4ac35; font-weight: 600; }
QPushButton[accent="true"]:disabled { background: #323339; color: #6b6f77; border-color: #383a40; }
QTreeWidget, QPlainTextEdit { background: #17181a; border: 1px solid #34363b; border-radius: 5px; }
QTreeWidget::item { padding: 4px; }
QTreeWidget::item:selected { background: #3f4148; color: #f0f1f3; }
QHeaderView::section { background: #26272b; color: #8b9099; border: none; padding: 5px 8px; }
QProgressBar { background: #323339; border: none; border-radius: 4px; min-height: 18px; }
QProgressBar::chunk { background: #d4ac35; border-radius: 4px; }
"""


def server_name():
    """As in unveil/boot.py."""
    try:
        user = getpass.getuser()
    except Exception:
        user = "user"
    return "Unveil-" + re.sub(r"[^A-Za-z0-9_.-]", "_", user)


def running():
    sock = QtNetwork.QLocalSocket()
    sock.connectToServer(server_name())
    return sock.waitForConnected(500)


class Window(QtWidgets.QDialog):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Unveil: change the version")
        self.setWindowFlag(QtCore.Qt.WindowMinimizeButtonHint)
        self.setStyleSheet(STYLE)
        self.setWindowIcon(QtGui.QIcon(str(V.HERE / "icon.png")))
        self.resize(900, 640)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        self.panel = VersionsPanel(V.data_folder())
        self.panel.chosen.connect(self._change)
        lay.addWidget(self.panel)

    def _change(self, what):
        while running():
            if QtWidgets.QMessageBox.information(self, "Unveil is open", "Close Unveil first, then click OK.",
                                                 QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel) != QtWidgets.QMessageBox.Ok:
                return
        self.setEnabled(False)

        def say(text):
            self.panel.said.setText(text + "...")
            QtWidgets.QApplication.processEvents(QtCore.QEventLoop.ExcludeUserInputEvents)
        wrong = V.carry_out(what, V.data_folder(), say)
        self.setEnabled(True)
        if wrong:
            QtWidgets.QMessageBox.warning(self, "Unveil", wrong)
            self.panel.refresh()
        else:
            self.accept()

    def reject(self):
        self.panel.stop.set()
        super().reject()


def main():
    app = QtWidgets.QApplication(sys.argv)
    app.setStyle("Fusion")
    if V.cut_off() and not running():
        V.undo()
    w = Window()
    w.show()
    if not w.panel.versions:
        w.panel.look()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
