"""
Elpjkit Editor Window - Timeline Editor with PyQt6
"""
from __future__ import annotations
import json
import os
import sys
from dataclasses import dataclass

from PyQt6.QtCore import Qt, QRectF, pyqtSignal
from PyQt6.QtGui import QPainter, QColor, QPen, QBrush, QFont, QAction, QCursor, QPainterPath
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QMenuBar, QMenu, QLabel, QStatusBar, QPushButton,
    QMessageBox, QScrollArea, QMenu as ContextMenu, QFileDialog
)
from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QMouseEvent, QWheelEvent, QContextMenuEvent


_ID_COUNTER = 0


def _next_id() -> int:
    global _ID_COUNTER
    _ID_COUNTER += 1
    return _ID_COUNTER


@dataclass
class Marker:
    """Time marker inside a clip (relative to clip start, in seconds)."""
    time: float
    label: str = ""


@dataclass
class GlobalMarker:
    """Time marker on the timeline (not inside any clip)."""
    time: float
    label: str = ""
    color: str = "#FFFFFF"


@dataclass
class Clip:
    id: int
    name: str
    duration: float
    track_idx: int
    start: float = 0.0
    color: str = "#3C8CDC"
    markers: list[Marker] = None

    def __post_init__(self):
        if self.markers is None:
            self.markers = []

    def end(self) -> float:
        return self.start + self.duration


class TimeRuler:
    ZOOM_LEVELS = [
        (50, 1.0),
        (100, 0.5),
        (200, 0.2),
        (500, 0.1),
        (1000, 0.05),
        (2000, 0.02),
        (5000, 0.01),
        (10000, 0.005),
        (20000, 0.002),
        (50000, 0.001),
    ]

    def __init__(self):
        self.zoom_idx = 3
        self.px_per_sec, self.interval = self.ZOOM_LEVELS[self.zoom_idx]

    def _update(self):
        self.px_per_sec, self.interval = self.ZOOM_LEVELS[self.zoom_idx]

    def zoom_in(self):
        if self.zoom_idx > 0:
            self.zoom_idx -= 1
            self._update()

    def zoom_out(self):
        if self.zoom_idx < len(self.ZOOM_LEVELS) - 1:
            self.zoom_idx += 1
            self._update()

    def sec_to_x(self, sec: float) -> float:
        return sec * self.px_per_sec

    def x_to_sec(self, x: float) -> float:
        return x / self.px_per_sec

    def tick_label(self, tick_sec: float) -> str:
        if tick_sec < 1.0 and self.px_per_sec >= 100:
            ms = int(tick_sec * 1000)
            return f"{ms}ms"
        else:
            if tick_sec == int(tick_sec):
                return f"{int(tick_sec)}s"
            else:
                return f"{tick_sec:.1f}s"

    def label_every(self) -> int:
        px_per_tick = self.interval * self.px_per_sec
        if px_per_tick >= 80:
            return 1
        elif px_per_tick >= 40:
            return 2
        elif px_per_tick >= 20:
            return 5
        else:
            return 10


class TimelineWidget(QWidget):
    RULER_HEIGHT = 28
    TRACK_HEIGHT = 48
    LABEL_WIDTH = 40

    clip_created = pyqtSignal(object)
    clip_selected = pyqtSignal(object)
    clip_moved = pyqtSignal(object)
    clip_deleted = pyqtSignal()
    track_changed = pyqtSignal()
    global_marker_added = pyqtSignal(object)  # GlobalMarker

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ruler = TimeRuler()
        self.clips: list[Clip] = []
        self.tracks: list[dict] = []
        self.TRACK_COUNT = 4
        self.selected_clip_id: int | None = None
        self.projection_mode = False

        self._dragging = False
        self._drag_clip_id: int | None = None
        self._drag_mode: str | None = None
        self._drag_start_x = 0.0
        self._drag_clip_start = 0.0

        # Playback state
        self.playback_time: float = 0.0
        self.is_playing: bool = False
        self.loop_mode: bool = True
        self.playback_end_time: float = 0.0  # where playhead stops after playback
        self._drag_clip_duration = 0.0

        # Global markers (on timeline, not inside clips)
        self.global_markers: list[GlobalMarker] = []
        # Marker placement mode: when True, single-click places a marker
        self._placing_marker: bool = False

        self._wheel_accum = 0

        self.setMinimumWidth(2000)
        self.setMinimumHeight(self.RULER_HEIGHT + self.TRACK_HEIGHT * self.TRACK_COUNT)
        self.setMouseTracking(True)

    def set_tracks(self, tracks: list[dict]):
        self.tracks = tracks
        self.TRACK_COUNT = len(tracks)
        self.setMinimumHeight(self.RULER_HEIGHT + self.TRACK_HEIGHT * self.TRACK_COUNT)
        self.update()

    def _get_clip_rect(self, clip: Clip) -> QRectF:
        x = self.ruler.sec_to_x(clip.start)
        y_offset = 0 if self.projection_mode else self.RULER_HEIGHT
        y = y_offset + clip.track_idx * self.TRACK_HEIGHT
        w = max(self.ruler.sec_to_x(clip.duration), 4)
        return QRectF(x, y, w, self.TRACK_HEIGHT)

    def _hit_test(self, x: float, y: float) -> tuple[int | None, str | None]:
        for clip in reversed(self.clips):
            r = self._get_clip_rect(clip)
            if not r.contains(x, y):
                continue
            if abs(x - r.left()) < 5:
                return clip.id, 'left'
            if abs(x - r.right()) < 5:
                return clip.id, 'right'
            return clip.id, 'body'
        return None, None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        if not self.projection_mode:
            self._draw_tracks(painter)
            self._draw_ruler(painter)
            self._draw_global_markers(painter)
        else:
            # Projection mode: draw ruler + tracks with limited height, transparent below
            self._draw_ruler(painter)
            self._draw_tracks_limited(painter)
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        for clip in self.clips:
            self._draw_clip(painter, clip)

        if not self.projection_mode:
            self._draw_playhead(painter)
        elif self.is_playing:
            # During playback in projection, draw the red scan line
            self._draw_playhead(painter)

    def _draw_tracks(self, painter: QPainter):
        for i in range(self.TRACK_COUNT):
            y = self.RULER_HEIGHT + i * self.TRACK_HEIGHT
            painter.fillRect(0, y, self.width(), self.TRACK_HEIGHT, QColor("#28282C"))

    def _draw_tracks_limited(self, painter: QPainter):
        # Only draw track rows, no background below last track
        for i in range(self.TRACK_COUNT):
            y = self.RULER_HEIGHT + i * self.TRACK_HEIGHT
            painter.fillRect(0, y, self.width(), self.TRACK_HEIGHT, QColor("#28282C"))

    def _draw_ruler(self, painter: QPainter):
        ruler_h = self.RULER_HEIGHT
        painter.fillRect(0, 0, self.width(), ruler_h, QColor("#1E1E22"))

        max_sec = self.ruler.x_to_sec(self.width())
        interval = self.ruler.interval

        tick_sec = 0.0
        tick_idx = 0
        label_every = self.ruler.label_every()
        px_per_tick = interval * self.ruler.px_per_sec

        painter.setFont(QFont("Microsoft YaHei", 8))

        while tick_sec <= max_sec and tick_idx < 10000:
            x = self.ruler.sec_to_x(tick_sec)

            is_major = (tick_idx % label_every) == 0
            is_minor = px_per_tick >= 3.0

            if is_major:
                painter.setPen(QPen(QColor("#FFFFFF"), 1))
                painter.drawLine(int(x), ruler_h - 12, int(x), ruler_h)
                label = self.ruler.tick_label(tick_sec)
                painter.setPen(QColor("#CCCCCC"))
                painter.drawText(int(x) + 2, ruler_h - 14, label)
            elif is_minor:
                painter.setPen(QPen(QColor("#8C8C91"), 1))
                painter.drawLine(int(x), ruler_h - 6, int(x), ruler_h)

            tick_sec += interval
            tick_idx += 1

    def _draw_clip(self, painter: QPainter, clip: Clip):
        r = self._get_clip_rect(clip)
        selected = (clip.id == self.selected_clip_id)

        base = QColor(clip.color)
        if selected:
            base = base.lighter(110)

        painter.setPen(QPen(base.darker(130), 1))
        painter.setBrush(QBrush(base.lighter(115) if selected else base))
        painter.drawRoundedRect(r, 4, 4)

        edge = base.darker(120)
        painter.setPen(QPen(edge, 2))
        painter.setBrush(QBrush(edge))
        painter.drawRect(int(r.left()), int(r.top() + 2), 4, int(r.height() - 4))
        painter.drawRect(int(r.right() - 4), int(r.top() + 2), 4, int(r.height() - 4))

        label_w = min(self.LABEL_WIDTH, r.width() * 0.4)
        painter.setPen(QPen(base.darker(140), 1))
        painter.drawLine(int(r.left() + label_w), int(r.top()), int(r.left() + label_w), int(r.bottom()))

        # Draw markers with labels
        for marker in clip.markers:
            mx = int(r.left() + self.ruler.sec_to_x(marker.time))
            if mx < int(r.left()) or mx > int(r.right()):
                continue
            painter.setPen(QPen(QColor("#FFFFFF"), 2))
            painter.drawLine(mx, int(r.top() + 4), mx, int(r.bottom() - 4))
            if marker.label:
                painter.setPen(Qt.GlobalColor.white)
                painter.setFont(QFont("Microsoft YaHei", 7))
                label_x = mx + 3
                label_y = int(r.top() + 12)
                painter.drawText(label_x, label_y, marker.label)

        painter.setPen(Qt.GlobalColor.white)
        painter.setFont(QFont("Microsoft YaHei", 8))
        name_text = clip.name[:6] + "..." if len(clip.name) > 6 else clip.name
        painter.drawText(int(r.left() + 4), int(r.top() + r.height() / 2 - 5), name_text)
        dur_text = f"{clip.duration:.2f}s"
        painter.drawText(int(r.left() + 4), int(r.top() + r.height() / 2 + 8), dur_text)

    def _draw_global_markers(self, painter: QPainter):
        """Draw global markers as small colored triangles in the ruler area."""
        for gm in self.global_markers:
            x = int(self.ruler.sec_to_x(gm.time))
            color = QColor(gm.color)
            painter.setPen(QPen(color, 1))
            painter.setBrush(QBrush(color))
            size = 8
            path = QPainterPath()
            path.moveTo(x - size, 0)
            path.lineTo(x + size, 0)
            path.lineTo(x, size)
            path.closeSubpath()
            painter.drawPath(path)
            if gm.label:
                painter.setPen(color)
                painter.setFont(QFont("Segoe UI", 7))
                painter.drawText(x - 20, size + 10, 40, 12, Qt.AlignmentFlag.AlignCenter, gm.label)

    def _draw_playhead(self, painter: QPainter):
        # Show playhead at playback_time when playing, or playback_end_time when stopped
        if self.is_playing:
            t = self.playback_time
        elif self.playback_end_time > 0:
            t = self.playback_end_time
        else:
            t = 0.0
        x = self.ruler.sec_to_x(t)
        painter.setPen(QPen(QColor("#FF2222"), 2))
        top_y = 0 if self.projection_mode else self.RULER_HEIGHT
        bottom_y = self.height()
        painter.drawLine(int(x), int(top_y), int(x), int(bottom_y))

    def mousePressEvent(self, event: QMouseEvent):
        x, y = event.pos().x(), event.pos().y()

        # In marker placement mode, click places a global marker
        if self._placing_marker:
            t = self.ruler.x_to_sec(x)
            t = max(0.0, t)
            marker = GlobalMarker(time=t, label=f"Marker {len(self.global_markers)+1}")
            self.global_markers.append(marker)
            self.global_markers.sort(key=lambda m: m.time)
            self._placing_marker = False
            self.global_marker_added.emit(marker)
            self.update()
            return

        # Seek: click on ruler area sets playback position
        if y <= self.RULER_HEIGHT:
            seek_time = self.ruler.x_to_sec(x)
            self.playback_time = max(0.0, seek_time)
            self.playback_end_time = 0.0
            self.update()
            return

        clip_id, edge = self._hit_test(x, y)

        if clip_id:
            self.selected_clip_id = clip_id
            self._dragging = True
            self._drag_clip_id = clip_id
            self._drag_mode = edge
            self._drag_start_x = x
            clip = next(c for c in self.clips if c.id == clip_id)
            self._drag_clip_start = clip.start
            self._drag_clip_duration = clip.duration
            self.clip_selected.emit(clip)
        else:
            if y > self.RULER_HEIGHT:
                track_idx = int((y - self.RULER_HEIGHT) / self.TRACK_HEIGHT)
                if 0 <= track_idx < self.TRACK_COUNT:
                    self._dragging = True
                    self._drag_clip_id = None
                    self._drag_mode = 'create'
                    self._drag_start_x = x
                    self._create_track_idx = track_idx

        self.update()

    def mouseMoveEvent(self, event: QMouseEvent):
        x, y = event.pos().x(), event.pos().y()

        if not self._dragging:
            clip_id, edge = self._hit_test(x, y)
            if edge in ('left', 'right'):
                self.setCursor(Qt.CursorShape.SizeHorCursor)
            elif clip_id:
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
            return

        if self._drag_mode == 'create':
            self.update()
            return

        if self._drag_clip_id is None:
            return

        clip = next(c for c in self.clips if c.id == self._drag_clip_id)
        dx = self.ruler.x_to_sec(x - self._drag_start_x)

        if self._drag_mode == 'body':
            clip.start = max(0.0, self._drag_clip_start + dx)
        elif self._drag_mode == 'left':
            new_start = max(0.0, self._drag_clip_start + dx)
            end = self._drag_clip_start + self._drag_clip_duration
            if new_start < end - 0.1:
                clip.start = new_start
                clip.duration = end - new_start
        elif self._drag_mode == 'right':
            new_duration = max(0.1, self._drag_clip_duration + dx)
            clip.duration = new_duration

        self.clip_moved.emit(clip)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent):
        if self._dragging and self._drag_mode == 'create':
            x = event.pos().x()
            start_sec = self.ruler.x_to_sec(min(self._drag_start_x, x))
            end_sec = self.ruler.x_to_sec(max(self._drag_start_x, x))
            duration = max(0.5, end_sec - start_sec)

            track_color = self.tracks[self._create_track_idx]["color"] if self.tracks else "#3C8CDC"
            clip = Clip(
                id=_next_id(),
                name=f"Clip{len(self.clips)+1}",
                duration=duration,
                track_idx=self._create_track_idx,
                start=start_sec,
                color=track_color
            )
            self.clips.append(clip)
            self.clip_created.emit(clip)

        self._dragging = False
        self._drag_clip_id = None
        self._drag_mode = None
        self.update()

    def wheelEvent(self, event: QWheelEvent):
        delta = event.angleDelta().y()
        self._wheel_accum += delta

        if abs(self._wheel_accum) >= 120:
            if self._wheel_accum > 0:
                self.ruler.zoom_in()
            else:
                self.ruler.zoom_out()
            self._wheel_accum = 0
            self.update()

    def contextMenuEvent(self, event: QContextMenuEvent):
        x, y = event.pos().x(), event.pos().y()
        clip_id, _ = self._hit_test(x, y)

        if clip_id:
            clip = next(c for c in self.clips if c.id == clip_id)
            self._show_clip_menu(clip, event.globalPos())
            return

        # Check if right-clicking near a global marker (within 8px)
        for gm in self.global_markers:
            mx = self.ruler.sec_to_x(gm.time)
            if abs(x - mx) <= 8:
                self._show_global_marker_menu(gm, event.globalPos())
                return

    def _show_global_marker_menu(self, gm: GlobalMarker, pos):
        menu = ContextMenu(self)
        rename_act = QAction("Rename", self)
        rename_act.triggered.connect(lambda: self._rename_global_marker(gm))
        menu.addAction(rename_act)
        delete_act = QAction("Delete", self)
        delete_act.triggered.connect(lambda: self._delete_global_marker(gm))
        menu.addAction(delete_act)
        menu.exec(pos)

    def _rename_global_marker(self, gm: GlobalMarker):
        from PyQt6.QtWidgets import QInputDialog
        new_label, ok = QInputDialog.getText(self, "Rename Marker", "Label:", text=gm.label)
        if ok:
            gm.label = new_label
            self._mark_dirty_notify()
            self.update()

    def _delete_global_marker(self, gm: GlobalMarker):
        self.global_markers.remove(gm)
        self._mark_dirty_notify()
        self.update()

    def _mark_dirty_notify(self):
        """Notify parent (EditorWindow) that data changed."""
        if hasattr(self, '_parent_dirty'):
            self._parent_dirty()

    def _show_clip_menu(self, clip: Clip, pos):
        menu = ContextMenu(self)

        edit_act = QAction("Edit", self)
        edit_act.triggered.connect(lambda: self._edit_clip(clip))
        menu.addAction(edit_act)

        add_marker_act = QAction("Add Marker", self)
        add_marker_act.triggered.connect(lambda: self._add_marker(clip))
        menu.addAction(add_marker_act)

        edit_markers_act = QAction("Edit Markers", self)
        edit_markers_act.triggered.connect(lambda: self._edit_markers(clip))
        menu.addAction(edit_markers_act)

        delete_act = QAction("Delete", self)
        delete_act.triggered.connect(lambda: self._delete_clip(clip))
        menu.addAction(delete_act)

        menu.exec(pos)

    def _edit_clip(self, clip: Clip):
        from PyQt6.QtWidgets import QInputDialog
        name, ok1 = QInputDialog.getText(self, "Edit Clip", "Name:", text=clip.name)
        if ok1:
            clip.name = name
        duration, ok2 = QInputDialog.getDouble(self, "Edit Clip", "Duration (s):",
                                               value=clip.duration, min=0.1, max=3600, decimals=2)
        if ok2:
            clip.duration = duration
        self.update()

    def _add_marker(self, clip: Clip):
        from PyQt6.QtWidgets import QInputDialog
        time_val, ok1 = QInputDialog.getDouble(
            self, "Add Marker", "Time (s from clip start):",
            value=0.0, min=0.0, max=clip.duration, decimals=3
        )
        if not ok1:
            return
        label, ok2 = QInputDialog.getText(self, "Add Marker", "Label (e.g., E, A, Q):", text="")
        if ok2:
            clip.markers.append(Marker(time_val, label))
            self.clip_moved.emit(clip)
            self.update()

    def _edit_markers(self, clip: Clip):
        from PyQt6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QDoubleSpinBox, QListWidget, QListWidgetItem

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Edit Markers - {clip.name}")
        dlg.setMinimumWidth(300)
        layout = QVBoxLayout(dlg)

        list_widget = QListWidget()
        marker_items = []

        for i, m in enumerate(clip.markers):
            item = QListWidgetItem(f"{m.time:.3f}s: {m.label}")
            list_widget.addItem(item)
            marker_items.append((i, m))

        layout.addWidget(list_widget)

        btn_layout = QHBoxLayout()
        delete_btn = QPushButton("Delete Selected")
        close_btn = QPushButton("Close")
        btn_layout.addWidget(delete_btn)
        btn_layout.addWidget(close_btn)
        layout.addLayout(btn_layout)

        def on_delete():
            row = list_widget.currentRow()
            if 0 <= row < len(clip.markers):
                clip.markers.pop(row)
                list_widget.takeItem(row)
                self.clip_moved.emit(clip)
                self.update()

        delete_btn.clicked.connect(on_delete)
        close_btn.clicked.connect(dlg.accept)

        dlg.exec()

    def _delete_clip(self, clip: Clip):
        self.clips.remove(clip)
        self.selected_clip_id = None
        self.clip_deleted.emit()
        self.update()


# ----------------------------------------------------------------------
# OverlayWidget - Screen-wide transparent border + text overlay
# ----------------------------------------------------------------------

class OverlayWidget(QWidget):
    """
    Transparent, frameless, always-on-top overlay.
    Draws a colored border around the screen and stacked text labels.
    """
    BORDER_WIDTH = 4

    def __init__(self, screen_rect):
        super().__init__()
        self._screen_rect = screen_rect
        self._border_color = QColor(0, 0, 0, 0)
        self._labels: list[tuple[str, QColor, int]] = []  # (text, color, font_size)

        # Frameless, transparent, always-on-top
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setGeometry(self._screen_rect)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_border(self, color: QColor):
        self._border_color = color
        self.update()

    def set_labels(self, labels: list[tuple[str, QColor, int]]):
        """Set text labels: list of (text, color, font_size_pt)."""
        self._labels = labels
        self.update()

    def clear(self):
        self._border_color = QColor(0, 0, 0, 0)
        self._labels = []
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect()

        # Draw border if color has alpha
        if self._border_color.alpha() > 0:
            pen = QPen(self._border_color, self.BORDER_WIDTH)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            inner = rect.adjusted(
                self.BORDER_WIDTH // 2, self.BORDER_WIDTH // 2,
                -self.BORDER_WIDTH // 2, -self.BORDER_WIDTH // 2
            )
            painter.drawRect(inner)

        # Draw stacked text labels
        x = rect.width() // 2  # center x
        y = int(rect.height() * 0.12)  # 12% from top
        line_h = 50

        for text, color, size in self._labels:
            font = QFont("Segoe UI", size, QFont.Weight.Bold)
            painter.setFont(font)
            painter.setPen(color)
            painter.drawText(x, y, text)
            y += line_h


class EditorWindow(QMainWindow):
    file_new = pyqtSignal()
    file_open_requested = pyqtSignal(str)

    def __init__(self, file_path: str | None = None):
        super().__init__()
        self.file_path = file_path
        self.dirty = False

        self.tracks = [
            {"name": "Track 1", "color": "#3C8CDC"},
            {"name": "Track 2", "color": "#DC3C3C"},
            {"name": "Track 3", "color": "#3CDC3C"},
            {"name": "Track 4", "color": "#DCDC3C"},
        ]
        self.track_labels: list[QLabel] = []

        self._setup_ui()
        self._setup_signals()

        self._apply_title()
        self.resize(1200, 700)

        if file_path:
            self._load_from(file_path)

    # ------------------------------------------------------------------
    # File operations
    # ------------------------------------------------------------------

    def _do_new(self):
        if self._maybe_save():
            self._reset()
            self._rebuild_track_panel()
            self._apply_title()

    def _do_open(self):
        if self._maybe_save():
            path, _ = QFileDialog.getOpenFileName(
                self, "Open", "",
                "DZ Files (*.dz);;All Files (*.*)"
            )
            if path:
                self._load_from(path)

    def _do_save(self):
        if self.file_path:
            self._save_to(self.file_path)
        else:
            self._do_save_as()

    def _do_save_as(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save As", "",
            "DZ Files (*.dz);;All Files (*.*)"
        )
        if path:
            if not path.endswith('.dz'):
                path += '.dz'
            self._save_to(path)

    def _maybe_save(self) -> bool:
        if not self.dirty:
            return True

        reply = QMessageBox.question(
            self, "Unsaved Changes",
            "Do you want to save changes before continuing?",
            QMessageBox.StandardButton.Save |
            QMessageBox.StandardButton.Discard |
            QMessageBox.StandardButton.Cancel
        )

        if reply == QMessageBox.StandardButton.Save:
            self._do_save()
            return True
        elif reply == QMessageBox.StandardButton.Discard:
            return True
        else:
            return False

    def _reset(self):
        """Reset data only; caller must rebuild UI."""
        global _ID_COUNTER
        _ID_COUNTER = 0

        self.file_path = None
        self.dirty = False

        self.tracks = [
            {"name": "Track 1", "color": "#3C8CDC"},
            {"name": "Track 2", "color": "#DC3C3C"},
            {"name": "Track 3", "color": "#3CDC3C"},
            {"name": "Track 4", "color": "#DCDC3C"},
        ]

        for lbl in self.track_labels:
            lbl.deleteLater()
        self.track_labels.clear()

        self.timeline.clips.clear()
        self.timeline.global_markers.clear()
        self.timeline.TRACK_COUNT = 4
        self.timeline.set_tracks(self.tracks)

    def _rebuild_track_panel(self):
        for lbl in self.track_labels:
            lbl.deleteLater()
        self.track_labels.clear()

        track_panel = self.findChild(QWidget, "track_panel")
        if track_panel:
            layout = track_panel.layout()
            while layout.count():
                item = layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()

            ruler_label = QLabel(" Timeline")
            ruler_label.setFixedHeight(TimelineWidget.RULER_HEIGHT)
            ruler_label.setStyleSheet(
                "background:#323232;color:#aaa;font-size:9pt;padding-left:4px;"
                "padding-top:0;padding-bottom:0;margin:0;border:none;"
            )
            layout.addWidget(ruler_label)

            for i, track in enumerate(self.tracks):
                lbl = QLabel(f" {track['name']}")
                lbl.setFixedHeight(TimelineWidget.TRACK_HEIGHT)
                lbl.setStyleSheet(
                    "background:#26262a;color:#ccc;font-size:9pt;"
                    "border-bottom:1px solid #444;border-left:4px solid " + track["color"] + ";"
                    "padding:0;margin:0;"
                )
                lbl.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                lbl.customContextMenuRequested.connect(
                    lambda pos, idx=i: self._show_track_menu(idx)
                )
                layout.insertWidget(i + 1, lbl)
                self.track_labels.append(lbl)

            add_btn = QPushButton("+ Add Track")
            add_btn.setFixedHeight(32)
            add_btn.setStyleSheet(
                "background:#3a3a40;color:#fff;border:none;font-size:9pt;"
                "border-top:1px solid #555;border-bottom:1px solid #555;"
            )
            add_btn.clicked.connect(self._add_track)
            layout.addWidget(add_btn)

            layout.addStretch()

    def _save_to(self, path: str):
        data = {
            "version": "1.0",
            "tracks": self.tracks,
            "clips": [
                {
                    "id": c.id,
                    "name": c.name,
                    "duration": c.duration,
                    "track_idx": c.track_idx,
                    "start": c.start,
                    "color": c.color,
                    "markers": [{"time": m.time, "label": m.label} for m in c.markers],
                }
                for c in self.timeline.clips
            ],
            "global_markers": [
                {"time": gm.time, "label": gm.label, "color": gm.color}
                for gm in self.timeline.global_markers
            ],
        }
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

        self.file_path = path
        self.dirty = False
        self._apply_title()
        self.status_bar.showMessage(f"Saved: {os.path.basename(path)}")

    def _load_from(self, path: str):
        global _ID_COUNTER
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception as e:
            QMessageBox.critical(self, "Open Failed", f"Cannot open file:\n{e}")
            return

        self._reset()

        self.tracks = data.get("tracks", self.tracks)

        max_id = 0
        self.timeline.clips = []
        for cdata in data.get("clips", []):
            markers = [Marker(m["time"], m.get("label", "")) for m in cdata.get("markers", [])]
            clip = Clip(
                id=cdata["id"],
                name=cdata["name"],
                duration=cdata["duration"],
                track_idx=cdata["track_idx"],
                start=cdata["start"],
                color=cdata.get("color", "#3C8CDC"),
                markers=markers,
            )
            self.timeline.clips.append(clip)
            if clip.id > max_id:
                max_id = clip.id
        _ID_COUNTER = max_id

        # Load global markers
        self.timeline.global_markers = []
        for gmdata in data.get("global_markers", []):
            gm = GlobalMarker(
                time=gmdata["time"],
                label=gmdata.get("label", ""),
                color=gmdata.get("color", "#FFFFFF"),
            )
            self.timeline.global_markers.append(gm)

        self.timeline.TRACK_COUNT = len(self.tracks)
        self.timeline.set_tracks(self.tracks)
        self._rebuild_track_panel()

        self.file_path = path
        self.dirty = False
        self._apply_title()
        self.status_bar.showMessage(f"Opened: {os.path.basename(path)}")

    def _apply_title(self):
        name = os.path.basename(self.file_path) if self.file_path else "Untitled"
        mark = " *" if self.dirty else ""
        self.setWindowTitle(f"Elpjkit - {name}{mark}")

    def _mark_dirty(self):
        self.dirty = True
        self._apply_title()

    # ------------------------------------------------------------------
    # UI setup
    # ------------------------------------------------------------------

    def _setup_ui(self):
        menubar = QMenuBar(self)
        self.setMenuBar(menubar)
        menu_file = QMenu("File", self)
        menubar.addMenu(menu_file)

        new_act = QAction("New", self)
        new_act.setShortcut("Ctrl+N")
        new_act.triggered.connect(self._do_new)
        menu_file.addAction(new_act)

        open_act = QAction("Open...", self)
        open_act.setShortcut("Ctrl+O")
        open_act.triggered.connect(self._do_open)
        menu_file.addAction(open_act)

        menu_file.addSeparator()

        save_act = QAction("Save", self)
        save_act.setShortcut("Ctrl+S")
        save_act.triggered.connect(self._do_save)
        menu_file.addAction(save_act)

        save_as_act = QAction("Save As...", self)
        save_as_act.setShortcut("Ctrl+Shift+S")
        save_as_act.triggered.connect(self._do_save_as)
        menu_file.addAction(save_as_act)

        menu_file.addSeparator()

        exit_act = QAction("Exit", self)
        exit_act.setShortcut("Alt+F4")
        exit_act.triggered.connect(self.close)
        menu_file.addAction(exit_act)

        menu_proj = QMenu("Projection", self)
        menubar.addMenu(menu_proj)

        self._proj_act = QAction("Start Projection", self)
        self._proj_act.setCheckable(True)
        self._proj_act.setShortcut("Ctrl+Shift+P")
        self._proj_act.triggered.connect(self._toggle_projection)
        menu_proj.addAction(self._proj_act)

        menu_play = QMenu("Playback", self)
        menubar.addMenu(menu_play)

        self._play_act = QAction("Play", self)
        self._play_act.setShortcut("Space")
        self._play_act.triggered.connect(self._toggle_playback)
        menu_play.addAction(self._play_act)

        stop_act = QAction("Stop", self)
        stop_act.triggered.connect(self._stop_playback)
        menu_play.addAction(stop_act)

        menu_play.addSeparator()

        self._once_act = QAction("Play Once", self)
        self._once_act.setCheckable(True)
        self._once_act.setChecked(False)
        self._once_act.triggered.connect(lambda checked: self._set_play_mode(checked, False))
        menu_play.addAction(self._once_act)

        self._loop_act = QAction("Loop", self)
        self._loop_act.setCheckable(True)
        self._loop_act.setChecked(True)
        self._loop_act.triggered.connect(lambda checked: self._set_play_mode(checked, True))
        menu_play.addAction(self._loop_act)

        menu_play.addSeparator()

        self._add_marker_act = QAction("Add Global Marker", self)
        self._add_marker_act.setCheckable(True)
        self._add_marker_act.setShortcut("M")
        self._add_marker_act.triggered.connect(self._toggle_marker_placement)
        menu_play.addAction(self._add_marker_act)

        central = QWidget()
        self.setCentralWidget(central)
        hbox = QHBoxLayout()
        hbox.setContentsMargins(0, 0, 0, 0)
        hbox.setSpacing(0)
        central.setLayout(hbox)

        track_panel = QWidget()
        track_panel.setObjectName("track_panel")
        track_panel.setFixedWidth(120)
        tv_layout = QVBoxLayout()
        tv_layout.setContentsMargins(0, 0, 0, 0)
        tv_layout.setSpacing(0)
        track_panel.setLayout(tv_layout)

        self._ruler_label = QLabel(" Timeline")
        self._ruler_label.setFixedHeight(TimelineWidget.RULER_HEIGHT)
        self._ruler_label.setStyleSheet(
            "background:#323232;color:#aaa;font-size:9pt;padding-left:4px;"
            "padding-top:0;padding-bottom:0;margin:0;border:none;"
        )
        tv_layout.addWidget(self._ruler_label)

        for i, track in enumerate(self.tracks):
            lbl = QLabel(f" {track['name']}")
            lbl.setFixedHeight(TimelineWidget.TRACK_HEIGHT)
            lbl.setStyleSheet(
                "background:#26262a;color:#ccc;font-size:9pt;"
                "border-bottom:1px solid #444;border-left:4px solid " + track["color"] + ";"
                "padding:0;margin:0;"
            )
            lbl.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            lbl.customContextMenuRequested.connect(
                lambda pos, idx=i: self._show_track_menu(idx)
            )
            tv_layout.addWidget(lbl)
            self.track_labels.append(lbl)

        self._add_track_btn = QPushButton("+ Add Track")
        self._add_track_btn.setFixedHeight(32)
        self._add_track_btn.setStyleSheet(
            "background:#3a3a40;color:#fff;border:none;font-size:9pt;"
            "border-top:1px solid #555;border-bottom:1px solid #555;"
        )
        self._add_track_btn.clicked.connect(self._add_track)
        tv_layout.addWidget(self._add_track_btn)

        # Close button for projection mode (hidden until projection starts)
        self._proj_close_btn = QPushButton("X Close")
        self._proj_close_btn.setFixedHeight(28)
        self._proj_close_btn.setStyleSheet(
            "background:#aa2222;color:#fff;border:none;font-size:8pt;"
            "border-top:1px solid #cc4444;"
        )
        self._proj_close_btn.clicked.connect(lambda: self._toggle_projection(False))
        self._proj_close_btn.hide()
        tv_layout.addWidget(self._proj_close_btn)

        tv_layout.addStretch()
        hbox.addWidget(track_panel)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)

        self.timeline = TimelineWidget()
        self.timeline.set_tracks(self.tracks)
        scroll.setWidget(self.timeline)
        hbox.addWidget(scroll, 1)

        self.status_bar = QStatusBar(self)
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage(
            "Ready | Ctrl+N New | Ctrl+O Open | Ctrl+S Save | "
            "Drag track to create clip | Right-click clip to edit/delete"
        )

        # Overlay widget (transparent, always-on-top, draws border + text)
        app = QApplication.instance()
        screen = app.primaryScreen().geometry() if app.primaryScreen() else None
        if screen:
            self._overlay = OverlayWidget(screen)
            self._overlay.hide()
        # Overlay trigger state
        self._active_overlay_labels: list = []
        self._active_overlay_border = QColor(0, 0, 0, 0)
        self._overlay_play_cycle: set = set()
        self._overlay_expires: dict = {}
        # Wire timeline dirty callback
        self.timeline._parent_dirty = self._mark_dirty

    def _setup_signals(self):
        self.timeline.clip_created.connect(lambda c: self.status_bar.showMessage(f"Created: {c.name}"))
        self.timeline.clip_selected.connect(lambda c: self.status_bar.showMessage(f"Selected: {c.name}"))
        self.timeline.clip_moved.connect(lambda c: self.status_bar.showMessage(f"Moved: {c.name}"))

        self.timeline.clip_created.connect(lambda _: self._mark_dirty())
        self.timeline.clip_deleted.connect(self._mark_dirty)
        self.timeline.clip_moved.connect(lambda _: self._mark_dirty())
        self.timeline.global_marker_added.connect(self._on_global_marker_added)

    def _on_global_marker_added(self, marker: GlobalMarker):
        self._add_marker_act.setChecked(False)
        self._mark_dirty()
        self.status_bar.showMessage(f"Global marker added at {self._fmt_time(marker.time)}: {marker.label}")

    def keyPressEvent(self, event):
        # ESC cancels marker placement mode
        if event.key() == 0x01000012:  # Qt.Key_Escape
            if self.timeline._placing_marker:
                self.timeline._placing_marker = False
                self._add_marker_act.setChecked(False)
                self.status_bar.showMessage("Marker placement cancelled")
                return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        if self._maybe_save():
            if hasattr(self, '_overlay') and self._overlay:
                self._overlay.hide()
            event.accept()
        else:
            event.ignore()

    # ------------------------------------------------------------------
    # Track actions
    # ------------------------------------------------------------------

    def _show_track_menu(self, track_idx: int):
        menu = ContextMenu(self)

        rename_act = QAction("Rename", self)
        rename_act.triggered.connect(lambda: self._rename_track(track_idx))
        menu.addAction(rename_act)

        color_act = QAction("Change Color", self)
        color_act.triggered.connect(lambda: self._change_track_color(track_idx))
        menu.addAction(color_act)

        if len(self.tracks) > 1:
            delete_act = QAction("Delete Track", self)
            delete_act.triggered.connect(lambda: self._delete_track(track_idx))
            menu.addAction(delete_act)

        menu.exec(QCursor.pos())

    def _rename_track(self, track_idx: int):
        from PyQt6.QtWidgets import QInputDialog
        old_name = self.tracks[track_idx]["name"]
        new_name, ok = QInputDialog.getText(self, "Rename Track", "New name:", text=old_name)
        if ok and new_name.strip():
            self.tracks[track_idx]["name"] = new_name.strip()
            self.track_labels[track_idx].setText(f" {new_name.strip()}")
            self._mark_dirty()
            self.status_bar.showMessage(f"Renamed to: {new_name.strip()}")

    def _change_track_color(self, track_idx: int):
        from PyQt6.QtWidgets import QColorDialog
        color = QColorDialog.getColor(parent=self)
        if color.isValid():
            self.tracks[track_idx]["color"] = color.name()
            self.track_labels[track_idx].setStyleSheet(
                "background:#26262a;color:#ccc;font-size:9pt;"
                "border-bottom:1px solid #444;border-left:4px solid " + color.name() + ";"
                "padding:0;margin:0;"
            )
            self._mark_dirty()
            self.status_bar.showMessage("Color updated")

    def _delete_track(self, track_idx: int):
        reply = QMessageBox.question(
            self, "Delete Track",
            f"Delete {self.tracks[track_idx]['name']}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.timeline.clips = [c for c in self.timeline.clips if c.track_idx != track_idx]
            for c in self.timeline.clips:
                if c.track_idx > track_idx:
                    c.track_idx -= 1
            self.tracks.pop(track_idx)
            lbl = self.track_labels.pop(track_idx)
            lbl.deleteLater()
            self.timeline.TRACK_COUNT = len(self.tracks)
            self.timeline.update()
            self._mark_dirty()
            self.status_bar.showMessage("Track deleted")

    def _add_track(self):
        track_name = f"Track {len(self.tracks) + 1}"
        self.tracks.append({"name": track_name, "color": "#888888"})

        lbl = QLabel(f" {track_name}")
        lbl.setFixedHeight(TimelineWidget.TRACK_HEIGHT)
        lbl.setStyleSheet(
            "background:#26262a;color:#ccc;font-size:9pt;"
            "border-bottom:1px solid #444;border-left:4px solid #888888;"
            "padding:0;margin:0;"
        )
        lbl.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        lbl.customContextMenuRequested.connect(
            lambda pos, idx=len(self.tracks) - 1: self._show_track_menu(idx)
        )

        track_panel = self.findChild(QWidget, "track_panel")
        layout = track_panel.layout()
        # Insert before "+ Add Track" button (before stretch and button)
        layout.insertWidget(layout.count() - 2, lbl)
        self.track_labels.append(lbl)

        self.timeline.TRACK_COUNT = len(self.tracks)
        self.timeline.setMinimumHeight(
            self.timeline.RULER_HEIGHT + self.timeline.TRACK_HEIGHT * self.timeline.TRACK_COUNT
        )
        self.timeline.update()
        self._mark_dirty()
        self.status_bar.showMessage(f"Added: {track_name}")

    # ------------------------------------------------------------------
    # Playback
    # ------------------------------------------------------------------

    def _toggle_playback(self):
        if self.timeline.is_playing:
            self._stop_playback()
        else:
            self._start_playback()

    def _start_playback(self):
        if self.timeline.is_playing:
            return
        self.timeline.is_playing = True
        if not hasattr(self, '_playback_timer') or self._playback_timer is None:
            self._playback_timer = QTimer(self)
            self._playback_timer.timeout.connect(self._tick_playback)
        self._playback_timer.start(33)
        self._play_act.setText("Pause")
        self.status_bar.showMessage(f"Playing... {self._fmt_time(self.timeline.playback_time)}")

    def _stop_playback(self):
        self.timeline.is_playing = False
        if hasattr(self, '_playback_timer') and self._playback_timer:
            self._playback_timer.stop()
        self._play_act.setText("Play")
        # Clear overlay state completely
        self._active_overlay_labels = []
        self._active_overlay_border = QColor(0, 0, 0, 0)
        self._overlay_play_cycle = set()
        self._overlay_expires = {}
        if hasattr(self, '_overlay') and self._overlay:
            self._overlay.clear()
            self._overlay.hide()
        self.status_bar.showMessage(f"Stopped at {self._fmt_time(self.timeline.playback_time)}")

    def _set_play_mode(self, checked: bool, is_loop: bool):
        if is_loop:
            self.timeline.loop_mode = checked
            if checked:
                self._once_act.setChecked(False)
        else:
            self.timeline.loop_mode = not checked
            if not checked:
                self._loop_act.setChecked(False)

    def _toggle_marker_placement(self, enabled: bool):
        self.timeline._placing_marker = enabled
        if enabled:
            self.status_bar.showMessage("Click on the timeline to place a global marker (Esc to cancel)")
        else:
            self.status_bar.showMessage("Marker placement cancelled")

    def _tick_playback(self):
        tl = self.timeline
        prev_time = tl.playback_time
        tl.playback_time += 0.033
        if tl.clips:
            max_time = max(c.start + c.duration for c in tl.clips)
        else:
            max_time = 60.0
        if tl.playback_time >= max_time:
            tl.playback_end_time = max_time
            if tl.loop_mode:
                tl.playback_time = 0.0
                self._overlay_play_cycle = set()
                self._overlay_expires = {}
            else:
                tl.playback_time = max_time
                self._stop_playback()
                return
        tl.update()

        # Overlay triggers
        self._update_overlay_triggers(prev_time, tl.playback_time)
        self._refresh_overlay()
        self.status_bar.showMessage(f"Playing... {self._fmt_time(tl.playback_time)}")

    def _update_overlay_triggers(self, prev_t: float, curr_t: float):
        """Check if we've crossed any clip start or marker time and trigger overlay.
        Stores active overlays in _overlay_expires: key -> (text, color_str, font_size, expiry_time)
        """
        now = self.timeline.playback_time

        # Expire old overlays first (use small epsilon for float safety)
        expired_keys = [k for k, info in list(self._overlay_expires.items()) if now >= info[3] - 0.005]
        for k in expired_keys:
            del self._overlay_expires[k]
            self._overlay_play_cycle.discard(k)

        # Track new triggers
        for clip in self.timeline.clips:
            trigger_key = f"clip_{clip.id}"
            if prev_t <= clip.start <= curr_t and trigger_key not in self._overlay_play_cycle:
                self._overlay_play_cycle.add(trigger_key)
                track_info = self.timeline.tracks[clip.track_idx] if clip.track_idx < len(self.timeline.tracks) else {"color": "#3C8CDC"}
                color_str = track_info.get("color", "#3C8CDC")
                text = f"It's {clip.name} time, use {clip.name}!"
                self._overlay_expires[trigger_key] = (text, color_str, 42, clip.end())

        for clip in self.timeline.clips:
            track_info = self.timeline.tracks[clip.track_idx] if clip.track_idx < len(self.timeline.tracks) else {"color": "#3C8CDC"}
            color_str = track_info.get("color", "#3C8CDC")
            for m in clip.markers:
                m_abs = clip.start + m.time
                trigger_key = f"m_{clip.id}_{m.time}"
                if prev_t <= m_abs <= curr_t and trigger_key not in self._overlay_play_cycle:
                    self._overlay_play_cycle.add(trigger_key)
                    label = m.label if m.label else clip.name
                    text = f"{clip.name}, use {label}!"
                    self._overlay_expires[trigger_key] = (text, color_str, 28, now + 0.5)

        for gm in self.timeline.global_markers:
            trigger_key = f"gm_{gm.time}"
            if prev_t <= gm.time <= curr_t and trigger_key not in self._overlay_play_cycle:
                self._overlay_play_cycle.add(trigger_key)
                text = f"{gm.label}!"
                self._overlay_expires[trigger_key] = (text, gm.color, 36, now + 2.0)

        # Build current label list from remaining (non-expired) overlays
        curr_labels: list[tuple[str, QColor, int]] = []
        for key, (text, color_str, size, _) in self._overlay_expires.items():
            curr_labels.append((text, QColor(color_str), size))

        # Border: take color from the first remaining active label (keeps showing while any overlay is active)
        if curr_labels:
            self._active_overlay_border = curr_labels[0][1]
        else:
            self._active_overlay_border = QColor(0, 0, 0, 0)

        self._active_overlay_labels = curr_labels

    def _refresh_overlay(self):
        """Update the overlay widget with current active labels and border."""
        if not hasattr(self, '_overlay') or self._overlay is None:
            return
        labels = getattr(self, '_active_overlay_labels', [])
        border = getattr(self, '_active_overlay_border', QColor(0, 0, 0, 0))
        if labels or border.alpha() > 0:
            self._overlay.set_border(border)
            self._overlay.set_labels(labels)
            self._overlay.show()
            self._overlay.raise_()
        else:
            self._overlay.clear()
            self._overlay.hide()

    def _fmt_time(self, sec: float) -> str:
        if sec >= 60:
            m = int(sec // 60)
            s = sec - m * 60
            return f"{m}:{s:06.3f}"
        return f"{sec:.3f}s"

    def _toggle_projection(self, enabled: bool):
        if enabled:
            self._proj_act.setText("Stop Projection")
            self._normal_geometry = self.geometry()
            self._normal_flags = self.windowFlags()
            self.menuBar().hide()
            self.statusBar().hide()
            self.setWindowOpacity(0.75)
            # Show track panel (labels) in projection
            track_panel = self.findChild(QWidget, "track_panel")
            if track_panel:
                track_panel.setFixedWidth(100)
                track_panel.show()
            # Show/hide buttons in track panel
            if hasattr(self, '_proj_close_btn') and self._proj_close_btn:
                self._proj_close_btn.show()
            if hasattr(self, '_add_track_btn') and self._add_track_btn:
                self._add_track_btn.hide()
            # Enable projection mode on timeline (keep ruler, transparent bg below tracks)
            self.timeline.projection_mode = True
            self.timeline.update()
            # Calculate exact height: ruler + tracks only (no bottom blank)
            ruler_h = TimelineWidget.RULER_HEIGHT
            track_h = TimelineWidget.TRACK_HEIGHT
            h = ruler_h + track_h * len(self.tracks)
            screen = QApplication.primaryScreen().geometry()
            w = int(screen.width() * 0.6)
            x = 20
            y = screen.height() - h - 60
            self.setGeometry(x, y, w, h)
            flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            self.setWindowFlags(flags)
            self.show()
        else:
            self._proj_act.setText("Start Projection")
            self.menuBar().show()
            self.statusBar().show()
            self.setWindowOpacity(1.0)
            # Restore track panel
            track_panel = self.findChild(QWidget, "track_panel")
            if track_panel:
                track_panel.setFixedWidth(120)
                track_panel.show()
            # Show/hide buttons
            if hasattr(self, '_proj_close_btn') and self._proj_close_btn:
                self._proj_close_btn.hide()
            if hasattr(self, '_add_track_btn') and self._add_track_btn:
                self._add_track_btn.show()
            # Disable projection mode
            self.timeline.projection_mode = False
            self.timeline.update()
            if hasattr(self, '_normal_geometry'):
                self.setGeometry(self._normal_geometry)
            self.setWindowFlags(self._normal_flags)
            self.show()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    win = EditorWindow()
    win.show()
    sys.exit(app.exec())
