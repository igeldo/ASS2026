"""AI controller: OCR text extraction + regex pre-pass + LLM-based invoice
field extraction (local Ollama or the Gemini API), all in one place.

Pipeline: a PDF/image is OCR'd to plain text (:class:`OCRProcessor`), a
deterministic regex pass pulls out strict-format fields (IBAN/BIC/dates/VAT
IDs, see :class:`OCRFieldExtractor`), then an LLM (:class:`InvoiceAIProcessor`
or :class:`GeminiAIProcessor`) verifies/completes the rest from the raw text.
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

from utils import normalize_date

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# OCR text extraction (Tesseract + PyMuPDF)
# --------------------------------------------------------------------------

# Common Windows install locations, used as a fallback when the "tesseract"
# command isn't on PATH (some installer builds don't offer an "Add to PATH"
# option). Only used if the command isn't already resolvable.
_WINDOWS_FALLBACK_PATHS = [
    Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
]


def _resolve_tesseract_cmd() -> None:
    """Point pytesseract at a known Tesseract install if it isn't already on PATH."""
    if shutil.which(pytesseract.pytesseract.tesseract_cmd):
        return

    for candidate in _WINDOWS_FALLBACK_PATHS:
        if candidate.is_file():
            logger.info("Tesseract not found on PATH, using fallback: %s", candidate)
            pytesseract.pytesseract.tesseract_cmd = str(candidate)
            return


_resolve_tesseract_cmd()


class OCRExtractionError(Exception):
    """Raised when text could not be extracted from an uploaded document."""


class OCRProcessor:
    """
    Extracts plain text from invoice documents (PDF or image) for downstream
    AI-based field extraction.

    Text-based PDFs are read directly via PyMuPDF. Image files, and PDFs
    with no embedded text (i.e. scanned documents), are rasterized and run
    through Tesseract OCR.

    Attributes:
        lang: Tesseract language string (e.g. ``"deu+eng"``).
        psm: Tesseract page segmentation mode.
        ocr_dpi: DPI used when rasterizing PDF pages for OCR fallback.
    """

    def __init__(self, lang: str = "deu+eng", psm: int = 6, ocr_dpi: int = 200) -> None:
        self.lang = lang
        self.psm = psm
        self.ocr_dpi = ocr_dpi

    def _tesseract_config(self) -> str:
        return f"--psm {self.psm}"

    def _run_tesseract(self, image: Image.Image) -> str:
        """Run Tesseract on a preprocessed image, translating its errors to :class:`OCRExtractionError`."""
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
        """Apply grayscale, autocontrast, upscaling and sharpening to improve OCR accuracy."""
        image = image.convert("RGBA")
        image = image.convert("L")
        image = ImageOps.autocontrast(image)
        image = image.resize((image.width * 2, image.height * 2))
        image = image.filter(ImageFilter.SHARPEN)
        return image

    def extract_text_from_image(self, contents: bytes) -> str:
        """
        Run Tesseract OCR on an image file.

        Raises:
            OCRExtractionError: If the bytes cannot be decoded as an image,
                or Tesseract is not installed/fails to process it.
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
        """
        Extract text from a PDF, preferring the embedded text layer and
        falling back to page-by-page OCR for scanned documents.

        Raises:
            OCRExtractionError: If the bytes cannot be opened as a PDF, or
                (for scanned PDFs) Tesseract is not installed/fails.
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
            logger.debug("Extracted %d characters directly from PDF text layer", len(text))
            return text

        logger.info("PDF has no embedded text layer, falling back to OCR")
        ocr_text = ""

        for page in doc:
            pix = page.get_pixmap(dpi=self.ocr_dpi)
            img = Image.open(io.BytesIO(pix.tobytes("png")))
            processed = self._preprocess_image(img)

            ocr_text += self._run_tesseract(processed) + "\n"

        return ocr_text

    def extract_text_from_file(self, contents: bytes, filename: str) -> str:
        """Extract text from an uploaded invoice file, dispatching by extension."""
        if filename.lower().endswith(".pdf"):
            return self.extract_text_from_pdf(contents)

        return self.extract_text_from_image(contents)


# --------------------------------------------------------------------------
# Deterministic regex pre-pass (IBAN, BIC, dates, VAT ID candidates)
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
# Recognized so its date gets consumed/skipped during sequential label<->date
# matching -- otherwise an unrecognized "Lieferdatum" between issue and due
# date labels shifts every later date assignment off by one.
_DELIVERY_DATE_LABELS = re.compile(
    r"(lieferdatum|delivery\s*date|leistungsdatum)", re.IGNORECASE
)


class OCRFieldExtractor:
    """
    Extracts IBAN, BIC, dates, and VAT ID candidates directly from raw OCR
    text via regex, without involving an LLM.

    The result is a "draft" dict meant to be handed to the AI extraction
    step, which verifies/corrects it and fills in everything that requires
    contextual understanding (see :class:`BaseInvoiceAIProcessor`).
    """

    def extract(self, text: str) -> Dict[str, Any]:
        """
        Returns:
            A dict with the keys ``iban``, ``bic``, ``invoice_date``,
            ``due_date``, ``vat_id_candidates`` (list), and ``currency``.
            Any field that couldn't be found is ``None`` (or an empty list
            for candidates).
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
        for match in _IBAN_RE.finditer(text):
            candidate = match.group(0).replace(" ", "")
            if 15 <= len(candidate) <= 34:
                return candidate
        return None

    def _find_bic(self, text: str) -> Optional[str]:
        match = _BIC_RE.search(text)
        return match.group(1).upper() if match else None

    def _find_vat_id_candidates(self, text: str) -> List[str]:
        seen = []
        for match in _VAT_ID_RE.finditer(text):
            candidate = match.group(0)
            if candidate not in seen:
                seen.append(candidate)
        return seen

    def _find_currency(self, text: str) -> Optional[str]:
        if "€" in text or re.search(r"\bEUR\b", text, re.IGNORECASE):
            return "EUR"
        return None

    def _find_dates(self, text: str) -> Tuple[Optional[str], Optional[str]]:
        """
        Find the issue date and due date by matching labels to dates in text
        order.

        Handles both inline layouts (``Rechnungsdatum: 06.05.2026``) and
        OCR'd table layouts, where a header row (``Rechnungsdatum
        Falligkeitsdatum``) is followed by a separate value row
        (``06.05.2026 20.05.2026``) -- labels and dates are matched
        positionally in the order they appear. A "Lieferdatum" (delivery
        date) label in between is recognized (and its date skipped) so it
        doesn't shift the invoice/due date pairing off by one.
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
# LLM-based field extraction (Ollama / Gemini)
# --------------------------------------------------------------------------


class AIServiceError(Exception):
    """Base exception for failures during AI-based invoice extraction."""


class AIConnectionError(AIServiceError):
    """Raised when the AI backend cannot be reached or times out."""


class AIResponseError(AIServiceError):
    """Raised when the AI backend returns a response that is missing, malformed, or not valid JSON."""


class BaseInvoiceAIProcessor:
    """
    Shared prompt-building logic for invoice field extraction.

    Subclasses implement :meth:`extract` against a specific LLM backend
    (Ollama, Gemini, ...) but all send the same extraction prompt and
    return the same raw field dictionary.
    """

    def _build_prompt(self, text: str, draft: Optional[Dict[str, Any]] = None) -> str:
        """
        Build the extraction prompt sent to the LLM.

        Args:
            text: Raw OCR/plain text extracted from the invoice document.
            draft: Optional pre-extracted fields from
                :class:`OCRFieldExtractor` (IBAN, BIC, dates, VAT ID
                candidates found via regex). When given, the model is asked
                to verify/correct these instead of extracting them from
                scratch.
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
        """Extract raw invoice fields from OCR text. Implemented by subclasses."""
        raise NotImplementedError


class InvoiceAIProcessor(BaseInvoiceAIProcessor):
    """
    Extracts structured invoice fields from raw OCR/plain text using a local
    Ollama LLM instance.

    Attributes:
        base_url: Base URL of the Ollama server (e.g. "http://localhost:11434").
        model: Name of the Ollama model to use for extraction.
        timeout: Request timeout in seconds for the Ollama HTTP call.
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
        """
        Send OCR text to the local LLM and parse the structured JSON response.

        Raises:
            AIConnectionError: If the Ollama endpoint could not be reached
                or the request timed out.
            AIResponseError: If Ollama returned an HTTP error, a non-JSON
                payload, or a payload that does not contain a usable
                'response' field.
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
        """Remove a surrounding ```json ... ``` / ``` ... ``` markdown fence, if present."""
        text = text.strip()
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        return text.strip()

    @staticmethod
    def _extract_json_object(text: str) -> str:
        """Slice out the outermost {...} object, in case the model added surrounding prose."""
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            return text[start : end + 1]
        return text

    @classmethod
    def _parse_model_json(cls, raw_response: str) -> Dict[str, Any]:
        """
        Parse the model's raw text output as a JSON object.

        LLMs occasionally wrap JSON in markdown code fences or add stray
        prose around it despite being asked for raw JSON. This tries a few
        increasingly lenient extraction strategies before giving up.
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
    """
    Extracts structured invoice fields using Google's Gemini API (free tier).

    Get a free API key at https://aistudio.google.com/apikey and set it via
    the ``GEMINI_API_KEY`` environment variable, or pass it explicitly.

    Attributes:
        api_key: Gemini API key.
        model: Gemini model name (e.g. "gemini-flash-latest").
        timeout: Request timeout in seconds.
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
        """
        Send OCR text to the Gemini API and parse the structured JSON response.

        Raises:
            AIConnectionError: If the Gemini API could not be reached or
                the request timed out.
            AIResponseError: If Gemini returned an HTTP error (e.g. invalid
                API key, rate limit), blocked the response, or returned an
                unusable/non-JSON payload.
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
                # The API key is sent via header (never in the URL), so it's safe
                # to include the status/body here without leaking credentials.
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
    """
    Tries a primary AI processor first, and only falls back to a secondary
    one if the primary is unreachable or errors out.

    Used to prefer the local, free Ollama backend when it's running, while
    still working automatically (via Gemini) when it isn't.
    """

    def __init__(self, primary: BaseInvoiceAIProcessor, fallback: BaseInvoiceAIProcessor) -> None:
        self.primary = primary
        self.fallback = fallback

    def extract(self, text: str, draft: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Extract invoice fields via the primary processor, falling back to
        the secondary one on any :class:`AIServiceError`.

        Raises:
            AIServiceError: If both the primary and fallback processor fail.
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
    """
    Build the default AI processor based on environment configuration.

    Always prefers the local, free Ollama backend. If ``GEMINI_API_KEY`` is
    set, Gemini is wired up as an automatic fallback for when Ollama isn't
    running or fails -- no manual switching required. Without a Gemini key,
    only Ollama is used (unchanged behavior).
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
