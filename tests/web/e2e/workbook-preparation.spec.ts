import { execFileSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { basename, delimiter, join, resolve } from 'node:path';
import { expect, test, type Browser, type Locator, type Page } from '@playwright/test';
import { newWorkbookInspectionSite } from './workbook-inspection-site';

const api = '/api/v1/maintenance';
const asset = 'DEMO-ALG03';
const sourceSheet = 'Лист1';
const selectedTitle = 'Проверка учебного узла';
const pendingTitle = 'Сверка вспомогательного журнала';
const operation = asset;
const role = 'chief_engineer';
const timezone = 'Asia/Yekaterinburg';
const workbookFixture = String.raw`
from base64 import b64encode
from calendar import monthrange
from sys import argv
from app.catalog_excel import write_workbook
from app.integration.schedule_sources import MONTHS

year, month, day, night = map(int, argv[1:5])
days = monthrange(year, month)[1]

def marked_row(code, name, marks):
    return [code, name, 'ТО2', '1/мес', '1', '', ''] + [marks.get(i, '') for i in range(1, days + 1)]

rows = [
    [argv[5]],
    ['№', 'Наименование операции', 'Вид ТО', 'Периодичность', 'Время на опер. ч', 'Деталь',
     'Наработка часов', MONTHS[month - 1].capitalize()],
    ['', '', '', '', '', '', ''] + [str(i) for i in range(1, days + 1)],
    ['1', 'Электроснабжение'],
    marked_row('1.1', 'Проверка учебного узла', {day: 'День', night: 'Ночь'}),
    marked_row('1.2', 'Сверка вспомогательного журнала', {day: 'ТО2'}),
]
print(b64encode(write_workbook({'Лист1': rows})).decode())
`;

const unrecognizedWorkbook = String.raw`
from base64 import b64encode
from app.catalog_excel import write_workbook

print(b64encode(write_workbook({"План инженера": [
  ["Идентификатор", "Что должно произойти", "6", "20"],
  ["A-01", "Контроль пустого объекта", "ТО2", "День"],
]})).decode())
`;

const emptySiteCheck = String.raw`
import json, os, sys
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

site, asset = sys.argv[1:]
url = make_url(os.environ['FIXRATE_CUSTOMER_XLSX_TEST_DB'])
assert url.host == '127.0.0.1' and url.database == 'fixrate_test_browser'
with create_engine(url).connect() as conn:
    equipment = conn.execute(text("""
        SELECT e.asset_code,e.location,e.properties->>'data_origin',s.code
        FROM equipment e JOIN engineering_systems s USING(site_id,system_id)
        WHERE e.site_id=:site ORDER BY e.asset_code
    """), {'site':site}).all()
    related = conn.scalar(text("SELECT count(*) FROM equipment WHERE asset_code=:asset AND site_id<>:site"),
                          {'site':site,'asset':asset})
    orders = conn.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"), {'site':site})
    assert related == orders == 0
    print(json.dumps([tuple(row) for row in equipment], ensure_ascii=False))
`;

const databaseCheck = String.raw`
from datetime import time
import json, os, sys
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

book, digest, day, night = sys.argv[1:]
url = make_url(os.environ['FIXRATE_CUSTOMER_XLSX_TEST_DB'])
assert url.host == '127.0.0.1' and url.database == 'fixrate_test_browser'
engine = create_engine(url)
with engine.connect() as conn:
    original = conn.scalar(text("SELECT sha256 FROM source_workbook_versions WHERE book_id=:book AND version=1"), {'book':book})
    assert original == digest
    applied = conn.scalar(text("SELECT schedule_applied_version FROM source_workbooks WHERE book_id=:book"), {'book':book})
    assert applied == 1
    found = conn.execute(text("""
        SELECT r.row_key, r.work_order_id, e.planned_date, e.regulatory_deadline_on,
               o.planned_start_at AT TIME ZONE 'Asia/Yekaterinburg',
               o.operation_snapshot->'workbook_schedule'->>'sheet'
        FROM source_workbook_schedule_rows r
        JOIN work_orders o USING(site_id,work_order_id)
        JOIN schedule_entries e USING(site_id,schedule_entry_id)
        WHERE r.book_id=:book ORDER BY e.planned_date
    """), {'book':book}).all()
    got = [(str(row[2]), str(row[3]), row[4].time(), row[5]) for row in found]
    assert got == [(day, day, time(10, 15), 'Лист1'), (night, night, time(21, 15), 'Лист1')], got
    assert len({row[0] for row in found}) == len({row[1] for row in found}) == 2
    print(json.dumps([{'row_key':row[0], 'task':str(row[1]), 'date':str(row[2])} for row in found]))
engine.dispose()
`;

const inspectOriginal = String.raw`
import json, sys
from openpyxl import load_workbook

original = load_workbook(sys.argv[1])
sheet = original["Лист1"]
assert sheet["H2"].value.strip().lower() == "январь"
assert str(sheet["A10"].value) == "2.1"
assert sheet["C10"].value.strip() == "ТО2"
marks = [cell for cell in sheet[10][7:38] if cell.value not in ("", None)]
assert [cell.column_letter for cell in marks] == list("HIJKLMNOPQ")
assert all(cell.value.strip() == "ТО2" for cell in marks)
days = [int(sheet.cell(3, cell.column).value) for cell in marks]
assert days == list(range(1, 11))
operations = [row for row in range(5, sheet.max_row + 1)
              if str(sheet.cell(row, 3).value or '').strip().casefold().startswith('то')]
mark_count = sum(cell.value not in ("", None) for row in operations for cell in sheet[row][7:38])
assert len(operations) == 20 and mark_count == 248
if len(sys.argv) > 2:
    edited = load_workbook(sys.argv[2])
    assert original.sheetnames == edited.sheetnames
    for left, right in zip(original, edited):
        assert {str(r) for r in left.merged_cells.ranges} == {str(r) for r in right.merged_cells.ranges}
        for row in left.iter_rows():
            for cell in row:
                candidate = right[cell.coordinate]
                value = sys.argv[3] if left.title == "Лист1" and cell.coordinate == "B10" else cell.value
                assert candidate.value == value, (left.title, cell.coordinate)
                assert candidate.style_id == cell.style_id, (left.title, cell.coordinate)
print(json.dumps({"title":sheet["B10"].value.strip(), "group":sheet["B9"].value.strip(),
                  "days":days, "columns":[cell.column_letter for cell in marks],
                  "operations":len(operations), "marks":mark_count}, ensure_ascii=False))
`;

const checkRealPublication = String.raw`
from hashlib import sha256
import json, os, sys
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

book, original_sha, applied_version, dates, times, sheet = sys.argv[1:]
url = make_url(os.environ['FIXRATE_CUSTOMER_XLSX_TEST_DB'])
assert url.host == '127.0.0.1' and url.database == 'fixrate_test_browser'
engine = create_engine(url)
with engine.connect() as conn:
    state = conn.execute(text("""
        SELECT b.schedule_applied_version, v.content FROM source_workbooks b
        JOIN source_workbook_versions v USING(site_id,book_id)
        WHERE b.book_id=:book AND v.version=1
    """), {'book':book}).one()
    assert state[0] == int(applied_version) and sha256(state[1]).hexdigest() == original_sha
    rows = conn.execute(text("""
        SELECT r.row_key, r.work_order_id, e.planned_date, e.regulatory_deadline_on,
               to_char(o.planned_start_at AT TIME ZONE 'Asia/Yekaterinburg','HH24:MI'),
               o.operation_snapshot->'workbook_schedule'->>'sheet'
        FROM source_workbook_schedule_rows r
        JOIN work_orders o USING(site_id,work_order_id)
        JOIN schedule_entries e USING(site_id,schedule_entry_id)
        WHERE r.book_id=:book ORDER BY e.planned_date
    """), {'book':book}).all()
    assert [str(row[2]) for row in rows] == json.loads(dates)
    assert [str(row[3]) for row in rows] == json.loads(dates)
    assert [row[4] for row in rows] == json.loads(times)
    assert all(row[5] == sheet for row in rows)
    assert len({row[0] for row in rows}) == len({row[1] for row in rows}) == len(rows)
    print(json.dumps([{'key':row[0], 'task':str(row[1]), 'date':str(row[2])} for row in rows]))
engine.dispose()
`;

const inspectSample = String.raw`
import json, sys
from openpyxl import load_workbook

path, sheet, row, period_row, columns = sys.argv[1:]
grid = load_workbook(path, data_only=False)[sheet]
row = int(row)
columns = json.loads(columns)
print(json.dumps({
    'title':grid[f'B{row}'].value.strip(),
    'periods':[int(grid[f'{col}{period_row}'].value) for col in columns],
    'raw':[grid[f'{col}{row}'].value for col in columns],
}, ensure_ascii=False))
`;

function runPython(program: string, ...args: string[]) {
  return execFileSync(process.env.FIXRATE_XLSX_PYTHON!, ['-c', program, ...args], {
    encoding: 'utf8',
    env: { ...process.env, PYTHONUTF8: '1', PYTHONPATH: [resolve('../backend'), resolve('..')].join(delimiter) },
  }).trim();
}

function datesFor(width: number) {
  const now = new Intl.DateTimeFormat('sv-SE', { timeZone: timezone }).format(new Date());
  const [year, month] = now.slice(0, 7).split('-').map(Number);
  const monthStart = new Date(Date.UTC(year, month, 1)).toISOString().slice(0, 7);
  const day = width === 1440 ? 6 : 20;
  const night = day + 1;
  const format = (value: number) => `${monthStart}-${String(value).padStart(2, '0')}`;
  return { monthStart, year: monthStart.slice(0, 4), month: monthStart.slice(5), day, night,
    dayDate: format(day), nightDate: format(night) };
}

async function signIn(page: Page, password: string, email = `fixrate-demo-${role}@example.test`) {
  const result = await page.request.post('/api/v1/auth/login', {
    data: { email, password },
  });
  expect(result.status()).toBe(200);
  const { csrfToken } = await result.json() as { csrfToken: string };
  return { 'X-CSRF-Token': csrfToken };
}

async function upload(page: Page, file: Buffer, marker: string) {
  await page.goto('/planning/upload');
  const form = page.getByRole('form', { name: 'Загрузить график' });
  await form.getByLabel('Исходный XLSX').setInputFiles({
    name: `${marker}.xlsx`,
    mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    buffer: file,
  });
  await form.getByLabel('Использовать документ как').selectOption('maintenance_schedule');
  await form.getByRole('button', { name: 'Перейти к проверке', exact: true }).click();
  await expect(page).toHaveURL(/version=1/);
  const id = new URL(page.url()).searchParams.get('book');
  expect(id).toMatch(/^[\da-f-]{36}$/);
  return id!;
}

async function listTasks(page: Page, year: string, month: string, days: string[], code = operation) {
  const response = await page.request.get(`${api}/ui/calendar?year=${year}&month=${Number(month)}`);
  expect(response.status()).toBe(200);
  const rows: { id: string; occurrenceDate: string; operationCode: string; taskId: string }[] = await response.json();
  return rows.filter(row => row.operationCode === code && days.includes(row.occurrenceDate))
    .map(({ id, occurrenceDate, operationCode, taskId }) => ({ id, occurrenceDate, operationCode, taskId }))
    .sort((left, right) => left.occurrenceDate.localeCompare(right.occurrenceDate));
}

async function openPreparation(page: Page): Promise<Locator> {
  await page.locator('.workbook-editor__actions').getByRole('button', { name: 'Подготовить ППР', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Подготовить ППР', exact: true });
  await expect(dialog).toBeVisible();
  return dialog;
}

async function pickTime(page: Page, dialog: Locator, label: string, value: string, editor?: Locator) {
  const trigger = dialog.getByRole('button', { name: label, exact: true });
  await trigger.click();
  const picker = (editor ?? page).getByRole('dialog', { name: label, exact: true });
  const [hour, minute] = value.split(':');
  await picker.getByLabel('Часы', { exact: true }).fill(hour);
  await picker.getByLabel('Минуты', { exact: true }).fill(minute);
  await picker.getByRole('button', { name: 'Применить', exact: true }).click();
  await expect(trigger).toHaveAttribute('data-value', value);
  if (editor) await expect(trigger).toBeFocused();
}

async function pickDay(page: Page, scope: Locator, label: string, date: string) {
  const trigger = scope.getByRole('button', { name: label, exact: true });
  await trigger.click();
  const picker = page.getByRole('dialog', { name: label, exact: true });
  await picker.getByLabel('Дата', { exact: true }).fill(date.slice(8) + date.slice(5, 7) + date.slice(0, 4));
  await picker.getByRole('button', { name: 'Применить', exact: true }).click();
  await expect(trigger).toHaveAttribute('data-value', date);
}

async function requestPreview(page: Page, dialog: Locator, endpoint: string) {
  const [response] = await Promise.all([
    page.waitForResponse(reply => reply.request().method() === 'POST' && reply.url().endsWith(`${endpoint}/preview`)),
    dialog.getByRole('button', { name: 'Предпросмотр', exact: true }).click(),
  ]);
  expect(response.status()).toBe(200);
  return response.json();
}

async function confirmPreparation(page: Page, dialog: Locator, endpoint: string) {
  await dialog.getByRole('button', { name: 'Применить к ППР', exact: true }).click();
  const [response] = await Promise.all([
    page.waitForResponse(reply => reply.request().method() === 'POST' && reply.url().endsWith(endpoint)),
    dialog.getByRole('button', { name: 'Подтвердить публикацию', exact: true }).click(),
  ]);
  expect(response.status()).toBe(200);
  await expect(dialog.getByRole('heading', { name: 'Календарь ППР обновлён', exact: true })).toBeVisible();
  return response;
}

async function expectCannotPublish(browser: Browser, origin: string, password: string, bookUrl: string, commandUrl: string, body: unknown) {
  const context = await browser.newContext();
  try {
    const request = await context.request.post(new URL('/api/v1/auth/login', origin).href, {
      data: { email: 'fixrate-demo-engineer@example.test', password },
    });
    expect(request.status()).toBe(200);
    const viewer = await context.newPage();
    await viewer.goto(bookUrl);
    const editor = viewer.getByRole('region', { name: 'Редактор Excel' });
    await expect(editor).toBeVisible();
    await expect(editor.getByRole('button', { name: 'Подготовить ППР', exact: true })).toHaveCount(0);
    const { csrfToken } = await request.json() as { csrfToken: string };
    const reply = await context.request.post(commandUrl, { data: body, headers: { 'X-CSRF-Token': csrfToken } });
    expect(reply.status()).toBe(403);
  } finally {
    await context.close();
  }
}

test('Подготовка ППР из оригинала №6 · публикация и повтор после правки исходной операции', async ({ page }, info) => {
  const password = process.env.FIXRATE_TEST_PASSWORD;
  const directory = process.env.FIXRATE_CUSTOMER_XLSX_DIR;
  test.skip(!directory || !password || !process.env.FIXRATE_XLSX_PYTHON || !process.env.FIXRATE_CUSTOMER_XLSX_TEST_DB
    || !process.env.FIXRATE_ORDER_TABLE_E2E, 'Нужны копия №6 и временная PostgreSQL verify_web.py --order-table');
  test.setTimeout(150_000);
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const headers = await signIn(page, password!);
  const names = readdirSync(directory!).filter(name => /гигачата\s+6\s+от\s+04\.12\.26.*\.xlsx$/iu.test(name));
  expect(names.length).toBeGreaterThan(0);
  const originalPath = join(directory!, names[0]);
  const original = readFileSync(originalPath);
  const hash = createHash('sha256').update(original).digest('hex');
  expect(hash).toBe('d199ce70722ee991814a014f9ee4c4ba37cfd4a3bc06e5f4cb313cc36147498c');
  const source = JSON.parse(runPython(inspectOriginal, originalPath)) as {
    title: string; group: string; days: number[]; columns: string[]; operations: number; marks: number;
  };
  // These are explicit test decisions. The source does not establish the real object's asset, year or start time.
  const year = String(Number(datesFor(1440).year) + 1);
  const chosenDays = source.days.map(day => `${year}-01-${String(day).padStart(2, '0')}`);
  const book = await upload(page, original, basename(originalPath, '.xlsx'));
  await page.goto(`/planning?mode=workbooks&book=${book}&version=1`);
  const bookApi = `${api}/workbooks/${book}`;
  const endpoint = (version: number) => `${bookApi}/versions/${version}/preparation`;
  const calendar = () => listTasks(page, year, '01', chosenDays);
  expect(await calendar()).toEqual([]);
  const editor = page.getByRole('region', { name: 'Редактор Excel' });
  const loaded = await page.request.get(endpoint(1));
  expect(loaded.ok()).toBe(true);
  const read = await loaded.json() as { sheets: { sections: { rows: { marks: unknown[] }[] }[] }[] };
  const operations = read.sheets.flatMap(sheet => sheet.sections).flatMap(section => section.rows);
  expect(operations).toHaveLength(source.operations);
  expect(operations.reduce((count, row) => count + row.marks.length, 0)).toBe(source.marks);

  async function prepare(title: string, start: string, columns?: string[]) {
    const dialog = await openPreparation(page);
    await dialog.getByLabel('Год графика', { exact: true }).fill(year);
    await pickTime(page, dialog, 'Начало обычной работы', start);
    const group = dialog.getByLabel('Группа работ', { exact: true });
    const groupLabel = await group.locator('option').filter({ hasText: source.group }).first().textContent();
    expect(groupLabel).toBeTruthy();
    await group.selectOption({ label: groupLabel! });
    await dialog.getByRole('button', { name: 'Выбрать группу', exact: true }).click();
    const row = dialog.getByRole('listitem').filter({
      has: page.getByRole('checkbox', { name: `Выбрать строку 10: ${title}`, exact: true }),
    }).first();
    await expect(row).toBeVisible();
    for (const checkbox of await dialog.getByRole('checkbox', { name: /^Выбрать строку/ }).all()) {
      if (!(await checkbox.getAttribute('aria-label'))?.startsWith('Выбрать строку 10:')) await checkbox.uncheck();
    }
    await dialog.getByLabel('Оборудование для выбранных строк группы', { exact: true }).selectOption(asset);
    await dialog.getByRole('button', { name: 'Назначить оборудование группе', exact: true }).click();
    await dialog.getByLabel('Операция · строка 10', { exact: true }).selectOption(operation);
    await dialog.getByLabel('Плановые чел.-ч · строка 10', { exact: true }).fill('2');
    await dialog.getByRole('checkbox', { name: 'Одна поддерживаемая отметка означает одно выполнение' }).check();
    await dialog.getByRole('checkbox', { name: 'Крайний срок совпадает с датой работы' }).check();
    if (columns) {
      await row.getByText(/^Отметки строки \(/).click();
      for (const column of source.columns) {
        const mark = row.getByRole('checkbox', { name: new RegExp(`^${column}10 ·`) });
        if (columns.includes(column)) await expect(mark).toBeChecked();
        else await mark.uncheck();
      }
    }
    return dialog;
  }

  const first = await prepare(source.title, '10:15');
  const preview = await requestPreview(page, first, endpoint(1));
  expect(preview).toMatchObject({ total: 10, pending: 10, added: 10, changed: 0, unselected: 19, issue_count: 0 });
  expect(preview.rows.map((row: { column: string; start: string }) => [row.column, row.start])).toEqual(
    source.columns.map((column, index) => [column, `${chosenDays[index]}T10:15:00`]),
  );
  expect(await calendar()).toEqual([]);
  await page.screenshot({ path: info.outputPath('source-6-preview.png'), animations: 'disabled' });
  await confirmPreparation(page, first, endpoint(1));
  const published = await calendar();
  expect(published.map(row => row.occurrenceDate)).toEqual(chosenDays);
  const datePayload = JSON.stringify(chosenDays);
  const startTimes = chosenDays.map(() => '10:15');
  const initial = JSON.parse(runPython(checkRealPublication, book, hash, '1', datePayload, JSON.stringify(startTimes), sourceSheet));
  await first.getByRole('button', { name: 'К таблице', exact: true }).click();
  const grid = editor.getByRole('grid', { name: 'Строки Excel' });
  const originalRow = grid.getByRole('row').filter({
    has: page.getByRole('button', { name: 'Открыть строку 10', exact: true }),
  });
  await originalRow.getByRole('gridcell', { name: source.title, exact: true }).click();
  await expect(editor.getByLabel('Адрес ячейки')).toHaveText('B10');
  const edited = `${source.title} (изменение QA)`;
  const cell = editor.getByLabel('Содержимое ячейки');
  await cell.fill(edited);
  await cell.press('Enter');
  await editor.getByRole('button', { name: 'Сохранить график', exact: true }).click();
  await expect(page).toHaveURL(/version=2/);
  expect(await calendar()).toEqual(published);
  await expect(grid.getByRole('gridcell', { name: edited, exact: true })).toBeVisible();
  const download = await page.request.get(`${bookApi}/versions/2/xlsx`);
  expect(download.ok()).toBe(true);
  const editedPath = info.outputPath('source-6-edited-test-copy.xlsx');
  writeFileSync(editedPath, await download.body());
  runPython(inspectOriginal, originalPath, editedPath, edited);

  const second = await prepare(edited, '11:30', source.columns.slice(0, 2));
  const update = await requestPreview(page, second, endpoint(2));
  expect(update).toMatchObject({ total: 2, pending: 2, added: 0, changed: 2, issue_count: 0 });
  const reply = await confirmPreparation(page, second, endpoint(2));
  const applied = reply.request().postDataJSON();
  expect((await page.request.post(reply.url(), { headers, data: applied })).status()).toBe(200);
  expect(await calendar()).toEqual(published);
  const updatedTimes = ['11:30', '11:30', ...startTimes.slice(2)];
  const persisted = JSON.parse(runPython(checkRealPublication, book, hash, '2', datePayload, JSON.stringify(updatedTimes), sourceSheet));
  expect(persisted).toEqual(initial);
  const workload = await page.request.get(`${api}/planning/workload?year=${year}&month=1`);
  expect(workload.ok()).toBe(true);
  const workloadDays: { date: string; occurrences: { occurrence_id: string; person_hours: string }[] }[] =
    (await workload.json()).days;
  for (const row of published) {
    const counted = workloadDays.find(day => day.date === row.occurrenceDate)?.occurrences.filter(item => item.occurrence_id === row.id);
    expect(counted).toHaveLength(1);
    expect(Number(counted![0].person_hours)).toBe(2);
  }
  const originalDownload = await page.request.get(`${bookApi}/versions/1/xlsx`);
  expect(await originalDownload.body()).toEqual(original);
  await page.screenshot({ path: info.outputPath('source-6-reapplied.png'), animations: 'disabled' });
  await second.getByRole('link', { name: 'Открыть календарь ППР', exact: true }).click();
  await expect.poll(() => new URL(page.url()).searchParams.get('date')).toBe(chosenDays[0]);
  await expect(page.getByRole('heading', { name: 'Календарь ППР', exact: true })).toBeVisible();
  await expect(page.locator('.fr-calendar-counters')).toContainText(/10\s+работ/);
  await page.screenshot({ path: info.outputPath('source-6-calendar.png'), animations: 'disabled' });
  writeFileSync(info.outputPath('source-6-result.json'), JSON.stringify({
      source: basename(originalPath), sha256: hash, operations: source.operations,
      marks: source.marks, sourceRow: 10, columns: source.columns, preview: preview.total,
      created: published.length, changed: update.changed, draftRows: preview.unselected,
      calendar: persisted.length, originalPreserved: true, normAppliedAsTestData: true,
  }, null, 2));
  expect(errors).toEqual([]);
});

test('Подготовка ППР на пустом объекте · ручная разметка, оборудование и утверждённый регламент', async ({ page, browser }, info) => {
  const password = process.env.FIXRATE_TEST_PASSWORD;
  test.skip(!password || !process.env.FIXRATE_XLSX_PYTHON || !process.env.FIXRATE_CUSTOMER_XLSX_TEST_DB
    || !process.env.FIXRATE_ORDER_TABLE_E2E, 'Нужна временная PostgreSQL verify_web.py --order-table');
  test.setTimeout(160_000);
  page.setDefaultTimeout(12_000);
  await page.setViewportSize({ width: 1440, height: 960 });
  const email = newWorkbookInspectionSite();
  await signIn(page, password!, email);
  const session = await page.request.get('/api/v1/auth/session');
  expect(session.status()).toBe(200);
  const { profile } = await session.json() as { profile: { siteId: string } };
  const assetCode = `QA-ASSET-${randomUUID().slice(0, 8)}`;
  const operationCode = assetCode + '-TO';
  const operationName = 'Учебная проверка на пустом объекте';
  const dates = datesFor(1440);
  expect(JSON.parse(runPython(emptySiteCheck, profile.siteId, assetCode))).toEqual([]);
  const workbook = Buffer.from(runPython(unrecognizedWorkbook), 'base64');
  const book = await upload(page, workbook, 'QA ' + assetCode);
  await page.goto(`/planning?mode=workbooks&book=${book}&version=1`);
  const dialog = await openPreparation(page);
  await expect(dialog.getByText(/календарь автоматически не распознан|нет распознанных календарных отметок/i)).toBeVisible();
  await dialog.getByRole('button', { name: 'Сопоставить столбцы вручную', exact: true }).click();
  await dialog.getByLabel('Столбец с названием работы', { exact: true }).fill('B');
  await dialog.getByLabel('Первый столбец календаря', { exact: true }).fill('C');
  await dialog.getByLabel('Последний столбец календаря', { exact: true }).fill('D');
  await dialog.getByRole('button', { name: 'Проверить сопоставление', exact: true }).click();
  const sourceRow = dialog.getByRole('checkbox', { name: 'Выбрать строку 2: Контроль пустого объекта', exact: true });
  await expect(sourceRow).toBeVisible();
  await expect(sourceRow).not.toBeChecked();
  await expect(dialog.getByRole('button', { name: 'Предпросмотр', exact: true })).toBeDisabled();
  await dialog.getByRole('button', { name: 'Добавить оборудование', exact: true }).click();
  await dialog.getByLabel('Инвентарный номер', { exact: true }).fill(assetCode);
  const equipmentName = 'Учебная единица пустого объекта';
  await dialog.getByLabel('Название оборудования', { exact: true }).fill(equipmentName);
  await dialog.getByLabel('Помещение или место установки', { exact: true }).fill('Учебное помещение');
  const system = dialog.getByLabel('Инженерная система', { exact: true });
  const existing = system.locator('option').filter({ hasText: 'BROWSER-QA' }).first();
  await system.selectOption({ label: (await existing.textContent())! });
  await dialog.getByRole('checkbox', { name: 'Тестовое оборудование', exact: true }).check();
  const create = dialog.getByRole('button', { name: 'Добавить в реестр', exact: true });
  await expect(create).toBeDisabled();
  expect(JSON.parse(runPython(emptySiteCheck, profile.siteId, assetCode))).toEqual([]);
  await dialog.getByRole('checkbox', { name: 'Подтверждаю добавление оборудования в реестр текущего объекта', exact: true }).check();
  await create.click();
  await expect(dialog.getByText(`Оборудование «${equipmentName}» добавлено на текущий объект.`, { exact: true })).toBeVisible();
  expect(JSON.parse(runPython(emptySiteCheck, profile.siteId, assetCode))).toEqual([
    [assetCode, 'Учебное помещение', 'synthetic_demo', 'BROWSER-QA'],
  ]);
  await dialog.getByRole('button', { name: 'Настроить операцию ТО', exact: true }).click();
  const rule = dialog.getByRole('region', { name: 'Редактор обслуживания', exact: true });
  await rule.getByLabel('Код операции', { exact: true }).fill(operationCode);
  await rule.getByLabel('Название обслуживания', { exact: true }).fill(operationName);
  await rule.locator('summary').filter({ hasText: 'Трудоёмкость и состав' }).click();
  await rule.getByLabel('Исходная норма труда', { exact: true }).fill('1');
  await rule.getByLabel('Единица нормы', { exact: true }).selectOption('person_hour');
  await rule.getByLabel('Длительность работы, минут', { exact: true }).fill('60');
  await rule.getByLabel('Повторять по', { exact: true }).selectOption('dates');
  await rule.getByRole('combobox', { name: /^Выходные/ }).selectOption('none');
  await pickDay(page, rule, 'Даты обслуживания: новая дата', dates.dayDate);
  await rule.getByRole('button', { name: 'Добавить дату', exact: true }).first().click();
  await expect(rule.getByRole('button', { name: `Убрать ${dates.dayDate}`, exact: true })).toBeVisible();
  await rule.locator('summary').filter({ hasText: 'Методика и доказательства' }).click();
  await rule.getByLabel('Инструкция', { exact: true }).fill('Учебный сценарий. Проверить состояние и отметить результат.');
  await rule.getByLabel('Документ и раздел утверждённой методики', { exact: true }).fill('Учебная методика QA, раздел 1');
  await rule.getByRole('checkbox', { name: 'Утвердить и опубликовать (главный инженер)', exact: true }).check();
  await rule.getByRole('button', { name: 'Сохранить обслуживание', exact: true }).click();
  await expect(sourceRow).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Предпросмотр', exact: true })).toBeDisabled();
  await page.screenshot({ path: info.outputPath('mapped-source-and-created-regulation.png'), animations: 'disabled' });
  await dialog.getByLabel('Год графика', { exact: true }).fill(dates.year);
  await dialog.getByLabel('Месяц для дневных отметок', { exact: true }).selectOption(String(Number(dates.month)));
  await pickTime(page, dialog, 'Начало обычной работы', '10:15');
  await sourceRow.check();
  await dialog.getByLabel('Оборудование · строка 2', { exact: true }).selectOption(assetCode);
  await dialog.getByLabel('Операция · строка 2', { exact: true }).selectOption(operationCode);
  await dialog.getByRole('checkbox', { name: 'Одна поддерживаемая отметка означает одно выполнение' }).check();
  await dialog.getByRole('checkbox', { name: 'Крайний срок совпадает с датой работы' }).check();
  await dialog.getByText(/^Отметки строки \(/).click();
  await dialog.getByRole('checkbox', { name: /^D2 ·/ }).uncheck();
  const endpoint = `${api}/workbooks/${book}/versions/1/preparation`;
  const calendar = () => listTasks(page, dates.year, dates.month, [dates.dayDate], operationCode);
  const preview = await requestPreview(page, dialog, endpoint);
  expect(preview).toMatchObject({ pending: 1, added: 1, issue_count: 0,
    rows: [{ row: 2, column: 'C', start: `${dates.dayDate}T10:15:00` }] });
  expect(await calendar()).toEqual([]);
  await confirmPreparation(page, dialog, endpoint);
  const plans = await calendar();
  expect(plans).toHaveLength(1);
  const persisted = JSON.parse(runPython(checkRealPublication, book, createHash('sha256').update(workbook).digest('hex'),
    '1', JSON.stringify([dates.dayDate]), JSON.stringify(['10:15']), 'План инженера')) as { task: string }[];
  expect(persisted.map(item => item.task)).toEqual(plans.map(item => item.taskId));
  const original = await page.request.get(`${api}/workbooks/${book}/versions/1/xlsx`);
  expect(original.ok()).toBe(true);
  expect(await original.body()).toEqual(workbook);
  const otherContext = await browser.newContext();
  try {
    const origin = new URL(page.url()).origin;
    const otherLogin = await otherContext.request.post(`${origin}/api/v1/auth/login`, {
      data: { email: `fixrate-demo-${role}@example.test`, password },
    });
    expect(otherLogin.ok()).toBe(true);
    const otherPreparation = await otherContext.request.get(`${origin}${api}/workbooks/${book}/versions/1/preparation`);
    expect(otherPreparation.status()).toBe(404);
  } finally {
    await otherContext.close();
  }
  await dialog.getByRole('link', { name: 'Открыть календарь ППР', exact: true }).click();
  await expect(page.locator('.fr-calendar-counters')).toContainText(/1\s+работа/);
  await page.screenshot({ path: info.outputPath('empty-site-published-calendar.png'), animations: 'disabled' });
});

const customerSamples = [
  {
    name: '№4', file: /гигачата\s+4(?:\s*\(1\))?\.xlsx$/iu,
    hash: '728f990873b506ca75fb91cd51eebc8cbe6efb9b230bb333338cd9c56c969da0',
    sheet: 'Лист2', row: 6, periodRow: 4, columns: ['H', 'I'], raw: ['=G6*F6', 8],
    periods: [1, 2], dayOfMonth: 9, month: 1,
  },
  {
    name: '№5', file: /гигачата\s+5(?:\s*\(1\))?\.xlsx$/iu,
    hash: 'e4a943f77ff58b1066be2be365e1697d98bbb9323d3fa8df2296dafd20e9d543',
    sheet: 'Лист1', row: 8, periodRow: 3, columns: ['H', 'I'], raw: ['ТО2', 'ТО2'],
    periods: [1, 2], month: 1,
  },
  {
    name: 'v3', file: /график обслуживания.*v3\.xlsx$/iu,
    hash: 'b8c7e324ec5efe963d4c3635941f6ef8c203c9e9a44324210bba59a198ced4fc',
    sheet: 'Лист1', row: 5, periodRow: 3, columns: ['S'], raw: ['ТО2'], periods: [12], month: 1,
  },
  {
    name: '«График для ии»', file: /^график для ии(?:\s*\(1\))?\.xlsx$/iu,
    hash: '8608662fe5d66519e990f65d1377f3fad32c1e6d29d6524dc4aeed24cd079957',
    sheet: 'Лист1', row: 6, periodRow: 4, columns: ['G', 'H'], raw: ['ТО1', 'ТО1'], periods: [1, 2], month: 10,
  },
];

for (const [index, sample] of customerSamples.entries()) {
  test(`Подготовка ППР из оригинала ${sample.name} · выбранные исходные отметки`, async ({ page }, info) => {
    const password = process.env.FIXRATE_TEST_PASSWORD;
    const directory = process.env.FIXRATE_CUSTOMER_XLSX_DIR;
    test.skip(!directory || !password || !process.env.FIXRATE_XLSX_PYTHON || !process.env.FIXRATE_CUSTOMER_XLSX_TEST_DB
      || !process.env.FIXRATE_ORDER_TABLE_E2E, 'Нужна контрольная книга и временная PostgreSQL verify_web.py --order-table');
    test.setTimeout(100_000);
    page.setDefaultTimeout(12_000);
    await page.setViewportSize({ width: 1440, height: 900 });
    await signIn(page, password!);
    const filename = readdirSync(directory!).find(name => sample.file.test(name));
    expect(filename).toBeTruthy();
    const path = join(directory!, filename!);
    const bytes = readFileSync(path);
    const hash = createHash('sha256').update(bytes).digest('hex');
    expect(hash).toBe(sample.hash);
    const original = JSON.parse(runPython(inspectSample, path, sample.sheet, String(sample.row), String(sample.periodRow),
      JSON.stringify(sample.columns))) as { title: string; periods: number[]; raw: (string | number)[] };
    expect(original.periods).toEqual(sample.periods);
    expect(original.raw).toEqual(sample.raw);
    const year = String(Number(datesFor(1440).year) + 2 + index);
    const twoDigits = (n: number) => String(n).padStart(2, '0');
    const dates = sample.periods.map(period => sample.dayOfMonth
      ? `${year}-${twoDigits(period)}-${twoDigits(sample.dayOfMonth)}`
      : `${year}-${twoDigits(sample.month)}-${twoDigits(period)}`);
    const relevantMonths = [...new Set(dates.map(date => date.slice(5, 7)))];
    const calendar = async () => (await Promise.all(relevantMonths.map(month => listTasks(page, year, month, dates)))).flat();

    const book = await upload(page, bytes, basename(filename!, '.xlsx'));
    await page.goto(`/planning?mode=workbooks&book=${book}&version=1`);
    const endpoint = `${api}/workbooks/${book}/versions/1/preparation`;
    const dialog = await openPreparation(page);
    await dialog.getByLabel('Лист', { exact: true }).selectOption(sample.sheet);
    await dialog.getByLabel('Год графика', { exact: true }).fill(year);
    await pickTime(page, dialog, 'Начало обычной работы', '11:00');
    if (sample.dayOfMonth) await dialog.getByLabel('День месяца', { exact: true }).fill(String(sample.dayOfMonth));
    const selection = dialog.getByRole('checkbox', { name: `Выбрать строку ${sample.row}: ${original.title}`, exact: true });
    await selection.check();
    const row = dialog.getByRole('listitem').filter({
      has: page.getByRole('checkbox', { name: `Выбрать строку ${sample.row}: ${original.title}`, exact: true }),
    }).first();
    await dialog.getByLabel(`Оборудование · строка ${sample.row}`, { exact: true }).selectOption(asset);
    await dialog.getByLabel(`Операция · строка ${sample.row}`, { exact: true }).selectOption(operation);
    await dialog.getByRole('checkbox', { name: 'Одна поддерживаемая отметка означает одно выполнение' }).check();
    await dialog.getByRole('checkbox', { name: 'Крайний срок совпадает с датой работы' }).check();
    await row.getByText(/^Отметки строки \(/).click();
    for (const mark of await row.getByRole('checkbox', { name: /^[A-Z]+\d+ ·/ }).all()) {
      const address = (await mark.locator('..').textContent())?.split(' · ')[0].trim();
      if (!sample.columns.some(column => address === `${column}${sample.row}`)) await mark.uncheck();
    }
    if (sample.dayOfMonth) {
      const unresolved = await requestPreview(page, dialog, endpoint);
      expect(unresolved).toMatchObject({ pending: 0, confirmation_token: null, issue_count: 2 });
      expect(await calendar()).toEqual([]);
      await dialog.getByRole('button', { name: 'К настройкам', exact: true }).click();
      await row.getByText(/^Отметки строки \(/).click();
      for (const col of sample.columns) {
        await row.getByLabel(`Смысл отметки ${col}${sample.row}`, { exact: true }).selectOption('regular');
      }
    }
    const summary = await requestPreview(page, dialog, endpoint);
    expect(summary).toMatchObject({ total: dates.length, pending: dates.length, added: dates.length, issue_count: 0 });
    expect(summary.rows.map((item: { column: string; start: string }) => [item.column, item.start])).toEqual(
      sample.columns.map((column, i) => [column, `${dates[i]}T11:00:00`]),
    );
    expect(await calendar()).toEqual([]);
    await page.screenshot({ path: info.outputPath('confirmed-preview.png'), animations: 'disabled' });
    await confirmPreparation(page, dialog, endpoint);
    const actual = await calendar();
    expect(actual.map(item => item.occurrenceDate)).toEqual(dates);
    const persisted = JSON.parse(runPython(checkRealPublication, book, hash, '1', JSON.stringify(dates),
      JSON.stringify(dates.map(() => '11:00')), sample.sheet)) as { task: string }[];
    expect(persisted.map(item => item.task)).toEqual(actual.map(item => item.taskId));
    const originalDownload = await page.request.get(`${api}/workbooks/${book}/versions/1/xlsx`);
    expect(await originalDownload.body()).toEqual(bytes);
    writeFileSync(info.outputPath('results.json'), JSON.stringify({
      filename, sha256: hash, sourceSheet: sample.sheet, sourceRow: sample.row, sourceColumns: sample.columns,
      expectedDates: dates, published: persisted.length, leftInDraft: summary.unselected, originalPreserved: true,
    }, null, 2));
  });
}

for (const width of [1440, 390]) {
  test.describe(`Подготовка исходного графика ППР при ${width}px`, () => {
    test.use({ hasTouch: width === 390, isMobile: width === 390, viewport: { width, height: 900 } });

    test('сопоставить операцию, проверить смены и опубликовать выбранную часть', async ({ page, browser }, info) => {
      const password = process.env.FIXRATE_TEST_PASSWORD;
      test.skip(!password || !process.env.FIXRATE_XLSX_PYTHON || !process.env.FIXRATE_CUSTOMER_XLSX_TEST_DB
        || !process.env.FIXRATE_ORDER_TABLE_E2E, 'Нужна временная PostgreSQL и регламент verify_web.py --order-table');
      test.setTimeout(105_000);
      const errors: string[] = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.emulateMedia({ reducedMotion: 'reduce' });
      const headers = await signIn(page, password!);
      const dates = datesFor(width);
      const marker = `График проверки ${width} ${randomUUID().slice(0, 8)}`;
      const file = Buffer.from(runPython(workbookFixture, dates.year, dates.month, String(dates.day), String(dates.night), marker), 'base64');
      const sourceSha256 = createHash('sha256').update(file).digest('hex');
      const book = await upload(page, file, marker);
      const bookUrl = new URL(`/planning?mode=workbooks&book=${book}&version=1`, page.url()).href;
      await page.goto(bookUrl);
      const bookApi = `${api}/workbooks/${book}`;
      const preparationApi = `${bookApi}/versions/1/preparation`;
      const chosenDays = [dates.dayDate, dates.nightDate];
      expect(await listTasks(page, dates.year, dates.month, chosenDays)).toEqual([]);

      const editor = page.getByRole('region', { name: 'Редактор Excel' });
      if (width === 1440) {
        await editor.getByRole('button', { name: 'На весь экран', exact: true }).click();
        await expect(editor).toHaveAttribute('data-expanded', 'true');
        await expect.poll(() => editor.evaluate(element => document.fullscreenElement === element)).toBe(true);
      }
      const dialog = await openPreparation(page);
      await expect(dialog.getByLabel('Лист', { exact: true })).toHaveValue(sourceSheet);
      await dialog.getByLabel('Год графика', { exact: true }).fill(dates.year);
      await pickTime(page, dialog, 'Начало дневной смены', '10:15', width === 1440 ? editor : undefined);
      await pickTime(page, dialog, 'Начало ночной смены', '21:15');
      const group = dialog.getByLabel('Группа работ', { exact: true });
      if (width === 1440) {
        await group.click();
        const listbox = editor.getByRole('listbox');
        await expect(listbox).toBeVisible();
        await group.press('Escape');
        await expect(listbox).toHaveCount(0);
        await expect(group).toBeFocused();
      }
      await group.selectOption({ label: 'Электроснабжение · 2' });
      await dialog.getByRole('button', { name: 'Выбрать группу', exact: true }).click();
      const selected = dialog.getByRole('checkbox', { name: `Выбрать строку 5: ${selectedTitle}` });
      const pending = dialog.getByRole('checkbox', { name: `Выбрать строку 6: ${pendingTitle}` });
      await expect(selected).toBeChecked();
      await pending.uncheck();
      await dialog.getByLabel('Оборудование для выбранных строк группы', { exact: true }).selectOption(asset);
      await dialog.getByRole('button', { name: 'Назначить оборудование группе', exact: true }).click();
      await expect(dialog.getByLabel('Оборудование · строка 5', { exact: true })).toHaveValue(asset);
      const operationInput = dialog.getByLabel('Операция · строка 5', { exact: true });
      await operationInput.selectOption(operation);
      const preview = dialog.getByRole('button', { name: 'Предпросмотр', exact: true });
      const occurrencePolicy = dialog.getByRole('checkbox', { name: 'Одна поддерживаемая отметка означает одно выполнение' });
      const duePolicy = dialog.getByRole('checkbox', { name: 'Крайний срок совпадает с датой работы' });
      await occurrencePolicy.check();
      await duePolicy.check();
      await expect(preview).toBeEnabled();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      await page.screenshot({ path: info.outputPath(`settings-${width}.png`), animations: 'disabled' });

      if (width === 1440) {
        await dialog.getByRole('button', { name: 'Сохранить настройки', exact: true }).click();
        await expect(dialog.getByRole('status').getByText('Настройки сохранены.', { exact: true })).toBeVisible();
        expect(await listTasks(page, dates.year, dates.month, chosenDays)).toEqual([]);
        await page.reload();
        await openPreparation(page);
        await expect(dialog.getByLabel('Год графика', { exact: true })).toHaveValue(dates.year);
        await expect(dialog.getByRole('button', { name: 'Начало ночной смены', exact: true })).toHaveAttribute('data-value', '21:15');
        await expect(selected).toBeChecked();
        await expect(pending).not.toBeChecked();
        await expect(operationInput).toHaveValue(operation);
        await expect(occurrencePolicy).toBeChecked();
        await expect(duePolicy).toBeChecked();
      }

      const [previewResponse] = await Promise.all([
        page.waitForResponse(resp => resp.request().method() === 'POST' && resp.url().endsWith(`${preparationApi}/preview`)),
        preview.click(),
      ]);
      expect(previewResponse.status()).toBe(200);
      const review = await previewResponse.json();
      expect(review).toMatchObject({
        total: 2, added: 2, pending: 2, issue_count: 0, unselected: 1,
        confirmation_token: expect.stringMatching(/^[\da-f]{64}$/),
        rows: [
          { row: 5, start: `${dates.dayDate}T10:15:00`, deadline: dates.dayDate },
          { row: 5, start: `${dates.nightDate}T21:15:00`, deadline: dates.nightDate },
        ],
      });
      if (width === 1440) {
        const draft = previewResponse.request().postDataJSON();
        const past = await page.request.post(`${preparationApi}/preview`, {
          headers, data: { ...draft, year: Number(dates.year) - 2 },
        });
        expect(past.status()).toBe(200);
        expect(await past.json()).toMatchObject({ pending: 0, confirmation_token: null });
        const invalid = await page.request.post(preparationApi, {
          headers,
          data: { settings: draft, expected_revision: 1, request_id: randomUUID(), confirmation_token: '0'.repeat(64) },
        });
        expect(invalid.status()).toBe(409);
      }
      const apply = dialog.getByRole('button', { name: 'Применить к ППР', exact: true });
      await expect(apply).toBeEnabled();
      await expect(dialog).toContainText('10:15');
      await expect(dialog).toContainText('21:15');
      expect(await listTasks(page, dates.year, dates.month, chosenDays)).toEqual([]);
      await page.screenshot({ path: info.outputPath(`preview-${width}.png`), animations: 'disabled' });

      await apply.click();
      const confirm = page.getByRole('button', { name: 'Подтвердить публикацию', exact: true });
      await expect(confirm).toBeVisible();
      expect(await listTasks(page, dates.year, dates.month, chosenDays)).toEqual([]);
      const [response] = await Promise.all([
        page.waitForResponse(resp => resp.request().method() === 'POST' && resp.url().endsWith(preparationApi)),
        confirm.click(),
      ]);
      expect(response.ok()).toBe(true);
      await expect(dialog.getByRole('heading', { name: 'Календарь ППР обновлён', exact: true })).toBeVisible();
      await page.screenshot({ path: info.outputPath(`published-${width}.png`), animations: 'disabled' });
      const expected = await listTasks(page, dates.year, dates.month, chosenDays);
      expect(expected.map(row => row.occurrenceDate)).toEqual(chosenDays);
      expect(expected.every(row => row.taskId)).toBe(true);

      const command = response.request().postDataJSON();
      const repeat = await page.request.post(response.url(), { data: command, headers });
      expect(repeat.ok()).toBe(true);
      expect(await listTasks(page, dates.year, dates.month, chosenDays)).toEqual(expected);
      const matches = JSON.parse(runPython(databaseCheck, book, sourceSha256, ...chosenDays)) as { task: string }[];
      expect(matches.map(row => row.task)).toEqual(expected.map(row => row.taskId));
      const original = await page.request.get(`${bookApi}/versions/1/xlsx`);
      expect(original.ok()).toBe(true);
      expect(await original.body()).toEqual(file);

      if (width === 1440) {
        await expectCannotPublish(browser, new URL(bookUrl).origin, password!, bookUrl, response.url(), command);
      }
      await dialog.getByRole('link', { name: 'Открыть календарь ППР', exact: true }).click();
      await expect.poll(() => new URL(page.url()).searchParams.get('date')).toBe(dates.dayDate);
      await expect(page.getByRole('heading', { name: 'Календарь ППР', exact: true })).toBeVisible();
      await page.screenshot({ path: info.outputPath(`calendar-${width}.png`), animations: 'disabled' });
      expect(errors).toEqual([]);
    });
  });
}
