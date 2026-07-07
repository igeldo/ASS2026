"""Invoice controller: builds, parses, and validates ZUGFeRD/Factur-X CII XML.

Covers the full XML side of the pipeline in one place: generating CII XML
from a structured invoice, embedding it into a visual PDF (Factur-X),
parsing CII XML/PDF back into a structured invoice, and validating against
EN16931 business rules and the ZUGFeRD XSD schema set.

XML fragments are assembled with small, direct functions instead of a
builder-class hierarchy -- there's no dynamic dispatch or shared builder
state involved, so plain functions are simpler to follow.
"""

import logging
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
from xml.dom import minidom
from xml.etree.ElementTree import Element, SubElement, register_namespace, tostring

import fitz
from facturx import generate_from_binary
from lxml import etree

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


# --------------------------------------------------------------------------
# Shared XML helpers
# --------------------------------------------------------------------------

NS = {
    "rsm": "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100",
    "ram": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
    "udt": "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100",
}

for _prefix, _uri in NS.items():
    register_namespace(_prefix, _uri)


def qname(prefix: str, tag: str) -> str:
    return f"{{{NS[prefix]}}}{tag}"


def format_decimal(value, digits: int = 2) -> str:
    quant = Decimal("1." + ("0" * digits))
    return str(Decimal(str(value)).quantize(quant, rounding=ROUND_HALF_UP))


def add_text(parent, prefix: str, tag: str, text, digits: Optional[int] = None):
    child = SubElement(parent, qname(prefix, tag))
    child.text = format_decimal(text, digits) if digits is not None else str(text)
    return child


def pretty_xml(element: Element) -> str:
    rough = tostring(element, encoding="utf-8")
    parsed = minidom.parseString(rough)
    return parsed.toprettyxml(indent="  ")


def format_yyyymmdd(date_value) -> str:
    return date_value.strftime("%Y%m%d")


def code_or_default(value: Optional[str], default: str) -> str:
    if value is None:
        return default

    value = value.strip()
    if not value or value.lower() == "string":
        return default

    return value


# --------------------------------------------------------------------------
# CII XML generation
# --------------------------------------------------------------------------


def build_document_context(root) -> None:
    context = SubElement(root, qname("rsm", "ExchangedDocumentContext"))
    guideline = SubElement(
        context,
        qname("ram", "GuidelineSpecifiedDocumentContextParameter"),
    )
    add_text(guideline, "ram", "ID", "urn:cen.eu:en16931:2017")


def build_exchanged_document(root, invoice) -> None:
    document = SubElement(root, qname("rsm", "ExchangedDocument"))
    add_text(document, "ram", "ID", invoice.number)
    add_text(document, "ram", "TypeCode", getattr(invoice, "type_code", "380"))

    issue_date = SubElement(document, qname("ram", "IssueDateTime"))
    date_node = add_text(
        issue_date,
        "udt",
        "DateTimeString",
        format_yyyymmdd(invoice.issue_date),
    )
    date_node.set("format", "102")


def build_header_delivery(transaction, invoice) -> None:
    header_delivery = SubElement(
        transaction,
        qname("ram", "ApplicableHeaderTradeDelivery"),
    )

    if invoice.delivery_date:
        delivery_event = SubElement(
            header_delivery,
            qname("ram", "ActualDeliverySupplyChainEvent"),
        )
        occurrence = SubElement(delivery_event, qname("ram", "OccurrenceDateTime"))
        date_node = add_text(
            occurrence,
            "udt",
            "DateTimeString",
            format_yyyymmdd(invoice.delivery_date),
        )
        date_node.set("format", "102")


def build_line_item(transaction, line) -> None:
    line_item = SubElement(
        transaction,
        qname("ram", "IncludedSupplyChainTradeLineItem"),
    )

    line_doc = SubElement(line_item, qname("ram", "AssociatedDocumentLineDocument"))
    add_text(line_doc, "ram", "LineID", line.id)

    product = SubElement(line_item, qname("ram", "SpecifiedTradeProduct"))
    add_text(product, "ram", "Name", line.name)

    description = getattr(line, "description", None)
    if description:
        add_text(product, "ram", "Description", description)

    agreement = SubElement(line_item, qname("ram", "SpecifiedLineTradeAgreement"))
    gross_price = SubElement(agreement, qname("ram", "GrossPriceProductTradePrice"))
    add_text(gross_price, "ram", "ChargeAmount", line.net_price, digits=4)
    basis_quantity = add_text(gross_price, "ram", "BasisQuantity", "1.0000")
    basis_quantity.set("unitCode", line.unit_code)

    net_price = SubElement(agreement, qname("ram", "NetPriceProductTradePrice"))
    add_text(net_price, "ram", "ChargeAmount", line.net_price, digits=4)
    basis_quantity = add_text(net_price, "ram", "BasisQuantity", "1.0000")
    basis_quantity.set("unitCode", line.unit_code)

    delivery = SubElement(line_item, qname("ram", "SpecifiedLineTradeDelivery"))
    quantity = add_text(delivery, "ram", "BilledQuantity", line.quantity, digits=4)
    quantity.set("unitCode", line.unit_code)

    settlement = SubElement(line_item, qname("ram", "SpecifiedLineTradeSettlement"))
    tax = SubElement(settlement, qname("ram", "ApplicableTradeTax"))
    add_text(tax, "ram", "TypeCode", "VAT")
    add_text(tax, "ram", "CategoryCode", "S")
    add_text(tax, "ram", "RateApplicablePercent", line.tax_rate, digits=2)

    line_sum = SubElement(
        settlement,
        qname("ram", "SpecifiedTradeSettlementLineMonetarySummation"),
    )
    add_text(line_sum, "ram", "LineTotalAmount", line.line_net_amount, digits=2)


def build_line_items(transaction, lines) -> None:
    for line in lines:
        build_line_item(transaction, line)


def add_address(parent, address_data) -> None:
    address = SubElement(parent, qname("ram", "PostalTradeAddress"))
    add_text(address, "ram", "PostcodeCode", address_data.postcode)
    add_text(address, "ram", "LineOne", address_data.line_one)
    add_text(address, "ram", "CityName", address_data.city)
    add_text(address, "ram", "CountryID", code_or_default(address_data.country_id, "DE"))


def add_vat_registration(parent, vat_id: str) -> None:
    tax_registration = SubElement(parent, qname("ram", "SpecifiedTaxRegistration"))
    tax_id = add_text(tax_registration, "ram", "ID", vat_id)
    tax_id.set("schemeID", "VA")


def add_trade_party(parent, tag: str, party_data):
    party = SubElement(parent, qname("ram", tag))
    add_text(party, "ram", "Name", party_data.name)

    if party_data.address:
        add_address(party, party_data.address)

    if party_data.vat_id:
        add_vat_registration(party, party_data.vat_id)

    return party


def build_header_agreement(transaction, invoice: GermanInvoice) -> None:
    header_agreement = SubElement(
        transaction,
        qname("ram", "ApplicableHeaderTradeAgreement"),
    )

    buyer_reference = getattr(invoice.invoice, "buyer_reference", None)
    if buyer_reference:
        add_text(header_agreement, "ram", "BuyerReference", buyer_reference)

    add_trade_party(header_agreement, "SellerTradeParty", invoice.seller)
    add_trade_party(header_agreement, "BuyerTradeParty", invoice.buyer)


def build_payment_means(header_settlement, payment_data) -> None:
    if not payment_data or not payment_data.iban:
        return

    payment = SubElement(
        header_settlement,
        qname("ram", "SpecifiedTradeSettlementPaymentMeans"),
    )
    add_text(payment, "ram", "TypeCode", getattr(payment_data, "type_code", "58"))

    payment_info = getattr(payment_data, "information", None)
    if payment_info:
        add_text(payment, "ram", "Information", payment_info)

    account = SubElement(payment, qname("ram", "PayeePartyCreditorFinancialAccount"))
    add_text(account, "ram", "IBANID", payment_data.iban)

    if payment_data.bic:
        institution = SubElement(
            payment,
            qname("ram", "PayeeSpecifiedCreditorFinancialInstitution"),
        )
        add_text(institution, "ram", "BICID", payment_data.bic)


def build_payment_terms(header_settlement, payment_terms, invoice) -> None:
    if not payment_terms:
        return

    terms = SubElement(
        header_settlement,
        qname("ram", "SpecifiedTradePaymentTerms"),
    )
    add_text(terms, "ram", "Description", payment_terms.description)

    if invoice.due_date:
        due_date = SubElement(terms, qname("ram", "DueDateDateTime"))
        date_node = add_text(
            due_date,
            "udt",
            "DateTimeString",
            format_yyyymmdd(invoice.due_date),
        )
        date_node.set("format", "102")


def build_header_taxes(header_settlement, tax_breakdowns) -> None:
    for tax_data in tax_breakdowns:
        header_tax = SubElement(header_settlement, qname("ram", "ApplicableTradeTax"))
        add_text(header_tax, "ram", "CalculatedAmount", tax_data.calculated_amount, digits=2)
        add_text(header_tax, "ram", "TypeCode", "VAT")
        add_text(header_tax, "ram", "BasisAmount", tax_data.basis_amount, digits=2)
        add_text(header_tax, "ram", "CategoryCode", tax_data.category_code)
        add_text(header_tax, "ram", "RateApplicablePercent", tax_data.rate, digits=2)


def build_monetary_summation(header_settlement, totals, currency: str) -> None:
    monetary = SubElement(
        header_settlement,
        qname("ram", "SpecifiedTradeSettlementHeaderMonetarySummation"),
    )

    add_text(monetary, "ram", "LineTotalAmount", totals.tax_exclusive_amount, digits=2)
    add_text(monetary, "ram", "TaxBasisTotalAmount", totals.tax_exclusive_amount, digits=2)

    tax_total = add_text(monetary, "ram", "TaxTotalAmount", totals.tax_amount, digits=2)
    tax_total.set("currencyID", currency)

    add_text(monetary, "ram", "GrandTotalAmount", totals.tax_inclusive_amount, digits=2)
    add_text(monetary, "ram", "DuePayableAmount", totals.payable_amount, digits=2)


class CIIBuilder:
    """Builds a ZUGFeRD/Factur-X compliant CII XML document from a :class:`GermanInvoice`."""

    DEFAULT_CURRENCY = "EUR"

    def build(self, invoice: GermanInvoice) -> str:
        """
        Build the pretty-printed CII XML string for the given invoice.

        Args:
            invoice: The structured invoice to serialize.

        Returns:
            The CII XML document as a formatted string.
        """
        root = Element(qname("rsm", "CrossIndustryInvoice"))

        build_document_context(root)
        build_exchanged_document(root, invoice.invoice)

        transaction = SubElement(root, qname("rsm", "SupplyChainTradeTransaction"))
        build_line_items(transaction, invoice.lines)
        build_header_agreement(transaction, invoice)
        build_header_delivery(transaction, invoice.invoice)

        header_settlement = SubElement(
            transaction,
            qname("ram", "ApplicableHeaderTradeSettlement"),
        )

        currency = code_or_default(invoice.invoice.currency, self.DEFAULT_CURRENCY)

        add_text(header_settlement, "ram", "InvoiceCurrencyCode", currency)
        build_payment_means(header_settlement, invoice.payment)
        build_header_taxes(header_settlement, invoice.tax_breakdowns)
        build_payment_terms(header_settlement, invoice.payment_terms, invoice.invoice)
        build_monetary_summation(header_settlement, invoice.totals, currency)

        xml = pretty_xml(root)
        logger.info("Generated CII XML for invoice %s", invoice.invoice.number)
        return xml


# --------------------------------------------------------------------------
# CII XML / PDF parsing
# --------------------------------------------------------------------------

PDF_SIGNATURE = b"%PDF"


def _looks_like_pdf(contents: bytes, filename: Optional[str]) -> bool:
    """Heuristically determine whether the uploaded bytes are a PDF."""
    return (
        bool(filename and filename.lower().endswith(".pdf"))
        or contents.lstrip().startswith(PDF_SIGNATURE)
    )


def _text(node: Any, xpath: str) -> Optional[str]:
    """Return the stripped text content at ``xpath`` relative to ``node``, or ``None``."""
    result = node.xpath(xpath, namespaces=NS)
    if not result:
        return None

    value = result[0].text
    return value.strip() if value else None


def _required_text(node: Any, xpath: str, field_name: str) -> str:
    """Like :func:`_text`, but raises :class:`ValueError` if the field is missing."""
    value = _text(node, xpath)
    if value is None:
        raise ValueError(f"Missing required XML field: {field_name}")
    return value


def _decimal(node: Any, xpath: str, field_name: str) -> Decimal:
    """Read a required field at ``xpath`` and parse it as a :class:`Decimal`."""
    return Decimal(_required_text(node, xpath, field_name))


def _date_from_cii(node: Any, xpath: str, field_name: str):
    """Read a required CII date field (``YYYYMMDD``) and parse it as a date."""
    value = _required_text(node, xpath, field_name)
    return datetime.strptime(value, "%Y%m%d").date()


def _optional_date_from_cii(node: Any, xpath: str):
    """Read an optional CII date field (``YYYYMMDD``), or ``None`` if absent."""
    value = _text(node, xpath)
    if value is None:
        return None
    return datetime.strptime(value, "%Y%m%d").date()


def _parse_address(party_node: Any) -> Optional[Address]:
    """Parse a party's ``PostalTradeAddress`` node, if present."""
    address_node = party_node.find("ram:PostalTradeAddress", namespaces=NS)
    if address_node is None:
        return None

    return Address(
        postcode=_required_text(address_node, "ram:PostcodeCode", "address.postcode"),
        line_one=_required_text(address_node, "ram:LineOne", "address.line_one"),
        city=_required_text(address_node, "ram:CityName", "address.city"),
        country_id=_text(address_node, "ram:CountryID"),
    )


def _parse_party(root: Any, xpath: str, field_name: str) -> Party:
    """Parse a trade party (seller/buyer) node at ``xpath``."""
    party_node = root.find(xpath, namespaces=NS)
    if party_node is None:
        raise ValueError(f"Missing required XML field: {field_name}")

    return Party(
        name=_required_text(party_node, "ram:Name", f"{field_name}.name"),
        vat_id=_text(party_node, "ram:SpecifiedTaxRegistration/ram:ID"),
        address=_parse_address(party_node),
    )


def _parse_payment(root: Any) -> Optional[Payment]:
    """Parse payment means (IBAN/BIC), if present."""
    payment_node = root.find(
        ".//ram:ApplicableHeaderTradeSettlement/"
        "ram:SpecifiedTradeSettlementPaymentMeans",
        namespaces=NS,
    )
    if payment_node is None:
        return None

    iban = _text(payment_node, "ram:PayeePartyCreditorFinancialAccount/ram:IBANID")
    bic = _text(payment_node, "ram:PayeeSpecifiedCreditorFinancialInstitution/ram:BICID")

    if not iban and not bic:
        return None

    return Payment(iban=iban, bic=bic)


def _parse_payment_terms(root: Any) -> Optional[PaymentTerms]:
    """Parse payment terms description, if present."""
    terms_node = root.find(
        ".//ram:ApplicableHeaderTradeSettlement/ram:SpecifiedTradePaymentTerms",
        namespaces=NS,
    )
    if terms_node is None:
        return None

    description = _text(terms_node, "ram:Description")
    if not description:
        return None

    return PaymentTerms(description=description)


def _parse_lines(root: Any) -> List[InvoiceLine]:
    """Parse all invoice line items."""
    lines = []

    for line_node in root.findall(
        ".//ram:IncludedSupplyChainTradeLineItem",
        namespaces=NS,
    ):
        quantity_node = line_node.find(
            "ram:SpecifiedLineTradeDelivery/ram:BilledQuantity",
            namespaces=NS,
        )
        unit_code = quantity_node.get("unitCode", "C62") if quantity_node is not None else "C62"

        lines.append(
            InvoiceLine(
                id=_required_text(
                    line_node,
                    "ram:AssociatedDocumentLineDocument/ram:LineID",
                    "line.id",
                ),
                name=_required_text(line_node, "ram:SpecifiedTradeProduct/ram:Name", "line.name"),
                quantity=_decimal(
                    line_node,
                    "ram:SpecifiedLineTradeDelivery/ram:BilledQuantity",
                    "line.quantity",
                ),
                unit_code=unit_code,
                net_price=_decimal(
                    line_node,
                    "ram:SpecifiedLineTradeAgreement/"
                    "ram:NetPriceProductTradePrice/ram:ChargeAmount",
                    "line.net_price",
                ),
                line_net_amount=_decimal(
                    line_node,
                    "ram:SpecifiedLineTradeSettlement/"
                    "ram:SpecifiedTradeSettlementLineMonetarySummation/"
                    "ram:LineTotalAmount",
                    "line.line_net_amount",
                ),
                tax_rate=_decimal(
                    line_node,
                    "ram:SpecifiedLineTradeSettlement/"
                    "ram:ApplicableTradeTax/ram:RateApplicablePercent",
                    "line.tax_rate",
                ),
            )
        )

    return lines


def _parse_tax_breakdowns(root: Any) -> List[TaxBreakdown]:
    """Parse all tax breakdown entries."""
    tax_breakdowns = []

    for tax_node in root.findall(
        ".//ram:ApplicableHeaderTradeSettlement/ram:ApplicableTradeTax",
        namespaces=NS,
    ):
        tax_breakdowns.append(
            TaxBreakdown(
                category_code=_text(tax_node, "ram:CategoryCode") or "S",
                rate=_decimal(tax_node, "ram:RateApplicablePercent", "tax.rate"),
                basis_amount=_decimal(tax_node, "ram:BasisAmount", "tax.basis_amount"),
                calculated_amount=_decimal(
                    tax_node,
                    "ram:CalculatedAmount",
                    "tax.calculated_amount",
                ),
            )
        )

    return tax_breakdowns


def _parse_totals(root: Any) -> Totals:
    """Parse the header monetary summation (totals) node."""
    monetary_xpath = ".//ram:SpecifiedTradeSettlementHeaderMonetarySummation"
    return Totals(
        tax_exclusive_amount=_decimal(
            root,
            f"{monetary_xpath}/ram:TaxBasisTotalAmount",
            "totals.tax_exclusive_amount",
        ),
        tax_inclusive_amount=_decimal(
            root,
            f"{monetary_xpath}/ram:GrandTotalAmount",
            "totals.tax_inclusive_amount",
        ),
        tax_amount=_decimal(root, f"{monetary_xpath}/ram:TaxTotalAmount", "totals.tax_amount"),
        payable_amount=_decimal(
            root,
            f"{monetary_xpath}/ram:DuePayableAmount",
            "totals.payable_amount",
        ),
    )


class CIIXmlParser:
    """
    Parses ZUGFeRD/Factur-X CII XML -- either as a raw ``.xml`` file or
    extracted from an embedded attachment in a ZUGFeRD/Factur-X PDF -- back
    into a structured :class:`GermanInvoice`.
    """

    def extract_from_file(self, contents: bytes, filename: Optional[str] = None) -> str:
        """
        Extract the raw CII XML string from an uploaded file.

        Raises:
            ValueError: If the file is a non-UTF-8 XML file, or a PDF with
                no usable embedded CII XML attachment.
        """
        if _looks_like_pdf(contents, filename):
            return self.extract_from_pdf(contents)

        try:
            return contents.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("Uploaded file is not valid UTF-8 XML") from exc

    def extract_from_pdf(self, contents: bytes) -> str:
        """
        Extract the embedded CII XML attachment from a ZUGFeRD/Factur-X PDF.

        Raises:
            ValueError: If the PDF is invalid, or contains no XML attachment
                that looks like a CII document.
        """
        try:
            doc = fitz.open(stream=contents, filetype="pdf")
        except Exception as exc:
            raise ValueError(f"Invalid PDF file: {exc}") from exc

        xml_candidates = []

        for index in range(doc.embfile_count()):
            info = doc.embfile_info(index)
            attachment_name = (info.get("filename") or info.get("ufilename") or "").lower()

            if not attachment_name.endswith(".xml"):
                continue

            try:
                xml_bytes = doc.embfile_get(index)
                xml = xml_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                continue

            if "CrossIndustryInvoice" in xml:
                return xml

            xml_candidates.append(xml)

        if xml_candidates:
            return xml_candidates[0]

        raise ValueError(
            "No embedded CII XML attachment found in PDF. "
            "Expected a ZUGFeRD/Factur-X PDF with an XML attachment."
        )

    def parse(self, xml_string: str) -> GermanInvoice:
        """
        Parse a CII XML string into a structured :class:`GermanInvoice`.

        Raises:
            ValueError: If the XML is malformed or missing required fields.
        """
        try:
            root = etree.fromstring(xml_string.encode("utf-8"))
        except etree.XMLSyntaxError as exc:
            raise ValueError(f"Invalid XML: {exc}") from exc

        invoice = InvoiceHeader(
            number=_required_text(root, "rsm:ExchangedDocument/ram:ID", "invoice.number"),
            issue_date=_date_from_cii(
                root,
                "rsm:ExchangedDocument/ram:IssueDateTime/udt:DateTimeString",
                "invoice.issue_date",
            ),
            delivery_date=_optional_date_from_cii(
                root,
                ".//ram:ApplicableHeaderTradeDelivery/"
                "ram:ActualDeliverySupplyChainEvent/"
                "ram:OccurrenceDateTime/udt:DateTimeString",
            ),
            due_date=_optional_date_from_cii(
                root,
                ".//ram:SpecifiedTradePaymentTerms/ram:DueDateDateTime/udt:DateTimeString",
            ),
            currency=_text(root, ".//ram:ApplicableHeaderTradeSettlement/ram:InvoiceCurrencyCode"),
        )

        result = GermanInvoice(
            invoice=invoice,
            seller=_parse_party(
                root,
                ".//ram:ApplicableHeaderTradeAgreement/ram:SellerTradeParty",
                "seller",
            ),
            buyer=_parse_party(
                root,
                ".//ram:ApplicableHeaderTradeAgreement/ram:BuyerTradeParty",
                "buyer",
            ),
            payment=_parse_payment(root),
            payment_terms=_parse_payment_terms(root),
            totals=_parse_totals(root),
            lines=_parse_lines(root),
            tax_breakdowns=_parse_tax_breakdowns(root),
        )
        logger.info("Parsed CII XML into invoice %s", invoice.number)
        return result


# --------------------------------------------------------------------------
# Factur-X (visual PDF + CII XML) embedding
# --------------------------------------------------------------------------


class FacturXError(Exception):
    """Raised when a visual PDF and CII XML could not be merged into a Factur-X PDF."""


class FacturXPdfBuilder:
    """
    Merges a human-readable "visual" PDF with machine-readable CII XML into
    a single ZUGFeRD/Factur-X compliant PDF/A-3 document.

    Delegates the actual PDF/A-3 metadata and embedding work to the
    third-party `factur-x` library, which already implements the
    ZUGFeRD/Factur-X conformance rules (XMP metadata, AFRelationship,
    XSD/schematron validation).
    """

    def build(self, pdf_bytes: bytes, xml: str) -> bytes:
        """
        Embed CII XML into a visual PDF as a Factur-X document.

        Raises:
            FacturXError: If the input is not a valid PDF, or the XML fails
                Factur-X XSD/schematron validation, or embedding otherwise
                fails.
        """
        if not pdf_bytes.lstrip().startswith(PDF_SIGNATURE):
            raise FacturXError(
                "The uploaded visual file is not a valid PDF "
                "(expected a PDF, but got something else, e.g. an image)."
            )

        try:
            result = generate_from_binary(
                pdf_bytes,
                xml.encode("utf-8"),
                check_xsd=True,
                check_schematron=True,
            )
        except Exception as exc:
            logger.error("Failed to build Factur-X PDF: %s", exc)
            raise FacturXError(str(exc)) from exc

        logger.info("Generated Factur-X PDF (%d bytes)", len(result))
        return result


# --------------------------------------------------------------------------
# EN16931 business-rule validation
# --------------------------------------------------------------------------


class EN16931Validator:
    """
    Validates a :class:`GermanInvoice` against a core subset of EN16931
    business rules (totals consistency, tax breakdown consistency).

    This is a lightweight arithmetic cross-check, not a full implementation
    of the EN16931 rule set (e.g. BR-CO-* rules). It is intended to catch
    obvious inconsistencies before CII XML generation and XSD validation.
    """

    def validate(self, invoice: GermanInvoice) -> Dict[str, Any]:
        """
        Returns:
            A dictionary with ``valid`` (bool) and ``errors`` (list of
            human-readable rule violation messages).
        """
        errors: List[str] = []

        line_sum = sum(line.line_net_amount for line in invoice.lines)
        if line_sum != invoice.totals.tax_exclusive_amount:
            errors.append("Sum of line_net_amount must equal tax_exclusive_amount")

        tax_sum = sum(tax.calculated_amount for tax in invoice.tax_breakdowns)
        if tax_sum != invoice.totals.tax_amount:
            errors.append("Sum of tax_breakdowns.calculated_amount must equal tax_amount")

        calculated_gross = invoice.totals.tax_exclusive_amount + invoice.totals.tax_amount
        if calculated_gross != invoice.totals.tax_inclusive_amount:
            errors.append("tax_exclusive_amount + tax_amount must equal tax_inclusive_amount")

        if invoice.totals.payable_amount != invoice.totals.tax_inclusive_amount:
            errors.append(
                "payable_amount must equal tax_inclusive_amount for invoices without prepaid amount"
            )

        if errors:
            logger.info("EN16931 validation failed for invoice %s: %s", invoice.invoice.number, errors)
        else:
            logger.debug("EN16931 validation passed for invoice %s", invoice.invoice.number)

        return {
            "valid": len(errors) == 0,
            "errors": errors,
        }


# --------------------------------------------------------------------------
# ZUGFeRD XSD validation
# --------------------------------------------------------------------------

SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schemas"
XSD_PATH = SCHEMA_DIR / "CrossIndustryInvoice_100pD22B.xsd"
XSD_NAMESPACE = "{http://www.w3.org/2001/XMLSchema}"


class CIIXsdValidator:
    """
    Validates CII XML strings against the ZUGFeRD/Factur-X CII XSD schema
    set bundled under ``schemas/``.

    Attributes:
        xsd_path: Path to the root CII XSD file.
    """

    def __init__(self, xsd_path: Path = XSD_PATH) -> None:
        self.xsd_path = xsd_path

    def _missing_imports(self, xsd_path: Path, seen: Optional[Set[Path]] = None) -> List[str]:
        """Recursively find any ``xsd:import`` schemaLocation files that are missing on disk."""
        seen = seen or set()
        xsd_path = xsd_path.resolve()

        if xsd_path in seen:
            return []

        seen.add(xsd_path)

        if not xsd_path.exists():
            return [str(xsd_path)]

        xsd_doc = etree.parse(str(xsd_path))
        missing = []

        for import_node in xsd_doc.findall(f"{XSD_NAMESPACE}import"):
            schema_location = import_node.get("schemaLocation")
            if not schema_location:
                continue

            import_path = xsd_path.parent / schema_location
            if import_path.exists():
                missing.extend(self._missing_imports(import_path, seen))
            else:
                missing.append(schema_location)

        return missing

    @staticmethod
    def _format_error_log(error_log: Any) -> List[str]:
        """Format an lxml schema error log into human-readable strings."""
        return [
            f"line {error.line}, column {error.column}: {error.message}"
            for error in error_log
        ]

    def validate(self, xml_string: str) -> Dict[str, Any]:
        """
        Validate a CII XML string against the bundled XSD schema.

        Returns:
            A dictionary with ``valid`` (bool) and ``errors`` (list of
            human-readable error strings). Never raises for malformed
            input -- validation failures are reported in the result instead.
        """
        try:
            xml_doc = etree.fromstring(xml_string.encode("utf-8"))
        except etree.XMLSyntaxError as exc:
            logger.warning("XSD validation received invalid XML: %s", exc)
            return {"valid": False, "errors": [f"Invalid XML: {exc}"]}

        missing_imports = self._missing_imports(self.xsd_path)
        if missing_imports:
            logger.error("CII XSD schema set is incomplete: %s", missing_imports)
            return {
                "valid": False,
                "errors": [
                    "CII XSD schema set is incomplete. Add the imported XSD files "
                    f"next to {self.xsd_path.name}: {', '.join(missing_imports)}"
                ],
            }

        try:
            # Parse from the path string so lxml keeps the schema directory as the
            # base URL for resolving relative xsd:import schemaLocation values.
            xsd_doc = etree.parse(str(self.xsd_path))
            schema = etree.XMLSchema(xsd_doc)
        except (OSError, etree.XMLSchemaParseError, etree.XMLSyntaxError) as exc:
            logger.error("Could not load CII XSD schema: %s", exc)
            return {"valid": False, "errors": [f"Could not load CII XSD schema: {exc}"]}

        valid = schema.validate(xml_doc)
        if not valid:
            logger.info("CII XML failed XSD validation: %s", schema.error_log)

        return {
            "valid": valid,
            "errors": self._format_error_log(schema.error_log),
        }
