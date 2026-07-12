"""
Welcome Screen - 初始界面，两个按钮：新建文件 / 打开文件
"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QFileDialog, QMessageBox
)
from PyQt6.QtCore import pyqtSignal, QTimer
from PyQt6.QtGui import QIcon, QAction


class WelcomeScreen(QWidget):
    """初始欢迎界面"""

    # 信号：请求新建文件 / 请求打开文件
    file_new_requested = pyqtSignal()
    file_open_requested = pyqtSignal(str)  # 传入文件路径

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Elpjkit")
        self.setFixedSize(400, 300)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout()
        layout.setSpacing(20)
        layout.setContentsMargins(40, 40, 40, 40)

        # 两个大按钮，垂直排列
        btn_new = QPushButton("新建文件")
        btn_new.setFixedHeight(60)
        btn_new.clicked.connect(self._on_new)

        btn_open = QPushButton("打开文件")
        btn_open.setFixedHeight(60)
        btn_open.clicked.connect(self._on_open)

        layout.addWidget(btn_new)
        layout.addWidget(btn_open)
        layout.addStretch()  # 按钮靠上

        self.setLayout(layout)

    def _on_new(self):
        """触发新建文件信号"""
        self.file_new_requested.emit()
        self.hide()  # 先隐藏，等编辑器打开
        QTimer.singleShot(100, self.close)

    def _on_open(self):
        """触发打开文件信号，调用 Windows 文件选择器"""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "打开文件",            # 对话框标题
            "",                    # 初始目录
            "DZ 文件 (*.dz);;所有文件 (*.*)"
        )
        if path:
            self.file_open_requested.emit(path)
            self.hide()
            QTimer.singleShot(100, self.close)
        # 如果点了取消，什么都不做

