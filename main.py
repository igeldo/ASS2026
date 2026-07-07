"""FastAPI-Anwendungseinstiegspunkt der German Invoice OCR API.

Richtet die zentrale Logging-Konfiguration ein, die von allen Diensten
genutzt wird, verdrahtet die HTTP-Routen für OCR/KI-Rechnungsextraktion
sowie ZUGFeRD/Factur-X-CII-Erzeugung & -Validierung, und stellt eine
kleine lokale HTML/JS-Upload-Oberfläche bereit.
"""

import logging
from typing import Any, Dict, List, Optional, Union

from fastapi import FastAPI, Form, HTTPException, Query, Request, UploadFile, File
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import ValidationError

from models.en16931 import GermanInvoice
from controllers.ai_controller import AIConnectionError, AIResponseError, OCRExtractionError, OCRProcessor
from controllers.invoice_controller import (
    CIIBuilder,
    CIIXmlParser,
    CIIXsdValidator,
    EN16931Validator,
    FacturXError,
    FacturXPdfBuilder,
)
from controllers.invoice_mapper import InvoiceMapper, InvoiceMappingError
from controllers.invoice_parser import parse_invoice
from controllers.visual_invoice_renderer import UnknownTemplateError, VisualInvoiceRenderer
from views.DocumentUploadView import UPLOAD_PAGE_HTML

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)
logger = logging.getLogger("invoice_api")

app = FastAPI(title="German Invoice OCR API")

ocr_processor = OCRProcessor()
cii_builder = CIIBuilder()
cii_parser = CIIXmlParser()
en16931_validator = EN16931Validator()
xsd_validator = CIIXsdValidator()
facturx_builder = FacturXPdfBuilder()
invoice_mapper = InvoiceMapper()
visual_invoice_renderer = VisualInvoiceRenderer()


def api_response(
    data: Optional[Any] = None,
    errors: Optional[List[Any]] = None,
    meta: Optional[Dict[str, Any]] = None,
    success: bool = True,
) -> Dict[str, Any]:
    """Baut den standardisierten JSON-Antwort-Umschlag der API.

    Args:
        data: Payload, das bei Erfolg zurückgegeben wird.
        errors: Liste von Fehlereinträgen (Strings oder Dicts). Standardmäßig eine leere Liste.
        meta: Zusätzliche Metadaten (z. B. Dateiname, Version).
        success: Ob die Anfrage erfolgreich war.

    Returns:
        Ein Dictionary mit den Schlüsseln success, data, errors und meta.
    """
    return {
        "success": success,
        "data": data,
        "errors": errors or [],
        "meta": meta or {},
    }


def error_response(errors: Union[str, List[Any]], status_code: int = 400) -> JSONResponse:
    """Baut eine JSON-Fehlerantwort im Standard-Umschlag.

    Args:
        errors: Eine einzelne Fehlermeldung oder eine Liste von Fehlereinträgen.
        status_code: Zurückzugebender HTTP-Statuscode.

    Returns:
        Eine JSONResponse mit success: false und den gegebenen Fehlern.
    """
    if isinstance(errors, str):
        errors = [errors]

    return JSONResponse(
        status_code=status_code,
        content=api_response(data=None, errors=errors, success=False),
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Wandelt ausgelöste HTTPException-Instanzen in den Standard-Fehlerumschlag um."""
    logger.warning("HTTPException on %s: %s", request.url.path, exc.detail)
    return error_response(exc.detail, exc.status_code)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Wandelt FastAPI/Pydantic-Validierungsfehler in den Standard-Fehlerumschlag um."""
    errors = [
        {
            "field": ".".join(str(part) for part in error["loc"]),
            "message": error["msg"],
            "type": error["type"],
        }
        for error in exc.errors()
    ]
    logger.warning("Validation error on %s: %s", request.url.path, errors)
    return error_response(errors, 422)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Fängt unerwartete Ausnahmen ab und protokolliert den vollständigen Traceback."""
    logger.exception("Unhandled exception on %s", request.url.path)
    return error_response("Internal server error", 500)


@app.get("/")
def home() -> Dict[str, Any]:
    """Gibt ein einfaches Liveness-/Info-Payload für die API zurück."""
    return api_response(
        data={"message": "German Invoice OCR API is running"},
        meta={"version": "v1"},
    )


@app.get("/health")
def health() -> Dict[str, Any]:
    """Gibt ein einfaches Health-Check-Payload zurück."""
    return api_response(data={"status": "ok"})


@app.get("/ui", response_class=HTMLResponse, include_in_schema=False)
def ui() -> HTMLResponse:
    """Liefert die lokale Drag-and-Drop-HTML/JS-Oberfläche für manuelle Tests aus."""
    return HTMLResponse(content=UPLOAD_PAGE_HTML)


@app.post("/api/v1/invoices/extract")
async def extract_invoice(file: UploadFile = File(...)) -> Dict[str, Any]:
    """Extrahiert strukturierte Rechnungsdaten aus einer hochgeladenen PDF- oder Bilddatei.

    Die Datei wird per OCR verarbeitet (PyMuPDF für textbasierte PDFs,
    sonst Tesseract), anschließend wird der resultierende Text zur
    strukturierten Feldextraktion an ein lokales Ollama-Modell gesendet.

    Args:
        file: Hochgeladene Rechnungsdatei (PDF, JPG oder PNG).

    Returns:
        Der Standard-Antwort-Umschlag mit den extrahierten
        Rechnungsfeldern und dem rohen OCR-Text.

    Raises:
        HTTPException: 400, falls die Datei nicht per OCR verarbeitet
            werden konnte; 503, falls der lokale KI-Dienst (Ollama) nicht
            erreichbar ist; 502, falls der KI-Dienst eine unverwertbare
            Antwort lieferte.
    """
    contents = await file.read()

    try:
        text = ocr_processor.extract_text_from_file(contents, file.filename)
    except OCRExtractionError as exc:
        logger.warning("OCR failed for %s: %s", file.filename, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        data = parse_invoice(text)
    except AIConnectionError as exc:
        logger.error("AI service unavailable while processing %s: %s", file.filename, exc)
        raise HTTPException(status_code=503, detail=f"AI service unavailable: {exc}") from exc
    except AIResponseError as exc:
        logger.error("AI service returned an invalid response for %s: %s", file.filename, exc)
        raise HTTPException(status_code=502, detail=f"AI parsing failed: {exc}") from exc

    logger.info("Extracted invoice data from %s", file.filename)

    mapped_invoice: Optional[Dict[str, Any]] = None
    mapping_warnings: List[str] = []
    try:
        mapped_invoice = invoice_mapper.map(data).model_dump(mode="json")
    except InvoiceMappingError as exc:
        logger.info("Could not fully map extracted fields to GermanInvoice: %s", exc)
        mapping_warnings = exc.missing_fields or [str(exc)]

    return api_response(
        data={
            "invoice": data,
            "mapped_invoice": mapped_invoice,
            "mapping_warnings": mapping_warnings,
            "raw_text": text,
        },
        meta={"filename": file.filename},
    )


@app.post("/api/v1/zugferd/xml")
def generate_zugferd_cii(
    invoice: GermanInvoice,
    validate: bool = Query(
        True,
        description="Run EN16931 business validation and XSD validation before returning XML.",
    ),
) -> Response:
    """Erzeugt ZUGFeRD/Factur-X-CII-XML aus einer strukturierten Rechnung.

    Args:
        invoice: Die strukturierte Rechnung.
        validate: Falls True (Standard), werden Rechnungen abgelehnt, die
            die EN16931-Geschäftsregeln oder die ZUGFeRD-XSD-Validierung
            nicht bestehen, statt XML zurückzugeben.

    Returns:
        Eine XML-Antwort mit den Headern X-EN16931-Valid und
        X-ZUGFeRD-XSD-Valid, die den Validierungsstatus anzeigen.

    Raises:
        HTTPException: 422, falls validate True ist und entweder die
            EN16931-Geschäftsvalidierung oder die XSD-Validierung fehlschlägt.
    """
    business_result = en16931_validator.validate(invoice)
    if validate and not business_result["valid"]:
        raise HTTPException(
            status_code=422,
            detail={
                "validation": "en16931",
                "errors": business_result["errors"],
            },
        )

    xml = cii_builder.build(invoice)

    xsd_result = xsd_validator.validate(xml)
    if validate and not xsd_result["valid"]:
        raise HTTPException(
            status_code=422,
            detail={
                "validation": "zugferd_xsd",
                "errors": xsd_result["errors"],
            },
        )

    return Response(
        content=xml,
        media_type="application/xml",
        headers={
            "X-API-Success": "true",
            "X-EN16931-Valid": str(business_result["valid"]).lower(),
            "X-ZUGFeRD-XSD-Valid": str(xsd_result["valid"]).lower(),
        },
    )


@app.post("/api/v1/zugferd/pdf")
async def generate_zugferd_pdf(
    invoice_json: str = Form(
        ..., description="The structured invoice as a JSON string (GermanInvoice schema)."
    ),
    file: Optional[UploadFile] = File(
        None, description="Visual/human-readable PDF to embed the XML into."
    ),
    template_id: Optional[int] = Form(
        None,
        description="Built-in visual template (1-3) to render with the invoice's own "
        "data instead of uploading a PDF. Ignored if 'file' is given.",
    ),
    validate: bool = Query(
        True,
        description="Run EN16931 business validation and XSD validation before embedding.",
    ),
) -> Response:
    """Erzeugt ein ZUGFeRD/Factur-X-PDF durch Einbetten von CII-XML in ein visuelles PDF.

    Das visuelle PDF stammt aus genau einer von zwei Quellen: einer
    hochgeladenen file, oder einer eingebauten template_id (1-3), die
    dynamisch mit den Daten der Rechnung selbst gerendert wird (sodass die
    visuelle Seite die echten Verkäufer-/Käufer-/Betragsdaten zeigt, nicht
    Platzhaltertext).

    Args:
        invoice_json: Die strukturierte Rechnung als JSON-String
            (Multipart-Formularfelder können kein verschachteltes JSON direkt tragen).
        file: Das visuelle/menschenlesbare PDF (z. B. der ursprünglich
            hochgeladene Rechnungsscan), in das das CII-XML eingebettet wird.
        template_id: Nummer der eingebauten Vorlage (1-3), die dynamisch
            gerendert wird, statt ein PDF hochzuladen. Wird ignoriert,
            falls file angegeben ist.
        validate: Falls True (Standard), werden Rechnungen abgelehnt, die
            die EN16931-Geschäftsregeln oder die ZUGFeRD-XSD-Validierung
            vor der Einbettung nicht bestehen.

    Returns:
        Das resultierende Factur-X-PDF als application/pdf-Download.

    Raises:
        HTTPException: 422, falls das Rechnungs-JSON ungültig ist, die
            Geschäfts-/XSD-Validierung fehlschlägt, weder file noch
            template_id angegeben wurde, template_id unbekannt ist, oder
            visuelles PDF und XML nicht zusammengeführt werden konnten.
    """
    try:
        invoice = GermanInvoice.model_validate_json(invoice_json)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc

    business_result = en16931_validator.validate(invoice)
    if validate and not business_result["valid"]:
        raise HTTPException(
            status_code=422,
            detail={"validation": "en16931", "errors": business_result["errors"]},
        )

    xml = cii_builder.build(invoice)

    xsd_result = xsd_validator.validate(xml)
    if validate and not xsd_result["valid"]:
        raise HTTPException(
            status_code=422,
            detail={"validation": "zugferd_xsd", "errors": xsd_result["errors"]},
        )

    if file is not None:
        pdf_bytes = await file.read()
    elif template_id is not None:
        try:
            pdf_bytes = visual_invoice_renderer.render(invoice, template_id)
        except UnknownTemplateError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        raise HTTPException(
            status_code=422, detail="Either 'file' or 'template_id' must be provided."
        )

    try:
        result_pdf = facturx_builder.build(pdf_bytes, xml)
    except FacturXError as exc:
        logger.warning("Failed to build Factur-X PDF for invoice %s: %s", invoice.invoice.number, exc)
        raise HTTPException(status_code=422, detail=f"Could not generate Factur-X PDF: {exc}") from exc

    return Response(
        content=result_pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{invoice.invoice.number}.pdf"',
            "X-EN16931-Valid": str(business_result["valid"]).lower(),
            "X-ZUGFeRD-XSD-Valid": str(xsd_result["valid"]).lower(),
        },
    )


@app.post("/api/v1/en16931/validate")
def validate_en16931(invoice: GermanInvoice) -> Dict[str, Any]:
    """Führt die EN16931-Geschäftsregel-Validierung für eine strukturierte Rechnung aus."""
    result = en16931_validator.validate(invoice)
    return api_response(data=result)


@app.post("/api/v1/zugferd/validate-xsd")
def validate_zugferd_xsd(invoice: GermanInvoice) -> Dict[str, Any]:
    """Erzeugt CII-XML für eine strukturierte Rechnung und validiert es gegen die ZUGFeRD-XSD."""
    xml = cii_builder.build(invoice)
    result = xsd_validator.validate(xml)

    return api_response(data=result)


@app.post("/api/v1/zugferd/parse")
async def convert_zugferd_xml_to_json(file: UploadFile = File(...)) -> Dict[str, Any]:
    """Parst ein ZUGFeRD/Factur-X-PDF oder eine rohe CII-XML-Datei zurück in strukturiertes JSON.

    Args:
        file: Ein ZUGFeRD/Factur-X-PDF (mit eingebettetem XML) oder eine rohe .xml-Datei.

    Returns:
        Der Standard-Antwort-Umschlag mit der geparsten Rechnung.

    Raises:
        HTTPException: 400, falls kein CII-XML aus der Datei extrahiert
            oder geparst werden konnte.
    """
    contents = await file.read()

    try:
        xml = cii_parser.extract_from_file(contents, file.filename)
        invoice = cii_parser.parse(xml)
    except ValueError as exc:
        logger.warning("Failed to parse ZUGFeRD file %s: %s", file.filename, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return api_response(
        data={"invoice": invoice},
        meta={"filename": file.filename},
    )


@app.post("/extract-invoice", include_in_schema=False)
async def extract_invoice_legacy(file: UploadFile = File(...)) -> Dict[str, Any]:
    """Veralteter Alias für extract_invoice."""
    return await extract_invoice(file)


@app.post("/generate/zugferd-cii", include_in_schema=False)
def generate_zugferd_cii_legacy(invoice: GermanInvoice) -> Response:
    """Veralteter Alias für generate_zugferd_cii."""
    return generate_zugferd_cii(invoice)


@app.post("/validate/en16931", include_in_schema=False)
def validate_en16931_legacy(invoice: GermanInvoice) -> Dict[str, Any]:
    """Veralteter Alias für validate_en16931."""
    return validate_en16931(invoice)


@app.post("/validate/zugferd-xsd", include_in_schema=False)
def validate_zugferd_xsd_legacy(invoice: GermanInvoice) -> Dict[str, Any]:
    """Veralteter Alias für validate_zugferd_xsd."""
    return validate_zugferd_xsd(invoice)


@app.post("/convert/zugferd-xml-to-json", include_in_schema=False)
async def convert_zugferd_xml_to_json_legacy(file: UploadFile = File(...)) -> Dict[str, Any]:
    """Veralteter Alias für convert_zugferd_xml_to_json."""
    return await convert_zugferd_xml_to_json(file)
