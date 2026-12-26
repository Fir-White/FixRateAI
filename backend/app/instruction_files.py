"""Bounded, read-only extraction of instruction text; never evaluates document content."""
from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePath
import re
from defusedxml import ElementTree
from zipfile import BadZipFile, ZipFile

from app.catalog_excel import read_workbook

MAX_INSTRUCTION_BYTES = 5 * 1024 * 1024
MAX_TEXT_CHARS = 200_000
MAX_PARTS = 2_000
MAX_PDF_PAGES = 100
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
DC = "{http://purl.org/dc/elements/1.1/}"


class InstructionFileError(ValueError):
    pass


@dataclass(frozen=True)
class InstructionPart:
    text: str
    section: str | None = None
    page: int | None = None


@dataclass(frozen=True)
class ExtractedInstruction:
    suggested_title: str | None
    parts: tuple[InstructionPart, ...]
    warnings: tuple[str, ...]


def _read_xml(data):
    markup = data.replace(b"\0", b"").upper()
    if b"<!DOCTYPE" in markup or b"<!ENTITY" in markup:
        raise InstructionFileError("Документ содержит неподдерживаемый XML.")
    return ElementTree.fromstring(data, forbid_dtd=True)


def _txt(content):
    text = content.decode("utf-8-sig")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", text):
        raise InstructionFileError("TXT должен содержать текст в UTF-8.")
    section = title = None
    parts = []
    lines = []
    for line in text.splitlines():
        heading = re.fullmatch(r"(#{1,6})[ \t]+(.+)", line.strip())
        if heading or not line.strip():
            if lines:
                parts.append(InstructionPart("\n".join(lines), section))
                lines.clear()
            if heading:
                section = heading[2].strip()
                if title is None:
                    title = section
        else:
            lines.append(line)
    if lines:
        parts.append(InstructionPart("\n".join(lines), section))
    return title, parts, []


def _docx(content):
    with ZipFile(BytesIO(content)) as archive:
        entries = archive.infolist()
        names = {entry.filename for entry in entries}
        if (len(entries) > 200 or len(names) != len(entries)
                or sum(entry.file_size for entry in entries) > 20 * 1024 * 1024):
            raise InstructionFileError("Превышен лимит размера или структуры DOCX.")
        if any(entry.flag_bits & 1 or "vbaproject" in entry.filename.lower() for entry in entries):
            raise InstructionFileError("Макросы и зашифрованные документы не поддерживаются.")
        document = _read_xml(archive.read("word/document.xml"))
        if document.tag != WORD + "document":
            raise InstructionFileError("Файл не является документом DOCX.")
        title = None
        if "docProps/core.xml" in names:
            title = _read_xml(archive.read("docProps/core.xml")).findtext(DC + "title")
        heading_styles = {"title", *(f"heading{n}" for n in range(1, 10))}
        if "word/styles.xml" in names:
            styles = _read_xml(archive.read("word/styles.xml"))
            for style in styles.findall(WORD + "style"):
                if style.find(f"{WORD}pPr/{WORD}outlineLvl") is not None:
                    heading_styles.add(style.get(WORD + "styleId", "").casefold())

        def text(node):
            return "".join(value.text or "" for value in node.iter(WORD + "t")).strip()

        section = None
        parts = []
        for node in document.find(WORD + "body"):
            if node.tag == WORD + "p":
                paragraph = text(node)
                if not paragraph:
                    continue
                sty = node.find(f"{WORD}pPr/{WORD}pStyle")
                if ((sty is not None and sty.get(WORD + "val", "").casefold() in heading_styles)
                        or node.find(f"{WORD}pPr/{WORD}outlineLvl") is not None):
                    section = paragraph
                    title = title or paragraph
                else:
                    parts.append(InstructionPart(paragraph, section))
            elif node.tag == WORD + "tbl":
                for row in node.findall(WORD + "tr"):
                    cells = ["; ".join(filter(None, map(text, cell.iter(WORD + "p"))))
                             for cell in row.findall(WORD + "tc")]
                    if any(cells):
                        parts.append(InstructionPart(" | ".join(cells), section))
        return title, parts, []


def _xlsx(content):
    parts = []
    skipped_formula = False
    for sheet, rows in read_workbook(content, provenance=True).items():
        for _, cells in rows:
            skipped_formula |= any(cell["formula"] for cell in cells.values())
            values = [f"{cell['address']}: {cell['value']}" for cell in cells.values()
                      if cell["value"] and not cell["formula"] and cell["cell_type"] != "e"]
            if values:
                parts.append(InstructionPart(" | ".join(values), sheet))
    return None, parts, ["Формулы и их сохранённые значения не используются как норматив."] if skipped_formula else []


def _pdf(content):
    from pypdf import PdfReader, apply_configuration
    from pypdf.errors import PyPdfError

    if not content.startswith(b"%PDF-"):
        raise InstructionFileError("Файл не является PDF.")
    stream_limit = 2 * 1024 * 1024
    try:
        with apply_configuration(
            maximum_declared_stream_length=MAX_INSTRUCTION_BYTES,
            array_based_stream_maximum_output_length=stream_limit,
            zlib_maximum_output_length=stream_limit,
            lzw_maximum_output_length=stream_limit,
            run_length_maximum_output_length=stream_limit,
            jbig2_maximum_output_length=stream_limit,
            brotli_maximum_output_length=stream_limit,
            stream_decoding_work_maximum_length=4 * stream_limit,
            stream_parsing_work_maximum_count=150_000,
            page_tree_maximum_entries=500,
            xform_maximum_invocations_per_extraction=50,
            jbig2dec_binary=None,
        ):
            reader = PdfReader(BytesIO(content), strict=True)
            if reader.is_encrypted:
                raise InstructionFileError("Зашифрованные PDF не поддерживаются.")
            if len(reader.pages) > MAX_PDF_PAGES:
                raise InstructionFileError(f"PDF должен содержать не более {MAX_PDF_PAGES} страниц.")
            parts = []
            text_chars = skipped = 0
            for number, page in enumerate(reader.pages, 1):
                text = page.extract_text().strip()
                if not text:
                    skipped += 1
                    continue
                text_chars += len(text)
                if text_chars > MAX_TEXT_CHARS:
                    raise InstructionFileError("Превышен лимит извлекаемого текста.")
                parts.append(InstructionPart(text, page=number))
            title = reader.metadata.title if reader.metadata else None
            warnings = [f"Страниц без текстового слоя: {skipped}. Сверьте их с оригиналом."] if skipped else []
            return title, parts, warnings
    except PyPdfError:
        raise InstructionFileError("Не удалось извлечь текст PDF. Проверьте оригинал или загрузите текстовую версию.") from None


def extract_instruction(filename: str, content: bytes) -> ExtractedInstruction:
    parsers = {".txt": _txt, ".docx": _docx, ".xlsx": _xlsx, ".pdf": _pdf}
    parser = parsers.get(PurePath(filename).suffix.lower())
    if parser is None:
        raise InstructionFileError("Загрузите PDF, DOCX, TXT или XLSX.")
    if not 1 <= len(content) <= MAX_INSTRUCTION_BYTES:
        raise InstructionFileError("Размер документа должен быть от 1 байта до 5 МиБ.")
    try:
        title, parts, warnings = parser(content)
    except InstructionFileError:
        raise
    except (BadZipFile, ElementTree.ParseError, KeyError, IndexError, ValueError, TypeError,
            OSError, RuntimeError, OverflowError, ArithmeticError):
        raise InstructionFileError("Не удалось извлечь текст. Проверьте формат и целостность файла.") from None
    if not parts:
        raise InstructionFileError("Документ не содержит извлекаемого текста. Для скана загрузите версию с распознанным текстом.")
    if len(parts) > MAX_PARTS or sum(len(part.text) + len(part.section or "") for part in parts) > MAX_TEXT_CHARS:
        raise InstructionFileError("Превышен лимит извлекаемого текста.")
    return ExtractedInstruction(title.strip()[:240] if title and title.strip() else None, tuple(parts), tuple(warnings))
