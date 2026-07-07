"""Pydantic-Datenmodelle für EN16931-konforme deutsche Rechnungen.

Definiert die GermanInvoice-Wurzelstruktur samt Teilstrukturen (Parteien,
Adressen, Positionen, Summen, Steueraufschlüsselung, Zahlungsdaten), wie
sie von CII-XML-Erzeugung, -Parsing und -Validierung verwendet werden.
"""

from datetime import date
from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel


class Address(BaseModel):
    """Postanschrift einer Vertragspartei (Verkäufer oder Käufer)."""

    postcode: str
    line_one: str
    city: str
    country_id: Optional[str] = None


class Party(BaseModel):
    """Vertragspartei (Verkäufer oder Käufer) einer Rechnung."""

    name: str
    vat_id: Optional[str] = None
    address: Optional[Address] = None


class InvoiceHeader(BaseModel):
    """Kopfdaten der Rechnung: Nummer, Datumsangaben und Währung."""

    number: str
    issue_date: date
    delivery_date: Optional[date] = None
    due_date: Optional[date] = None
    currency: Optional[str] = None


class Payment(BaseModel):
    """Bankverbindung für die Zahlung der Rechnung."""

    iban: Optional[str] = None
    bic: Optional[str] = None


class PaymentTerms(BaseModel):
    """Freitext-Zahlungsbedingungen der Rechnung."""

    description: str


class InvoiceLine(BaseModel):
    """Einzelne Rechnungsposition mit Menge, Preis und Steuersatz."""

    id: str
    name: str
    quantity: Decimal
    unit_code: str = "C62"
    net_price: Decimal
    line_net_amount: Decimal
    tax_rate: Decimal


class Totals(BaseModel):
    """Summenblock der Rechnung (Netto-, Brutto- und Steuerbetrag)."""

    tax_exclusive_amount: Decimal
    tax_inclusive_amount: Decimal
    tax_amount: Decimal
    payable_amount: Decimal


class TaxBreakdown(BaseModel):
    """Aufschlüsselung der Umsatzsteuer nach Steuersatz und -kategorie."""

    category_code: str = "S"
    rate: Decimal
    basis_amount: Decimal
    calculated_amount: Decimal


class GermanInvoice(BaseModel):
    """Vollständige EN16931-konforme Rechnung mit allen Teilstrukturen."""

    invoice: InvoiceHeader
    seller: Party
    buyer: Party
    payment: Optional[Payment] = None
    payment_terms: Optional[PaymentTerms] = None
    totals: Totals
    lines: List[InvoiceLine]
    tax_breakdowns: List[TaxBreakdown]
