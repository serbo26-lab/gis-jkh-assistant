"""Dialogs used by work fixation UI."""

from __future__ import annotations

import mimetypes
import sqlite3
from .icons import bind_icons, set_button_icon
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from gis_jkh_assistant.database import Repository
from gis_jkh_assistant.work_fixation import calculate_fact_total_cost, validate_fact_numbers
from .widgets import SafeComboBox
from .workflow_widgets import style_danger_button
from .error_messages import context_text, error_text


_ALLOWED_PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".bmp", ".gif"}
_MAX_PHOTO_SIZE = 50 * 1024 * 1024


class FixationPhotoDialog(QDialog):
    def __init__(
        self,
        repository: Repository,
        *,
        fixation_item_id: str | None = None,
        unplanned_item_id: str | None = None,
        work_name: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.repository = repository
        self.fixation_item_id = fixation_item_id
        self.unplanned_item_id = unplanned_item_id
        self.setWindowTitle("Фотографические изображения")
        self.resize(640, 420)

        layout = QVBoxLayout(self)
        details = [context_text(parent)] if parent is not None else []
        if work_name:
            details.append("Работа / услуга: " + work_name)
        self.context_label = QLabel("\n".join(value for value in details if value))
        self.context_label.setWordWrap(True)
        self.context_label.setObjectName("Muted")
        self.context_label.setVisible(bool(self.context_label.text()))
        layout.addWidget(self.context_label)
        note = QLabel(
            "Допустимые форматы: jpg, jpeg, bmp, gif. Размер одного файла — до 50 МБ."
        )
        note.setWordWrap(True)
        note.setObjectName("Muted")
        layout.addWidget(note)

        self.list = QListWidget()
        layout.addWidget(self.list, 1)

        actions = QHBoxLayout()
        add_button = QPushButton("Добавить фото")
        remove_button = style_danger_button(QPushButton("Удалить выбранное фото"))
        set_button_icon(add_button, "camera")
        set_button_icon(remove_button, "trash")
        add_button.setToolTip("Выбрать фотографии для открытой работы.")
        def update_remove(*_):
            selected = self.list.currentItem() is not None
            remove_button.setEnabled(selected)
            remove_button.setToolTip("Убрать выбранную фотографию из работы." if selected else "Сначала выберите фотографию.")
        update_remove()
        self.list.currentItemChanged.connect(update_remove)
        actions.addWidget(add_button)
        actions.addWidget(remove_button)
        actions.addStretch(1)
        layout.addLayout(actions)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Закрыть")
        layout.addWidget(buttons)

        add_button.clicked.connect(self._add)
        remove_button.clicked.connect(self._remove)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)

        self._reload()

    def _photos(self):
        return self.repository.list_work_fixation_photos(
            fixation_item_id=self.fixation_item_id,
            unplanned_item_id=self.unplanned_item_id,
        )

    def _reload(self) -> None:
        self.list.clear()
        for photo in self._photos():
            text = f"{photo.file_name} • {photo.file_size / 1024:.1f} КБ"
            if photo.remote_content_guid:
                text += " • загружено в ГИС"
            item = QListWidgetItem(text)
            item.setToolTip(text)
            item.setData(Qt.ItemDataRole.UserRole, photo.id)
            self.list.addItem(item)

    def _add(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Выберите фото",
            "",
            "Изображения (*.jpg *.jpeg *.bmp *.gif)",
        )
        for raw in paths:
            path = Path(raw)
            if path.suffix.lower() not in _ALLOWED_PHOTO_EXTENSIONS:
                QMessageBox.warning(
                    self,
                    "Неподдерживаемый файл",
                    f"{path.name}: допустимы только jpg, jpeg, bmp и gif.",
                )
                continue
            content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            try:
                size = path.stat().st_size
                if size > _MAX_PHOTO_SIZE:
                    QMessageBox.warning(self, "Файл слишком большой", f"{path.name}: размер превышает 50 МБ. Выберите файл меньшего размера.")
                    continue
                self.repository.add_work_fixation_photo(
                    fixation_item_id=self.fixation_item_id,
                    unplanned_item_id=self.unplanned_item_id,
                    file_name=path.name,
                    description=path.name,
                    content_type=content_type,
                    content=path.read_bytes(),
                )
            except (OSError, ValueError, sqlite3.DatabaseError) as exc:
                QMessageBox.warning(self, "Не удалось добавить фото", error_text(
                    exc, context=path.name, effect="Это фото не добавлено. Ранее добавленные фотографии сохранены.",
                ))
        self._reload()

    def _remove(self) -> None:
        item = self.list.currentItem()
        if not item:
            return
        photo_id = item.data(Qt.ItemDataRole.UserRole)
        if photo_id:
            context = context_text(self.parentWidget()) if self.parentWidget() else ""
            answer = QMessageBox.question(
                self, "Удалить локальное фото?",
                f"{item.text()}\n{context}\n\nУдаляется выбранное фото из локальной фиксации. "
                "Сведения в ГИС ЖКХ этим действием не изменяются. Продолжить?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            try:
                self.repository.delete_work_fixation_photo(str(photo_id))
            except (sqlite3.DatabaseError, OSError, ValueError) as exc:
                QMessageBox.warning(self, "Не удалось удалить фото", error_text(
                    exc, context=item.text(), effect="Фото остаётся в списке. Проверьте локальные данные перед повтором.",
                ))
                return
            self._reload()


class AddUnplannedWorkDialog(QDialog):
    def __init__(
        self, options: list[dict], parent=None, *,
        house_address: str = "", month_label: str = "",
    ) -> None:
        super().__init__(parent)
        self.options = options
        self._photo_paths: list[Path] = []
        self._syncing_fact_fields = False
        self._active_mode = "detail"
        self._manual_cost = ""
        self.setWindowTitle("Добавление внеплановой работы")
        self.resize(700, 500)

        outer = QVBoxLayout(self)
        self.form_scroll = QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        self.form_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.form_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.form_content = QWidget()
        root = QVBoxLayout(self.form_content)
        root.setContentsMargins(0, 0, 0, 0)
        self.form_scroll.setWidget(self.form_content)
        outer.addWidget(self.form_scroll, 1)
        if house_address or month_label:
            context_label = QLabel(" • ".join(filter(None, (house_address, month_label))))
            context_label.setObjectName("Muted")
            context_label.setWordWrap(True)
            root.addWidget(context_label)
        form = QFormLayout()
        self.fact_form = form

        self.work_combo = SafeComboBox()
        self.work_combo.setMinimumWidth(520)
        for option in options:
            label = option.get("name") or option.get("code") or "Без наименования"
            self.work_combo.addItem(label, option)
        form.addRow("Работа / услуга *", self.work_combo)

        self.work_type_label = QLabel("—")
        form.addRow("Вид работы / услуги", self.work_type_label)

        self.unit_label = QLabel("—")
        form.addRow("Единица измерения", self.unit_label)

        self.mode_combo = SafeComboBox()
        self.mode_combo.addItem("Рассчитать по цене и объёму", "detail")
        self.mode_combo.addItem("Указать стоимость", "total")
        form.addRow("Способ ввода *", self.mode_combo)
        self.mode_hint = QLabel()
        self.mode_hint.setObjectName("Muted")
        self.mode_hint.setWordWrap(True)
        form.addRow("", self.mode_hint)

        self.price_edit = QLineEdit()
        self.amount_edit = QLineEdit()
        self.count_edit = QLineEdit()
        self.cost_edit = QLineEdit()
        self.comment_edit = QTextEdit()
        self.comment_edit.setMaximumHeight(90)

        form.addRow("Цена", self.price_edit)
        form.addRow("Объем", self.amount_edit)
        form.addRow("Количество", self.count_edit)
        form.addRow("Стоимость (расчёт / ввод)", self.cost_edit)
        form.addRow("Комментарий", self.comment_edit)
        root.addLayout(form)

        photo_header = QHBoxLayout()
        photo_header.addWidget(QLabel("Фотографические изображения"))
        self.add_photo_button = QPushButton("Добавить фото")
        self.remove_photo_button = style_danger_button(QPushButton("Удалить выбранное фото"))
        bind_icons(self, add_photo_button="camera", remove_photo_button="trash")
        photo_header.addStretch(1)
        photo_header.addWidget(self.add_photo_button)
        photo_header.addWidget(self.remove_photo_button)
        root.addLayout(photo_header)

        self.photo_list = QListWidget()
        self.photo_list.setMaximumHeight(120)
        self.add_photo_button.setToolTip("Добавить фотографии к новой внеплановой работе.")
        self.remove_photo_button.setToolTip("Выберите фотографию в списке, чтобы убрать её из новой работы.")
        self.work_combo.setToolTip("Выберите внеплановую работу из справочника.")
        self.mode_combo.setToolTip("Выберите расчёт по цене и объёму или ввод готовой стоимости.")
        self.price_edit.setToolTip("Фактическая цена за единицу в рублях.")
        self.amount_edit.setToolTip("Фактический объём за одно выполнение.")
        self.comment_edit.setToolTip("Дополнительные сведения о выполненной работе.")
        self.remove_photo_button.setEnabled(False)
        self.photo_list.itemSelectionChanged.connect(
            lambda: self.remove_photo_button.setEnabled(bool(self.photo_list.selectedItems()))
        )
        root.addWidget(self.photo_list)

        hint = QLabel(
            'При смене способа заполнения числа остаются в форме. Сохраняются только значения выбранного способа.'
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        root.addWidget(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.setText("Добавить")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        outer.addWidget(buttons)

        self.work_combo.currentIndexChanged.connect(self._update_work_type)
        self.work_combo.currentIndexChanged.connect(self._update_save)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        self.price_edit.textChanged.connect(self._sync_fact_fields)
        self.amount_edit.textChanged.connect(self._sync_fact_fields)
        self.count_edit.textChanged.connect(self._sync_fact_fields)
        self.cost_edit.textChanged.connect(self._sync_fact_fields)
        self.add_photo_button.clicked.connect(self._add_photos)
        self.remove_photo_button.clicked.connect(self._remove_photo)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        self._update_work_type()
        self._mode_changed()
        self.ensurePolished()
        # Preserve the natural field spacing; scroll instead of compressing it.
        self.form_content.setMinimumHeight(root.sizeHint().height())
        margins = outer.contentsMargins()
        self.setMinimumWidth(root.minimumSize().width() + margins.left() + margins.right()
                             + self.form_scroll.verticalScrollBar().sizeHint().width())
        preferred_height = self.form_content.minimumHeight() + buttons.sizeHint().height() + 34
        screen = self.screen()
        available_height = screen.availableGeometry().height() - 48 if screen else 720
        if parent is not None:
            available_height = min(available_height, parent.window().height() - 48)
        self.resize(max(700, self.minimumWidth()), min(preferred_height, available_height))

    def _mode_changed(self, *_args) -> None:
        mode = self.mode_combo.currentData()
        if mode == self._active_mode and self.mode_hint.text():
            return
        if self._active_mode == "total":
            self._manual_cost = self.cost_edit.text()
        self._active_mode = mode
        detailed = mode == "detail"
        self.fact_form.setRowVisible(self.price_edit, detailed)
        self.fact_form.setRowVisible(self.amount_edit, detailed)
        self.cost_edit.setReadOnly(detailed)
        self.count_edit.setToolTip("Целое количество выполнений для расчёта стоимости." if detailed else "Количество выполнений, если известно.")
        self.cost_edit.setToolTip("Стоимость рассчитывается по цене, объёму и количеству." if detailed else "Общая стоимость работы в рублях.")
        self.mode_hint.setText(
            "Введите цену, объём и количество; стоимость вычисляется автоматически."
            if detailed else
            "Введите готовую стоимость и, при необходимости, количество."
        )
        if not detailed:
            self._syncing_fact_fields = True
            self.cost_edit.setText(self._manual_cost)
            self._syncing_fact_fields = False
        self._sync_fact_fields()

    def _sync_fact_fields(self, *_args) -> None:
        if self._syncing_fact_fields:
            return
        if self.mode_combo.currentData() == "total":
            self._manual_cost = self.cost_edit.text()
            self._update_save()
            return
        calculated = calculate_fact_total_cost(
            self.price_edit.text().strip(),
            self.amount_edit.text().strip(),
            self.count_edit.text().strip(),
        )
        self._syncing_fact_fields = True
        try:
            self.cost_edit.setText(calculated or "")
        finally:
            self._syncing_fact_fields = False

        self._update_save()

    def _add_photos(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Выберите фото",
            "",
            "Изображения (*.jpg *.jpeg *.bmp *.gif)",
        )
        for raw in paths:
            path = Path(raw)
            if path in self._photo_paths:
                continue
            if len(self._photo_paths) >= 1000:
                QMessageBox.warning(
                    self,
                    "Слишком много фото",
                    "К одной внеплановой работе можно прикрепить не более 1000 фото.",
                )
                break
            if path.suffix.lower() not in _ALLOWED_PHOTO_EXTENSIONS:
                QMessageBox.warning(
                    self,
                    "Неподдерживаемый файл",
                    f"{path.name}: допустимы только jpg, jpeg, bmp и gif.",
                )
                continue
            try:
                size = path.stat().st_size
            except OSError as exc:
                QMessageBox.warning(self, "Не удалось прочитать файл", str(exc))
                continue
            if size > _MAX_PHOTO_SIZE:
                QMessageBox.warning(
                    self,
                    "Файл слишком большой",
                    f"{path.name}: размер превышает 50 МБ.",
                )
                continue
            if size <= 0:
                QMessageBox.warning(
                    self,
                    "Пустой файл",
                    f"{path.name}: файл пуст.",
                )
                continue
            self._photo_paths.append(path)
        self._reload_photo_paths()

    def _remove_photo(self) -> None:
        row = self.photo_list.currentRow()
        if row < 0:
            return
        self._photo_paths.pop(row)
        self._reload_photo_paths()

    def _reload_photo_paths(self) -> None:
        self.photo_list.clear()
        for path in self._photo_paths:
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            self.photo_list.addItem(f"{path.name} • {size / 1024:.1f} КБ")
            self.photo_list.item(self.photo_list.count() - 1).setToolTip(str(path))

    def photo_paths(self) -> list[Path]:
        return list(self._photo_paths)

    def _update_work_type(self) -> None:
        option = self.work_combo.currentData() or {}
        self.work_type_label.setText(option.get("workTypeName") or "—")
        self.unit_label.setText(option.get("unitName") or "—")

    def _input_problem(self) -> str:
        if self.work_combo.currentIndex() < 0:
            return "Выберите внеплановую работу."
        count = self.count_edit.text().strip()
        if count:
            try:
                if int(count) < 0:
                    raise ValueError
            except ValueError:
                return "Количество должно быть целым числом не меньше нуля."
        cost_text = self.cost_edit.text().strip()
        if not cost_text:
            if self.mode_combo.currentData() == "detail":
                return "Для расчёта укажите неотрицательные цену, объём и целое количество."
            return "Укажите фактическую стоимость."
        try:
            validate_fact_numbers(None, None, count, cost_text)
        except ValueError as exc:
            return str(exc)
        return ""

    def _update_save(self):
        problem = self._input_problem()
        self.save_button.setEnabled(not problem)
        self.save_button.setToolTip(problem or "Добавить работу в фиксацию открытого месяца.")

    def _accept(self) -> None:
        self._sync_fact_fields()
        problem = self._input_problem()
        if problem:
            QMessageBox.warning(self, "Проверьте данные работы", problem)
            return
        self.accept()

    def values(self) -> dict:
        option = dict(self.work_combo.currentData() or {})
        def clean(widget: QLineEdit) -> str | None:
            text = widget.text().strip()
            return text or None
        count_text = self.count_edit.text().strip()
        detailed = self.mode_combo.currentData() == "detail"
        return {
            "work_code": str(option.get("code") or ""),
            "work_name": str(option.get("name") or ""),
            "work_guid": str(option.get("guid") or ""),
            "work_type_code": option.get("workTypeCode"),
            "work_type_guid": option.get("workTypeGuid"),
            "work_type_name": option.get("workTypeName"),
            "unit_name": option.get("unitName"),
            "fact_price": clean(self.price_edit) if detailed else None,
            "fact_amount": clean(self.amount_edit) if detailed else None,
            "fact_count": int(count_text) if count_text else None,
            "fact_total_cost": clean(self.cost_edit),
            "comment": self.comment_edit.toPlainText().strip() or None,
        }
