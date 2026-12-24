"""Portable XLSX template for house charge areas and tariff history."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from gis_jkh_assistant.database.models import House, HouseTariff
from gis_jkh_assistant.period_dates import ParsedPeriodDate, parse_period_date


class HouseDataImportError(ValueError):
    """Raised when a house-data workbook is structurally invalid."""


@dataclass(frozen=True, slots=True)
class ImportedAreaRow:
    house_id: str | None
    address: str
    area: str
    row_number: int
    residential_area: str | None = None
    non_residential_area: str | None = None
    house_object_guid: str | None = None
    fias_house_guid: str | None = None
    gis_unique_house_number: str | None = None
    charge_explicit: bool = True


@dataclass(frozen=True, slots=True)
class ImportedTariffRow:
    house_id: str | None
    address: str
    start: ParsedPeriodDate
    amount: str
    row_number: int
    house_object_guid: str | None = None
    fias_house_guid: str | None = None
    gis_unique_house_number: str | None = None
    end: ParsedPeriodDate | None = None
    auto_renew: bool | None = None


@dataclass(frozen=True, slots=True)
class HouseDataImportResult:
    areas: tuple[ImportedAreaRow, ...]
    tariffs: tuple[ImportedTariffRow, ...]
    warnings: tuple[str, ...] = ()
    houses: tuple = ()
    people: tuple = ()


AREA_SHEET = "Площади"
TARIFF_SHEET = "Тарифы"
TARIFF_PERIOD_SHEET = "Сроки тарифов"
INSTRUCTION_SHEET = "Инструкция"
MIN_TARIFF_PAIRS = 20
IDENTITY_HEADERS = ["_house_object_guid", "_fias_house_guid", "_gis_unique_house_number"]
AREA_HEADERS = ["Площадь жилых помещений, м²", "Площадь нежилых помещений, м²"]


def _tariff_year_layout(histories: dict[str, list[HouseTariff]]) -> dict[int, tuple[int, bool]]:
    """Shared number of pairs per year and whether the first is reserved for 1 January."""
    counts: Counter[int] = Counter()
    january = set()
    for history in histories.values():
        counts |= Counter(t.start_year for t in history)
        january.update(t.start_year for t in history if (t.start_month, t.start_day) == (1, 1))
    if not counts:
        return {}

    split = {year for year in january if counts[year] > 1}
    layout = {}
    for year in range(min(counts), max(counts) + 1):
        layout[year] = (max(1, counts[year]), year in split)
    # A house without a January entry may have several later changes.
    for history in histories.values():
        later = Counter(t.start_year for t in history
                        if t.start_year in split and (t.start_month, t.start_day) != (1, 1))
        for year, count in later.items():
            layout[year] = (max(layout[year][0], 1 + count), True)
    return layout


def _tariff_date_headers(layout: dict[int, tuple[int, bool]]) -> list[str]:
    headers = []
    for year, (width, january) in layout.items():
        headers.append(f"{year}: с 01.01" if january else f"{year}: действует с")
        for index in range(1, width):
            headers.append(f"{year}: изменение" if index == 1 else f"{year}: изменение {index}")
    headers.extend(["Действует с"] * (MIN_TARIFF_PAIRS - len(headers)))
    return headers


def write_house_data_template(
    path: str | Path,
    *,
    houses: Iterable[House],
    tariffs_by_house: dict[str, Iterable[HouseTariff]],
    repository=None,
) -> None:
    """Write a reusable workbook prefilled with the current houses."""

    workbook = Workbook()
    instruction = workbook.active
    instruction.title = INSTRUCTION_SHEET
    instruction.append(["Импорт площадей и тарифов"])
    instruction["A1"].font = Font(bold=True, size=14)
    instructions = [
        "Лист «Площади»: заполните жилую, нежилую и/или начисляемую площадь. Если начисляемая не указана, используется сумма указанных жилой и нежилой; ноль сохраняется как значение.",
        "Лист «Тарифы»: один дом занимает одну строку, история идет вправо парами "
        "«Действует с» / «Тариф». Пустые пары можно пропускать.",
        "Адрес и все пары тарифов расположены подряд: можно вставлять сразу всю историю из другого файла. "
        "В шаблоне есть не менее 20 пар; более длинную историю вставляйте дальше вправо полными парами дат и тарифов.",
        "Годы в заголовках общие для всех домов. Пустая пара означает, что в ней нет новой записи. "
        "При импорте используется дата из ячейки, даже если год в заголовке другой.",
        "Перед вставкой проверьте адреса строк: порядок и число домов в файлах могут различаться.",
        "Дата «08.2025» означает начало с 01.08.2025.",
        "Дата «10.08.2025» сохраняется как точная дата 10.08.2025.",
        "Лист «Сроки тарифов» сохраняет окончание включительно и пролонгацию. Пары дат и сумм на листе «Тарифы» можно копировать как прежде.",
        "Если тариф не менялся, повторять его каждый год не обязательно.",
        "Старый вертикальный формат (одна строка = одна точка тарифа) тоже поддерживается.",
        "В шаблоне нет скрытых столбцов и служебных идентификаторов. Дома сопоставляются по адресу "
        "в выбранной УО, независимо от порядка строк. Неоднозначный адрес нужно сопоставить перед импортом.",
    ]
    for line in instructions:
        instruction.append([line])
    instruction.column_dimensions["A"].width = 105

    areas = workbook.create_sheet(AREA_SHEET)
    areas.append(["Адрес", "Площадь к начислению, м²", *AREA_HEADERS])
    _style_header(areas)

    sorted_houses = sorted(houses, key=lambda item: item.address.casefold())
    histories = {
        house.id: sorted(
            list(tariffs_by_house.get(house.id, ())),
            key=lambda item: item.effective_from_date,
        )
        for house in sorted_houses
    }
    layout = _tariff_year_layout(histories)
    date_headers = _tariff_date_headers(layout)
    tariffs = workbook.create_sheet(TARIFF_SHEET)
    tariff_header = ["Адрес"]
    for header in date_headers:
        tariff_header.extend([header, "Тариф, руб./м² в месяц"])
    tariffs.append(tariff_header)
    _style_header(tariffs)

    for house in sorted_houses:
        areas.append([house.address, house.charge_area or "", house.residential_area or "", house.non_residential_area or ""])

        tariff_row: list[object] = [house.address]
        by_year: dict[int, list[HouseTariff]] = {}
        for tariff in histories[house.id]:
            by_year.setdefault(tariff.start_year, []).append(tariff)
        for year, (width, january) in layout.items():
            entries = by_year.get(year, [])
            if january and entries and (entries[0].start_month, entries[0].start_day) != (1, 1):
                tariff_row.extend([None, None])
                width -= 1
            for tariff in entries:
                tariff_row.extend([tariff.effective_from_label, tariff.amount])
            tariff_row.extend([None, None] * (width - len(entries)))
        tariffs.append(tariff_row)

    periods = workbook.create_sheet(TARIFF_PERIOD_SHEET)
    periods.append(["Адрес", "Действует с", "Действует до включительно", "Пролонгировать на следующий год"])
    for house in sorted_houses:
        for tariff in histories[house.id]:
            periods.append([house.address, tariff.effective_from_label,
                            tariff.manual_end_date or (tariff.effective_to_date.isoformat() if tariff.effective_to_date else ""),
                            "Да" if tariff.auto_renew else "Нет"])
    _style_header(periods)
    periods.freeze_panes = "B2"
    periods.column_dimensions["A"].width = 70
    for column in ("B", "C", "D"):
        periods.column_dimensions[column].width = 32

    for row in range(2, areas.max_row + 1):
        for column in (2, 3, 4):
            areas.cell(row, column).number_format = "@"
    for row in range(2, tariffs.max_row + 1):
        for column in range(2, tariffs.max_column + 1):
            tariffs.cell(row, column).number_format = "@"

    for sheet in (areas, tariffs):
        sheet.freeze_panes = "B2"
        sheet.auto_filter.ref = sheet.dimensions
    areas.column_dimensions["A"].width = 70
    for column in ("B", "C", "D"):
        areas.column_dimensions[column].width = 28
    tariffs.column_dimensions["A"].width = 70
    for column in range(2, tariffs.max_column + 1):
        tariffs.column_dimensions[
            tariffs.cell(1, column).column_letter
        ].width = 25 if column % 2 == 0 else 28

    from .house_extra_data import write_extra_sheets
    write_extra_sheets(workbook, sorted_houses, repository)
    instruction.append(["Лист «Дома»: количество помещений, договор, сроки управления и адресные реквизиты акта. Перечень квартир и помещений не выгружается. Пустые ячейки не удаляют сохранённые значения; явный ноль меняет количество помещений на ноль."])
    instruction.append(["Листы «Представители домов» и «Подписанты УО»: одна строка — один период полномочий. Заполните ФИО, основание и точную дату начала; окончание необязательно и включается в период. Совпадение ФИО и даты начала обновляет существующую запись этого дома / УО. Для нового периода добавьте строку. Подпись и печать загружаются только в программе."])
    workbook.save(Path(path))


def parse_house_data_template(path: str | Path) -> HouseDataImportResult:
    """Parse the application house-data workbook."""

    workbook = load_workbook(Path(path), read_only=True, data_only=True)
    try:
        missing = [name for name in (AREA_SHEET, TARIFF_SHEET) if name not in workbook.sheetnames]
        if missing:
            raise HouseDataImportError(
                "В файле отсутствуют обязательные листы: " + ", ".join(missing)
            )

        areas_sheet = workbook[AREA_SHEET]
        tariffs_sheet = workbook[TARIFF_SHEET]
        _require_headers(
            areas_sheet,
            ["Адрес", "Площадь к начислению, м²"],
        )
        tariff_pairs = _tariff_column_pairs(tariffs_sheet)

        area_headers = [str(c.value or "").strip() for c in areas_sheet[1]]
        tariff_headers = [str(c.value or "").strip() for c in tariffs_sheet[1]]
        _require_unique_headers(areas_sheet, ["_house_id", *AREA_HEADERS, *IDENTITY_HEADERS])
        def identity_fields(values, headers):
            return {header[1:]: _text(_at(values, headers.index(header)))
                    for header in IDENTITY_HEADERS if header in headers}
        area_rows: list[ImportedAreaRow] = []
        tariff_rows: list[ImportedTariffRow] = []
        warnings: list[str] = []

        for row_number, values in enumerate(
            areas_sheet.iter_rows(min_row=2, values_only=True),
            start=2,
        ):
            house_id = _text(_at(values, area_headers.index("_house_id"))) if "_house_id" in area_headers else None
            address = _text(_at(values, area_headers.index("Адрес"))) or ""
            raw_area = _at(values, area_headers.index("Площадь к начислению, м²"))
            raw_components = [_at(values, area_headers.index(header)) if header in area_headers else None
                              for header in AREA_HEADERS]
            supplied = [v is not None and str(v).strip() != "" for v in (raw_area, *raw_components)]
            if not any(supplied):
                continue
            if not house_id and not address:
                raise HouseDataImportError(
                    f"Лист «{AREA_SHEET}», строка {row_number}: не указан дом."
                )
            try:
                components = [normalize_area(v) if present else None for v, present in zip(raw_components, supplied[1:])]
                area = normalize_area(raw_area) if supplied[0] else normalize_area(sum(
                    (Decimal(v.replace(",", ".")) for v in components if v is not None), Decimal(0)))
            except ValueError as exc:
                raise HouseDataImportError(
                    f"Лист «{AREA_SHEET}», строка {row_number}: {exc}"
                ) from exc
            area_rows.append(ImportedAreaRow(house_id, address, area, row_number, *components,
                                           **identity_fields(values, area_headers), charge_explicit=supplied[0]))

        seen_tariffs: set[tuple[str, str]] = set()
        recovered_rows = 0
        for row_number, cells in enumerate(
            tariffs_sheet.iter_rows(min_row=2),
            start=2,
        ):
            house_id = _text(_cell_value(cells, tariff_headers.index("_house_id") + 1)) if "_house_id" in tariff_headers else None
            address = _text(_cell_value(cells, tariff_headers.index("Адрес") + 1)) or ""
            row_pairs = tariff_pairs
            identities = identity_fields(tuple(c.value for c in cells), tariff_headers)
            recovered_pair = _legacy_overwritten_tariff_pair(cells, tariff_headers, tariff_pairs)
            if recovered_pair:
                row_pairs = [*tariff_pairs, recovered_pair]
                # These two cells contain a pasted tariff, not house GUIDs.
                identities.pop("house_object_guid", None)
                identities.pop("fias_house_guid", None)
                recovered_rows += 1

            for pair_number, (start_column, amount_column) in enumerate(
                row_pairs,
                start=1,
            ):
                start_cell = _cell(cells, start_column)
                amount_cell = _cell(cells, amount_column)
                raw_start = start_cell.value if start_cell is not None else None
                raw_amount = amount_cell.value if amount_cell is not None else None
                start_blank = raw_start is None or not str(raw_start).strip()
                amount_blank = raw_amount is None or not str(raw_amount).strip()

                if start_blank and amount_blank:
                    continue
                if start_blank or amount_blank:
                    raise HouseDataImportError(
                        f"Лист «{TARIFF_SHEET}», строка {row_number}, "
                        f"пара {pair_number}: заполните одновременно "
                        "«Действует с» и тариф."
                    )
                if not house_id and not address:
                    raise HouseDataImportError(
                        f"Лист «{TARIFF_SHEET}», строка {row_number}: не указан дом."
                    )

                try:
                    start = _parse_tariff_start_cell(start_cell)
                    amount = normalize_positive_decimal(raw_amount)
                except ValueError as exc:
                    raise HouseDataImportError(
                        f"Лист «{TARIFF_SHEET}», строка {row_number}, "
                        f"пара {pair_number}: {exc}"
                    ) from exc

                identity = house_id or _normalize_address(address)
                duplicate_key = (identity, start.value.isoformat())
                if duplicate_key in seen_tariffs:
                    raise HouseDataImportError(
                        f"Лист «{TARIFF_SHEET}», строка {row_number}, "
                        f"пара {pair_number}: для этого дома уже есть тариф "
                        "с такой датой начала."
                    )
                seen_tariffs.add(duplicate_key)
                tariff_rows.append(
                    ImportedTariffRow(house_id, address, start, amount, row_number, **identities)
                )

        if TARIFF_PERIOD_SHEET in workbook.sheetnames:
            limits = {}
            sheet = workbook[TARIFF_PERIOD_SHEET]
            headers = ["Адрес", "Действует с", "Действует до включительно", "Пролонгировать на следующий год"]
            _require_headers(sheet, headers)
            positions = [next(c.column - 1 for c in sheet[1] if str(c.value or "").strip() == header) for header in headers]
            for number, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
                if not any(v is not None and str(v).strip() for v in values):
                    continue
                try:
                    values = [_at(values, position) for position in positions]
                    address, start = _normalize_address(str(_at(values, 0) or "")), parse_period_date(_at(values, 1))
                    end = parse_period_date(_at(values, 2), boundary="end")
                    flag = str(_at(values, 3) or "").strip().casefold()
                    if not address or end.value < start.value or end.value.year >= 9999 or flag not in {"да", "нет"}:
                        raise ValueError("Проверьте адрес, даты и пролонгацию (Да/Нет).")
                    key = (address, start.value)
                    if key in limits:
                        raise ValueError("Повторный срок тарифа на одну дату.")
                    limits[key] = (end, flag == "да")
                except ValueError as exc:
                    raise HouseDataImportError(f"Лист «{TARIFF_PERIOD_SHEET}», строка {number}: {exc}") from exc
            tariff_rows = [replace(row, end=limits[key][0], auto_renew=limits[key][1])
                           if (key := (_normalize_address(row.address), row.start.value)) in limits else row
                           for row in tariff_rows]

        if recovered_rows:
            warnings.append(
                f"В старом шаблоне последняя пара тарифа попала в скрытые служебные столбцы. "
                f"Эти пары прочитаны как тарифы, включая последний период. Строк: {recovered_rows}. "
                "Для следующего заполнения экспортируйте новый шаблон без скрытых столбцов."
            )
        if not area_rows and not tariff_rows:
            warnings.append("В файле нет заполненных площадей или тарифов.")

        from .house_extra_data import parse_extra_sheets
        extra_houses, extra_people = parse_extra_sheets(workbook)
        if extra_houses or extra_people:
            warnings = [text for text in warnings if text != "В файле нет заполненных площадей или тарифов."]
        return HouseDataImportResult(
            areas=tuple(area_rows),
            tariffs=tuple(tariff_rows),
            warnings=tuple(warnings),
            houses=extra_houses, people=extra_people,
        )
    finally:
        workbook.close()


def normalize_positive_decimal(value: object) -> str:
    text = str(value or "").replace("\u00a0", "").replace(" ", "").replace(",", ".").strip()
    try:
        decimal = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"некорректное число: {value!r}.") from exc
    if not decimal.is_finite() or decimal <= 0:
        raise ValueError("значение должно быть конечным числом больше нуля.")
    result = format(decimal, "f")
    if "." in result:
        result = result.rstrip("0").rstrip(".")
    return result.replace(".", ",")


def _tariff_column_pairs(sheet) -> list[tuple[int, int]]:  # noqa: ANN001
    _require_headers(sheet, ["Адрес"])
    _require_unique_headers(sheet, ["_house_id"])
    _require_unique_headers(sheet, IDENTITY_HEADERS)
    headers = [str(cell.value if cell.value is not None else "").strip() for cell in sheet[1]]
    # The year is a visual guide. Pasted ranges can start in a different year.
    for index, header in enumerate(headers):
        if re.fullmatch(r"[0-9]{4}: (?:действует с|с 01\.01|изменение(?: [0-9]+)?)", header, re.IGNORECASE):
            headers[index] = "Действует с"
    start_header, amount_header = "Действует с", "Тариф, руб./м² в месяц"
    first_pair = next((i for i, header in enumerate(headers) if header == start_header), None)
    metadata_headers = {"_house_id", "Адрес", *IDENTITY_HEADERS}
    if (first_pair is None
            or "Адрес" not in headers[:first_pair]
            or any(header not in metadata_headers for header in headers[:first_pair])):
        raise HouseDataImportError(
            f"Лист «{sheet.title}» имеет неизвестную структуру. "
            "Сформируйте новый шаблон в приложении."
        )
    pairs: list[tuple[int, int]] = []
    column = first_pair
    while column < len(headers):
        if headers[column:column + 2] == [start_header, amount_header]:
            pairs.append((column + 1, column + 2))
            column += 2
            continue

        # Older templates put portable house IDs after the tariff history.
        # They remain readable, but extending past those IDs is ambiguous.
        if pairs and headers[column] in IDENTITY_HEADERS:
            while column < len(headers) and headers[column] in IDENTITY_HEADERS:
                column += 1
            if any(headers[column:]) or _last_populated_column(sheet, column + 1) is not None:
                raise HouseDataImportError(
                    f"Лист «{sheet.title}»: данные после служебных столбцов старого шаблона. "
                    "Сформируйте новый шаблон и вставьте историю рядом с адресом."
                )
            return pairs

        if pairs and not any(headers[column:]):
            # A continuous paste can extend beyond the preallocated header.
            # Include every occupied trailing pair so it cannot be silently lost.
            last_column = _last_populated_column(sheet, column + 1)
            if last_column is not None:
                pairs.extend((start, start + 1) for start in range(column + 1, last_column + 1, 2))
            return pairs

        raise HouseDataImportError(
            f"Лист «{sheet.title}»: неверные заголовки в паре {len(pairs) + 1}. "
            "Ожидаются «Действует с» и «Тариф, руб./м² в месяц»."
        )
    return pairs


def _legacy_overwritten_tariff_pair(cells, headers, pairs):
    """Recover a complete pasted pair occupying the old trailing GUID columns.

    A real GUID cannot parse as a date. Do not discard other identity evidence,
    or infer tariffs from arbitrary malformed identifiers.
    """
    first = pairs[-1][1]  # Zero-based index immediately after the last pair.
    if headers[first:first + 3] != IDENTITY_HEADERS:
        return None
    start_cell = _cell(cells, first + 1)
    amount = _cell_value(cells, first + 2)
    start_value = start_cell.value if start_cell else None
    if start_value is None or not str(start_value).strip():
        try:
            normalize_positive_decimal(amount)
        except ValueError:
            return None
        # Let the normal pair validation explain the missing date.
        return first + 1, first + 2
    try:
        _parse_tariff_start_cell(start_cell)
    except ValueError:
        return None
    return first + 1, first + 2


def _last_populated_column(sheet, first_column: int) -> int | None:  # noqa: ANN001
    if first_column > sheet.max_column:
        return None
    last_column = None
    for values in sheet.iter_rows(min_row=2, min_col=first_column, values_only=True):
        for column, value in enumerate(values, first_column):
            if value is not None and str(value).strip():
                last_column = max(last_column or column, column)
    return last_column


def _parse_tariff_start_cell(cell) -> ParsedPeriodDate:  # noqa: ANN001
    if cell is None:
        raise ValueError("Дата не заполнена.")

    value = cell.value
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        number_format = str(getattr(cell, "number_format", "") or "").lower()
        number_format = number_format.replace("\\", "")
        month_only_format = (
            "m" in number_format
            and "y" in number_format
            and "d" not in number_format
        )
        if month_only_format:
            return ParsedPeriodDate(
                value=date(value.year, value.month, 1),
                precision="month",
            )
        return ParsedPeriodDate(value=value, precision="day")

    return parse_period_date(value, boundary="start")


def _cell(cells: tuple[object, ...], column: int):  # noqa: ANN001
    index = column - 1
    return cells[index] if 0 <= index < len(cells) else None


def _cell_value(cells: tuple[object, ...], column: int) -> object | None:
    cell = _cell(cells, column)
    return cell.value if cell is not None else None


def _style_header(sheet) -> None:  # noqa: ANN001
    for cell in sheet[1]:
        cell.font = Font(bold=True)


def _require_headers(sheet, expected: list[str]) -> None:  # noqa: ANN001
    actual = [str(cell.value or "").strip() for cell in sheet[1]]
    if any(actual.count(header) != 1 for header in expected):
        raise HouseDataImportError(
            f"Лист «{sheet.title}» имеет неизвестную структуру. "
            "Сформируйте новый шаблон в приложении."
        )


def _require_unique_headers(sheet, expected: list[str]) -> None:  # noqa: ANN001
    actual = [str(cell.value or "").strip() for cell in sheet[1]]
    if any(actual.count(header) > 1 for header in expected):
        raise HouseDataImportError(
            f"Лист «{sheet.title}»: повторяются заголовки столбцов. "
            "Сформируйте новый шаблон в приложении."
        )


def _at(values: tuple[object, ...], index: int) -> object | None:
    return values[index] if index < len(values) else None


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalize_address(value: str) -> str:
    return " ".join(value.split()).casefold()


def normalize_area(value):
    text = str(value).replace("\u00a0", "").replace(" ", "").replace(",", ".").strip()
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"некорректная площадь: {value!r}.") from exc
    if not number.is_finite() or number < 0:
        raise ValueError("площадь должна быть конечным неотрицательным числом.")
    return "0" if number == 0 else normalize_positive_decimal(number)


def resolve_house_row(row, houses):
    """Require all supplied identity evidence to agree; never match row numbers."""
    houses = list(houses)
    by_id = {h.id: h for h in houses}
    address = _normalize_address(row.address)
    identities = {key: str(getattr(row, key, None) or "").strip().casefold()
                  for key in ("house_object_guid", "fias_house_guid", "gis_unique_house_number")}
    identities = {key: value for key, value in identities.items() if value}
    if row.house_id in by_id:
        house = by_id[row.house_id]
        if address and _normalize_address(house.address) != address:
            raise ValueError("служебный идентификатор и адрес указывают на разные дома")
        if any(str(getattr(house, key) or "").casefold() != value for key, value in identities.items()):
            raise ValueError("идентификаторы дома противоречат друг другу")
        return house
    # Portable GIS identifiers take precedence after local IDs have changed.
    if identities:
        matches = [h for h in houses if all(str(getattr(h, key) or "").casefold() == value
                                            for key, value in identities.items())]
        if len(matches) == 1 and (not address or _normalize_address(matches[0].address) == address):
            return matches[0]
        raise ValueError("идентификаторы ГИС не удалось однозначно сопоставить с адресом у выбранной УО")
    matches = [h for h in houses if address and _normalize_address(h.address) == address]
    if len(matches) == 1:
        return matches[0]
    raise ValueError("адрес отсутствует у выбранной УО или встречается несколько раз; выберите дом вручную")


def area_values_for_house(row, house):
    """Blank component cells retain existing values before deriving charge area."""
    fields = {name: getattr(row, name) for name in ("residential_area", "non_residential_area")
              if getattr(row, name) is not None}
    area = row.area
    if not row.charge_explicit:
        effective = [fields.get(name, getattr(house, name)) for name in ("residential_area", "non_residential_area")]
        area = normalize_area(sum((Decimal(normalize_area(v).replace(",", "."))
                                   for v in effective if v is not None and str(v).strip()), Decimal(0)))
    return {"charge_area": area, **fields}
