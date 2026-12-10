"""Local document extraction; never website cleaning or model execution."""

import base64
import binascii
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from docx.text.paragraph import Paragraph
from pydantic import BaseModel, ConfigDict, Field
from pypdf import PdfReader

MAX_BYTES = 5 * 1024 * 1024
MAX_TEXT = 1_000_000
MAX_FILES = 5


class UploadError(ValueError):
    pass


class Attachment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    filename: str = Field(min_length=1, max_length=255)
    data: str = Field(max_length=7_000_000)


def paragraph_text(paragraph: Paragraph) -> str:
    parts = []
    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    for node in paragraph._p.iter():
        if node.tag == namespace + "t":
            parts.append(node.text or "")
        elif node.tag == namespace + "tab":
            parts.append("\t")
        elif node.tag in {
            namespace + "br",
            namespace + "cr",
            namespace + "lastRenderedPageBreak",
        }:
            parts.append(
                "\n[Page break]\n"
                if node.get(namespace + "type") == "page"
                or node.tag == namespace + "lastRenderedPageBreak"
                else "\n"
            )
    return "".join(parts)


def extract(attachment: Attachment) -> tuple[bytes, str, str, list[str]]:
    kind = Path(attachment.filename).suffix.lower().lstrip(".")
    if kind not in {"txt", "md", "pdf", "docx"}:
        raise UploadError("Supported files: .txt, .md, text-based .pdf and .docx")
    try:
        raw = base64.b64decode(attachment.data, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise UploadError("Invalid attachment encoding") from exc
    if not raw or len(raw) > MAX_BYTES:
        raise UploadError("Each file must be nonempty and at most 5 MiB")
    limitations: list[str] = []
    try:
        if kind in {"txt", "md"}:
            text = raw.decode("utf-8-sig")
            if "\x00" in text:
                raise UploadError("Text files must be UTF-8 text, not binary")
        elif kind == "pdf":
            pdf = PdfReader(BytesIO(raw))
            if pdf.is_encrypted:
                raise UploadError("Encrypted PDFs are not supported")
            if len(pdf.pages) > 300:
                raise UploadError("PDF limit: 300 pages")
            parts = []
            for number, page in enumerate(pdf.pages, 1):
                content = page.get_contents()
                if content is not None and len(content.get_data()) > 20 * 1024 * 1024:
                    raise UploadError("PDF page is too complex to extract locally")
                body = page.extract_text()
                if not body.strip():
                    limitations.append(
                        f"Page {number} has no extractable text; OCR is unavailable"
                    )
                parts.append(body)
                if sum(map(len, parts)) > MAX_TEXT:
                    raise UploadError("Extracted text exceeds 1,000,000 characters")
            if not any(part.strip() for part in parts):
                raise UploadError("PDF has no usable text; scanned files require OCR")
            text = "\n\n".join(f"[Page {i}]\n{part}" for i, part in enumerate(parts, 1))
            limitations.append(
                "PDF reading order/layout may differ from the original; images are not extracted"
            )
        else:
            with ZipFile(BytesIO(raw)) as archive:
                if (
                    sum(item.file_size for item in archive.infolist())
                    > 20 * 1024 * 1024
                ):
                    raise UploadError("DOCX expanded content exceeds 20 MiB")
            doc = Document(BytesIO(raw))
            text = "\n\n".join(
                paragraph_text(item)
                if isinstance(item, Paragraph)
                else "\n".join(
                    "\t".join(cell.text for cell in row.cells) for row in item.rows
                )
                for item in doc.iter_inner_content()
            )
            limitations.append(
                "DOCX body paragraphs/tables extracted; images, comments, headers/footers and automatic page layout are not extracted"
            )
    except UploadError:
        raise
    except Exception as exc:
        raise UploadError(
            "File is unreadable or unsupported; text files must use UTF-8"
        ) from exc
    if not text.strip():
        raise UploadError("File has no usable text")
    if len(text) > MAX_TEXT:
        raise UploadError("Extracted text exceeds 1,000,000 characters")
    return raw, text, kind, limitations
