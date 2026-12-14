"""F4: parts, the stores that hold them, and every movement in and out.

docs/superpowers/specs/2026-12-14-f4-stock-and-parts-design.md. A store's
quantity of a part is kept on `StockLevel`, written only with a movement in
the same transaction, so the level is always the sum of its movements.
"""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.db import models

from core.models import CompanyOwnedModel


class PartUnit(models.TextChoices):
    PIECE = "piece", "Piece"
    METRE = "metre", "Metre"
    KILOGRAM = "kilogram", "Kilogram"
    LITRE = "litre", "Litre"
    SET = "set", "Set"


class Part(CompanyOwnedModel):
    """A part the firm stocks or sells. Prices are net of VAT."""

    code = models.CharField(max_length=40)
    name = models.CharField(max_length=200)
    unit = models.CharField(max_length=10, choices=PartUnit.choices, default=PartUnit.PIECE)
    sale_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    #: The last purchase's unit cost, or what the office states.
    cost_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    vat_rate = models.DecimalField(max_digits=5, decimal_places=2, default=20)
    #: At or below this, across every store, the office is told once.
    critical_level = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    #: Set when the office was told; cleared when stock rises above the level.
    critical_notified_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        db_table = "stock_part"
        ordering = ["name", "code", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"],
                condition=models.Q(is_deleted=False),
                name="stock_part_code_unique",
            ),
            models.CheckConstraint(
                condition=models.Q(vat_rate__gte=0, vat_rate__lte=100),
                name="stock_part_vat_rate_range",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.code} {self.name}"


class StoreKind(models.TextChoices):
    MAIN = "main", "Main store"
    VAN = "van", "Technician's van"


class Store(CompanyOwnedModel):
    """The main store (depo), or one technician's van (araç stoğu)."""

    kind = models.CharField(max_length=10, choices=StoreKind.choices)
    name = models.CharField(max_length=120)
    technician = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="vans",
        null=True,
        blank=True,
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "stock_store"
        ordering = ["kind", "name", "id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(kind=StoreKind.MAIN, technician__isnull=True)
                    | models.Q(kind=StoreKind.VAN, technician__isnull=False)
                ),
                name="stock_store_van_has_technician",
            ),
            models.UniqueConstraint(
                fields=["company"],
                condition=models.Q(kind=StoreKind.MAIN, is_deleted=False),
                name="stock_store_one_main",
            ),
            models.UniqueConstraint(
                fields=["technician"],
                condition=models.Q(kind=StoreKind.VAN, is_deleted=False),
                name="stock_store_one_van_each",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class StockLevel(CompanyOwnedModel):
    part = models.ForeignKey(Part, on_delete=models.PROTECT, related_name="levels")
    store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="levels")
    quantity = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    class Meta:
        db_table = "stock_level"
        ordering = ["part__name", "store__name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["part", "store"], name="stock_level_unique"),
        ]

    def __str__(self) -> str:
        return f"{self.part_id} @ {self.store_id}: {self.quantity}"


class MovementKind(models.TextChoices):
    PURCHASE = "purchase", "Purchase"
    PURCHASE_CANCEL = "purchase_cancel", "Purchase cancelled"
    TRANSFER_IN = "transfer_in", "Transfer in"
    TRANSFER_OUT = "transfer_out", "Transfer out"
    USE = "use", "Used on a job"
    USE_RETURN = "use_return", "Use taken back"
    ADJUSTMENT = "adjustment", "Adjustment"
    COUNT = "count", "Count"


class StockMovement(CompanyOwnedModel):
    """One change to one store's quantity of one part. Never edited."""

    part = models.ForeignKey(Part, on_delete=models.PROTECT, related_name="movements")
    store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="movements")
    kind = models.CharField(max_length=20, choices=MovementKind.choices)
    #: Signed: positive in, negative out.
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    date = models.DateField()
    purchase = models.ForeignKey(
        "stock.Purchase", on_delete=models.PROTECT, related_name="movements", null=True, blank=True
    )
    usage = models.ForeignKey(
        "stock.PartUsage", on_delete=models.PROTECT, related_name="movements", null=True, blank=True
    )
    #: Both halves of a transfer carry the same reference.
    transfer_ref = models.UUIDField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        db_table = "stock_movement"
        ordering = ["-date", "-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(kind__in=MovementKind.values), name="stock_movement_kind_valid"
            ),
            models.CheckConstraint(condition=~models.Q(quantity=0), name="stock_movement_not_zero"),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.quantity}"


class Purchase(CompanyOwnedModel):
    """Parts bought from a supplier into a store, owed on the supplier's account."""

    account = models.ForeignKey(
        "ledger.Account", on_delete=models.PROTECT, related_name="stock_purchases"
    )
    store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="purchases")
    date = models.DateField()
    document_no = models.CharField(max_length=60, blank=True)
    note = models.TextField(blank=True)
    net_total = models.DecimalField(max_digits=14, decimal_places=2)
    vat_total = models.DecimalField(max_digits=14, decimal_places=2)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "stock_purchase"
        ordering = ["-date", "-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.date} {self.document_no or self.pk}"

    @property
    def total(self) -> Decimal:
        return self.net_total + self.vat_total


class PurchaseLine(CompanyOwnedModel):
    purchase = models.ForeignKey(Purchase, on_delete=models.CASCADE, related_name="lines")
    part = models.ForeignKey(Part, on_delete=models.PROTECT, related_name="purchase_lines")
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2)
    vat_rate = models.DecimalField(max_digits=5, decimal_places=2)

    class Meta:
        db_table = "stock_purchase_line"
        ordering = ["purchase", "created_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="stock_purchase_line_quantity_positive"
            ),
            models.CheckConstraint(
                condition=models.Q(unit_cost__gte=0), name="stock_purchase_line_cost_not_negative"
            ),
        ]


class PartUsage(CompanyOwnedModel):
    """A part used on a fault or a maintenance visit, from one store.

    The price is the part's sale price when it was used, net of VAT. On a
    fault, the usages' total is the fault's parts amount.
    """

    part = models.ForeignKey(Part, on_delete=models.PROTECT, related_name="usages")
    store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="usages")
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    fault = models.ForeignKey(
        "faults.Fault", on_delete=models.PROTECT, related_name="part_usages", null=True, blank=True
    )
    visit = models.ForeignKey(
        "maintenance.MaintenanceVisit",
        on_delete=models.PROTECT,
        related_name="part_usages",
        null=True,
        blank=True,
    )
    #: Whose job it was, copied from the record, so a technician's view narrows.
    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.PROTECT, related_name="part_usages"
    )
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        db_table = "stock_part_usage"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(fault__isnull=False, visit__isnull=True)
                    | models.Q(fault__isnull=True, visit__isnull=False)
                ),
                name="stock_part_usage_one_job",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="stock_part_usage_quantity_positive"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.part_id} x {self.quantity}"
