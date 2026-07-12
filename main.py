"""
Elpjkit - Entry Point
"""

import sys
from PyQt6.QtWidgets import QApplication
from ui.welcome_screen import WelcomeScreen
from ui.editor_window import EditorWindow


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # 防止关闭欢迎窗口时退出

    # 保持引用避免 GC
    welcome = None
    editor = None

    def open_editor(file_path: str | None):
        nonlocal editor, welcome
        print(f"[DEBUG] open_editor called with {file_path}")
        print("[DEBUG] creating EditorWindow")
        editor = EditorWindow(file_path)
        print("[DEBUG] showing editor")
        editor.show()
        print("[DEBUG] editor shown")
        # 先显示编辑器，再关闭欢迎窗口，避免事件循环退出
        if welcome:
            print("[DEBUG] closing welcome")
            welcome.close()
            welcome = None

    def on_new():
        open_editor(None)

    def on_open(path: str):
        open_editor(path)

    welcome = WelcomeScreen()
    welcome.file_new_requested.connect(on_new)
    welcome.file_open_requested.connect(on_open)
    welcome.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
