from PySide6.QtCore import Qt, QTimer, QRect, QPoint
from PySide6.QtGui import QPainter, QColor, QFontMetrics, QPainterPath, QFont
from PySide6.QtWidgets import QWidget, QApplication, QMenu

from models.data_manager import DataManager
from ui.detail_dialog import DetailDialog
from utils.config import AppConfig


CARD_HEIGHT = 40
CARD_GAP = 16
CARD_PADDING_X = 16
BAR_HEIGHT = 60
DEFAULT_WIDTH = 560
RESIZE_MARGIN = 8
MIN_WIDTH = 240
MIN_HEIGHT = 44

# 星级 -> 卡片颜色，数字越大越重要，颜色也更醒目/更"警示"
DEFAULT_PRIORITY_COLORS = {
    "1": "#4A90D9",  # 蓝色
    "2": "#3FB88F",  # 青绿色
    "3": "#E8A33D",  # 橙色
    "4": "#E0703D",  # 深橙色
    "5": "#D9434E",  # 红色
}


class TickerWindow(QWidget):
    """
    桌面悬浮滚动条：
    - 无边框、置顶、半透明背景
    - 卡片一张一张从右向左滚动
    - 鼠标悬停暂停，移开继续滚动
    - 双击某张卡片弹出详情
    - 可拖动到桌面任意位置
    - 外观 (字体/颜色/透明度) 和行为 (置顶/悬停暂停) 都从 config 读取
    """

    def __init__(self, config=None):
        super().__init__()

        self.config = config or AppConfig()

        self.manager = DataManager()
        self.speed = self.config.get("scroll_speed", 2)
        self.offset = 0.0
        self.paused = False
        self._drag_offset = None
        self._pause_on_hover = self.config.get("pause_on_hover", True)
        self._hovering = False

        # 缩放相关状态
        self._resizing = False
        self._resize_edge = None
        self._resize_start_geo = None
        self._resize_start_mouse = None

        # 每次绘制时记录每张卡片当前的屏幕位置，用来判断双击点到了哪一张
        self._card_rects = []  # list of (QRect, item)
        self._sequence = []  # 按优先级加权、跳过已完成后的滚动播放序列

        self._restore_geometry()
        self._apply_window_flags()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._on_tick)
        self.timer.start(16)  # 约 60 FPS

        self.setMouseTracking(True)

        self._rebuild_sequence()

    # ---------- 位置 / 大小 / 窗口标志 ----------

    def _restore_geometry(self):
        """优先使用上次保存的位置和大小，没有则用默认值。"""
        x = self.config.get("ticker_x")
        y = self.config.get("ticker_y")
        w = self.config.get("ticker_width") or DEFAULT_WIDTH
        h = self.config.get("ticker_height") or BAR_HEIGHT

        self.resize(max(w, MIN_WIDTH), max(h, MIN_HEIGHT))

        if x is not None and y is not None:
            self.move(x, y)
        else:
            self._move_to_default_position()

    def _save_geometry(self):
        self.config.update(
            ticker_x=self.x(),
            ticker_y=self.y(),
            ticker_width=self.width(),
            ticker_height=self.height(),
        )

    def _apply_window_flags(self):
        flags = Qt.FramelessWindowHint | Qt.Tool
        if self.config.get("always_on_top", True):
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground)

    def _move_to_default_position(self):
        screen = QApplication.primaryScreen().availableGeometry()
        x = screen.x() + (screen.width() - self.width()) // 2
        y = screen.y() + screen.height() - self.height() - 40
        self.move(x, y)

    # ---------- 数据 ----------

    def refresh_data(self):
        """当主窗口新增/删除数据后调用，让滚动条同步最新内容。"""
        self.manager.load()
        self._rebuild_sequence()

    def _rebuild_sequence(self):
        """
        滚动播放顺序：每条只出现一次（不再按优先级重复），
        已完成的条目直接跳过，不出现在悬浮条里。
        重要性改用卡片颜色区分，见 paintEvent。
        """
        self._sequence = [i for i in self.manager.items if not i.completed]
        self.offset = 0.0

    def apply_settings(self):
        """设置窗口保存后调用，让悬浮条立即应用新的外观/行为设置。"""
        self.speed = self.config.get("scroll_speed", self.speed)
        self._pause_on_hover = self.config.get("pause_on_hover", True)
        was_visible = self.isVisible()
        self._apply_window_flags()
        if was_visible:
            self.show()
        self.update()

    # ---------- 滚动动画 ----------

    def _on_tick(self):
        if self.paused or not self._sequence:
            return
        self.offset += self.speed
        self.update()

    def enterEvent(self, event):
        if self._pause_on_hover:
            self.paused = True
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.paused = False
        self.setCursor(Qt.ArrowCursor)
        super().leaveEvent(event)

    # ---------- 绘制 ----------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        opacity_pct = self.config.get("opacity", 85)
        bg_alpha = int(255 * (opacity_pct / 100) * 0.75)
        card_alpha = int(255 * (opacity_pct / 100))

        priority_colors = self.config.get("priority_colors") or DEFAULT_PRIORITY_COLORS

        font_family = self.config.get("font_family", "Microsoft YaHei")
        base_font_size = self.config.get("font_size", 14)
        # 悬浮条被拉得越大，字体跟着等比例放大，方便当大屏幕展示用
        scale = max(1.0, self.height() / BAR_HEIGHT)
        font_size = int(base_font_size * scale)
        painter.setFont(QFont(font_family, font_size))

        # 整条背景（圆角、半透明深色）
        bg_path = QPainterPath()
        bg_path.addRoundedRect(0, 0, self.width(), self.height(), 16, 16)
        painter.fillPath(bg_path, QColor(30, 30, 30, bg_alpha))

        items = self._sequence
        self._card_rects = []

        if not items:
            painter.setPen(QColor(255, 255, 255, 200))
            painter.drawText(self.rect(), Qt.AlignCenter, "暂无内容，先在主窗口里新增一条吧")
            painter.end()
            return

        metrics = QFontMetrics(painter.font())

        # 预先算出每张卡片的显示文字和宽度（收藏的加个星标前缀）
        card_texts = [
            ("⭐ " + item.title) if item.favorite else item.title
            for item in items
        ]
        card_widths = [
            metrics.horizontalAdvance(text) + CARD_PADDING_X * 2
            for text in card_texts
        ]

        # 关键设计：每条信息在悬浮条里"登场"到"退场"固定走完一整个悬浮条宽度的距离，
        # 不管文字长短，这样一条信息刚好完全消失在左边时，
        # 下一条正好从右边探出头，感觉左右两端是连起来的。
        slot = max(1, self.width())
        total_unit = slot * len(items)

        # offset 保持在一个周期内，避免数字无限增大（数学上这是连续的，不会造成跳跃）
        self.offset %= total_unit
        cycle_pos = self.offset

        card_height = max(28, int(self.height() * 0.6))
        card_y = (self.height() - card_height) // 2

        # 当前该轮到第几条、以及它在自己这一轮里走了多远
        current_index = int(cycle_pos // slot)
        local_phase = cycle_pos - current_index * slot

        item = items[current_index]
        text = card_texts[current_index]
        w = card_widths[current_index]

        # local_phase=0 时，卡片右边缘刚好贴着悬浮条右边界（开始探出头）；
        # local_phase=slot 时，卡片左边缘刚好到 -w（完全消失在左边）。
        x = (self.width() - w) - local_phase

        card_rect = QRect(int(x), card_y, w, card_height)

        if card_rect.right() >= 0 and card_rect.left() <= self.width():
            card_color = QColor(priority_colors.get(str(item.priority), "#4682DC"))
            card_color.setAlpha(card_alpha)

            card_path = QPainterPath()
            card_path.addRoundedRect(card_rect, 10, 10)
            painter.fillPath(card_path, card_color)

            painter.setPen(QColor(255, 255, 255))
            painter.drawText(card_rect, Qt.AlignCenter, text)

            self._card_rects.append((QRect(card_rect), item))

        painter.end()

    # ---------- 鼠标交互：拖动 / 缩放 / 双击 ----------

    def _detect_edge(self, pos):
        """判断鼠标当前在窗口的哪个边缘/角落，用于缩放。"""
        margin = RESIZE_MARGIN
        w, h = self.width(), self.height()

        left = pos.x() <= margin
        right = pos.x() >= w - margin
        top = pos.y() <= margin
        bottom = pos.y() >= h - margin

        if top and left:
            return "top-left"
        if top and right:
            return "top-right"
        if bottom and left:
            return "bottom-left"
        if bottom and right:
            return "bottom-right"
        if left:
            return "left"
        if right:
            return "right"
        if top:
            return "top"
        if bottom:
            return "bottom"
        return None

    _EDGE_CURSORS = {
        "left": Qt.SizeHorCursor,
        "right": Qt.SizeHorCursor,
        "top": Qt.SizeVerCursor,
        "bottom": Qt.SizeVerCursor,
        "top-left": Qt.SizeFDiagCursor,
        "bottom-right": Qt.SizeFDiagCursor,
        "top-right": Qt.SizeBDiagCursor,
        "bottom-left": Qt.SizeBDiagCursor,
    }

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            edge = self._detect_edge(event.position().toPoint())
            if edge:
                self._resizing = True
                self._resize_edge = edge
                self._resize_start_geo = self.geometry()
                self._resize_start_mouse = event.globalPosition().toPoint()
            else:
                self._drag_offset = event.globalPosition().toPoint() - self.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._resizing and event.buttons() & Qt.LeftButton:
            self._perform_resize(event.globalPosition().toPoint())
        elif self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
        else:
            # 没有按键的普通移动：根据是否靠近边缘，切换鼠标光标样式
            edge = self._detect_edge(event.position().toPoint())
            self.setCursor(self._EDGE_CURSORS.get(edge, Qt.ArrowCursor))
        super().mouseMoveEvent(event)

    def _perform_resize(self, global_pos):
        delta = global_pos - self._resize_start_mouse
        geo = QRect(self._resize_start_geo)
        edge = self._resize_edge

        if "left" in edge:
            new_left = geo.left() + delta.x()
            if geo.right() - new_left + 1 >= MIN_WIDTH:
                geo.setLeft(new_left)
        if "right" in edge:
            new_width = geo.width() + delta.x()
            if new_width >= MIN_WIDTH:
                geo.setWidth(new_width)
        if "top" in edge:
            new_top = geo.top() + delta.y()
            if geo.bottom() - new_top + 1 >= MIN_HEIGHT:
                geo.setTop(new_top)
        if "bottom" in edge:
            new_height = geo.height() + delta.y()
            if new_height >= MIN_HEIGHT:
                geo.setHeight(new_height)

        self.setGeometry(geo)

    def mouseReleaseEvent(self, event):
        if self._resizing:
            self._resizing = False
            self._resize_edge = None
            self._save_geometry()
        if self._drag_offset is not None:
            self._save_geometry()
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        pos = event.position().toPoint()
        for rect, item in self._card_rects:
            if rect.contains(pos):
                dialog = DetailDialog(item, self)
                dialog.exec()
                return
        super().mouseDoubleClickEvent(event)

    # ---------- 右键菜单：调速 / 关闭 ----------

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        speed_up = menu.addAction("加快滚动")
        slow_down = menu.addAction("减慢滚动")
        menu.addSeparator()
        reset_size = menu.addAction("还原默认大小/位置")
        menu.addSeparator()
        close_action = menu.addAction("关闭悬浮条")

        action = menu.exec(event.globalPos())

        if action == speed_up:
            self.speed = min(self.speed + 1, 20)
        elif action == slow_down:
            self.speed = max(self.speed - 1, 1)
        elif action == reset_size:
            self.resize(DEFAULT_WIDTH, BAR_HEIGHT)
            self._move_to_default_position()
            self._save_geometry()
        elif action == close_action:
            self.close()
