from io import BytesIO
from zipfile import ZipFile

import pytest


def test_utf8_text_includes_short_requirements_and_suggests_heading():
    from app.instruction_files import extract_instruction

    result = extract_instruction("procedure.txt", "\ufeff# Осмотр\n\nНе запускать.\n".encode())
    assert result.suggested_title == "Осмотр"
    assert result.parts[0].text == "Не запускать."
    assert result.parts[0].section == "Осмотр"


def test_docx_preserves_document_order_heading_table_cells_and_title():
    from app.instruction_files import extract_instruction

    content = BytesIO()
    with ZipFile(content, "w") as archive:
        archive.writestr("docProps/core.xml", """
            <cp:coreProperties xmlns:dc="http://purl.org/dc/elements/1.1/"
                xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties">
              <dc:title>Проверка клапана</dc:title>
            </cp:coreProperties>""")
        archive.writestr("word/document.xml", """
            <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
            <w:body>
              <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Контроль</w:t></w:r></w:p>
              <w:p><w:r><w:t>Записать результат.</w:t></w:r></w:p>
              <w:tbl><w:tr>
                <w:tc><w:p><w:r><w:t>Позиция A</w:t></w:r></w:p></w:tc>
                <w:tc><w:p><w:r><w:t>Не применять</w:t></w:r></w:p></w:tc>
              </w:tr></w:tbl>
              <w:p><w:r><w:t>Сверить маркировку.</w:t></w:r></w:p>
            </w:body></w:document>""")

    result = extract_instruction("main.docx", content.getvalue())

    assert result.suggested_title == "Проверка клапана"
    assert [(part.section, part.text) for part in result.parts] == [
        ("Контроль", "Записать результат."),
        ("Контроль", "Позиция A | Не применять"),
        ("Контроль", "Сверить маркировку."),
    ]


def test_xlsx_preserves_cell_coordinates_but_does_not_use_cached_formula_value():
    from app.catalog_excel import write_workbook
    from app.instruction_files import extract_instruction

    original = write_workbook({"Контроль": [["Позиция", "Требование"], ["B-7", "Осмотр корпуса", "marker"]]})
    content = BytesIO()
    with ZipFile(BytesIO(original)) as source, ZipFile(content, "w") as archive:
        for name in source.namelist():
            data = source.read(name)
            if name == "xl/worksheets/sheet1.xml":
                data = data.replace(b'<c r="C2" t="inlineStr"><is><t>marker</t></is></c>',
                                    b'<c r="C2"><f>10+1</f><v>555</v></c>')
            archive.writestr(name, data)
    result = extract_instruction("procedure.xlsx", content.getvalue())
    assert result.parts[1].section == "Контроль"
    assert result.parts[1].text == "A2: B-7 | B2: Осмотр корпуса"
    assert result.warnings


def test_pdf_uses_physical_page_numbers_and_marks_unreadable_pages():
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    from app.instruction_files import extract_instruction

    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    page = writer.add_blank_page(200, 200)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
    })
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 10 100 Td (Inspect the casing.) Tj ET")
    page[NameObject("/Contents")] = stream
    writer.add_metadata({"/Title": "Service manual"})
    content = BytesIO()
    writer.write(content)

    result = extract_instruction("manual.pdf", content.getvalue())
    assert result.suggested_title == "Service manual"
    assert [(part.page, part.text) for part in result.parts] == [(2, "Inspect the casing.")]
    assert result.warnings


@pytest.mark.parametrize(("name", "content"), [
    ("procedure.txt", b""),
    ("procedure.txt", b"\x01\x02\x03"),
    ("procedure.docx", b"Not an office document"),
    ("procedure.exe", b"does not match"),
])
def test_invalid_or_non_text_documents_return_a_defined_parse_error(name, content):
    from app.instruction_files import InstructionFileError, extract_instruction

    with pytest.raises(InstructionFileError):
        extract_instruction(name, content)


def test_docx_rejects_dtd_and_entities():
    from app.instruction_files import InstructionFileError, extract_instruction

    content = BytesIO()
    with ZipFile(content, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<!DOCTYPE x [<!ENTITY e "boom">]><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>&e;</w:t></w:r></w:p></w:body></w:document>",
        )
    with pytest.raises(InstructionFileError):
        extract_instruction("evil.docx", content.getvalue())
