"""Read a single meeting agenda on demand, without changing the fee document."""
from datetime import date
from html import escape
import re
from uuid import UUID

from PySide6.QtCore import Qt, QTimer, QUrl, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout,
)

from gis_jkh_assistant.browser.helper_update import version_parts
from gis_jkh_assistant.gis_integration import IntegrationError
from .gis_integration_worker import GisIntegrationWorker
from .icons import set_button_icon
from .styles import color


def _identity(item):
    return item.get("votingGuid"), item.get("votingVersionGuid")


def _card_url(item):
    try:
        guid = UUID(str(item.get("votingGuid")))
    except ValueError:
        return None
    return QUrl(f"https://my.dom.gosuslugi.ru/organization-cabinet/#!/voting/card/view/{guid}?fromTab=3")


_VOTING_FORMS = {
    "MEETING": "Собрание",
    "IN_PERSON": "Очное",
    "ABSENTEE": "Заочное",
    "IN_PERSON_ABSENTEE": "Очно-заочное",
    "FULL_TIME": "Очное",
    "PART_TIME": "Заочное",
    "FULL_PART_TIME": "Очно-заочное",
}


def _form_item(value):
    form = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", form):
        return QTableWidgetItem(form or "—")
    item = QTableWidgetItem(_VOTING_FORMS.get(form, "Не определена"))
    item.setToolTip(f"Код формы голосования в ГИС ЖКХ — {form}")
    return item


def _question_html(question):
    number = escape(str(question.get("number") or ""))
    title = f"№ {number}. " if number else ""
    text = escape(question["text"]).replace("\n", "<br>")
    result, tone = {
        "DECISION_IS_MADE": ("Решение принято", "success"),
        "DECISION_IS_NOT_MADE": ("Решение не принято", "danger"),
    }.get(question.get("result"), ("Итог не определён", "muted_text"))
    votes = " · ".join(f"{label} — {escape(str(question[key]))}"
                       for key, label in (("yes", "За"), ("no", "Против"), ("abstained", "Воздержались"))
                       if question.get(key) not in (None, ""))
    return (f'<p><b>{title}</b><span style="white-space:pre-wrap">{text}</span><br><span style="color:{color(tone)}">{result}</span>'
            f'{" · " if votes else ""}{votes}</p>')


class FeeProtocolDialog(QDialog):
    def __init__(self, parent, page, protocols, current=None):
        super().__init__(parent)
        self.page = page
        self.protocols = protocols
        self.house = page.repository.get_house(page._house_id)
        self._worker = None
        self._requested = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._load)
        self.setWindowTitle("Выбор протокола ОСС")
        self.resize(800, 570)
        layout = QVBoxLayout(self)
        caption = QLabel(self.house.address)
        caption.setTextFormat(Qt.TextFormat.PlainText)
        caption.setWordWrap(True)
        layout.addWidget(caption)
        self.table = QTableWidget(len(protocols), 3)
        self.table.setHorizontalHeaderLabels(("Номер протокола", "Дата протокола", "Форма голосования"))
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for row, item in enumerate(protocols):
            try:
                day = date.fromisoformat(item["protocolDate"]).strftime("%d.%m.%Y")
            except (KeyError, ValueError, TypeError):
                day = "—"
            self.table.setItem(row, 0, QTableWidgetItem(str(item.get("protocolCode") or "Без номера")))
            self.table.setItem(row, 1, QTableWidgetItem(day))
            self.table.setItem(row, 2, _form_item(item.get("votingForm")))
            for column in range(3):
                cell = self.table.item(row, column)
                if not cell.toolTip():
                    cell.setToolTip(f"Протокол {self.table.item(row, 0).text()} от {day}. Выберите строку для просмотра повестки.")
        layout.addWidget(self.table, 2)
        row_layout = QHBoxLayout()
        self.heading = QLabel("Повестка собрания")
        self.heading.setObjectName("ToolbarGroupLabel")
        row_layout.addWidget(self.heading, 1)
        self.retry = QPushButton("Повторить")
        set_button_icon(self.retry, "sync")
        self.retry.clicked.connect(self._load)
        self.open_card = QPushButton("Открыть протокол в ГИС ЖКХ")
        self.open_card.clicked.connect(self._open_card)
        for button in (self.retry, self.open_card):
            button.setAutoDefault(False)
            row_layout.addWidget(button)
        layout.addLayout(row_layout)
        self.preview = QTextBrowser()
        self.preview.setAccessibleName("Повестка собрания и итоги голосования")
        self.preview.setOpenLinks(False)
        layout.addWidget(self.preview, 4)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.choose = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.choose.setText("Выбрать протокол")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        index = next((i for i, item in enumerate(protocols)
                      if current and _identity(item) == _identity(current)), -1)
        self.table.setCurrentCell(index, 0 if index >= 0 else -1)
        self.table.itemSelectionChanged.connect(self._changed)
        self._changed()

    def selected(self):
        rows = self.table.selectionModel().selectedRows()
        return self.protocols[rows[0].row()] if rows else None

    def _changed(self):
        self._timer.stop()
        item = self.selected()
        self.choose.setEnabled(bool(item))
        self.open_card.setEnabled(bool(item and _card_url(item)))
        self.choose.setToolTip("Использовать выбранный протокол как основание." if item else "Выберите протокол в таблице.")
        self.open_card.setToolTip(
            "Открыть карточку собрания в браузере по умолчанию." if self.open_card.isEnabled() else
            "ГИС не передала корректный идентификатор собрания." if item else "Сначала выберите протокол."
        )
        self.retry.setToolTip("Повторно запросить повестку выбранного собрания из ГИС.")
        self.retry.hide()
        self.preview.setPlainText("Загружаем повестку…" if item else "Выберите протокол в таблице выше.")
        if item:
            self._timer.start()

    def _open_card(self):
        url = _card_url(self.selected() or {})
        if url and not QDesktopServices.openUrl(url):
            QMessageBox.warning(self, "Протокол", "Не удалось открыть карточку в браузере.")

    def _message(self, text):
        self.preview.setPlainText(text)
        self.retry.show()

    def _load(self):
        item = self.selected()
        if not item or self._worker or not self.isVisible():
            return
        self.retry.hide()
        gateway = self.page.integration_gateway
        status = gateway.status() if gateway else None
        if not status or not status.gis_page_ready:
            self._message("Для просмотра повестки откройте ГИС ЖКХ в браузере и подключите помощника.")
            return
        try:
            supported = version_parts(status.helper_version) >= (0, 1, 41)
        except ValueError:
            supported = False
        if not supported:
            self._message("Для просмотра повестки обновите помощника до версии 0.1.41 или новее.")
            return
        fias = self.house.fias_house_guid
        if not fias or fias not in item.get("fiasHouseCodes", []):
            self._message("Не удалось подтвердить адрес собрания. Обновите список протоколов дома.")
            return
        self._requested = _identity(item)
        payload = dict(votingGuid=self._requested[0], votingVersionGuid=self._requested[1], fiasHouseGuid=fias)
        try:
            # The page outlives this dialog. Closing the preview must not destroy a running QThread.
            worker = GisIntegrationWorker(gateway, "load_fee_protocol_agenda", payload, timeout=30, parent=self.page)
        except (ValueError, IntegrationError) as exc:
            self._message(str(exc))
            return
        self._worker = worker
        self.preview.setPlainText("Загружаем повестку…")
        worker.succeeded.connect(self._loaded)
        worker.failed.connect(self._failed)
        worker.finished.connect(self._finished)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _current(self):
        return self.isVisible() and self._requested == _identity(self.selected() or {})

    @Slot(dict)
    def _loaded(self, result):
        if not self._current():
            return
        self._timer.stop()
        questions = result.get("questions")
        if _identity(result) != self._requested:
            self._message("Версия протокола не совпадает. Обновите список протоколов дома.")
        elif not isinstance(questions, list) or not all(
            isinstance(q, dict) and isinstance(q.get("text"), str) and q["text"].strip() for q in questions
        ):
            self._message("Не удалось прочитать повестку из ГИС ЖКХ.")
        elif questions:
            self.preview.setHtml("".join(map(_question_html, questions)))
        else:
            self.preview.setPlainText("ГИС ЖКХ не передала повестку этого протокола.")

    @Slot(str)
    def _failed(self, message):
        if self._current():
            self._timer.stop()
            self._message(f"Не удалось загрузить повестку. {message}")

    @Slot()
    def _finished(self):
        self._worker = None
        if self.isVisible() and self.selected() and not self._current() and not self._timer.isActive():
            self._load()


def choose_protocol(parent, page, protocols, current):
    dialog = FeeProtocolDialog(parent, page, protocols, current)
    try:
        return dialog.selected() if dialog.exec() == QDialog.DialogCode.Accepted else None
    finally:
        dialog.deleteLater()
