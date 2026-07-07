"""KI-Controller: OCR-Texterkennung + Regex-Vorpass + LLM-basierte
Rechnungsfeld-Extraktion (lokales Ollama oder die Gemini-API), alles an
einem Ort.

Pipeline: Ein PDF/Bild wird per OCR zu Klartext (OCRProcessor), ein
deterministischer Regex-Durchlauf extrahiert strikt formatierte Felder
(IBAN/BIC/Datumsangaben/USt-IdNrn., siehe OCRFieldExtractor), dann prüft
und vervollständigt ein LLM (InvoiceAIProcessor oder GeminiAIProcessor)
den Rest anhand des Rohtexts.
"""

import io
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import fitz  # pymupdf
import pytesseract
import requests
from PIL import Image, ImageFilter, ImageOps
from datetime import datetime

logger = logging.getLogger(__name__)

_DATE_FORMATS = ["%d.%m.%Y", "%d.%m.%y"]


def normalize_date(date_str: Optional[str]) -> Optional[str]:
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


# --------------------------------------------------------------------------
# OCR-Texterkennung (Tesseract + PyMuPDF)
# --------------------------------------------------------------------------

# Gängige Windows-Installationspfade, als Fallback falls der Befehl
# "tesseract" nicht im PATH liegt (manche Installer bieten keine
# "Add to PATH"-Option an). Wird nur genutzt, wenn der Befehl nicht
# bereits auflösbar ist.
_WINDOWS_FALLBACK_PATHS = [
    Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
]


def _resolve_tesseract_cmd() -> None:
    """Verweist pytesseract auf eine bekannte Tesseract-Installation, falls sie nicht im PATH liegt."""
    if shutil.which(pytesseract.pytesseract.tesseract_cmd):
        return

    for candidate in _WINDOWS_FALLBACK_PATHS:
        if candidate.is_file():
            logger.info("Tesseract not found on PATH, using fallback: %s", candidate)
            pytesseract.pytesseract.tesseract_cmd = str(candidate)
            return


_resolve_tesseract_cmd()


class OCRExtractionError(Exception):
    """Wird ausgelöst, wenn aus einem hochgeladenen Dokument kein Text extrahiert werden konnte."""


class OCRProcessor:
    """Extrahiert Klartext aus Rechnungsdokumenten (PDF oder Bild) für die
    nachgelagerte KI-basierte Feldextraktion.

    Textbasierte PDFs werden direkt per PyMuPDF gelesen. Bilddateien sowie
    PDFs ohne eingebetteten Text (also gescannte Dokumente) werden
    rasterisiert und per Tesseract-OCR verarbeitet.

    Attributes:
        lang: Tesseract-Sprachstring (z. B. "deu+eng").
        psm: Tesseract Page-Segmentation-Mode.
        ocr_dpi: DPI-Wert beim Rasterisieren von PDF-Seiten für den OCR-Fallback.
    """

    def __init__(self, lang: str = "deu+eng", psm: int = 6, ocr_dpi: int = 200) -> None:
        self.lang = lang
        self.psm = psm
        self.ocr_dpi = ocr_dpi

    def _tesseract_config(self) -> str:
        """Baut den Tesseract-Konfigurationsstring aus dem Page-Segmentation-Mode auf."""
        return f"--psm {self.psm}"

    def _run_tesseract(self, image: Image.Image) -> str:
        """Führt Tesseract auf einem vorverarbeiteten Bild aus und übersetzt dessen Fehler in OCRExtractionError."""
        try:
            return pytesseract.image_to_string(
                image,
                lang=self.lang,
                config=self._tesseract_config(),
            )
        except pytesseract.TesseractNotFoundError as exc:
            logger.error("Tesseract executable not found: %s", exc)
            raise OCRExtractionError(
                "Tesseract OCR is not installed or not on PATH. "
                "See README.md for installation instructions."
            ) from exc
        except pytesseract.TesseractError as exc:
            logger.error("Tesseract failed to process the image: %s", exc)
            raise OCRExtractionError(f"Tesseract OCR failed: {exc}") from exc

    def _preprocess_image(self, image: Image.Image) -> Image.Image:
        """Wendet Graustufen, Autokontrast, Hochskalierung und Schärfung an, um die OCR-Genauigkeit zu verbessern."""
        image = image.convert("RGBA")
        image = image.convert("L")
        image = ImageOps.autocontrast(image)
        image = image.resize((image.width * 2, image.height * 2))
        image = image.filter(ImageFilter.SHARPEN)
        return image

    def extract_text_from_image(self, contents: bytes) -> str:
        """Führt Tesseract-OCR auf einer Bilddatei aus.

        Raises:
            OCRExtractionError: Falls die Bytes nicht als Bild dekodiert
                werden können, oder Tesseract nicht installiert ist bzw.
                die Verarbeitung fehlschlägt.
        """
        try:
            image = Image.open(io.BytesIO(contents))
        except Exception as exc:
            logger.error("Could not open uploaded file as an image: %s", exc)
            raise OCRExtractionError("Uploaded file is not a valid image") from exc

        processed = self._preprocess_image(image)
        text = self._run_tesseract(processed)
        logger.debug("OCR extracted %d characters from image", len(text))
        return text

    def extract_text_from_pdf(self, contents: bytes) -> str:
        """Extrahiert Text aus einem PDF, bevorzugt aus der eingebetteten
        Textebene, mit Fallback auf seitenweise OCR für gescannte Dokumente.

        Raises:
            OCRExtractionError: Falls die Bytes nicht als PDF geöffnet
                werden können, oder (bei gescannten PDFs) Tesseract nicht
                installiert ist bzw. fehlschlägt.
        """
        try:
            doc = fitz.open(stream=contents, filetype="pdf")
        except Exception as exc:
            logger.error("Could not open uploaded file as a PDF: %s", exc)
            raise OCRExtractionError("Uploaded file is not a valid PDF") from exc

        text = ""
        for page in doc:
            text += page.get_text() + "\n"

        if text.strip():
            logger.debug("%d Zeichen direkt aus der PDF-Textebene extrahiert", len(text))
            return text

        logger.info("PDF hat keine eingebettete Textebene, Fallback auf OCR")
        ocr_text = ""

        for page in doc:
            pix = page.get_pixmap(dpi=self.ocr_dpi)
            img = Image.open(io.BytesIO(pix.tobytes("png")))
            processed = self._preprocess_image(img)

            ocr_text += self._run_tesseract(processed) + "\n"

        return ocr_text

    def extract_text_from_file(self, contents: bytes, filename: str) -> str:
        """Extrahiert Text aus einer hochgeladenen Rechnungsdatei, Auswahl anhand der Dateiendung."""
        if filename.lower().endswith(".pdf"):
            return self.extract_text_from_pdf(contents)

        return self.extract_text_from_image(contents)


# --------------------------------------------------------------------------
# Deterministischer Regex-Vorpass (IBAN, BIC, Datumsangaben, USt-IdNr.-Kandidaten)
# --------------------------------------------------------------------------

_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{1,4}){2,7}\b")
_BIC_RE = re.compile(r"\bBIC\s*:?\s*([A-Z0-9]{8}(?:[A-Z0-9]{3})?)\b", re.IGNORECASE)
_VAT_ID_RE = re.compile(r"\b[A-Z]{2}\d{8,12}\b")
_DATE_RE = re.compile(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b")

_DUE_DATE_LABELS = re.compile(
    r"(f(?:ä|ae|a)llig|zahlbar\s*bis|due\s*date)", re.IGNORECASE
)
_ISSUE_DATE_LABELS = re.compile(
    r"(rechnungsdatum|invoice\s*date|ausstellungsdatum|\bdatum\b)", re.IGNORECASE
)
# Wird erkannt, damit sein Datum beim sequenziellen Label<->Datum-Matching
# konsumiert/übersprungen wird -- sonst verschiebt ein unerkanntes
# "Lieferdatum" zwischen Rechnungs- und Fälligkeitsdatum-Label jede
# spätere Datumszuordnung um eins.
_DELIVERY_DATE_LABELS = re.compile(
    r"(lieferdatum|delivery\s*date|leistungsdatum)", re.IGNORECASE
)


class OCRFieldExtractor:
    """Extrahiert IBAN, BIC, Datumsangaben und USt-IdNr.-Kandidaten direkt
    aus rohem OCR-Text per Regex, ohne ein LLM einzubeziehen.

    Das Ergebnis ist ein "Entwurfs"-Dict, das an den KI-Extraktionsschritt
    übergeben wird, welcher es prüft/korrigiert und alles ergänzt, was
    kontextuelles Verständnis erfordert (siehe BaseInvoiceAIProcessor).
    """

    def extract(self, text: str) -> Dict[str, Any]:
        """Führt den Regex-Vorpass auf dem OCR-Text aus.

        Returns:
            Ein Dict mit den Schlüsseln iban, bic, invoice_date, due_date,
            vat_id_candidates (Liste) und currency. Nicht gefundene Felder
            sind None (bzw. eine leere Liste für vat_id_candidates).
        """
        invoice_date, due_date = self._find_dates(text)
        return {
            "iban": self._find_iban(text),
            "bic": self._find_bic(text),
            "invoice_date": invoice_date,
            "due_date": due_date,
            "vat_id_candidates": self._find_vat_id_candidates(text),
            "currency": self._find_currency(text),
        }

    def _find_iban(self, text: str) -> Optional[str]:
        """Findet die erste plausible IBAN (15-34 Zeichen nach Entfernen der Leerzeichen) im Text, sonst None."""
        for match in _IBAN_RE.finditer(text):
            candidate = match.group(0).replace(" ", "")
            if 15 <= len(candidate) <= 34:
                return candidate
        return None

    def _find_bic(self, text: str) -> Optional[str]:
        """Findet einen mit "BIC" gekennzeichneten BIC/SWIFT-Code im Text, sonst None."""
        match = _BIC_RE.search(text)
        return match.group(1).upper() if match else None

    def _find_vat_id_candidates(self, text: str) -> List[str]:
        """Sammelt alle eindeutigen USt-IdNr.-Kandidaten in der Reihenfolge ihres Auftretens."""
        seen = []
        for match in _VAT_ID_RE.finditer(text):
            candidate = match.group(0)
            if candidate not in seen:
                seen.append(candidate)
        return seen

    def _find_currency(self, text: str) -> Optional[str]:
        """Erkennt die Währung EUR anhand des Euro-Symbols oder des Kürzels "EUR", sonst None."""
        if "€" in text or re.search(r"\bEUR\b", text, re.IGNORECASE):
            return "EUR"
        return None

    def _find_dates(self, text: str) -> Tuple[Optional[str], Optional[str]]:
        """Findet Rechnungs- und Fälligkeitsdatum durch Zuordnung von Labels zu Daten in Textreihenfolge.

        Behandelt sowohl Inline-Layouts ("Rechnungsdatum: 06.05.2026") als
        auch OCR-Tabellenlayouts, bei denen eine Kopfzeile ("Rechnungsdatum
        Falligkeitsdatum") von einer separaten Wertezeile
        ("06.05.2026 20.05.2026") gefolgt wird -- Labels und Daten werden
        positionell in Erscheinungsreihenfolge zugeordnet. Ein
        dazwischenliegendes "Lieferdatum"-Label wird erkannt (und dessen
        Datum übersprungen), damit es die Zuordnung von Rechnungs- und
        Fälligkeitsdatum nicht um eins verschiebt.
        """
        labels = sorted(
            [(m.start(), "invoice_date") for m in _ISSUE_DATE_LABELS.finditer(text)]
            + [(m.start(), "due_date") for m in _DUE_DATE_LABELS.finditer(text)]
            + [(m.start(), "delivery_date") for m in _DELIVERY_DATE_LABELS.finditer(text)]
        )
        dates = [m.group(0) for m in _DATE_RE.finditer(text)]

        result: Dict[str, Optional[str]] = {"invoice_date": None, "due_date": None, "delivery_date": None}
        for (_, field), raw_date in zip(labels, dates):
            if result[field] is None:
                result[field] = normalize_date(raw_date)

        return result["invoice_date"], result["due_date"]


# --------------------------------------------------------------------------
# LLM-basierte Feldextraktion (Ollama / Gemini)
# --------------------------------------------------------------------------


class AIServiceError(Exception):
    """Basisausnahme für Fehler während der KI-basierten Rechnungsextraktion."""


class AIConnectionError(AIServiceError):
    """Wird ausgelöst, wenn das KI-Backend nicht erreichbar ist oder ein Timeout auftritt."""


class AIResponseError(AIServiceError):
    """Wird ausgelöst, wenn die Antwort des KI-Backends fehlt, fehlerhaft oder kein gültiges JSON ist."""


class BaseInvoiceAIProcessor:
    """Gemeinsame Prompt-Erzeugungslogik für die Rechnungsfeld-Extraktion.

    Unterklassen implementieren extract() gegen ein konkretes LLM-Backend
    (Ollama, Gemini, ...), senden aber alle denselben Extraktions-Prompt
    und liefern dasselbe rohe Feld-Dictionary zurück.
    """

    def _build_prompt(self, text: str, draft: Optional[Dict[str, Any]] = None) -> str:
        """Baut den an das LLM gesendeten Extraktions-Prompt auf.

        Args:
            text: Roher OCR-/Klartext, extrahiert aus dem Rechnungsdokument.
            draft: Optionale, vorab extrahierte Felder aus OCRFieldExtractor
                (per Regex gefundene IBAN, BIC, Datumsangaben,
                USt-IdNr.-Kandidaten). Falls angegeben, wird das Modell
                gebeten, diese zu prüfen/korrigieren statt sie neu zu
                extrahieren.
        """
        draft_section = ""
        if draft:
            draft_section = f"""
A preliminary automated scan already found these values by pattern
matching. Verify each one against the text below and correct it if it
looks wrong; if a value is null, try to determine it yourself from the
text. If "vat_id_candidates" has entries, assign the correct one to
"seller_vat_id" and, if there is another, to "buyer_vat_id" based on
context (which company issued the invoice).

Pre-scanned values:
{json.dumps(draft, ensure_ascii=False)}

"""

        return f"""
You are an invoice extraction API.

Return ONLY valid JSON. Use null for anything you cannot find in the text.
Do not guess values that are not present in the text.
{draft_section}
Fields:
{{
    "invoice_number": null,
    "invoice_date": null,
    "due_date": null,
    "currency": null,

    "seller_name": null,
    "seller_vat_id": null,
    "seller_street": null,
    "seller_postcode": null,
    "seller_city": null,
    "seller_country": null,

    "buyer_name": null,
    "buyer_vat_id": null,
    "buyer_street": null,
    "buyer_postcode": null,
    "buyer_city": null,
    "buyer_country": null,

    "iban": null,
    "bic": null,
    "payment_terms": null,

    "net_total": null,
    "gross_total": null,
    "vat_amount": null,
    "vat_rate": null,

    "line_items": [
        {{
            "name": null,
            "quantity": null,
            "unit_price": null,
            "line_total": null
        }}
    ]
}}

If the invoice lists individual line items/positions, extract each one into
"line_items". If not, return an empty list for "line_items".

Text:
{text}
"""

    def extract(self, text: str, draft: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Extrahiert rohe Rechnungsfelder aus OCR-Text. Implementiert von Unterklassen."""
        raise NotImplementedError


class InvoiceAIProcessor(BaseInvoiceAIProcessor):
    """Extrahiert strukturierte Rechnungsfelder aus rohem OCR-/Klartext
    mittels einer lokalen Ollama-LLM-Instanz.

    Attributes:
        base_url: Basis-URL des Ollama-Servers (z. B. "http://localhost:11434").
        model: Name des zu nutzenden Ollama-Modells.
        timeout: Timeout in Sekunden für den Ollama-HTTP-Aufruf.
    """

    DEFAULT_BASE_URL = "http://localhost:11434"
    DEFAULT_MODEL = "qwen3:8b"
    DEFAULT_TIMEOUT = 120

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        model: str = DEFAULT_MODEL,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def extract(self, text: str, draft: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Sendet OCR-Text an das lokale LLM und parst die strukturierte JSON-Antwort.

        Raises:
            AIConnectionError: Falls der Ollama-Endpunkt nicht erreichbar
                war oder die Anfrage einen Timeout hatte.
            AIResponseError: Falls Ollama einen HTTP-Fehler, eine
                Nicht-JSON-Antwort, oder eine Antwort ohne verwertbares
                'response'-Feld zurückgab.
        """
        prompt = self._build_prompt(text, draft)
        logger.debug("Sending extraction request to Ollama model '%s'", self.model)

        try:
            res = requests.post(
                f"{self.base_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "format": "json",
                    "stream": False,
                },
                timeout=self.timeout,
            )
            res.raise_for_status()
        except requests.exceptions.ConnectionError as exc:
            logger.error("Could not connect to Ollama at %s", self.base_url)
            raise AIConnectionError(
                f"Ollama service unreachable at {self.base_url}"
            ) from exc
        except requests.exceptions.Timeout as exc:
            logger.error("Ollama request timed out after %ss", self.timeout)
            raise AIConnectionError("Ollama request timed out") from exc
        except requests.exceptions.HTTPError as exc:
            logger.error("Ollama returned an HTTP error: %s", exc)
            raise AIResponseError(f"Ollama returned an error status: {exc}") from exc

        try:
            envelope = res.json()
        except json.JSONDecodeError as exc:
            logger.error("Ollama response envelope was not valid JSON")
            raise AIResponseError("Ollama returned a non-JSON response") from exc

        raw_response = envelope.get("response")
        if not raw_response:
            logger.error("Ollama response envelope missing 'response' field: %s", envelope)
            raise AIResponseError("Ollama response did not contain a 'response' field")

        data = self._parse_model_json(raw_response)
        logger.info("AI extraction succeeded (model=%s)", self.model)
        return data

    @staticmethod
    def _strip_code_fences(text: str) -> str:
        """Entfernt einen umschließenden ```json ... ``` / ``` ... ``` Markdown-Codeblock, falls vorhanden."""
        text = text.strip()
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        return text.strip()

    @staticmethod
    def _extract_json_object(text: str) -> str:
        """Schneidet das äußerste {...}-Objekt heraus, falls das Modell umgebenden Fließtext ergänzt hat."""
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            return text[start : end + 1]
        return text

    @classmethod
    def _parse_model_json(cls, raw_response: str) -> Dict[str, Any]:
        """Parst die rohe Textausgabe des Modells als JSON-Objekt.

        LLMs verpacken JSON gelegentlich in Markdown-Codeblöcke oder fügen
        vereinzelten Fließtext hinzu, obwohl reines JSON angefragt wurde.
        Dies versucht mehrere zunehmend tolerante Extraktionsstrategien,
        bevor aufgegeben wird.
        """
        stripped = cls._strip_code_fences(raw_response)
        candidates = [raw_response, stripped, cls._extract_json_object(stripped)]

        last_error: Exception = ValueError("empty model output")
        for candidate in candidates:
            try:
                data = json.loads(candidate)
            except json.JSONDecodeError as exc:
                last_error = exc
                continue

            if isinstance(data, dict):
                return data
            last_error = ValueError("Model output JSON was not a JSON object")

        preview = raw_response[:500]
        logger.error("Model output could not be parsed as JSON: %s", raw_response)
        raise AIResponseError(
            f"Model output could not be parsed as JSON. Raw output (truncated): {preview!r}"
        ) from last_error


class GeminiAIProcessor(BaseInvoiceAIProcessor):
    """Extrahiert strukturierte Rechnungsfelder mittels der Google-Gemini-API (Free Tier).

    Einen kostenlosen API-Key gibt es unter https://aistudio.google.com/apikey,
    gesetzt über die Umgebungsvariable GEMINI_API_KEY oder explizit übergeben.

    Attributes:
        api_key: Gemini-API-Key.
        model: Name des Gemini-Modells (z. B. "gemini-flash-latest").
        timeout: Timeout in Sekunden.
    """

    DEFAULT_MODEL = "gemini-flash-latest"
    DEFAULT_TIMEOUT = 120
    API_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
    MAX_OVERLOAD_RETRIES = 2
    OVERLOAD_RETRY_DELAY_SECONDS = 3

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def extract(self, text: str, draft: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Sendet OCR-Text an die Gemini-API und parst die strukturierte JSON-Antwort.

        Raises:
            AIConnectionError: Falls die Gemini-API nicht erreichbar war
                oder die Anfrage einen Timeout hatte.
            AIResponseError: Falls Gemini einen HTTP-Fehler zurückgab
                (z. B. ungültiger API-Key, Rate-Limit), die Antwort
                blockierte, oder eine unverwertbare/Nicht-JSON-Antwort lieferte.
        """
        prompt = self._build_prompt(text, draft)
        logger.debug("Sending extraction request to Gemini model '%s'", self.model)

        res = None
        for attempt in range(self.MAX_OVERLOAD_RETRIES + 1):
            try:
                res = requests.post(
                    f"{self.API_BASE_URL}/{self.model}:generateContent",
                    headers={"x-goog-api-key": self.api_key},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"response_mime_type": "application/json"},
                    },
                    timeout=self.timeout,
                )
                res.raise_for_status()
                break
            except requests.exceptions.ConnectionError as exc:
                logger.error("Could not connect to Gemini API")
                raise AIConnectionError("Gemini API unreachable") from exc
            except requests.exceptions.Timeout as exc:
                logger.error("Gemini request timed out after %ss", self.timeout)
                raise AIConnectionError("Gemini request timed out") from exc
            except requests.exceptions.HTTPError as exc:
                # Der API-Key wird per Header gesendet (nie in der URL), daher
                # ist es unbedenklich, Status/Body hier ohne Credential-Leak einzubinden.
                status = exc.response.status_code if exc.response is not None else None
                if status == 503 and attempt < self.MAX_OVERLOAD_RETRIES:
                    logger.warning(
                        "Gemini overloaded (503), retrying in %ss (attempt %d/%d)",
                        self.OVERLOAD_RETRY_DELAY_SECONDS,
                        attempt + 1,
                        self.MAX_OVERLOAD_RETRIES,
                    )
                    time.sleep(self.OVERLOAD_RETRY_DELAY_SECONDS)
                    continue
                logger.error("Gemini returned an HTTP error: %s", exc)
                raise AIResponseError(f"Gemini returned HTTP {status}") from exc

        try:
            envelope = res.json()
        except json.JSONDecodeError as exc:
            logger.error("Gemini response envelope was not valid JSON")
            raise AIResponseError("Gemini returned a non-JSON response") from exc

        candidates = envelope.get("candidates") or []
        if not candidates:
            block_reason = envelope.get("promptFeedback", {}).get("blockReason")
            logger.error("Gemini returned no candidates (blockReason=%s): %s", block_reason, envelope)
            raise AIResponseError(f"Gemini returned no result (blockReason={block_reason})")

        parts = candidates[0].get("content", {}).get("parts") or []
        raw_response = parts[0].get("text") if parts else None
        if not raw_response:
            logger.error("Gemini candidate had no text part: %s", envelope)
            raise AIResponseError("Gemini response did not contain any text")

        data = InvoiceAIProcessor._parse_model_json(raw_response)
        logger.info("AI extraction succeeded (model=%s)", self.model)
        return data


class FallbackAIProcessor(BaseInvoiceAIProcessor):
    """Versucht zuerst einen primären KI-Prozessor und weicht nur bei
    Nichterreichbarkeit oder Fehler auf einen sekundären aus.

    Dient dazu, das lokale, kostenlose Ollama-Backend zu bevorzugen, wenn
    es läuft, aber automatisch (über Gemini) weiterzufunktionieren, wenn nicht.
    """

    def __init__(self, primary: BaseInvoiceAIProcessor, fallback: BaseInvoiceAIProcessor) -> None:
        self.primary = primary
        self.fallback = fallback

    def extract(self, text: str, draft: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Extrahiert Rechnungsfelder über den primären Prozessor, mit
        Rückfall auf den sekundären bei jedem AIServiceError.

        Raises:
            AIServiceError: Falls sowohl der primäre als auch der
                Fallback-Prozessor fehlschlagen.
        """
        try:
            return self.primary.extract(text, draft)
        except AIServiceError as exc:
            logger.warning(
                "%s failed (%s), falling back to %s",
                type(self.primary).__name__,
                exc,
                type(self.fallback).__name__,
            )
            return self.fallback.extract(text, draft)


def get_default_ai_processor() -> BaseInvoiceAIProcessor:
    """Baut den Standard-KI-Prozessor anhand der Umgebungskonfiguration auf.

    Bevorzugt stets das lokale, kostenlose Ollama-Backend. Falls
    GEMINI_API_KEY gesetzt ist, wird Gemini als automatischer Fallback
    verdrahtet, falls Ollama nicht läuft oder fehlschlägt -- kein
    manuelles Umschalten nötig. Ohne Gemini-Key wird nur Ollama genutzt
    (unverändertes Verhalten).
    """
    ollama = InvoiceAIProcessor()

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        logger.info("GEMINI_API_KEY not set, using local Ollama AI processor only")
        return ollama

    model = os.environ.get("GEMINI_MODEL", GeminiAIProcessor.DEFAULT_MODEL)
    gemini = GeminiAIProcessor(api_key=api_key, model=model)
    logger.info("Using Ollama with automatic Gemini fallback (model=%s)", model)
    return FallbackAIProcessor(primary=ollama, fallback=gemini)
