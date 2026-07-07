"""Happy-Path-Integrationstest für die Rechnungs-Pipeline.

Prüft den vollständigen Weg durch die echte FastAPI-App (OCR/KI-Extraktion
-> Mapping -> Factur-X-PDF -> XSD/EN16931-Validierung). OCR und der lokale
Ollama-Aufruf werden per monkeypatch direkt im Test gemockt, es wird also
keine laufende Ollama/Tesseract-Instanz benötigt.
"""

import io
import json

import fitz

import main

_EXTRACTED_INVOICE_DATA = {
    "invoice_number": "INV-2026-001",
    "invoice_date": "2026-05-06",
    "due_date": "2026-05-20",
    "currency": "EUR",
    "seller_name": "Seller GmbH",
    "seller_vat_id": "DE123456789",
    "seller_street": None,
    "seller_postcode": None,
    "seller_city": None,
    "seller_country": None,
    "buyer_name": "Buyer GmbH",
    "buyer_vat_id": None,
    "buyer_street": None,
    "buyer_postcode": None,
    "buyer_city": None,
    "buyer_country": None,
    "iban": "DE89370400440532013000",
    "bic": "COBADEFFXXX",
    "payment_terms": None,
    "net_total": 100.0,
    "gross_total": 119.0,
    "vat_amount": 19.0,
    "vat_rate": 19.0,
    "line_items": [],
}


def _blank_pdf_bytes() -> bytes:
    """Erzeugt die Rohbytes eines leeren, einseitigen PDFs für Testzwecke."""
    doc = fitz.open()
    doc.new_page()
    return doc.tobytes()


def test_document_upload_to_zugferd_pdf_pipeline(client, monkeypatch):
    """Happy Path: Dokument-Upload -> OCR -> KI-Extraktion -> Mapping -> gültiges Factur-X-PDF."""
    monkeypatch.setattr(
        main.ocr_processor, "extract_text_from_file", lambda contents, filename: "OCR text"
    )
    monkeypatch.setattr(main, "parse_invoice", lambda text, processor=None: dict(_EXTRACTED_INVOICE_DATA))

    extract_response = client.post(
        "/api/v1/invoices/extract",
        files={"file": ("invoice.pdf", io.BytesIO(b"%PDF-1.4 fake"), "application/pdf")},
    )
    assert extract_response.status_code == 200
    mapped_invoice = extract_response.json()["data"]["mapped_invoice"]
    assert mapped_invoice is not None

    pdf_response = client.post(
        "/api/v1/zugferd/pdf",
        data={"invoice_json": json.dumps(mapped_invoice)},
        files={"file": ("visual.pdf", io.BytesIO(_blank_pdf_bytes()), "application/pdf")},
    )

    assert pdf_response.status_code == 200
    assert pdf_response.headers["X-EN16931-Valid"] == "true"
    assert pdf_response.headers["X-ZUGFeRD-XSD-Valid"] == "true"

    doc = fitz.open(stream=pdf_response.content, filetype="pdf")
    filenames = [doc.embfile_info(i)["filename"] for i in range(doc.embfile_count())]
    assert "factur-x.xml" in filenames
