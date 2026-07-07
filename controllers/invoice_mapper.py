"""Bildet normalisierte, KI-extrahierte Rechnungsfelder auf das strukturierte GermanInvoice-Schema ab."""

import logging
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from pydantic import ValidationError

from models.en16931 import (
    Address,
    GermanInvoice,
    InvoiceHeader,
    InvoiceLine,
    Party,
    Payment,
    PaymentTerms,
    TaxBreakdown,
    Totals,
)

logger = logging.getLogger(__name__)

REQUIRED_FIELDS = ["invoice_number", "invoice_date", "seller_name", "buyer_name", "net_total", "gross_total"]


class InvoiceMappingError(Exception):
    """Wird ausgelöst, wenn normalisierte KI-Felder nicht zu einer gültigen GermanInvoice zusammengesetzt werden können."""

    def __init__(self, message: str, missing_fields: Optional[List[str]] = None) -> None:
        """Initialisiert den Fehler mit Beschreibung und den betroffenen Feldern.

        Args:
            message: Menschenlesbare Zusammenfassung des Fehlers.
            missing_fields: Namen der Felder, die das Mapping unmöglich
                gemacht haben, damit ein Aufrufer (z. B. die API-Schicht)
                dem Nutzer genau zeigen kann, was auszufüllen ist.
        """
        super().__init__(message)
        self.missing_fields = missing_fields or []


class InvoiceMapper:
    """Baut eine bestmögliche GermanInvoice aus den flachen Feldern, die die
    KI-basierte Rechnungsextraktion liefert (siehe controllers.invoice_parser).

    Felder, die die KI nicht bestimmen konnte (z. B. Käuferadresse,
    einzelne Rechnungspositionen), bleiben entweder leer (wo das Schema es
    erlaubt) oder werden mit einer einzelnen, aus den Rechnungssummen
    abgeleiteten Position/Steueraufschlüsselung gefüllt, sodass das
    Ergebnis stets eine gültige, XML-fähige Rechnung ist. Der Aufrufer
    soll den Nutzer verbleibende Lücken prüfen/ergänzen lassen, bevor XML
    oder ein Factur-X-PDF erzeugt wird.
    """

    DEFAULT_UNIT_CODE = "C62"
    DEFAULT_CATEGORY_CODE = "S"

    def map(self, data: Dict[str, Any]) -> GermanInvoice:
        """Setzt aus normalisierten Feldern eine validierte GermanInvoice zusammen.

        Args:
            data: Normalisierte Felder, wie sie
                controllers.invoice_parser.parse_invoice liefert.

        Returns:
            Eine validierte GermanInvoice.

        Raises:
            InvoiceMappingError: Falls Pflichtfelder fehlen, oder die
                zusammengesetzten Daten die GermanInvoice-Validierung nicht bestehen.
        """
        missing = [field for field in REQUIRED_FIELDS if not data.get(field)]
        if missing:
            raise InvoiceMappingError(
                f"Cannot build invoice, missing required fields: {', '.join(missing)}",
                missing_fields=missing,
            )

        try:
            return GermanInvoice(
                invoice=self._build_header(data),
                seller=self._build_party(data, "seller"),
                buyer=self._build_party(data, "buyer"),
                payment=self._build_payment(data),
                payment_terms=self._build_payment_terms(data),
                totals=self._build_totals(data),
                lines=self._build_lines(data),
                tax_breakdowns=[self._build_tax_breakdown(data)],
            )
        except ValidationError as exc:
            missing = sorted({".".join(str(p) for p in err["loc"]) for err in exc.errors()})
            raise InvoiceMappingError(
                f"Assembled invoice failed validation: {missing}", missing_fields=missing
            ) from exc

    @staticmethod
    def _decimal(value: Any, default: str = "0") -> Decimal:
        """Wandelt einen Float-/String-Wert in Decimal um, mit Rückfall auf default bei ungültigem Wert."""
        if value is None:
            return Decimal(default)
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return Decimal(default)

    def _build_header(self, data: Dict[str, Any]) -> InvoiceHeader:
        """Baut die Rechnungskopfdaten aus den normalisierten Feldern."""
        return InvoiceHeader(
            number=data["invoice_number"],
            issue_date=data["invoice_date"],
            due_date=data.get("due_date"),
            currency=data.get("currency"),
        )

    def _build_party(self, data: Dict[str, Any], prefix: str) -> Party:
        """Baut eine Vertragspartei (Verkäufer oder Käufer) aus den Feldern mit dem gegebenen Präfix."""
        postcode = data.get(f"{prefix}_postcode")
        line_one = data.get(f"{prefix}_street")
        city = data.get(f"{prefix}_city")

        address = None
        if postcode and line_one and city:
            address = Address(
                postcode=postcode,
                line_one=line_one,
                city=city,
                country_id=data.get(f"{prefix}_country"),
            )

        return Party(
            name=data[f"{prefix}_name"],
            vat_id=data.get(f"{prefix}_vat_id"),
            address=address,
        )

    def _build_payment(self, data: Dict[str, Any]) -> Optional[Payment]:
        """Baut die Zahlungsdaten (IBAN/BIC), oder None, falls beide fehlen."""
        iban = data.get("iban")
        bic = data.get("bic")
        if not iban and not bic:
            return None
        return Payment(iban=iban, bic=bic)

    def _build_payment_terms(self, data: Dict[str, Any]) -> Optional[PaymentTerms]:
        """Baut die Zahlungsbedingungen, oder None, falls keine Beschreibung vorliegt."""
        description = data.get("payment_terms")
        if not description:
            return None
        return PaymentTerms(description=description)

    def _build_totals(self, data: Dict[str, Any]) -> Totals:
        """Baut den Summenblock aus Netto-, Brutto- und Steuerbetrag."""
        net = self._decimal(data.get("net_total"))
        gross = self._decimal(data.get("gross_total"))
        vat = self._decimal(data.get("vat_amount"), default=str(gross - net))
        return Totals(
            tax_exclusive_amount=net,
            tax_inclusive_amount=gross,
            tax_amount=vat,
            payable_amount=gross,
        )

    def _build_lines(self, data: Dict[str, Any]) -> List[InvoiceLine]:
        """Baut die Rechnungspositionen, oder eine synthetische Sammelposition, falls keine erkannt wurden."""
        items = data.get("line_items") or []
        vat_rate = self._decimal(data.get("vat_rate"))

        if not items:
            return [
                InvoiceLine(
                    id="1",
                    name=f"Invoice {data['invoice_number']}",
                    quantity=Decimal("1"),
                    unit_code=self.DEFAULT_UNIT_CODE,
                    net_price=self._decimal(data.get("net_total")),
                    line_net_amount=self._decimal(data.get("net_total")),
                    tax_rate=vat_rate,
                )
            ]

        lines = []
        for index, item in enumerate(items, start=1):
            quantity = self._decimal(item.get("quantity"), default="1")
            line_total = self._decimal(item.get("line_total"))
            unit_price = self._decimal(item.get("unit_price"), default=str(line_total))
            lines.append(
                InvoiceLine(
                    id=str(index),
                    name=item.get("name") or f"Position {index}",
                    quantity=quantity,
                    unit_code=self.DEFAULT_UNIT_CODE,
                    net_price=unit_price,
                    line_net_amount=line_total,
                    tax_rate=vat_rate,
                )
            )
        return lines

    def _build_tax_breakdown(self, data: Dict[str, Any]) -> TaxBreakdown:
        """Baut die Umsatzsteuer-Aufschlüsselung aus Satz, Basis- und Steuerbetrag."""
        return TaxBreakdown(
            category_code=self.DEFAULT_CATEGORY_CODE,
            rate=self._decimal(data.get("vat_rate")),
            basis_amount=self._decimal(data.get("net_total")),
            calculated_amount=self._decimal(data.get("vat_amount")),
        )
