"""Small edit dialogs for organizations and manual houses."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from PySide6.QtWidgets import (
    QDialog,
    QCheckBox,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from gis_jkh_assistant.database.models import House, HouseTariff, ManagementOrganization
from gis_jkh_assistant.period_dates import parse_period_date
from gis_jkh_assistant.database.tariff_renewal import year_end

from .widgets import SafeSpinBox


class OrganizationForm(QWidget):
    """The existing four organization fields, shared by the page and add dialog."""

    def __init__(self, parent=None, organization: ManagementOrganization | None = None) -> None:
        super().__init__(parent)
        self.name_edit = QLineEdit(organization.name if organization else "")
        self.ogrn_edit = QLineEdit(organization.ogrn if organization else "")
        self.kpp_edit = QLineEdit((organization.kpp or "") if organization else "")
        self.comment_edit = QPlainTextEdit((organization.comment or "") if organization else "")
        self.comment_edit.setMaximumHeight(90)
        self.name_edit.setToolTip("Укажите название УО, которое будет видно в программе и в актах.")
        self.ogrn_edit.setToolTip("Регистрационный номер организации. Обязательное поле.")
        self.kpp_edit.setToolTip("Код причины постановки на учёт, если он есть.")
        self.comment_edit.setToolTip("Заметка к карточке организации.")

        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow("Наименование *", self.name_edit)
        form.addRow("ОГРН *", self.ogrn_edit)
        form.addRow("КПП", self.kpp_edit)
        form.addRow("Комментарий", self.comment_edit)

    def values(self) -> dict[str, str | None]:
        return {
            "name": self.name_edit.text().strip(),
            "ogrn": self.ogrn_edit.text().strip(),
            "kpp": self.kpp_edit.text().strip() or None,
            "comment": self.comment_edit.toPlainText().strip() or None,
        }

    def validate(self) -> bool:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Не заполнено поле", "Укажите наименование УО.")
            self.name_edit.setFocus()
            return False
        if not self.ogrn_edit.text().strip():
            QMessageBox.warning(self, "Не заполнено поле", "Укажите ОГРН УО.")
            self.ogrn_edit.setFocus()
            return False
        return True

    def set_organization(self, organization: ManagementOrganization | None) -> None:
        self.name_edit.setText(organization.name if organization else "")
        self.ogrn_edit.setText(organization.ogrn if organization else "")
        self.kpp_edit.setText((organization.kpp or "") if organization else "")
        self.comment_edit.setPlainText((organization.comment or "") if organization else "")


class OrganizationDialog(QDialog):
    def __init__(self, parent=None, organization: ManagementOrganization | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Управляющая организация")
        self.setMinimumWidth(500)
        self.form = OrganizationForm(self, organization)
        for name in ("name_edit", "ogrn_edit", "kpp_edit", "comment_edit"):
            setattr(self, name, getattr(self.form, name))
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.setText("Сохранить")
        self.save_button.setObjectName("PrimaryButton")
        self.name_edit.textChanged.connect(self._update_save)
        self.ogrn_edit.textChanged.connect(self._update_save)
        self._update_save()
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.form)
        layout.addWidget(buttons)

    def _update_save(self):
        ready = bool(self.name_edit.text().strip() and self.ogrn_edit.text().strip())
        self.save_button.setEnabled(ready)
        self.save_button.setToolTip("Сохранить организацию." if ready else "Укажите наименование и ОГРН.")

    def values(self) -> dict[str, str | None]:
        return self.form.values()

    def _validate_and_accept(self) -> None:
        if self.form.validate():
            super().accept()


class HouseDialog(QDialog):
    def __init__(self, parent=None, house: House | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Дом")
        self.setMinimumWidth(560)

        self.address_edit = QLineEdit(house.address if house else "")
        self.object_guid_edit = QLineEdit((house.house_object_guid or "") if house else "")
        self.gis_guid_edit = QLineEdit((house.gis_house_guid or "") if house else "")
        self.fias_guid_edit = QLineEdit((house.fias_house_guid or "") if house else "")
        self.unique_number_edit = QLineEdit((house.gis_unique_house_number or "") if house else "")
        self.cadastral_edit = QLineEdit((house.cadastral_number or "") if house else "")
        self.charge_area_edit = QLineEdit((house.charge_area or "") if house else "")
        self.charge_area_edit.setPlaceholderText("Например: 395,6")
        self.management_start_edit = QLineEdit(
            (house.management_start_date or "") if house else ""
        )
        self.management_start_edit.setPlaceholderText("ДД.ММ.ГГГГ")
        self.management_end_edit = QLineEdit(
            (house.management_end_date or "") if house else ""
        )
        self.management_end_edit.setPlaceholderText("ДД.ММ.ГГГГ или пусто")
        self.management_agreement_number_edit = QLineEdit(
            (house.management_agreement_number or "") if house else ""
        )
        self.management_agreement_date_edit = QLineEdit(
            (house.management_agreement_date or "") if house else ""
        )
        self.management_agreement_date_edit.setPlaceholderText("ДД.ММ.ГГГГ")
        self.residential_spin = SafeSpinBox()
        self.residential_spin.setRange(0, 100000)
        self.residential_spin.setValue(house.residential_premises_count if house else 0)
        self.non_residential_spin = SafeSpinBox()
        self.non_residential_spin.setRange(0, 100000)
        self.non_residential_spin.setValue(house.non_residential_premises_count if house else 0)

        # Keep the working fields before optional technical identifiers.
        form = QFormLayout()
        form.addRow("Адрес *", self.address_edit)
        form.addRow("Начало управления", self.management_start_edit)
        form.addRow("Окончание управления", self.management_end_edit)
        form.addRow("Номер договора управления", self.management_agreement_number_edit)
        form.addRow("Дата договора управления", self.management_agreement_date_edit)
        form.addRow("Площадь к начислению, м²", self.charge_area_edit)
        form.addRow("Жилых помещений", self.residential_spin)
        form.addRow("Нежилых помещений", self.non_residential_spin)

        self.ids_toggle = QPushButton("Связь с ГИС и идентификаторы")
        self.address_edit.setToolTip("Укажите полный адрес дома, включая номер и корпус.")
        self.management_start_edit.setToolTip("Первый день управления домом.")
        self.management_end_edit.setToolTip("Первый день, когда дом уже не в управлении. Оставьте пустым для действующего договора.")
        self.management_agreement_date_edit.setToolTip("Дата заключения договора. Начало управления указывается отдельно.")
        self.management_agreement_number_edit.setToolTip("Номер договора управления домом.")
        self.charge_area_edit.setToolTip("Площадь для расчёта стоимости работ по тарифу в м².")
        self.residential_spin.setToolTip("Количество жилых помещений в доме.")
        self.non_residential_spin.setToolTip("Количество нежилых помещений в доме.")
        self.ids_toggle.setCheckable(True)
        self.ids_toggle.setToolTip("Показать или скрыть идентификаторы дома в ГИС и ФИАС.")
        self.ids_toggle.setAccessibleDescription("Показать или скрыть технические реквизиты дома")
        self.ids_group = QWidget()
        ids_form = QFormLayout(self.ids_group)
        ids_form.addRow("GUID объекта жилищного фонда", self.object_guid_edit)
        ids_form.addRow("HOUSEGUID ГИС ЖКХ", self.gis_guid_edit)
        ids_form.addRow("HOUSEGUID ФИАС", self.fias_guid_edit)
        ids_form.addRow("Уникальный номер дома", self.unique_number_edit)
        ids_form.addRow("Кадастровый номер", self.cadastral_edit)
        self.ids_toggle.toggled.connect(self.ids_group.setVisible)
        show_ids = bool(house and any(
            (house.house_object_guid, house.gis_house_guid, house.fias_house_guid,
             house.gis_unique_house_number, house.cadastral_number)
        ))
        self.ids_toggle.setChecked(show_ids)
        self.ids_group.setVisible(show_ids)

        self.form_content = QWidget()
        content = QVBoxLayout(self.form_content)
        content.addLayout(form)
        content.addWidget(self.ids_toggle)
        content.addWidget(self.ids_group)
        content.addStretch(1)
        self.form_scroll = QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        self.form_scroll.setWidget(self.form_content)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        self.save_button = save_button
        self.address_edit.textChanged.connect(self._update_save)
        self._update_save()
        save_button.setText("Добавить дом" if house is None else "Сохранить")
        save_button.setObjectName("PrimaryButton")
        cancel_button.setText("Отмена")
        save_button.clicked.connect(self._validate_and_accept)
        cancel_button.clicked.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.form_scroll, 1)
        layout.addWidget(buttons)
        self.resize(620, 630)

    def _update_save(self):
        ready = bool(self.address_edit.text().strip())
        self.save_button.setEnabled(ready)
        self.save_button.setToolTip("Добавить дом в выбранную УО." if ready else "Укажите адрес дома.")

    def values(self) -> dict[str, object]:
        return {
            "address": self.address_edit.text().strip(),
            "house_object_guid": self.object_guid_edit.text().strip() or None,
            "gis_house_guid": self.gis_guid_edit.text().strip() or None,
            "fias_house_guid": self.fias_guid_edit.text().strip() or None,
            "gis_unique_house_number": self.unique_number_edit.text().strip() or None,
            "cadastral_number": self.cadastral_edit.text().strip() or None,
            "charge_area": self.charge_area_edit.text().strip() or None,
            "management_start_date": self.management_start_edit.text().strip() or None,
            "management_end_date": self.management_end_edit.text().strip() or None,
            "management_agreement_number": self.management_agreement_number_edit.text().strip() or None,
            "management_agreement_date": self.management_agreement_date_edit.text().strip() or None,
            "management_data_source": "manual",
            "residential_premises_count": self.residential_spin.value(),
            "non_residential_premises_count": self.non_residential_spin.value(),
        }

    def _validate_and_accept(self) -> None:
        if not self.address_edit.text().strip():
            QMessageBox.warning(self, "Не заполнено поле", "Укажите адрес дома.")
            self.address_edit.setFocus()
            return
        for label, widget in (
            ("Начало управления", self.management_start_edit),
            ("Окончание управления", self.management_end_edit),
            ("Дата договора управления", self.management_agreement_date_edit),
        ):
            value = widget.text().strip()
            if not value:
                continue
            try:
                datetime.strptime(value, "%d.%m.%Y")
            except ValueError:
                QMessageBox.warning(
                    self,
                    "Проверьте дату",
                    f"Поле «{label}» должно быть в формате ДД.ММ.ГГГГ.",
                )
                widget.setFocus()
                return
        super().accept()



class HouseTariffDialog(QDialog):
    def __init__(
        self,
        parent=None,
        tariff: HouseTariff | None = None,
        *,
        default_start_year: int | None = None,
        default_start_month: int | None = None,
        default_start_day: int = 1,
        default_start_precision: str = "month",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Тариф дома")
        self.setMinimumWidth(560)

        self.amount_edit = QLineEdit(tariff.amount if tariff else "")
        self.amount_edit.setPlaceholderText("Например: 25,04")

        if tariff:
            start_text = tariff.effective_from_label
        elif default_start_year and default_start_month:
            if default_start_precision == "day":
                start_text = (
                    f"{int(default_start_day):02d}."
                    f"{int(default_start_month):02d}.{int(default_start_year)}"
                )
            else:
                start_text = f"{int(default_start_month):02d}.{int(default_start_year)}"
        else:
            today = date.today()
            start_text = f"{today.month:02d}.{today.year}"

        self.start_date_edit = QLineEdit(start_text)
        self.start_date_edit.setPlaceholderText("08.2025 или 10.08.2025")
        self.start_date_edit.setToolTip(
            "ММ.ГГГГ означает первый день месяца. "
            "ДД.ММ.ГГГГ сохраняет точную дату."
        )
        end = None
        if tariff:
            if tariff.gis_fee_guid:
                end = tariff.effective_to_date
            elif tariff.manual_end_date:
                end = date.fromisoformat(tariff.manual_end_date)
        if end is None:
            end = year_end(parse_period_date(start_text).value)
        self.end_date_edit = QLineEdit(end.strftime("%d.%m.%Y"))
        self._suggested_end = self.end_date_edit.text()
        self.start_date_edit.textChanged.connect(self._suggest_end)
        self.end_date_edit.setPlaceholderText("ММ.ГГГГ или ДД.ММ.ГГГГ")
        self.end_date_edit.setToolTip(
            "Дата включительно. ММ.ГГГГ означает последний день месяца."
        )
        self.auto_renew_checkbox = QCheckBox("Пролонгировать на следующий год")
        self.amount_edit.setToolTip("Месячная плата за 1 м² в рублях. Например, 25,04.")
        self.auto_renew_checkbox.setToolTip(
            "Создавать следующий годовой период по той же цене, пока не задан новый тариф."
        )
        self.auto_renew_checkbox.setChecked(bool(tariff.auto_renew) if tariff else True)

        explanation = QLabel(
            ("Будет создан локальный тариф с приоритетом перед сведениями ГИС. "
             "Размещённые сведения и основание в ГИС не изменятся. " if tariff and tariff.gis_fee_guid else "")
            + "Укажите дату, с которой меняется тариф. Можно использовать ММ.ГГГГ "
            "(например 08.2025 — это 01.08.2025) или точную дату ДД.ММ.ГГГГ "
            "(например 10.08.2025). Окончание можно указать вручную без добавления "
            "нового тарифа. При пролонгации для нужного года сохраняется следующий "
            "годовой период с той же ценой. "
            "Новый тариф всегда ограничивает предыдущий днём накануне своего начала."
        )
        explanation.setWordWrap(True)
        explanation.setObjectName("Muted")

        form = QFormLayout()
        form.addRow("Тариф, руб./м² в месяц *", self.amount_edit)
        form.addRow("Действует с *", self.start_date_edit)
        form.addRow("Действует до включительно *", self.end_date_edit)
        form.addRow(self.auto_renew_checkbox)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        save_button.setText("Сохранить")
        save_button.setObjectName("PrimaryButton")
        cancel_button.setText("Отмена")
        save_button.clicked.connect(self._validate_and_accept)
        cancel_button.clicked.connect(self.reject)
        self.save_button = save_button
        for field in (self.amount_edit, self.start_date_edit, self.end_date_edit):
            field.textChanged.connect(self._update_save)
        self._update_save()

        layout = QVBoxLayout(self)
        layout.addWidget(explanation)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def _update_save(self):
        ready = all(field.text().strip() for field in (self.amount_edit, self.start_date_edit, self.end_date_edit))
        self.save_button.setEnabled(ready)
        self.save_button.setToolTip("Сохранить тариф." if ready else "Заполните сумму и обе даты тарифа.")

    def _suggest_end(self):
        if self.end_date_edit.text() != self._suggested_end:
            return
        try:
            end = year_end(parse_period_date(self.start_date_edit.text()).value)
        except ValueError:
            return
        self._suggested_end = end.strftime("%d.%m.%Y")
        self.end_date_edit.setText(self._suggested_end)

    def values(self) -> dict[str, object]:
        parsed = parse_period_date(self.start_date_edit.text(), boundary="start")
        end = parse_period_date(self.end_date_edit.text(), boundary="end").value
        if end.year >= 9999:
            raise ValueError("Укажите конечную дату периода тарифа.")
        if end < parsed.value:
            raise ValueError("Окончание периода не может быть раньше начала.")
        return {
            "amount": self.amount_edit.text().strip(),
            "start_year": parsed.value.year,
            "start_month": parsed.value.month,
            "start_day": parsed.value.day,
            "start_precision": parsed.precision,
            "end_year": end.year,
            "end_month": end.month,
            "end_day": end.day,
            "auto_renew": self.auto_renew_checkbox.isChecked(),
        }

    def _validate_and_accept(self) -> None:
        raw = (
            self.amount_edit.text()
            .replace("\u00a0", "")
            .replace(" ", "")
            .replace(",", ".")
        )
        try:
            amount = Decimal(raw)
        except InvalidOperation:
            amount = Decimal("0")
        if not amount.is_finite() or amount <= 0:
            QMessageBox.warning(
                self,
                "Проверьте тариф",
                "Укажите тариф больше нуля.",
            )
            self.amount_edit.setFocus()
            return

        try:
            parse_period_date(self.start_date_edit.text(), boundary="start")
        except ValueError as exc:
            QMessageBox.warning(self, "Проверьте дату", str(exc))
            self.start_date_edit.setFocus()
            return

        try:
            self.values()
        except ValueError as exc:
            QMessageBox.warning(self, "Проверьте дату", str(exc))
            self.end_date_edit.setFocus()
            return

        super().accept()
