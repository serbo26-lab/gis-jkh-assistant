"""Small desktop components for context, lifecycle and progressive disclosure."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QTimer, Signal, Qt
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu,
    QPushButton, QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

from .icons import set_action_icon, set_button_icon, set_label_icon
from .action_layout import ActionFlowLayout
from .widgets import StatusStrip


def repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def recommend_command(page, button=None):
    """Emphasize the existing command without changing its size or focus."""
    if button is not None and not button.isEnabled():
        button = None
    previous = getattr(page, "_recommended_command", None)
    if previous is button:
        return
    page._recommended_command = button
    for control in (previous, button):
        if control is not None:
            control.setProperty("recommended", control is button)
            repolish(control)


def status_tone(label, tone):
    if label.property("dataTone") != tone:
        label.setProperty("dataTone", tone)
        repolish(label)


class ContentHeightGuard(QObject):
    """Reserve wrapped content height before a splitter compresses the panel.

    Qt's minimumSizeHint does not include height-for-width at the actual width.
    Calculate it after layout events, never inside a stylesheet/paint callback.
    The owned timer is cancelled with its widget.
    """

    def __init__(self, widget):
        super().__init__(widget)
        self.widget = widget
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.fit)
        widget.installEventFilter(self)

    def queue(self):
        if not self.timer.isActive():
            self.timer.start(0)

    def fit(self):
        widget = self.widget
        layout = widget.layout()
        if not widget.isVisible() or layout is None:
            return
        margins = layout.contentsMargins()
        width = max(1, widget.contentsRect().width() - margins.left() - margins.right())
        heights = []
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if item.isEmpty():
                continue
            child = item.widget()
            if child is not None:
                height = max(child.minimumHeight(), child.minimumSizeHint().height())
                if child.hasHeightForWidth():
                    height = max(height, child.heightForWidth(width))
            else:
                height = max(0, item.minimumSize().height())
                if item.hasHeightForWidth():
                    height = max(height, item.heightForWidth(width))
            if height > 0:
                heights.append(height)
        frame = widget.contentsMargins()
        height = (frame.top() + frame.bottom() + margins.top() + margins.bottom()
                  + sum(heights) + layout.spacing() * max(0, len(heights) - 1))
        if widget.minimumHeight() != height:
            widget.setMinimumHeight(height)

    def eventFilter(self, watched, event):  # noqa: N802 - Qt API
        if event.type() in (QEvent.Type.Show, QEvent.Type.Resize, QEvent.Type.LayoutRequest,
                            QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.queue()
        return False


class ReservedVBoxLayout(QVBoxLayout):
    """The guard measures wrapping; a parent box must respect the resulting minimum.

    Qt otherwise substitutes a cached height-for-width smaller than the widget's
    new minimum, advances its next item by that size and overlaps the panels.
    Internal heightForWidth remains usable for the deferred measurement.
    """

    def hasHeightForWidth(self):  # noqa: N802 - Qt API
        return False


class WorkspaceSplitter(QSplitter):
    """Refresh cached splitter minima when wrapped child panels change height."""

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Vertical, parent)
        self._minimum_timer = QTimer(self)
        self._minimum_timer.setSingleShot(True)
        self._minimum_timer.timeout.connect(self._fit_minimum)

    def addWidget(self, widget):  # noqa: N802 - Qt API
        super().addWidget(widget)
        widget.installEventFilter(self)
        self._queue_minimum()

    def _queue_minimum(self):
        if not self._minimum_timer.isActive():
            self._minimum_timer.start(0)

    def _fit_minimum(self):
        if not self.isVisible():
            return
        children = [self.widget(i) for i in range(self.count()) if not self.widget(i).isHidden()]
        height = sum(max(widget.minimumHeight(), widget.minimumSizeHint().height()) for widget in children)
        height += max(0, len(children) - 1) * self.handleWidth()
        if self.minimumHeight() != height:
            self.setMinimumHeight(height)
            self.refresh()

    def eventFilter(self, watched, event):  # noqa: N802 - Qt API
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Resize, QEvent.Type.Show,
                            QEvent.Type.Hide, QEvent.Type.FontChange):
            self._queue_minimum()
        return False

    def showEvent(self, event):  # noqa: N802 - Qt API
        super().showEvent(event)
        self._queue_minimum()


class CommandGroup(QFrame):
    """A compact framed operation scope; commands wrap, captions stay readable."""

    def __init__(self, title, parent=None, *, inline=False):
        super().__init__(parent)
        self.setObjectName("CommandGroup")
        self.setAccessibleName(title)
        self.body = ReservedVBoxLayout(self)
        self.body.setContentsMargins(8, 3 if inline else 4, 8, 3 if inline else 6)
        self.body.setSpacing(3)
        self.caption = QLabel(title)
        self.caption.setObjectName("SectionTitle")
        self.actions = ActionFlowLayout()
        if inline:
            self.actions.addWidget(self.caption)
        else:
            self.body.addWidget(self.caption)
        self.body.addLayout(self.actions)
        self.height_guard = ContentHeightGuard(self)


class PageHeader(QWidget):
    def __init__(self, title: str, subtitle: str = "", parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        text = QVBoxLayout()
        text.setSpacing(3)
        heading = QLabel(title)
        heading.setObjectName("Title")
        text.addWidget(heading)
        if subtitle:
            label = QLabel(subtitle)
            label.setObjectName("Muted")
            label.setWordWrap(True)
            text.addWidget(label)
            label.hide()
            heading.setToolTip(subtitle)
        layout.addLayout(text, 1)
        self.status = LocalSaveStatus()
        self.status.setToolTip("Локальные изменения сохраняются автоматически")
        self.status.setObjectName("SaveStatus")
        self.status.setWordWrap(False)
        layout.addWidget(self.status)


class LocalSaveStatus(QLabel):
    """Keep persistence vocabulary separate from exchange and business results."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setText("Сохранено локально")

    def setText(self, text):  # noqa: N802 - Qt API
        aliases = {
            "Сохранено локально": "Локально: сохранено",
            "Сохраняется…": "Локально: сохранение…",
            "Ошибка сохранения": "Локально: ошибка сохранения",
        }
        super().setText(aliases.get(text, text))
        self.setProperty("saveError", "ошибка" in self.text().lower() or "несохранённые" in self.text())
        repolish(self)


class ContextBar(QFrame):
    """A compact responsive context; field order is consistent across pages."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ContextBar")
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(8, 6, 8, 6)
        self.grid.setSpacing(6)
        self.fields: list[QWidget] = []
        self._columns = 2
        self._compact = False
        self._expanded = False
        self.summary = QLabel()
        self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.summary.setAccessibleName("Текущий дом, перечень и год")
        self.expand_button = QPushButton("Изменить выбор…")
        self.expand_button.setCheckable(True)
        self.expand_button.toggled.connect(self._expand)
        self.controls = []

    def _expand(self, expanded):
        self._expanded = expanded
        self._relayout()

    def set_compact(self, compact):
        # Critical context remains directly selectable at every window size.
        self._compact = False
        self._relayout()

    def _summary_changed(self):
        if not all(isinstance(control, QComboBox) for control in self.controls):
            return
        values = [control.currentText() for control in self.controls]
        full = " • ".join(values)
        self.summary.setToolTip(full)
        self.summary.setText(self.summary.fontMetrics().elidedText(full, Qt.TextElideMode.ElideRight, max(80, self.summary.width())))

    def add_field(self, label: str, control: QWidget) -> None:
        field = QWidget(self)
        layout = QHBoxLayout(field)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        short = {"Управляющая организация": "УО", "Размещённый перечень": "Перечень",
                 "Существующий перечень": "Перечень", "Месяц просмотра": "Месяц"}
        caption = QLabel(short.get(label, label))
        caption.setToolTip(label)
        caption.setObjectName("ContextCaption")
        caption.setBuddy(control)
        layout.addWidget(caption)
        control.setMinimumWidth(0)
        if isinstance(control, QComboBox):
            control.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            control.setMinimumContentsLength(8)
            control.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            control.currentTextChanged.connect(control.setToolTip)
        control.setAccessibleName(label)
        control.setProperty("contextFieldLabel", label)
        layout.addWidget(control, 1)
        self.fields.append(field)
        self.controls.append(control)
        if isinstance(control, QComboBox):
            control.currentTextChanged.connect(self._summary_changed)
        self._relayout()

    def _relayout(self) -> None:
        self._columns = self._readable_columns(self.width())
        while self.grid.count():
            self.grid.takeAt(0)
        self.summary.setVisible(self._compact)
        self.expand_button.setVisible(self._compact)
        if self._compact:
            self.grid.addWidget(self.summary, 0, 0, 1, max(1, self._columns - 1))
            self.grid.addWidget(self.expand_button, 0, max(1, self._columns - 1))
        count = len(self.fields)
        scale = float(QApplication.instance().property("uiScale") or 1.0)
        for control in self.controls:
            if control.property("contextFieldLabel") in {"Месяц", "Месяц просмотра"}:
                control.setMinimumWidth(control.fontMetrics().horizontalAdvance("Сентябрь") + round(72 * scale))
            elif control.property("contextFieldLabel") == "Год":
                control.setMinimumWidth(control.fontMetrics().horizontalAdvance("2026") + round(64 * scale))
        for i, field in enumerate(self.fields):
            field.setVisible(not self._compact or self._expanded)
            if self._columns == 2 and count == 3:
                # At small widths keep the address on its own full-width row.
                if i == 0:
                    self.grid.addWidget(field, 0, 0, 1, 2)
                else:
                    self.grid.addWidget(field, 1, i - 1)
            else:
                self.grid.addWidget(field, i // self._columns, i % self._columns)
        for column in range(6):
            # House address gets the spare width; year/month keep readable sizes.
            self.grid.setColumnStretch(column, 1 if column == 0 else 0)
        self._summary_changed()

    def _readable_columns(self, width: int) -> int:
        scale = float(QApplication.instance().property("uiScale") or 1.0)
        # The fields have stylesheet fonts different from the container font.
        # Include text padding and the styled arrow when choosing a single row.
        samples = {"Дом": "о" * 28, "Год": "2026", "Месяц": "Сентябрь", "Месяц просмотра": "Сентябрь"}
        required = sum(
            control.fontMetrics().horizontalAdvance(samples.get(control.property("contextFieldLabel"), "о" * 12))
            + 72 * scale + field.layout().itemAt(0).widget().sizeHint().width()
            for field, control in zip(self.fields, self.controls)
        ) + 16 * scale + max(0, len(self.fields) - 1) * self.grid.spacing()
        return max(1, len(self.fields)) if width >= required else 1 if width < 420 * scale else 2

    def resizeEvent(self, event):  # noqa: N802
        width = event.size().width()
        columns = self._readable_columns(width)
        if columns != self._columns:
            self._columns = columns
            self._relayout()
        self._summary_changed()
        super().resizeEvent(event)

    def changeEvent(self, event):  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(self, "controls"):
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self._relayout)


class SectionCard(QFrame):
    def __init__(self, title: str = "", parent=None, *, fit_content=False, reserve_height=False,
                 icon_name=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.body = ReservedVBoxLayout(self) if fit_content or reserve_height else QVBoxLayout(self)
        self.body.setContentsMargins(8, 6, 8, 8)
        self.body.setSpacing(6)
        self.actions = ActionFlowLayout()
        self.actions.setSpacing(6)
        if title:
            label = QLabel(title)
            label.setObjectName("SectionTitle")
            label.setWordWrap(True)
            if icon_name:
                heading = QHBoxLayout()
                glyph = QLabel()
                set_label_icon(glyph, icon_name, 18)
                heading.addWidget(glyph)
                heading.addWidget(label, 1)
                self.body.addLayout(heading)
            else:
                self.body.addWidget(label)
        self.body.addLayout(self.actions)
        if fit_content:
            self.height_guard = ContentHeightGuard(self)


class WorkspaceCard(SectionCard):
    """Respect wrapped command/error heights when a splitter sizes the workspace."""
    def __init__(self):
        super().__init__(reserve_height=True)
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.timeout.connect(self._fit_minimum)

    def event(self, event):
        result = super().event(event)
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest, QEvent.Type.FontChange):
            if hasattr(self, "_fit_timer") and not self._fit_timer.isActive():
                self._fit_timer.start(0)
        return result

    def _fit_minimum(self):
        if not self.isVisible():
            return
        margins = self.body.contentsMargins()
        width = max(1, self.width() - margins.left() - margins.right())
        heights = []
        for index in range(self.body.count()):
            item = self.body.itemAt(index)
            widget = item.widget()
            if widget:
                if item.isEmpty():
                    continue
                height = max(widget.minimumHeight(), widget.minimumSizeHint().height())
                if widget.hasHeightForWidth():
                    height = max(height, widget.heightForWidth(width))
            else:
                height = max(0, item.heightForWidth(width) if item.hasHeightForWidth() else item.minimumSize().height())
            if height > 0:
                heights.append(height)
        required = margins.top() + margins.bottom() + sum(heights) + self.body.spacing() * max(0, len(heights) - 1)
        if self.minimumHeight() != required:
            self.setMinimumHeight(required)


class ActionMenuButton(QPushButton):
    """Menu entries observe existing commands, keeping one execution path."""
    def __init__(self, text: str, name: str = "actions", parent=None):
        super().__init__(text, parent)
        set_button_icon(self, name)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.menu_model = QMenu(self)
        self.menu_model.setToolTipsVisible(True)
        self.setMenu(self.menu_model)
        self.entries: list[tuple[object, QPushButton, Callable[[], bool] | None]] = []
        self.submenus: list[ActionMenuButton] = []
        self.menu_model.aboutToShow.connect(self.sync)

    def add_command(self, button: QPushButton, *, when=None, text: str | None = None):
        action = self.menu_model.addAction(text or button.text())
        action.setIcon(button.icon())
        if name := button.property("iconName"):
            set_action_icon(action, name, int(button.property("iconBaseSize") or 18),
                            button.property("iconSemantic") or "muted_text")
        action.setProperty("followCommandText", text is None)
        action.triggered.connect(button.click)
        self.entries.append((action, button, when))
        return action

    def add_submenu(self, button):
        button.menu_model.setTitle(button.text())
        self.menu_model.addMenu(button.menu_model)
        self.submenus.append(button)

    def sync(self) -> None:
        for submenu in self.submenus:
            submenu.sync()
        for action, button, when in self.entries:
            if action.property("followCommandText"):
                action.setText(button.text())
            action.setEnabled(button.isEnabled())
            action.setVisible(when is None or bool(when()))
            action.setToolTip(button.toolTip())
            action.setIcon(button.icon())
            if name := button.property("iconName"):
                set_action_icon(action, name, int(button.property("iconBaseSize") or 18),
                                button.property("iconSemantic") or "muted_text")


class DangerZone(ActionMenuButton):
    def __init__(self, text: str = "Опасные действия", parent=None):
        super().__init__(text, "danger", parent)
        self.setObjectName("DangerButton")
        self.setToolTip("Команды удаления и отмены. Перед выполнением потребуется подтверждение.")


def style_danger_button(button: QPushButton) -> QPushButton:
    """Show the named command directly, retaining its existing confirmation."""
    button.setObjectName("DangerButton")
    set_button_icon(button, "danger", "danger")
    button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    button.show()
    return button


class HelpToggle(QPushButton):
    """The same checked state controls the label, indicator and help content."""

    def __init__(self, panel, show, hide, topic, *, chevron=True):
        super().__init__()
        self._show_text = show
        self._hide_text = hide
        self._topic = topic
        self._chevron = chevron
        self.setCheckable(True)
        self.toggled.connect(self._update_label)
        self.toggled.connect(panel.setVisible)
        self._update_label(False)
        panel.hide()

    def set_show_text(self, text):
        if self._show_text != text:
            self._show_text = text
            self._update_label(self.isChecked())
            self.updateGeometry()

    def _update_label(self, expanded):
        self.setText(self._hide_text if expanded else self._show_text)
        description = f"{'Скрыть' if expanded else 'Показать'} {self._topic}"
        self.setToolTip(description)
        self.setAccessibleDescription(description)
        if self._chevron:
            set_button_icon(self, "chevron_up" if expanded else "chevron_down", "accent", size=16)

    def sizeHint(self):  # noqa: N802 - Qt API
        # Keep the click target and the adjacent action in place when toggled.
        size = super().sizeHint()
        width = self.fontMetrics().horizontalAdvance
        size.setWidth(size.width() + max(width(self._show_text), width(self._hide_text)) - width(self.text()))
        return size


def prerequisite_step(page, title, detail):
    """Navigate to the earliest missing prerequisite, even on a fresh profile."""
    if not page.organization_combo.currentData():
        target, action = -1, "К разделу «УО»"
        title, detail = "Добавьте управляющую организацию", "Получите УО из ГИС ЖКХ или добавьте её вручную."
    elif not page.house_combo.currentData():
        target, action = 0, "К домам"
        title, detail = "Выберите или добавьте дом", "В разделе «Дома» можно загрузить дома из ГИС ЖКХ, импортировать из XLSX или добавить вручную."
    else:
        target, action = 1, "К перечням"
    if hasattr(page, "empty_hint"):
        page.empty_hint.setText(detail)
    page.workflow.register("context", lambda: page.workflow.navigateRequested.emit(target))
    return title, detail, action


class WorkflowPanel(QFrame):
    """Lifecycle plus one recommended action, with an inline blocking reason."""
    navigateRequested = Signal(int)

    def __init__(self, steps: tuple[str, ...], parent=None):
        super().__init__(parent)
        self.setObjectName("WorkflowPanel")
        self._key: str | None = None
        self.guidance_enabled = True
        self._recommendation_visible = True
        self.commands: dict[str, QPushButton | Callable] = {}
        self.body = ReservedVBoxLayout(self)
        self.body.setContentsMargins(8, 6, 8, 6)
        self.body.setSpacing(4)
        self.steps: list[QLabel] = []
        self.step_icons: list[QLabel] = []
        step_row = QHBoxLayout()
        self.step_widgets = []
        step_row.setSpacing(6)
        for index, title in enumerate(steps):
            step = QWidget()
            step_layout = QHBoxLayout(step)
            step_layout.setContentsMargins(0, 0, 0, 0)
            step_layout.setSpacing(2)
            status_icon = QLabel()
            status_icon.hide()
            step_layout.addWidget(status_icon)
            label = QLabel(f"{index + 1}. {title}")
            label.setObjectName("WorkflowStep")
            label.setProperty("stepTitle", title)
            label.setWordWrap(True)
            step_layout.addWidget(label, 1)
            step_row.addWidget(step, 1)
            self.steps.append(label)
            self.step_widgets.append(step)
            self.step_icons.append(status_icon)
        row = QHBoxLayout()
        self.action_row = row
        row.setSpacing(12)
        self._summary_widget = QWidget(self)
        text = QVBoxLayout(self._summary_widget)
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(4)
        self.title = QLabel()
        self.title.setObjectName("SectionTitle")
        self.title.setWordWrap(True)
        text.addWidget(self.title)
        row.addWidget(self._summary_widget, 1)
        self.primary = QPushButton()
        self.primary.setObjectName("PrimaryButton")
        self.primary.setMinimumWidth(160)
        self.primary.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.primary.clicked.connect(self._execute)
        row.addWidget(self.primary)
        self.help_panel = QWidget(self)
        self.help_button = HelpToggle(self.help_panel, "Подробнее", "Скрыть", "пояснение и этапы работы")
        self.help_button.setObjectName("DisclosureButton")
        row.addWidget(self.help_button)
        self.body.addLayout(row)
        self.reason = QLabel()
        self.reason.setObjectName("BlockingReason")
        self.reason.setWordWrap(True)
        self.body.addWidget(self.reason)

        # The height guard uses the actual line wraps, unlike QLabel.sizeHint().
        self.help_panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)
        content = QVBoxLayout(self.help_panel)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(4)
        self.detail = QLabel()
        for label in (self.title, self.detail, self.reason):
            label.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        self.detail.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        content.addWidget(self.detail)
        content.addLayout(step_row)
        self.body.addWidget(self.help_panel)
        self._text_metrics_timer = QTimer(self)
        self._text_metrics_timer.setSingleShot(True)
        self._text_metrics_timer.timeout.connect(self._fit_text_metrics)
        self.height_guard = ContentHeightGuard(self)
        self.help_button.toggled.connect(self.height_guard.fit)
        self.help_button.toggled.connect(self._queue_text_metrics)

    def set_guidance_enabled(self, enabled: bool) -> None:
        """Hide guidance, including its button when hosted outside this frame."""
        self.guidance_enabled = bool(enabled)
        self.help_button.setVisible(self.guidance_enabled)
        self.setVisible(self.guidance_enabled and self._recommendation_visible)

    def set_recommendation_visible(self, visible: bool) -> None:
        """Density changes cannot re-enable globally disabled guidance."""
        self._recommendation_visible = bool(visible)
        self.setVisible(self.guidance_enabled and self._recommendation_visible)

    def _queue_text_metrics(self):
        if hasattr(self, "_text_metrics_timer") and not self._text_metrics_timer.isActive():
            self._text_metrics_timer.start(0)

    def _fit_text_metrics(self):
        self._fit_action_row()
        for label in (self.title, self.detail, self.reason):
            if label.isVisible() and label.width() > 0:
                required = max(label.fontMetrics().height(), label.heightForWidth(label.width()))
                if label.minimumHeight() != required:
                    label.setMinimumHeight(required)
        self.height_guard.queue()

    def register(self, key: str, command) -> None:
        self.commands[key] = command

    def show_step(self, active: int, title: str, detail: str, key: str | None,
                  text: str, *, reason: str = "", completed: bool = False,
                  done: set[int] | None = None) -> None:
        self._key = key
        for index, label in enumerate(self.steps):
            is_done = (index < active if done is None else index in done) or completed
            state = "done" if is_done else "current" if index == active else "next"
            label.setProperty("stage", state)
            prefix = "" if state == "done" else f"{index + 1}. "
            caption = label.property("stepTitle")
            if state == "current" and key == "load":
                caption = "Загрузить из ГИС"
            label.setText(f"{prefix}{caption}")
            status_icon = self.step_icons[index]
            set_label_icon(status_icon, "check")
            status_icon.setVisible(state == "done")
            repolish(label)
        self.title.setText(title)
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail) and detail != reason)
        self.primary.setText(text)
        command = self.commands.get(key)
        self.primary.setVisible(command is not None and bool(text) and key not in getattr(self, "direct_keys", set()))
        for alternate in self.commands.values():
            if isinstance(alternate, QPushButton) and alternate.property("workflowAlternate") and not hasattr(self, "direct_keys"):
                alternate.setVisible(alternate is not command)
        enabled = command is not None and (not isinstance(command, QPushButton) or command.isEnabled())
        self.primary.setEnabled(enabled and not reason)
        command_tip = command.toolTip() if isinstance(command, QPushButton) else ""
        self.primary.setToolTip(reason or (command_tip if not enabled else detail) or command_tip or text)
        glyph = {"check": "check", "fill": "wand", "form": "wand", "acts": "wand",
                 "review_acts": "act", "resume": "sync", "sync": "sync", "new": "add",
                 "create": "add", "organization": "plus", "organization_load": "download-cloud", "add": "add",
                 "load": "download-cloud", "save": "save",
                 "context": "lists", "fixation": "fixation", "missing": "next", "plan": "planning"}.get(key, "upload")
        if isinstance(command, QPushButton) and command.property("iconName"):
            glyph = command.property("iconName")
        set_button_icon(self.primary, "next" if key and key.startswith("next") else glyph, "on_accent")
        self.primary.setAccessibleName(text)
        self.reason.setText(reason)
        self.reason.setVisible(bool(reason))
        self._queue_text_metrics()

    def _fit_action_row(self):
        primary_width = 0 if self.primary.isHidden() else self.primary.minimumSizeHint().width()
        needed = self.title.minimumSizeHint().width() + primary_width + self.help_button.minimumSizeHint().width() + 2 * self.action_row.spacing() + 16
        direction = (QBoxLayout.Direction.TopToBottom if self.contentsRect().width() < needed
                     else QBoxLayout.Direction.LeftToRight)
        if self.action_row.direction() != direction:
            self.action_row.setDirection(direction)

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._queue_text_metrics()

    def changeEvent(self, event):  # noqa: N802 - Qt API
        if event.type() == QEvent.Type.FontChange and hasattr(self, "primary"):
            self._queue_text_metrics()
        super().changeEvent(event)

    def _execute(self) -> None:
        command = self.commands.get(self._key)
        if isinstance(command, QPushButton):
            command.click()
        elif callable(command):
            command()


class OperationStatus(StatusStrip):
    """Shared status/progress presentation; does not change worker execution."""
    def __init__(self, text: str = "Готово к работе", parent=None):
        super().__init__(text, parent)
        self._generation = 0

    def outcome(self, text: str, *, tone: str = "muted"):
        self._outcome_generation = self._generation
        self.setProperty("tone", tone)
        repolish(self)
        self.hide_progress()
        self.set_text(text)
        self.show()

    def bind_worker(self, worker, title: str, context: str = "", queue=None):
        self._generation += 1
        generation = self._generation
        prefix = " • ".join(value for value in (title, context) if value)
        self.setProperty("tone", "accent")
        repolish(self)
        self.set_text(prefix + "…")
        self.show_progress(0)
        self.show()

        def progress(data):
            if generation != self._generation:
                return
            if data.get("phase") == "queued":
                position = f" • месяц {queue[0] + 1} из {queue[1]}" if queue else ""
                self.set_text(prefix + position + " • ожидание предыдущей операции")
                return
            total = data.get("total") or data.get("totalCount")
            value = data.get("processed") or data.get("current") or data.get("received") or 0
            if queue:
                index, months = queue
                self.show_progress(months, index)
                within = f" • данные: {value} из {total}" if total else f" • получено {value}" if value else ""
                self.set_text(f"{prefix} • месяц {index + 1} из {months}" + within)
            elif total:
                self.show_progress(int(total), int(value))
                self.set_text(f"{prefix} • обработано {value} из {total}")
            elif value:
                self.set_text(f"{prefix} • получено {value}")

        def failed(message):
            if generation != self._generation:
                return
            self.setProperty("tone", "danger")
            repolish(self)
            self.hide_progress()
            self.set_text(f"Остановлено • {prefix}\n{message}")

        def succeeded(_result):
            if generation != self._generation:
                return
            self.setProperty("tone", "accent")
            repolish(self)
            if queue:
                index, total = queue
                self.show_progress(total, index)
                self.set_text(f"{prefix} • ответ получен, проверка результата • завершено {index} из {total} месяцев")
            else:
                self.hide_progress()
                self.set_text(prefix + " • ответ получен, проверка результата")

        if queue:
            index, total = queue
            self.set_text(f"{prefix} • {index + 1} из {total} месяцев")
            self.show_progress(total, index)
        worker.progressed.connect(progress)
        worker.failed.connect(failed)
        worker.succeeded.connect(succeeded)
