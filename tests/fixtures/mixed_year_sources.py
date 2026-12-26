"""Final anonymous XLSX bytes are generated before any version is uploaded."""
from datetime import date
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED,ZipFile

from app.catalog_excel import NS,REL,read_workbook,write_workbook
from tests.fixtures.catalog_source import catalog_book


def _column_number(label):
    value=0
    for letter in label:
        value=value*26+ord(letter)-ord("A")+1
    return value


def monthly_source(year,month):
    title=f"Месяц {month:02}"
    observed=[date(year,month,9),date(year,month,11)] if month==1 else [date(year,month,10)]
    sheets={}
    if month==1:
        # This source fixture has only inline strings. Reconstruction is test
        # setup, not a lossless conversion of a previously uploaded workbook.
        for name,entries in read_workbook(catalog_book(217),provenance=True).items():
            rows=[]
            for number,cells in entries:
                while len(rows)<number:
                    rows.append([])
                row=[None]*max((_column_number(key) for key in cells),default=0)
                for key,cell in cells.items():
                    row[_column_number(key)-1]=cell["text"]
                rows[number-1]=row
            sheets[name]=rows
    sheets[title]=[
        ["Код","Операция","Вид ТО","Периодичность","Норма",title],
        [None,None,None,None,None,*[day.isoformat() for day in observed],*([date(year,month,11).isoformat()] if month!=1 else [])],
        ["NORM","TEST ONLY daily maintenance","ТО2","2/сутки",None,*[" ТО2 " for _ in observed]],
    ]
    sheets["Контроль"]=[["FORMULA"],[],[None,None,"TEST ONLY merged label"]]
    original=write_workbook(sheets)
    control=f"xl/worksheets/sheet{len(sheets)}.xml"
    styles=f'''<styleSheet xmlns="{NS}"><fonts count="2"><font/><font><b/></font></fonts>
        <fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>
        <borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
        <cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs></styleSheet>'''
    output=BytesIO()
    with ZipFile(BytesIO(original)) as source,ZipFile(output,"w",ZIP_DEFLATED) as target:
        for entry in source.infolist():
            content=source.read(entry)
            if entry.filename==control:
                sheet=ET.fromstring(content)
                cell=sheet.find(f".//{{{NS}}}c")
                cell.clear();cell.attrib.update(r="A1",s="1")
                ET.SubElement(cell,f"{{{NS}}}f").text="1+1"
                ET.SubElement(cell,f"{{{NS}}}v").text="2"
                ET.SubElement(ET.SubElement(sheet,f"{{{NS}}}mergeCells",count="1"),f"{{{NS}}}mergeCell",ref="C3:D3")
                content=ET.tostring(sheet,encoding="utf-8",xml_declaration=True)
            elif entry.filename=="[Content_Types].xml":
                content=content.replace(b"</Types>",b'<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>')
            elif entry.filename=="xl/_rels/workbook.xml.rels":
                content=content.replace(b"</Relationships>",f'<Relationship Id="rIdStyles" Type="{REL}/styles" Target="styles.xml"/></Relationships>'.encode())
            target.writestr(entry,content)
        target.writestr("xl/styles.xml",styles)
    return output.getvalue(),title,observed
