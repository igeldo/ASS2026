"""End-to-end integration tests for the invoice pipeline.

Deliberately just two tests instead of many small unit tests: each one drives
a full input-to-output path through the real FastAPI app (OCR/AI extraction
-> mapping -> CII XML/Factur-X PDF -> XSD/EN16931 validation) and only checks
that a valid German e-invoice comes out the other end. The local Ollama call
is mocked (see `conftest.py`/`client` fixture) so no running Ollama/Tesseract
instance is required to run this.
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
    doc = fitz.open()
    doc.new_page()
    return doc.tobytes()


def test_document_upload_to_zugferd_pdf_pipeline(client, monkeypatch):
    """Uploaded document -> OCR -> AI extraction -> mapping -> valid Factur-X PDF."""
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


def test_invoice_json_to_zugferd_xml_pipeline(client, example_invoice_dict):
    """Structured invoice JSON -> EN16931 validation -> CII XML, valid against the ZUGFeRD XSD."""
    response = client.post("/api/v1/zugferd/xml", json=example_invoice_dict)

    assert response.status_code == 200
    assert response.headers["X-EN16931-Valid"] == "true"
    assert response.headers["X-ZUGFeRD-XSD-Valid"] == "true"
    assert "CrossIndustryInvoice" in response.text
