"""Normalisiert rohe, KI-extrahierte Rechnungsfelder zu sauberen, typisierten Werten."""

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from controllers.ai_controller import BaseInvoiceAIProcessor, OCRFieldExtractor, get_default_ai_processor

logger = logging.getLogger(__name__)

_DATE_FORMATS = ["%d.%m.%Y", "%d.%m.%y"]


def _normalize_date(date_str: Optional[str]) -> Optional[str]:
    """Wandelt ein deutsches Datumsformat (z. B. "06.05.2026") in ISO 8601 um.

    Args:
        date_str: Rohes Datum, wie es vom KI-Modell geliefert wird.

    Returns:
        Das Datum im Format "YYYY-MM-DD", oder None bei leerem/unbekanntem Format.
    """
    if not date_str:
        return None

    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(date_str, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue

    logger.warning("Could not normalize date string: %r", date_str)
    return None

_default_processor = get_default_ai_processor()
_field_extractor = OCRFieldExtractor()

# Gängige Ländernamen (wie sie auf Rechnungen vorkommen), abgebildet auf ihren
# ISO-3166-1-Alpha-2-Code, wie ihn das CountryID-Feld des CII-XSD-Schemas verlangt.
_COUNTRY_NAME_TO_ISO = {
    "deutschland": "DE",
    "germany": "DE",
    "österreich": "AT",
    "oesterreich": "AT",
    "austria": "AT",
    "schweiz": "CH",
    "switzerland": "CH",
    "frankreich": "FR",
    "france": "FR",
    "italien": "IT",
    "italy": "IT",
    "spanien": "ES",
    "spain": "ES",
    "niederlande": "NL",
    "netherlands": "NL",
    "belgien": "BE",
    "belgium": "BE",
    "polen": "PL",
    "poland": "PL",
}


def normalize_country(value: Optional[str]) -> Optional[str]:
    """Normalisiert einen Ländernamen/-code zu einem ISO-3166-1-Alpha-2-Code.

    Args:
        value: Roher Länderwert vom KI-Modell, z. B. "Deutschland",
            "Germany" oder bereits ein ISO-Code wie "DE".

    Returns:
        Der zweistellige ISO-Code, oder None, falls value leer ist oder
        kein bekannter Ländername/-code (Aufrufer sollten dann auf einen
        sinnvollen Standardwert zurückfallen, statt einen unbekannten Wert
        ins XML zu schreiben).
    """
    if not value:
        return None

    value = value.strip()
    if len(value) == 2 and value.isalpha():
        return value.upper()

    iso_code = _COUNTRY_NAME_TO_ISO.get(value.lower())
    if iso_code is None:
        logger.warning("Could not map country name to ISO code: %r", value)
    return iso_code


def to_float(value: Any) -> Optional[float]:
    """Wandelt einen deutsch formatierten Währungsstring (z. B. "1.350,00 €") in einen Float um.

    Args:
        value: Roher Wert vom KI-Modell. Kann None, eine Zahl oder ein
            String mit Währungssymbolen/deutschen Tausendertrennzeichen sein.

    Returns:
        Der geparste Float, oder None, falls value None ist oder nicht
        geparst werden kann.
    """
    if value is None:
        return None

    value = str(value)
    value = value.replace("€", "").replace("EUR", "").replace(" ", "").strip()

    # German number format: 1.350,00 or 1350,00
    if "," in value:
        value = value.replace(".", "").replace(",", ".")

    try:
        return float(value)
    except ValueError:
        logger.warning("Could not parse numeric value: %r", value)
        return None


def fix_vat(data: Dict[str, Any]) -> Dict[str, Any]:
    """Berechnet Umsatzsteuerbetrag und -satz neu aus Netto-/Bruttosumme, falls beide vorhanden sind.

    Args:
        data: Rechnungsfeld-Dictionary, erwartet net_total und gross_total
            als Floats (oder None).

    Returns:
        Dasselbe Dictionary, dessen vat_amount und vat_rate aktualisiert
        wurden, sofern ein gültiges Netto-/Brutto-Paar vorliegt.
    """
    net = data.get("net_total")
    gross = data.get("gross_total")

    if net is None or gross is None or net <= 0:
        return data

    vat_amount = round(gross - net, 2)
    vat_rate = round((vat_amount / net) * 100, 2)

    data["vat_amount"] = vat_amount
    data["vat_rate"] = vat_rate

    return data


def clean_iban(value: Optional[str]) -> Optional[str]:
    """Entfernt Leerzeichen aus einer IBAN, oder gibt None bei leerem Wert zurück."""
    if not value:
        return None

    return str(value).replace(" ", "").strip()


def clean_vat_id(value: Optional[str]) -> Optional[str]:
    """Entfernt Leerzeichen aus einer USt-IdNr., oder gibt None bei leerem Wert zurück."""
    if not value:
        return None

    return str(value).replace(" ", "").strip()


# BIC/SWIFT-Codes und USt-IdNrn. werden gleich formatiert (Leerzeichen entfernen).
clean_bic = clean_vat_id


def normalize_line_items(items: Any) -> List[Dict[str, Any]]:
    """Normalisiert ein rohes line_items-Array vom KI-Modell.

    Args:
        items: Roher Wert des Felds line_items. Erwartet wird eine Liste
            von Dicts mit name, quantity, unit_price und line_total,
            toleriert aber None/fehlerhafte Eingaben.

    Returns:
        Eine Liste normalisierter Positions-Dicts (numerische Felder als
        Floats). Positionen ohne name oder ohne jegliches numerisches Feld
        werden verworfen.
    """
    if not isinstance(items, list):
        return []

    normalized = []
    for item in items:
        if not isinstance(item, dict) or not item.get("name"):
            continue

        quantity = to_float(item.get("quantity"))
        unit_price = to_float(item.get("unit_price"))
        line_total = to_float(item.get("line_total"))

        if quantity is None and unit_price is None and line_total is None:
            continue

        normalized.append(
            {
                "name": str(item["name"]).strip(),
                "quantity": quantity,
                "unit_price": unit_price,
                "line_total": line_total,
            }
        )

    return normalized


def parse_invoice(
    text: str,
    processor: Optional[BaseInvoiceAIProcessor] = None,
) -> Dict[str, Any]:
    """Extrahiert und normalisiert Rechnungsfelder aus rohem OCR-Text.

    Zuerst läuft eine deterministische, regex-basierte Vorab-Extraktion
    (IBAN, BIC, Datumsangaben, USt-IdNr.-Kandidaten -- siehe
    controllers.ai_controller.OCRFieldExtractor), da diese strikt
    formatierten Felder per Mustererkennung zuverlässiger gelesen werden
    als von einem LLM. Die KI-Extraktion prüft und vervollständigt danach
    diesen Entwurf (Parteinamen, Adressen, Beträge, Rechnungspositionen).
    Nach der KI-Antwort werden die vorab extrahierten IBAN/BIC/Datumswerte
    unverändert wiederhergestellt, sofern der Regex-Scan sie gefunden hat,
    damit die KI dort keinen Tippfehler/Zahlendreher einführen kann.

    Args:
        text: Roher OCR-/Klartext, extrahiert aus dem Rechnungsdokument.
        processor: Optionale KI-Prozessor-Instanz (Ollama- oder
            Gemini-basiert). Standardmäßig eine gemeinsame Modul-Instanz.

    Returns:
        Ein Dictionary mit normalisierten Rechnungsfeldern.

    Raises:
        AIConnectionError: Falls der Ollama-Endpunkt nicht erreichbar war.
        AIResponseError: Falls Ollama eine ungültige/unparsbare Antwort lieferte.
    """
    ai_processor = processor or _default_processor
    draft = _field_extractor.extract(text)
    ai_data = ai_processor.extract(text, draft=draft)

    ai_data["net_total"] = to_float(ai_data.get("net_total"))
    ai_data["gross_total"] = to_float(ai_data.get("gross_total"))
    ai_data["vat_amount"] = to_float(ai_data.get("vat_amount"))

    ai_data = fix_vat(ai_data)

    ai_data["invoice_date"] = _normalize_date(ai_data.get("invoice_date"))
    ai_data["due_date"] = _normalize_date(ai_data.get("due_date"))

    ai_data["iban"] = clean_iban(ai_data.get("iban"))
    ai_data["bic"] = clean_bic(ai_data.get("bic"))
    ai_data["seller_vat_id"] = clean_vat_id(ai_data.get("seller_vat_id"))
    ai_data["buyer_vat_id"] = clean_vat_id(ai_data.get("buyer_vat_id"))

    ai_data["seller_country"] = normalize_country(ai_data.get("seller_country"))
    ai_data["buyer_country"] = normalize_country(ai_data.get("buyer_country"))

    ai_data["line_items"] = normalize_line_items(ai_data.get("line_items"))

    ai_data["currency"] = "EUR"

    # Per Regex extrahierte Werte stimmen garantiert exakt mit dem
    # Quelltext überein, sie haben daher Vorrang vor der KI-Antwort.
    for field in ("iban", "bic", "invoice_date", "due_date"):
        if draft.get(field):
            ai_data[field] = draft[field]

    logger.info("Parsed and normalized invoice fields")
    return ai_data
