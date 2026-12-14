"""Bringing a firm's records in from a spreadsheet (F13).

One kind per file: customers, contacts, buildings, lifts, contracts or opening
balances. Every row goes through the same serializer or service the screens
use, so an imported record obeys every rule a typed one does.

All or nothing. The rows are written inside one transaction; when any row is
wrong, or the caller only asked to preview, the transaction is rolled back and
the answer lists every row's errors. Rows refer to records made by earlier
rows of the same file, so a preview runs the real writes too.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import IntegrityError, transaction
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.request import Request

from apps.onboarding.data.columns import (
    CHOICES,
    COLUMNS,
    FALSE_WORDS,
    MESSAGES,
    TRUE_WORDS,
)

MAX_ROWS = 2000
MAX_BYTES = 5 * 1024 * 1024
KINDS = tuple(COLUMNS)

# The permission resource a kind writes, and the action it needs.
RESOURCES = {
    "customers": "customer",
    "contacts": "customer",
    "buildings": "building",
    "elevators": "elevator",
    "contracts": "contract",
    "openings": "ledger_admin",
}


class Unreadable(Exception):
    """The file is not a sheet this importer can read. Says why, in Turkish."""


def header_of(name: str, required: bool) -> str:
    return f"{name} *" if required else name


def _clean_header(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("*", "")).strip().casefold()


# Reading ----------------------------------------------------------------------------


def read_rows(name: str, content: bytes) -> list[list[Any]]:
    """The sheet's rows, the header first. Blank rows are dropped."""
    if len(content) > MAX_BYTES:
        raise Unreadable(MESSAGES["file_too_heavy"])
    if name.lower().endswith(".csv"):
        rows = _read_csv(content)
    else:
        rows = _read_xlsx(content)
    rows = [row for row in rows if any(_blank(cell) is False for cell in row)]
    if not rows:
        raise Unreadable(MESSAGES["file_empty"])
    if len(rows) - 1 > MAX_ROWS:
        raise Unreadable(MESSAGES["file_too_large"].format(limit=MAX_ROWS))
    return rows


def _blank(cell: Any) -> bool:
    return cell is None or (isinstance(cell, str) and not cell.strip())


def _read_csv(content: bytes) -> list[list[Any]]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1254", errors="replace")
    first = text.split("\n", 1)[0]
    delimiter = ";" if first.count(";") >= first.count(",") else ","
    return [list(row) for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _read_xlsx(content: bytes) -> list[list[Any]]:
    from openpyxl import load_workbook

    try:
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as error:  # openpyxl raises a zoo of types on a bad file
        raise Unreadable(MESSAGES["file_unreadable"]) from error
    sheet = book.worksheets[0]
    rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    book.close()
    return rows


# Cells ------------------------------------------------------------------------------


class CellError(Exception):
    pass


def _text(cell: Any) -> str:
    if cell is None:
        return ""
    if isinstance(cell, float) and cell.is_integer():
        return str(int(cell))
    if isinstance(cell, datetime):
        return cell.date().isoformat()
    return str(cell).strip()


def _int(cell: Any) -> int:
    if isinstance(cell, int | float) and float(cell).is_integer():
        return int(cell)
    text = _text(cell).replace(".", "").replace(" ", "")
    if not re.fullmatch(r"-?\d+", text):
        raise CellError(MESSAGES["not_number"])
    return int(text)


def _decimal(cell: Any) -> str:
    if isinstance(cell, int | float | Decimal):
        return str(Decimal(str(cell)))
    text = _text(cell).replace(" ", "").replace("₺", "")
    if "," in text:
        # Turkish: 1.234,56
        text = text.replace(".", "").replace(",", ".")
    try:
        return str(Decimal(text))
    except InvalidOperation as error:
        raise CellError(MESSAGES["not_number"]) from error


def _date(cell: Any) -> str:
    if isinstance(cell, datetime):
        return cell.date().isoformat()
    if isinstance(cell, date):
        return cell.isoformat()
    text = _text(cell)
    for pattern in ("%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%y"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            continue
    raise CellError(MESSAGES["not_date"])


def _bool(cell: Any) -> bool:
    if isinstance(cell, bool):
        return cell
    word = _text(cell).casefold()
    if word in TRUE_WORDS:
        return True
    if word in FALSE_WORDS:
        return False
    raise CellError(MESSAGES["not_bool"])


def _choice(group: str, cell: Any) -> str:
    labels = CHOICES[group]
    word = _text(cell).casefold()
    for label, value in labels.items():
        if word in (label.casefold(), value):
            return value
    raise CellError(MESSAGES["not_choice"].format(values=", ".join(labels)))


# References -------------------------------------------------------------------------


def find_customer(text: str) -> Any:
    from apps.customers.models import Customer
    from core.crypto import fingerprint
    from core.text import normalize

    digits = re.sub(r"\D", "", text)
    if digits == text.replace(" ", "") and len(digits) == 10:
        found = list(Customer.objects.filter(tax_number=digits)[:2])
    elif digits == text.replace(" ", "") and len(digits) == 11:
        found = list(Customer.objects.filter(national_id_fingerprint=fingerprint(digits))[:2])
        if not found:
            found = list(Customer.objects.filter(tax_number=digits)[:2])
    else:
        found = list(Customer.objects.filter(legal_name_normalized=normalize(text))[:2])
    if not found:
        raise CellError(MESSAGES["customer_missing"])
    if len(found) > 1:
        raise CellError(MESSAGES["customer_ambiguous"])
    return found[0]


def find_building(text: str, customer: Any | None) -> Any:
    from apps.properties.models import Building

    buildings = Building.objects.filter(name__iexact=text)
    if customer is not None:
        buildings = buildings.filter(customer=customer)
    found = list(buildings[:2])
    if not found:
        raise CellError(MESSAGES["building_missing"])
    if len(found) > 1:
        raise CellError(MESSAGES["building_ambiguous"])
    return found[0]


# Rows -------------------------------------------------------------------------------


@dataclass
class RowResult:
    row: int
    values: dict[str, str]
    errors: list[dict[str, str]] = field(default_factory=list)


@dataclass
class ImportResult:
    kind: str
    columns: list[str]
    rows: list[RowResult]
    committed: bool

    @property
    def invalid(self) -> int:
        return sum(1 for row in self.rows if row.errors)


def _map_columns(kind: str, header: list[Any]) -> dict[int, tuple[str, str, str, bool]]:
    known = {_clean_header(name): spec for spec in COLUMNS[kind] for name in [spec[1]]}
    known.update({spec[0]: spec for spec in COLUMNS[kind]})
    mapping: dict[int, tuple[str, str, str, bool]] = {}
    unknown: list[str] = []
    for index, cell in enumerate(header):
        title = _text(cell)
        if not title:
            continue
        spec = known.get(_clean_header(title))
        if spec is None:
            unknown.append(title)
        else:
            mapping[index] = spec
    if unknown:
        raise Unreadable(MESSAGES["unknown_columns"].format(columns=", ".join(unknown)))
    present = {spec[0] for spec in mapping.values()}
    missing = [spec[1] for spec in COLUMNS[kind] if spec[3] and spec[0] not in present]
    if missing:
        raise Unreadable(MESSAGES["missing_columns"].format(columns=", ".join(missing)))
    return mapping


def _flatten(detail: Any) -> Iterable[str]:
    if isinstance(detail, dict):
        for value in detail.values():
            yield from _flatten(value)
    elif isinstance(detail, list):
        for value in detail:
            yield from _flatten(value)
    else:
        yield str(detail)


def _errors_of(detail: Any, headers: dict[str, str]) -> list[dict[str, str]]:
    if not isinstance(detail, dict):
        return [{"column": "", "message": message} for message in _flatten(detail)]
    out: list[dict[str, str]] = []
    for name, value in detail.items():
        column = headers.get(name, "")
        out.extend({"column": column, "message": message} for message in _flatten(value))
    return out


def run_import(kind: str, rows: list[list[Any]], *, request: Request, commit: bool) -> ImportResult:
    mapping = _map_columns(kind, rows[0])
    headers = {spec[0]: spec[1] for spec in COLUMNS[kind]}
    columns = [mapping[index][1] for index in sorted(mapping)]
    writer = WRITERS[kind]
    results: list[RowResult] = []
    with transaction.atomic():
        for number, row in enumerate(rows[1:], start=2):
            values: dict[str, str] = {}
            result = RowResult(row=number, values=values)
            data: dict[str, Any] = {}
            refs: dict[str, str] = {}
            for index, (name, title, kind_of, required) in mapping.items():
                cell = row[index] if index < len(row) else None
                values[title] = _text(cell)
                if _blank(cell):
                    if required:
                        result.errors.append({"column": title, "message": MESSAGES["required"]})
                    continue
                try:
                    if kind_of in ("customer", "building"):
                        refs[name] = _text(cell)
                    elif kind_of == "text":
                        data[name] = _text(cell)
                    else:
                        data[name] = CONVERTERS.get(kind_of, lambda c, g=kind_of: _choice(g, c))(
                            cell
                        )
                except CellError as error:
                    result.errors.append({"column": title, "message": str(error)})
            if not result.errors:
                try:
                    customer = find_customer(refs["customer"]) if "customer" in refs else None
                    if customer is not None:
                        data["customer"] = customer.pk
                except CellError as error:
                    result.errors.append({"column": headers["customer"], "message": str(error)})
                    customer = None
                if not result.errors and "building" in refs:
                    try:
                        data["building"] = find_building(refs["building"], customer).pk
                    except CellError as error:
                        result.errors.append({"column": headers["building"], "message": str(error)})
            if not result.errors:
                try:
                    with transaction.atomic():
                        writer(data, request)
                except ValidationError as error:
                    result.errors.extend(_errors_of(error.detail, headers))
                except IntegrityError:
                    result.errors.append({"column": "", "message": MESSAGES["duplicate"]})
            results.append(result)
        committed = commit and not any(result.errors for result in results)
        if not committed:
            transaction.set_rollback(True)
    return ImportResult(kind=kind, columns=columns, rows=results, committed=committed)


CONVERTERS: dict[str, Callable[[Any], Any]] = {
    "int": _int,
    "decimal": _decimal,
    "date": _date,
    "bool": _bool,
}


# Writers ----------------------------------------------------------------------------


def _save_with(
    serializer_class: type[serializers.Serializer[Any]], save: Callable[..., Any]
) -> Callable[[dict[str, Any], Request], Any]:
    def write(data: dict[str, Any], request: Request) -> Any:
        serializer = serializer_class(data=data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        return save(serializer, request)

    return write


def _stamped(serializer: serializers.Serializer[Any], request: Request) -> Any:
    from core.requests import authenticated_user

    user = authenticated_user(request)
    return serializer.save(company_id=user.company_id, created_by=user, updated_by=user)


def _write_customer(data: dict[str, Any], request: Request) -> Any:
    from apps.customers.api.v1.serializers import CustomerWriteSerializer

    return _save_with(CustomerWriteSerializer, _stamped)(data, request)


def _write_contact(data: dict[str, Any], request: Request) -> Any:
    from apps.customers.api.v1.serializers import CustomerContactWriteSerializer

    return _save_with(CustomerContactWriteSerializer, _stamped)(data, request)


def _write_building(data: dict[str, Any], request: Request) -> Any:
    from apps.properties.api.v1.serializers import BuildingWriteSerializer

    return _save_with(BuildingWriteSerializer, _stamped)(data, request)


def _write_elevator(data: dict[str, Any], request: Request) -> Any:
    from apps.elevators.api.v1.serializers import ElevatorWriteSerializer

    data.pop("customer", None)
    return _save_with(ElevatorWriteSerializer, save_elevator)(data, request)


def save_elevator(serializer: serializers.Serializer[Any], request: Request) -> Any:
    """As the elevator endpoint saves one: with a QR token from birth."""
    from apps.elevators.services import save_with_qr_token
    from core.requests import authenticated_user

    user = authenticated_user(request)
    return save_with_qr_token(
        lambda token: serializer.save(
            qr_token=token, company_id=user.company_id, created_by=user, updated_by=user
        )
    )


def _write_contract(data: dict[str, Any], request: Request) -> Any:
    from apps.contracts import services
    from apps.contracts.api.v1.serializers import ContractWriteSerializer
    from core.requests import authenticated_company_id, authenticated_user

    data.setdefault("vat_rate", "20")

    def save(serializer: serializers.Serializer[Any], request: Request) -> Any:
        user = authenticated_user(request)
        company_id = authenticated_company_id(request)
        number = serializer.validated_data.get("contract_number") or services.next_contract_number(
            company_id
        )
        return serializer.save(
            contract_number=number, company_id=user.company_id, created_by=user, updated_by=user
        )

    return _save_with(ContractWriteSerializer, save)(data, request)


def _write_opening(data: dict[str, Any], request: Request) -> Any:
    from apps.customers.models import Customer
    from apps.ledger import services
    from apps.ledger.models import DEFAULT_CURRENCY
    from core.requests import authenticated_user

    customer = Customer.objects.get(pk=data["customer"])
    currency = (data.get("currency") or DEFAULT_CURRENCY).upper()
    return services.record_opening(
        direction=data["direction"],
        amount=Decimal(data["amount"]),
        date=date.fromisoformat(data["date"]),
        by=authenticated_user(request),
        account=services.account_for_customer(customer, currency),
    )


WRITERS: dict[str, Callable[[dict[str, Any], Request], Any]] = {
    "customers": _write_customer,
    "contacts": _write_contact,
    "buildings": _write_building,
    "elevators": _write_elevator,
    "contracts": _write_contract,
    "openings": _write_opening,
}
