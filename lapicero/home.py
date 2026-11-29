"""Home page: one card per subject; choosing one opens it in the library window."""

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton,
                               QScrollArea, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from . import icons
from .i18n import tr

CARD_WIDTH = 280  # Minimum card width; the grid fits as many columns as the window allows.
# Notion-like palette for one-color icons: (name, color).
ICON_COLORS = (("Default", "#37352F"), ("Gray", "#787774"), ("Brown", "#9F6B53"), ("Orange", "#D9730D"),
               ("Yellow", "#CB912F"), ("Green", "#448361"), ("Blue", "#337EA9"), ("Purple", "#9065B0"),
               ("Pink", "#C14C8A"), ("Red", "#D44C47"))
# One-color symbols that take the chosen color: math, science and study themes.
SYMBOLS = ("∑", "∫", "∮", "∂", "∇", "π", "√", "∞",
           "Δ", "Ω", "λ", "μ", "θ", "φ", "≈", "±",
           "⚛", "⚙", "⚡", "⚗", "⚖", "⚕", "☢", "☀",
           "☁", "☂", "❄", "♨", "✎", "✉", "✂", "⌘",
           "★", "♥", "♦", "♣", "♠", "♫", "⚑", "✿",
           "☯", "♞", "⌂", "⚓", "✈", "☎", "⌨", "✔")
EMOJIS = tuple("📚 📖 📝 ✏️ 📐 📏 🧮 🔢 "
               "➗ 🔬 🔭 🧪 🧬 ⚗️ 🧲 ⚡ "
               "💡 🌍 🗺️ 🏛️ ⚖️ 💻 🖥️ ⌨️ "
               "🤖 ⚙️ 🔧 🏗️ 📊 📈 💰 🧾 "
               "🧠 🩺 💊 💉 🌱 🐾 🎨 🎵 "
               "🗣️ 🌐 ✍️ 🎯 🚀 🔥 ⭐ 🍀".split())


def _count(section):
    """(sections, pages) inside a section, nested ones included."""
    sections, pages = 0, len(section.pages)
    for nested in section.sections:
        inner_sections, inner_pages = _count(nested)
        sections, pages = sections + 1 + inner_sections, pages + inner_pages
    return sections, pages


def subject_summary(subject):
    sections, pages = 0, 0
    for section in subject.sections:
        inner_sections, inner_pages = _count(section)
        sections, pages = sections + 1 + inner_sections, pages + inner_pages
    return tr("{sections} sections · {pages} pages", sections=sections, pages=pages)


def _swatch(color, size=18):
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(2)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(1, 1, size - 2, size - 2)
    painter.end()
    return QIcon(pixmap)


class IconPicker(QDialog):
    """Pick an emoji, or a one-color symbol and its color, like Notion's icon menu."""

    def __init__(self, icon="", color="", parent=None):
        super().__init__(parent)
        self.setObjectName("iconPicker")
        self.setWindowTitle(tr("Change icon"))
        self._icon, self._color = icon, color
        self._symbol_color = color or ICON_COLORS[0][1]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        tabs = self.tabs = QTabWidget()
        layout.addWidget(tabs)

        emoji_page = QWidget()
        emoji_layout = QVBoxLayout(emoji_page)
        emoji_layout.addLayout(self._grid(EMOJIS, lambda value: self._choose(value, ""), emoji=True))
        typed = QHBoxLayout()
        self.emoji_input = QLineEdit()
        self.emoji_input.setPlaceholderText(tr("Any emoji (Win + . opens the emoji panel)"))
        self.emoji_input.returnPressed.connect(self.use_typed_emoji)
        typed.addWidget(self.emoji_input, 1)
        use = QPushButton(tr("Use"))
        use.clicked.connect(lambda checked=False: self.use_typed_emoji())
        typed.addWidget(use)
        emoji_layout.addLayout(typed)
        tabs.addTab(emoji_page, tr("Emoji"))

        symbol_page = QWidget()
        symbol_layout = QVBoxLayout(symbol_page)
        colors = QHBoxLayout()
        colors.setSpacing(4)
        self.color_buttons = {}
        for name, value in ICON_COLORS:
            button = QToolButton()
            button.setObjectName("colorSwatch")
            button.setIcon(_swatch(value))
            button.setIconSize(QSize(18, 18))
            button.setCheckable(True)
            button.setToolTip(tr(name))
            button.setAccessibleName(tr(name))
            button.clicked.connect(lambda checked=False, v=value: self.pick_color(v))
            colors.addWidget(button)
            self.color_buttons[value] = button
        colors.addStretch(1)
        symbol_layout.addLayout(colors)
        self.symbol_buttons = {}
        symbol_layout.addLayout(self._grid(SYMBOLS, self.pick_symbol, store=self.symbol_buttons))
        tabs.addTab(symbol_page, tr("Icons"))
        if icon and color:
            tabs.setCurrentIndex(1)

        footer = QHBoxLayout()
        remove = QPushButton(tr("Remove icon"))
        remove.clicked.connect(lambda checked=False: self.remove_icon())
        footer.addWidget(remove)
        footer.addStretch(1)
        cancel = QPushButton(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        layout.addLayout(footer)
        self._paint_symbols()

    def _grid(self, values, choose, emoji=False, store=None):
        grid = QGridLayout()
        grid.setSpacing(2)
        for index, value in enumerate(values):
            button = QToolButton()
            button.setObjectName("iconChoice")
            button.setIconSize(QSize(26, 26))
            button.setIcon(icons.subject_icon(value, "" if emoji else self._symbol_color, 26))
            button.setToolTip(value)
            button.setAccessibleName(value)
            button.clicked.connect(lambda checked=False, v=value: choose(v))
            grid.addWidget(button, index // 8, index % 8)
            if store is not None:
                store[value] = button
        return grid

    def _paint_symbols(self):
        for value, button in self.symbol_buttons.items():
            button.setIcon(icons.subject_icon(value, self._symbol_color, 26))
        for value, button in self.color_buttons.items():
            button.setChecked(value == self._symbol_color)

    def pick_color(self, color):
        """Recolor the symbols the next click chooses from."""
        self._symbol_color = color
        self._paint_symbols()

    def pick_symbol(self, symbol):
        self._choose(symbol, self._symbol_color)

    def use_typed_emoji(self):
        text = self.emoji_input.text().strip()
        if text:
            self._choose(text, "")

    def remove_icon(self):
        self._choose("", "")

    def _choose(self, icon, color):
        self._icon, self._color = icon, color
        self.accept()

    def result_icon(self):
        return self._icon, self._color


class SubjectCard(QPushButton):
    icon_requested = Signal(str)  # subject id

    def __init__(self, subject, parent=None):
        super().__init__(parent)
        self.subject_id = subject.id
        self.setObjectName("subjectCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(170)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        # The icon is its own button, as in Notion: click it to change the icon.
        self.icon_button = QToolButton(self)
        self.icon_button.setObjectName("cardIcon")
        self.icon_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.icon_button.setToolTip(tr("Change icon"))
        self.icon_button.setAccessibleName(tr("Change icon"))
        self.icon_button.clicked.connect(lambda checked=False: self.icon_requested.emit(self.subject_id))
        self._icon_always = bool(subject.icon)
        if subject.icon:
            self.icon_button.setIcon(icons.subject_icon(subject.icon, subject.icon_color, 44))
            self.icon_button.setIconSize(QSize(44, 44))
        else:
            self.icon_button.setText(tr("+ Add icon"))
        # An empty slot keeps the name from jumping when "Add icon" appears on hover.
        policy = self.icon_button.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.icon_button.setSizePolicy(policy)
        self.icon_button.setFixedHeight(56)  # Same slot with or without an icon: names line up.
        self.icon_button.setVisible(self._icon_always)
        layout.addStretch(1)
        layout.addWidget(self.icon_button, 0, Qt.AlignmentFlag.AlignHCenter)
        name = QLabel(subject.name)
        name.setObjectName("cardTitle")
        name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name.setWordWrap(True)
        summary = QLabel(subject_summary(subject))
        summary.setObjectName("cardSummary")
        summary.setAlignment(Qt.AlignmentFlag.AlignCenter)
        for label in (name, summary):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(label)
        layout.addStretch(1)
        self.setAccessibleName(tr("Open {name}", name=subject.name))

    def enterEvent(self, event):
        super().enterEvent(event)
        self.icon_button.setVisible(True)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.icon_button.setVisible(self._icon_always)


class HomePage(QWidget):
    opened = Signal(str)  # subject id
    create_requested = Signal()
    rename_requested = Signal(str)
    delete_requested = Signal(str)
    icon_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("home")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.cards = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(40, 28, 40, 28)
        outer.setSpacing(24)
        head = QHBoxLayout()
        head.addStretch(1)
        logo = QLabel()
        logo.setObjectName("logo")
        logo.setFixedSize(32, 32)
        pixmap = icons.app_logo_pixmap(32 * 2)
        pixmap.setDevicePixelRatio(2)
        logo.setPixmap(pixmap)
        head.addWidget(logo)
        title = QLabel("Lapicero")
        title.setObjectName("homeTitle")
        head.addWidget(title)
        head.addStretch(1)
        outer.addLayout(head)
        hint = QLabel(tr("Choose a subject"))
        hint.setObjectName("homeHint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(hint)

        scroll = QScrollArea()
        scroll.setObjectName("homeScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        holder = QWidget()
        holder.setObjectName("homeGrid")
        self.grid = QGridLayout(holder)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(20)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(holder)
        outer.addWidget(scroll, 1)

        self.new_card = QPushButton(tr("+  New subject"))
        self.new_card.setObjectName("newSubjectCard")
        self.new_card.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_card.setMinimumHeight(170)
        self.new_card.clicked.connect(self.create_requested.emit)
        self._columns = 0

    def set_subjects(self, subjects):
        for card in self.cards:
            card.deleteLater()
        self.cards = []
        for subject in subjects:
            card = SubjectCard(subject)
            card.clicked.connect(lambda checked=False, s=subject.id: self.opened.emit(s))
            card.icon_requested.connect(self.icon_requested.emit)
            card.customContextMenuRequested.connect(
                lambda position, c=card: self._card_menu(c, position))
            self.cards.append(card)
        self._columns = 0
        self._layout_cards()

    def _card_menu(self, card, position):
        menu = QMenu(self)
        menu.addAction(tr("Open"), lambda: self.opened.emit(card.subject_id))
        menu.addAction(tr("Change icon…"), lambda: self.icon_requested.emit(card.subject_id))
        menu.addAction(tr("Rename…"), lambda: self.rename_requested.emit(card.subject_id))
        menu.addAction(tr("Delete subject…"), lambda: self.delete_requested.emit(card.subject_id))
        menu.exec(card.mapToGlobal(position))

    def _layout_cards(self):
        width = self.width() - 80
        columns = max(1, min(4, width // CARD_WIDTH)) if width > 0 else 3
        if columns == self._columns:
            return
        self._columns = columns
        while self.grid.count():
            self.grid.takeAt(0)
        for index, widget in enumerate([*self.cards, self.new_card]):
            self.grid.addWidget(widget, index // columns, index % columns)
        for column in range(4):
            self.grid.setColumnStretch(column, 1 if column < columns else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_cards()
