"""Bounded XLSX interchange using inline strings; formulas are never evaluated."""
from io import BytesIO
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import os
import re
from pathlib import PurePosixPath
from time import monotonic
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED, BadZipFile

NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
ET.register_namespace('', NS)
MAX_FILE = 5 * 1024 * 1024


def xml(data):
    markup=data.replace(b'\x00',b'').upper()
    if b'<!DOCTYPE' in markup or b'<!ENTITY' in markup: raise ValueError('Недопустимый XML в Excel')
    return ET.fromstring(data)


def column(index):
    result = ''
    while index:
        index, digit = divmod(index-1, 26)
        result = chr(65+digit) + result
    return result


def read_workbook(data, *, provenance=False, max_file=MAX_FILE, datetime_cells=False, include_formula_text=False,
                  sheet_states=None):
    if not data or len(data) > max_file: raise ValueError(f'Размер Excel должен быть от 1 байта до {max_file//1048576} МиБ')
    deadline = monotonic() + int(os.environ.get("FIXRATE_XLSX_PARSE_SECONDS", "10"))
    try:
        with ZipFile(BytesIO(data)) as archive:
            files = archive.infolist()
            max_members = int(os.environ.get("FIXRATE_XLSX_MAX_MEMBERS", "200"))
            max_unpacked = int(os.environ.get("FIXRATE_XLSX_MAX_UNPACKED_BYTES", str(20 * 1024 * 1024)))
            if len(files) > max_members or sum(f.file_size for f in files) > max_unpacked or len({f.filename for f in files}) != len(files):
                raise ValueError('Слишком большой или неоднозначный архив Excel')
            if any('vbaproject' in f.filename.lower() or f.flag_bits & 1 for f in files): raise ValueError('Макросы и зашифрованные книги не поддерживаются')
            shared = []
            book=xml(archive.read('xl/workbook.xml'))
            workbook_sheets = book.findall(f'{{{NS}}}sheets/{{{NS}}}sheet')
            names = [sheet.attrib['name'] for sheet in workbook_sheets]
            if len(set(names)) != len(names):
                raise ValueError('Повтор названия листа')
            properties=book.find(f'{{{NS}}}workbookPr')
            calendar1904=properties is not None and properties.attrib.get('date1904') in ('1','true')
            date_styles=set()
            if 'xl/styles.xml' in archive.namelist():
                styles=xml(archive.read('xl/styles.xml'))
                custom={int(e.attrib['numFmtId']):e.attrib['formatCode'] for e in styles.findall(f'{{{NS}}}numFmts/{{{NS}}}numFmt')}
                for index,style in enumerate(styles.findall(f'{{{NS}}}cellXfs/{{{NS}}}xf')):
                    number=int(style.attrib.get('numFmtId','0'))
                    code=re.sub(r'"[^"\\]*(?:\\.[^"\\]*)*"|\[[^]]*\]|\\.', '', custom.get(number,'')).lower()
                    if number in (14,15,16,17,22) or 'y' in code or 'd' in code:date_styles.add(index)
            if 'xl/sharedStrings.xml' in archive.namelist():
                shared = [''.join(si.itertext()) for si in xml(archive.read('xl/sharedStrings.xml')).findall(f'{{{NS}}}si')]
            links = {e.attrib['Id']: e.attrib['Target'] for e in xml(archive.read('xl/_rels/workbook.xml.rels')) if e.attrib.get('TargetMode') != 'External'}
            sheets = {}
            count = 0
            cell_count = 0
            text_size = 0
            for sheet in workbook_sheets:
                if sheet_states is not None:
                    sheet_states[sheet.attrib["name"]] = sheet.attrib.get("state", "visible") != "visible"
                target = links[sheet.attrib[f'{{{REL}}}id']]
                target = target.lstrip('/') if target.startswith('/') else 'xl/' + target
                if '..' in PurePosixPath(target).parts: raise ValueError('Недопустимая ссылка на лист')
                rows = []
                seen_rows = set()
                for row in xml(archive.read(target)).findall(f'{{{NS}}}sheetData/{{{NS}}}row'):
                    if monotonic() >= deadline:
                        raise ValueError("Книга Excel обрабатывается слишком долго. Разделите её на несколько файлов.")
                    row_number = int(row.attrib['r'])
                    if row_number in seen_rows or not 1 <= row_number <= 1048576:
                        raise ValueError('Неоднозначный номер строки Excel')
                    seen_rows.add(row_number)
                    count += 1
                    if count > 5000: raise ValueError('В книге допускается не более 5000 строк')
                    cells = {}
                    for cell in row.findall(f'{{{NS}}}c'):
                        cell_count += 1
                        if cell_count % 1024 == 0 and monotonic() >= deadline:
                            raise ValueError("Книга Excel обрабатывается слишком долго. Разделите её на несколько файлов.")
                        if cell_count > 200000: raise ValueError('Слишком много ячеек в Excel')
                        address = cell.attrib['r']
                        match = re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]{0,6})', address)
                        if match is None or int(match[2]) != row_number:
                            raise ValueError('Некорректный адрес ячейки Excel')
                        key = match[1]
                        if key in cells: raise ValueError('Повтор адреса ячейки Excel')
                        value = cell.findtext(f'{{{NS}}}v', '')
                        raw_value = value
                        if cell.attrib.get('t') == 's':
                            index = int(value)
                            if not 0 <= index < len(shared):
                                raise ValueError("Некорректная ссылка на строку Excel")
                            value = shared[index]
                        elif cell.attrib.get('t') == 'inlineStr': value = ''.join(cell.find(f'{{{NS}}}is').itertext())
                        elif value and cell.attrib.get('t','n')=='n' and int(cell.attrib.get('s','0')) in date_styles:
                            serial=Decimal(value)
                            if not serial.is_finite() or serial<0:raise ValueError('Некорректная дата Excel')
                            if not calendar1904 and int(serial)==60:raise ValueError('Excel содержит несуществующую дату 1900-02-29')
                            base=datetime(1904,1,1) if calendar1904 else datetime(1899,12,31) if serial<60 else datetime(1899,12,30)
                            value=((base+timedelta(seconds=round(serial*86400))).isoformat() if datetime_cells
                                   else (base+timedelta(days=float(serial))).date().isoformat())
                        if len(value) > 32767: raise ValueError('Слишком длинное значение в Excel')
                        text_size += len(value)
                        if text_size > max_unpacked:
                            raise ValueError("Слишком большой объём текста в книге Excel")
                        formula=cell.find(f'{{{NS}}}f')
                        cells[key] = dict(value=value.strip(), formula=formula is not None)
                        if include_formula_text or provenance:
                            cells[key]["formula_text"] = (formula.text or "") if formula is not None else None
                        if provenance:
                            cell_type=cell.attrib.get('t','n')
                            cells[key].update(address=address, text=value if cell_type in ('s','inlineStr') else raw_value,
                                raw_value=raw_value, cell_type=cell_type, style=cell.attrib.get('s'))
                            if row.get("hidden") in ("1", "true"):
                                cells[key]["row_hidden"] = True
                    rows.append((row_number, cells))
                sheets[sheet.attrib['name']] = rows
            return sheets
    except (BadZipFile, KeyError, IndexError, AttributeError, InvalidOperation, ET.ParseError, TypeError, OSError,
            RuntimeError, OverflowError, ValueError) as error:
        if isinstance(error, ValueError): raise
        raise ValueError('Не удалось прочитать XLSX. Используйте шаблон реестра без пароля и макросов.') from None


def table(rows):
    if not rows: return []
    headers = {key: cell['value'] for key, cell in rows[0][1].items() if cell['value']}
    if len(set(headers.values())) != len(headers): raise ValueError('Повторяющиеся заголовки колонок')
    result = []
    for number, cells in rows[1:]:
        if any(cell['formula'] for cell in cells.values()): raise ValueError(f'Строка {number}: замените формулы подтверждёнными значениями')
        values = {header: cells.get(key, {}).get('value', '') for key, header in headers.items()}
        if any(values.values()): result.append((number, values))
    return result


def write_workbook(sheets):
    buffer = BytesIO()
    with ZipFile(buffer, 'w', ZIP_DEFLATED) as archive:
        types = ET.Element('Types', xmlns='http://schemas.openxmlformats.org/package/2006/content-types')
        ET.SubElement(types, 'Default', Extension='rels', ContentType='application/vnd.openxmlformats-package.relationships+xml')
        ET.SubElement(types, 'Default', Extension='xml', ContentType='application/xml')
        ET.SubElement(types, 'Override', PartName='/xl/workbook.xml', ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml')
        workbook = ET.Element(f'{{{NS}}}workbook'); sheet_nodes = ET.SubElement(workbook, f'{{{NS}}}sheets')
        links = ET.Element('Relationships', xmlns='http://schemas.openxmlformats.org/package/2006/relationships')
        for index, (name, rows) in enumerate(sheets.items(), 1):
            ET.SubElement(types, 'Override', PartName=f'/xl/worksheets/sheet{index}.xml', ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml')
            ET.SubElement(sheet_nodes, f'{{{NS}}}sheet', name=name, sheetId=str(index), attrib={f'{{{REL}}}id': f'rId{index}'})
            ET.SubElement(links, 'Relationship', Id=f'rId{index}', Type=REL+'/worksheet', Target=f'worksheets/sheet{index}.xml')
            sheet = ET.Element(f'{{{NS}}}worksheet'); content = ET.SubElement(sheet, f'{{{NS}}}sheetData')
            for number, values in enumerate(rows, 1):
                row = ET.SubElement(content, f'{{{NS}}}row', r=str(number))
                for col, value in enumerate(values, 1):
                    cell = ET.SubElement(row, f'{{{NS}}}c', r=f'{column(col)}{number}', t='inlineStr')
                    text = ET.SubElement(ET.SubElement(cell, f'{{{NS}}}is'), f'{{{NS}}}t')
                    text.text = '' if value is None else str(value)
            archive.writestr(f'xl/worksheets/sheet{index}.xml', ET.tostring(sheet, encoding='utf-8', xml_declaration=True))
        archive.writestr('xl/workbook.xml', ET.tostring(workbook, encoding='utf-8', xml_declaration=True))
        archive.writestr('xl/_rels/workbook.xml.rels', ET.tostring(links, encoding='utf-8', xml_declaration=True))
        archive.writestr('[Content_Types].xml', ET.tostring(types, encoding='utf-8', xml_declaration=True))
        archive.writestr('_rels/.rels', f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
    return buffer.getvalue()
