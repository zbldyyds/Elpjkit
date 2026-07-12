"""
Windows API 封装（占位，后续扩展原生文件对话框等功能）
"""

from PyQt6.QtWidgets import QFileDialog


def open_dz_file_dialog(parent=None):
    """
    打开 .dz 文件选择对话框
    返回: (文件路径, _) 或 ("", False) 用户取消时
    """
    path, selected = QFileDialog.getOpenFileName(
        parent,
        "打开文件",
        "",
        "DZ 文件 (*.dz);;所有文件 (*.*)"
    )
    return path, selected


def save_dz_file_dialog(parent=None, default_name=""):
    """
    另存为 .dz 文件对话框
    返回: (文件路径, _) 或 ("", False) 用户取消时
    """
    path, selected = QFileDialog.getSaveFileName(
        parent,
        "另存为",
        default_name,
        "DZ 文件 (*.dz);;所有文件 (*.*)"
    )
    return path, selected
