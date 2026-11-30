"""Local RAG/XLSX benchmark; never connects to a DB or an AI provider."""
from __future__ import annotations

import argparse
from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
from statistics import median, quantiles
import sys
from time import perf_counter, process_time
import tracemalloc

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

from app.catalog_excel import read_workbook, write_workbook
from ml_service.app.rag import RAGService

QUERIES = (
    ("Какое рабочее давление должно быть на манометре в ИТП?", "doc-reg-itp-01"),
    ("Норма по давлению на вводе отопления?", "doc-reg-itp-01"),
    ("Сколько бар показывает исправный манометр?", "doc-reg-itp-01"),
    ("Как правильно чистить сетчатый фильтр ФСФ?", "doc-tk-filter-04"),
    ("Порядок разборки и промывки грязевика отопления", "doc-tk-filter-04"),
    ("Когда нужно снимать крышку фильтра для очистки?", "doc-tk-filter-04"),
)


def measure(operation, iterations):
    operation()
    wall, cpu = [], []
    for _ in range(iterations):
        start, start_cpu = perf_counter(), process_time()
        operation()
        wall.append((perf_counter() - start) * 1000)
        cpu.append((process_time() - start_cpu) * 1000)
    tracemalloc.start()
    try:
        operation()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    return {
        "p50_ms": round(median(wall), 3),
        "p95_ms": round(quantiles(wall, n=20, method="inclusive")[18], 3),
        "cpu_mean_ms": round(sum(cpu) / len(cpu), 3),
        "peak_python_alloc_bytes": peak,
    }


def read_openpyxl(data, *, read_only=False, data_only=False):
    from openpyxl import load_workbook

    workbook = load_workbook(BytesIO(data), read_only=read_only, data_only=data_only, keep_links=False)
    try:
        return {sheet.title: list(sheet.values) for sheet in workbook.worksheets}
    finally:
        workbook.close()


def write_openpyxl(sheets):
    from openpyxl import Workbook

    workbook = Workbook(write_only=True)
    for name, rows in sheets.items():
        sheet = workbook.create_sheet(name)
        for row in rows:
            sheet.append(row)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def read_calamine(data):
    from python_calamine import CalamineWorkbook

    workbook = CalamineWorkbook.from_filelike(BytesIO(data))
    return {name: workbook.get_sheet_by_name(name).to_python(skip_empty_area=False) for name in workbook.sheet_names}


def write_xlsxwriter(sheets):
    from xlsxwriter import Workbook

    buffer = BytesIO()
    with Workbook(buffer, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}) as workbook:
        for name, rows in sheets.items():
            sheet = workbook.add_worksheet(name)
            for i, row in enumerate(rows):
                sheet.write_row(i, 0, row)
    return buffer.getvalue()


def fidelity():
    from openpyxl import load_workbook
    from xlsxwriter import Workbook

    buffer = BytesIO()
    with Workbook(buffer, {"in_memory": True}) as workbook:
        sheet = workbook.add_worksheet("ТО")
        sheet.merge_range("A1:B1", "Работы", workbook.add_format({"bold": True}))
        sheet.write_datetime("A2", datetime(2026, 12, 1, 8, 30), workbook.add_format({"num_format": "yyyy-mm-dd hh:mm"}))
        sheet.write_number("B2", 2.75)
        sheet.write_formula("C2", "=B2+1", None, 99)
        sheet.data_validation("B2", {"validate": "decimal", "criteria": "between", "minimum": 0, "maximum": 5})
        sheet.set_row(2, None, None, {"hidden": True})
        sheet.write("A3", "Примечание")
        hidden = workbook.add_worksheet("Архив")
        hidden.hide()
        hidden.write("A1", "История")
    data = buffer.getvalue()
    native = dict(read_workbook(data, provenance=True, datetime_cells=True)["ТО"])[2]
    values = read_calamine(data)["ТО"][1]
    book = load_workbook(BytesIO(data), keep_links=False)
    roundtrip = BytesIO()
    book.save(roundtrip)
    output = load_workbook(roundtrip, keep_links=False)
    sheet = output["ТО"]
    return {
        "native_date": native["A"]["value"],
        "native_number": native["B"]["value"],
        "native_formula": native["C"]["formula_text"],
        "native_cached_value": native["C"]["value"],
        "calamine_date": values[0].isoformat(),
        "calamine_number": values[1],
        "calamine_formula_value": values[2],
        "openpyxl_input_cached_value": read_openpyxl(data, data_only=True)["ТО"][1][2],
        "openpyxl_roundtrip_cached_value": read_openpyxl(roundtrip.getvalue(), data_only=True)["ТО"][1][2],
        "openpyxl_roundtrip_formula": sheet["C2"].value,
        "openpyxl_roundtrip_bold": sheet["A1"].font.bold,
        "openpyxl_roundtrip_merged": str(sheet.merged_cells),
        "openpyxl_roundtrip_sheet_hidden": output["Архив"].sheet_state == "hidden",
        "openpyxl_roundtrip_row_hidden": sheet.row_dimensions[3].hidden,
        "openpyxl_roundtrip_validation": str(sheet.data_validations.dataValidation[0].sqref),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidates", action="store_true", help="Requires openpyxl, python-calamine and XlsxWriter in a separate environment")
    parser.add_argument("--iterations", type=int, default=30)
    args = parser.parse_args()
    if not 2 <= args.iterations <= 200:
        parser.error("--iterations must be between 2 and 200")

    index = RAGService.create_with_frozen_corpus()

    def queries():
        return [index.query(text, site_id="site-itp-severnaya-01", user_role="executor") for text, _ in QUERIES]

    results = queries()
    rag = {
        "documents": len(index.index.documents),
        "chunks": len(index.index.chunks),
        "queries": len(QUERIES),
        "hit_at": {k: sum(any(c.document_id == expected for c in result.citations[:k])
                         for (_, expected), result in zip(QUERIES, results)) for k in (1, 5)},
        "index": measure(RAGService.create_with_frozen_corpus, args.iterations),
        "six_queries": measure(queries, args.iterations),
    }
    readers = {"native": read_workbook}
    writers = {"native": write_workbook}
    if args.candidates:
        readers.update(openpyxl=read_openpyxl, openpyxl_stream=lambda data: read_openpyxl(data, read_only=True), calamine=read_calamine)
        writers.update(openpyxl=write_openpyxl, xlsxwriter=write_xlsxwriter)

    sheets = {"ТО": [["ID", "Примечание"]] + [[str(n), "Осмотр корпуса"] for n in range(4900)]}
    books = {
        "customer": (ROOT / "data/customer/techical_service_schedule.xlsx").read_bytes(),
        "synthetic": write_workbook(sheets),
    }
    print(json.dumps({
        "iterations": args.iterations,
        "rag": rag,
        "xlsx_read": {
            name: {"bytes": len(data), **{reader: measure(lambda: load(data), args.iterations) for reader, load in readers.items()}}
            for name, data in books.items()
        },
        "xlsx_write": {
            name: {"bytes": len(write(sheets)), **measure(lambda: write(sheets), args.iterations)}
            for name, write in writers.items()
        },
        "fidelity": fidelity() if args.candidates else None,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
