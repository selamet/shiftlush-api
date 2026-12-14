"""F13: spreadsheet import, bulk lift add and the support channel link.

docs/superpowers/specs/2026-12-14-f13-onboarding-import-design.md.
"""

from __future__ import annotations

import io
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from apps.contracts.models import Contract
from apps.customers.models import Customer, CustomerContact
from apps.elevators.models import Elevator
from apps.ledger.models import OpeningBalance
from core.context import company_context
from tests.test_faults import Shop, api_for


@pytest.fixture
def shop(db) -> Shop:
    return Shop("I")


def csv_file(lines: list[str]) -> SimpleUploadedFile:
    return SimpleUploadedFile("sheet.csv", ("\n".join(lines)).encode("utf-8-sig"), "text/csv")


def xlsx_file(rows: list[list[object]]) -> SimpleUploadedFile:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    for row in rows:
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return SimpleUploadedFile("sheet.xlsx", out.getvalue())


def send(user, kind: str, upload, *, commit: bool = False):
    return api_for(user).post(
        reverse("import"),
        {"kind": kind, "file": upload, "commit": commit},
        format="multipart",
    )


def count(shop: Shop, model) -> int:
    with company_context(shop.company.id):
        return model.objects.count()


def test_the_template_carries_the_columns_and_a_guide(shop):
    response = api_for(shop.owner).get(reverse("import-template"), {"kind": "elevators"})
    assert response.status_code == 200
    book = load_workbook(io.BytesIO(response.content))
    header = [cell.value for cell in book.worksheets[0][1]]
    assert "Bina *" in header and "Tescil no" in header
    assert len(book.worksheets) == 2


def test_a_technician_cannot_import_customers(shop):
    assert (
        api_for(shop.tech).get(reverse("import-template"), {"kind": "customers"}).status_code == 403
    )
    upload = csv_file(["Müşteri tipi;Ünvan / ad soyad", "Kurumsal;Yeni Ltd"])
    assert send(shop.tech, "customers", upload).status_code == 403


def test_a_preview_writes_nothing_and_a_commit_writes_every_row(shop):
    lines = [
        "Müşteri tipi *;Ünvan / ad soyad *;Vergi no",
        "Kurumsal;Yeni Ltd;1234567890",
        "Site yönetimi;Gül Sitesi;",
    ]
    before = count(shop, Customer)
    preview = send(shop.owner, "customers", csv_file(lines))
    assert preview.status_code == 200, preview.data
    assert preview.data["invalid"] == 0, preview.data["rows"]
    assert preview.data["total"] == 2 and preview.data["invalid"] == 0
    assert preview.data["committed"] is False
    assert count(shop, Customer) == before

    done = send(shop.owner, "customers", csv_file(lines), commit=True)
    assert done.data["committed"] is True
    assert count(shop, Customer) == before + 2
    with company_context(shop.company.id):
        assert Customer.objects.get(tax_number="1234567890").type == "corporate"


def test_one_bad_row_keeps_every_row_out(shop):
    lines = ["Müşteri tipi;Ünvan / ad soyad", "Kurumsal;İyi Ltd", "Uzaylı;Kötü Ltd", "Kurumsal;"]
    before = count(shop, Customer)
    response = send(shop.owner, "customers", csv_file(lines), commit=True)
    assert response.data["committed"] is False
    assert response.data["invalid"] == 2
    errors = {row["row"]: row["errors"] for row in response.data["rows"]}
    assert errors[2] == []
    assert errors[3][0]["column"] == "Müşteri tipi"
    assert errors[4] == [{"column": "Ünvan / ad soyad", "message": "Zorunlu."}]
    assert count(shop, Customer) == before


def test_an_unknown_column_is_refused_with_its_name(shop):
    response = send(
        shop.owner, "customers", csv_file(["Müşteri tipi;Ünvan / ad soyad;Renk", "Kurumsal;A;mavi"])
    )
    assert response.status_code == 200
    assert "Renk" in response.data["problem"]
    assert response.data["committed"] is False and response.data["rows"] == []


def test_buildings_lifts_contacts_find_their_customer_by_name_or_tax_number(shop):
    with company_context(shop.company.id):
        shop.customer.tax_number = "9876543210"
        shop.customer.save()
    buildings = xlsx_file([["Müşteri", "Bina adı", "Bina tipi"], ["9876543210", "C Blok", "Konut"]])
    assert send(shop.owner, "buildings", buildings, commit=True).data["committed"] is True

    lifts = xlsx_file(
        [
            ["Bina", "Asansör adı", "Tahrik", "Kapasite (kg)", "Montaj tarihi"],
            ["C Blok", "Sağ", "Hidrolik", 630, "01.03.2020"],
            ["C Blok", "Sol", "geared_electric", "480", None],
        ]
    )
    response = send(shop.owner, "elevators", lifts, commit=True)
    assert response.data["committed"] is True, response.data
    with company_context(shop.company.id):
        made = Elevator.objects.filter(building__name="C Blok").order_by("name")
        assert [lift.name for lift in made] == ["Sağ", "Sol"]
        assert all(lift.qr_token for lift in made)
        assert made[0].drive_type == "hydraulic" and str(made[0].installation_date) == "2020-03-01"

    contacts = csv_file(
        [
            "Müşteri;Ad soyad;Görevi;Birincil kişi",
            f"{shop.customer.legal_name};Mehmet;Yönetici;Evet",
        ]
    )
    assert send(shop.owner, "contacts", contacts, commit=True).data["committed"] is True
    with company_context(shop.company.id):
        assert CustomerContact.objects.get(full_name="Mehmet").is_primary


def test_a_missing_customer_or_building_is_named_on_its_row(shop):
    response = send(shop.owner, "elevators", csv_file(["Bina;Asansör adı", "Yok Blok;A"]))
    assert response.data["rows"][0]["errors"] == [
        {"column": "Bina", "message": "Bu bina bulunamadı."}
    ]
    response = send(
        shop.owner, "buildings", csv_file(["Müşteri;Bina adı;Bina tipi", "Kimse;X;Konut"])
    )
    assert response.data["rows"][0]["errors"][0]["message"] == "Bu müşteri bulunamadı."


def test_contracts_get_a_number_and_the_default_vat(shop):
    lines = [
        "Müşteri;Kapsam;Başlangıç;Bitiş;Fiyatlama;Aylık ücret",
        f"{shop.customer.legal_name};Sadece bakım;01.01.2027;31.12.2027;Sabit;1.250,50",
    ]
    before = count(shop, Contract)
    response = send(shop.owner, "contracts", csv_file(lines), commit=True)
    assert response.data["committed"] is True, response.data
    with company_context(shop.company.id):
        contract = Contract.objects.order_by("-created_at").first()
        assert contract is not None
        assert contract.monthly_fee == Decimal("1250.50")
        assert contract.vat_rate == Decimal("20")
        assert contract.contract_number
    assert count(shop, Contract) == before + 1


def test_opening_balances_land_on_the_customer_account(shop):
    lines = ["Müşteri;Yön;Tutar;Tarih", f"{shop.customer.legal_name};Borç;1500;01.12.2026"]
    response = send(shop.owner, "openings", csv_file(lines), commit=True)
    assert response.data["committed"] is True, response.data
    with company_context(shop.company.id):
        opening = OpeningBalance.objects.get()
        assert opening.direction == "debit" and opening.amount == Decimal("1500.00")
        assert opening.account is not None
        assert opening.account.customer_id == shop.customer.id


def test_bulk_add_numbers_the_lifts_and_shares_the_fields(shop):
    client = api_for(shop.owner)
    response = client.post(
        reverse("elevator-bulk"),
        {
            "building": str(shop.building.id),
            "count": 3,
            "name_pattern": "B{n}",
            "start": 2,
            "shared": {"drive_type": "hydraulic", "capacity_kg": 630},
        },
        format="json",
    )
    assert response.status_code == 201, response.data
    assert response.data["created"] == 3
    with company_context(shop.company.id):
        made = Elevator.objects.filter(pk__in=response.data["ids"]).order_by("name")
        assert [lift.name for lift in made] == ["B2", "B3", "B4"]
        assert {lift.drive_type for lift in made} == {"hydraulic"}
        assert all(lift.qr_token for lift in made)


def test_bulk_add_wants_a_number_slot_and_writes_nothing_on_error(shop):
    client = api_for(shop.owner)
    before = count(shop, Elevator)
    bad = client.post(
        reverse("elevator-bulk"),
        {"building": str(shop.building.id), "count": 2, "name_pattern": "Lift"},
        format="json",
    )
    assert bad.status_code == 400
    worse = client.post(
        reverse("elevator-bulk"),
        {
            "building": str(shop.building.id),
            "count": 2,
            "name_pattern": "L{n}",
            "shared": {"drive_type": "rocket"},
        },
        format="json",
    )
    assert worse.status_code == 400
    assert count(shop, Elevator) == before
    assert (
        api_for(shop.tech)
        .post(
            reverse("elevator-bulk"),
            {"building": str(shop.building.id), "count": 1, "name_pattern": "L{n}"},
            format="json",
        )
        .status_code
        == 403
    )


def test_the_support_channel_is_ours_to_set_and_theirs_to_read(shop):
    call_command("set_support_channel", str(shop.company.id), "https://chat.whatsapp.com/abc")
    client = api_for(shop.owner)
    assert (
        client.get(reverse("company")).data["support_channel_url"]
        == "https://chat.whatsapp.com/abc"
    )
    client.patch(reverse("company"), {"support_channel_url": "https://evil.example"}, format="json")
    assert (
        client.get(reverse("company")).data["support_channel_url"]
        == "https://chat.whatsapp.com/abc"
    )
