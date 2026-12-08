import { execFileSync } from 'node:child_process';
import { delimiter, resolve } from 'node:path';

const prepareInspectionSite = String.raw`
import os
from sqlalchemy.engine import make_url
from app.db.session import make_engine
from tests.fixtures.browser_site import browser_site

url = make_url(os.environ['FIXRATE_CUSTOMER_XLSX_TEST_DB'])
assert url.host == '127.0.0.1' and url.database == 'fixrate_test_browser'
engine = make_engine(str(url))
try:
    with browser_site(engine, os.environ['FIXRATE_BASE_URL'], os.environ['FIXRATE_TEST_PASSWORD'],
                      label='Excel source inspection') as (_, email):
        print(email)
finally:
    engine.dispose()
`;

export function newWorkbookInspectionSite() {
  return execFileSync(process.env.FIXRATE_XLSX_PYTHON!, ['-c', prepareInspectionSite], {
    encoding: 'utf8',
    env: { ...process.env, PYTHONUTF8: '1', PYTHONPATH: [resolve('../backend'), resolve('..')].join(delimiter) },
  }).trim();
}
