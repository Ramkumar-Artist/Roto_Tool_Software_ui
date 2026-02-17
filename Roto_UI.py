import sys
import os
import cv2

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget,
    QGraphicsView, QGraphicsScene, QGraphicsTextItem,
    QPushButton, QSlider, QLabel,
    QToolBar, QTextEdit, QListWidget,
    QListWidgetItem, QDockWidget,
    QHBoxLayout, QFileDialog
)
from PySide6.QtCore import Qt, Signal, QTimer, QSize
from PySide6.QtGui import QImage, QPixmap, QIcon, QFont


# -----------------------------
# Viewer Widget (SAFE HUD)
# -----------------------------
class MovieViewer(QGraphicsView):
    doubleClicked = Signal()

    def __init__(self):
        super().__init__()
        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)

        self.pixmap_item = None
        self.zoom_factor = 1.0
        self._panning = False
        self._pan_start = None

        self.setAlignment(Qt.AlignCenter)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorUnderMouse)

        # HUD (persistent – never deleted)
        self.hud = QGraphicsTextItem()
        self.hud.setFont(QFont("Consolas", 10))
        self.hud.setDefaultTextColor(Qt.white)
        self.hud.setZValue(1000)
        self.scene.addItem(self.hud)

        info = QGraphicsTextItem("Double-click to import video")
        info.setDefaultTextColor(Qt.gray)
        self.scene.addItem(info)

    def mouseDoubleClickEvent(self, event):
        self.doubleClicked.emit()
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event):
        factor = 1.25 if event.angleDelta().y() > 0 else 0.8
        self.scale(factor, factor)
        self.zoom_factor *= factor
        self.update_hud()

    def mousePressEvent(self, event):
        if event.button() == Qt.MiddleButton:
            self._panning = True
            self._pan_start = event.pos()
            self.setCursor(Qt.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._panning:
            delta = event.pos() - self._pan_start
            self._pan_start = event.pos()
            self.translate(delta.x(), delta.y())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MiddleButton:
            self._panning = False
            self.setCursor(Qt.ArrowCursor)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F:
            self.fit_to_view()
        super().keyPressEvent(event)

    def fit_to_view(self):
        if self.pixmap_item:
            self.resetTransform()
            self.fitInView(self.pixmap_item.boundingRect(), Qt.KeepAspectRatio)
            self.zoom_factor = 1.0
            self.update_hud()

    def show_frame(self, frame, frame_no):
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        h, w, ch = rgb.shape
        img = QImage(rgb.data, w, h, ch * w, QImage.Format_RGB888)
        pix = QPixmap.fromImage(img)

        if self.pixmap_item is None:
            self.pixmap_item = self.scene.addPixmap(pix)
            self.fit_to_view()
        else:
            self.pixmap_item.setPixmap(pix)

        self.hud.setPlainText(
            f"Zoom: {int(self.zoom_factor * 100)} %\nFrame: {frame_no}"
        )
        self.hud.setPos(self.mapToScene(10, 10))
        self.setSceneRect(self.pixmap_item.boundingRect())

    def update_hud(self):
        text = self.hud.toPlainText()
        if text:
            lines = text.split("\n")
            lines[0] = f"Zoom: {int(self.zoom_factor * 100)} %"
            self.hud.setPlainText("\n".join(lines))


# -----------------------------
# Project Panel (Ctrl + Wheel zoom)
# -----------------------------
class ProjectListWidget(QListWidget):
    def __init__(self):
        super().__init__()
        self.thumb = 120
        self.setIconSize(QSize(self.thumb, int(self.thumb * 0.6)))

    def wheelEvent(self, event):
        if QApplication.keyboardModifiers() == Qt.ControlModifier:
            self.thumb += 10 if event.angleDelta().y() > 0 else -10
            self.thumb = max(40, min(300, self.thumb))
            self.setIconSize(QSize(self.thumb, int(self.thumb * 0.6)))
            event.accept()
        else:
            super().wheelEvent(event)


# -----------------------------
# Console
# -----------------------------
class Console(QTextEdit):
    def __init__(self):
        super().__init__()
        self.setReadOnly(True)

    def write(self, text):
        self.append(text.rstrip())

    def flush(self):
        pass


# -----------------------------
# Main Window
# -----------------------------
class RotoMainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Roto App")
        self.resize(1920, 1080)

        self.cap = None
        self.video_db = {}
        self.cache = {}
        self.frame = 0
        self.total = 0
        self.fps = 24

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.play_step)

        self.create_menu()
        self.create_toolbar()
        self.create_docks()
        self.apply_theme()

    def create_menu(self):
        self.menuBar().addMenu("File").addAction("Import Video...", self.import_video)

    def create_toolbar(self):
        tb = QToolBar("Tools", self)
        self.addToolBar(tb)
        tb.addAction("Select")
        tb.addAction("Draw")
        tb.addAction("Erase")

    def create_docks(self):
        def dock(title, widget):
            d = QDockWidget(title, self)
            d.setWidget(widget)
            return d

        # Left
        self.info = QTextEdit(readOnly=True)
        self.project = ProjectListWidget()
        self.project.itemClicked.connect(self.update_info)
        self.project.itemDoubleClicked.connect(self.load_from_project)

        info_d = dock("Info", self.info)
        proj_d = dock("Project", self.project)
        self.addDockWidget(Qt.LeftDockWidgetArea, info_d)
        self.splitDockWidget(info_d, proj_d, Qt.Vertical)

        # Viewer
        self.viewer = MovieViewer()
        self.viewer.doubleClicked.connect(self.import_video)
        view_d = dock("Viewer", self.viewer)

        # Timeline
        timeline = QWidget()
        l = QHBoxLayout(timeline)

        self.btn_prev = QPushButton("◀")
        self.btn_play = QPushButton("▶")
        self.btn_next = QPushButton("▶▶")
        self.slider = QSlider(Qt.Horizontal)
        self.label = QLabel("Frame: 0")

        self.btn_prev.clicked.connect(self.prev_frame)
        self.btn_next.clicked.connect(self.next_frame)
        self.btn_play.clicked.connect(self.toggle_play)
        self.slider.sliderMoved.connect(self.seek)

        l.addWidget(self.btn_prev)
        l.addWidget(self.btn_play)
        l.addWidget(self.btn_next)
        l.addWidget(self.slider, 1)
        l.addWidget(self.label)

        time_d = dock("Timeline", timeline)

        # Layer
        layer = QListWidget()
        layer.addItems(["BG", "FG", "Roto"])
        layer_d = dock("Layer Panel", layer)

        self.addDockWidget(Qt.RightDockWidgetArea, view_d)
        self.splitDockWidget(view_d, time_d, Qt.Vertical)
        self.splitDockWidget(time_d, layer_d, Qt.Vertical)

        # Console
        self.console = Console()
        sys.stdout = self.console
        self.addDockWidget(Qt.BottomDockWidgetArea, dock("Console", self.console))

    # ---------------- Playback ----------------
    def import_video(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import Video", "", "Video Files (*.mov *.mp4 *.avi)"
        )
        if not path:
            return

        cap = cv2.VideoCapture(path)
        ok, frame = cap.read()
        if not ok:
            return

        thumb = cv2.resize(frame, (120, 70))
        rgb = cv2.cvtColor(thumb, cv2.COLOR_BGR2RGB)
        img = QImage(rgb.data, 120, 70, 360, QImage.Format_RGB888)

        item = QListWidgetItem(QIcon(QPixmap.fromImage(img)), os.path.basename(path))
        item.setData(Qt.UserRole, path)
        self.project.addItem(item)

        self.video_db[path] = cap
        print("Imported:", path)
        self.load_video(path)

    def load_video(self, path):
        self.cap = self.video_db[path]
        self.cache.clear()
        self.total = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 24
        self.frame = 0

        self.slider.blockSignals(True)
        self.slider.setRange(0, self.total - 1)
        self.slider.setValue(0)
        self.slider.blockSignals(False)

        self.show_frame()

    def get_frame(self, f):
        if f in self.cache:
            return self.cache[f]
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, f)
        ok, frame = self.cap.read()
        if ok:
            self.cache[f] = frame
            return frame
        return None

    def show_frame(self):
        frame = self.get_frame(self.frame)
        if frame is not None:
            self.viewer.show_frame(frame, self.frame)
            self.slider.setValue(self.frame)
            self.label.setText(f"Frame: {self.frame}")

    def next_frame(self):
        if self.frame < self.total - 1:
            self.frame += 1
            self.show_frame()

    def prev_frame(self):
        if self.frame > 0:
            self.frame -= 1
            self.show_frame()

    def seek(self, f):
        self.frame = f
        self.show_frame()

    def toggle_play(self):
        if self.timer.isActive():
            self.timer.stop()
            self.btn_play.setText("▶")
        else:
            self.timer.start(int(1000 / self.fps))
            self.btn_play.setText("⏸")

    def play_step(self):
        if self.frame >= self.total - 1:
            self.toggle_play()
            return
        self.frame += 1
        self.show_frame()

    def update_info(self, item):
        cap = self.video_db[item.data(Qt.UserRole)]
        self.info.setText(
            f"Resolution: {int(cap.get(3))}x{int(cap.get(4))}\n"
            f"FPS: {cap.get(5)}\n"
            f"Frames: {int(cap.get(7))}"
        )

    def load_from_project(self, item):
        self.load_video(item.data(Qt.UserRole))

    def apply_theme(self):
        self.setStyleSheet("""
        QDockWidget::title { background:#333; padding:4px; }
        QWidget { background:#2b2b2b; color:#ddd; }
        QGraphicsView { background:#1e1e1e; }
        QListWidget, QTextEdit { background:#252525; }
        """)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    win = RotoMainWindow()
    win.show()
    sys.exit(app.exec())
