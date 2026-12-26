"""Run the SPA browser suite against an isolated API and disposable PostgreSQL.

Use verify.py --browser for the full SQL/backend/ML release check.
This focused runner checks the built SPA without changing the working database.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

from scripts.verification_paths import log_reference, prepare_run
from scripts.verify import unused_port


def verification_app():
    from app.main import create_app
    from uuid import UUID

    app = create_app(frontend_dist=Path(os.environ["FIXRATE_VERIFY_WEB_DIST"]))
    if os.environ.get("FIXRATE_DI_TEST_RELEASES"):
        from tests.fixtures.document_analysis_web import install_mock
        install_mock()
    if raw := os.environ.get("FIXRATE_VERIFY_ANNUAL_GRANT"):
        site,assembly,year=json.loads(raw)
        app.state.synthetic_annual_release_grant=(UUID(site),UUID(assembly),int(year))
    return app


def shift_source_state():
    scope=["backend","frontend","database","scripts","tests"]
    tracked=subprocess.check_output(["git","diff","HEAD","--no-ext-diff","--binary","--",*scope],cwd=ROOT)
    untracked=subprocess.check_output(["git","ls-files","--others","--exclude-standard","--",*scope],cwd=ROOT,
                                      encoding="utf-8").splitlines()
    return dict(head=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,encoding="utf-8").strip(),
                tracked_diff_sha256=sha256(tracked).hexdigest(),
                untracked_sha256={path:sha256((ROOT/path).read_bytes()).hexdigest() for path in untracked})


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--grep", help="Optional Playwright test name filter")
    parser.add_argument("--document-analysis", action="store_true", help="Synthetic package and local mock HTTP transport")
    parser.add_argument("--document-clarifications", action="store_true", help="Synthetic school workbook with interactive clarifications, staffing and plan")
    parser.add_argument("--shift-budget-ui",action="store_true",help="Read synthetic whole-shift versions without business writes")
    parser.add_argument("--shift-policy-editor",action="store_true",help="Edit and create synthetic shift policies with a separate SQL mutation oracle")
    parser.add_argument("--procurement-ui",action="store_true",help="Check confirmed demand with chief/director using the isolated common-planning fixture")
    parser.add_argument("--order-table", action="store_true", help="Enable the synthetic one-time order fixture and worksheet E2E")
    parser.add_argument("--workbook-order", action="store_true", help="Publish a disposable order for the Excel review flow")
    parser.add_argument("--common-planning", action="store_true",
                        help="Prepare common requirements and portfolio fixtures and run the real solver")
    parser.add_argument("--common-planning-publish", action="store_true",
                        help="Publish exactly one synthetic regulation occurrence and verify its persisted receipt")
    parser.add_argument("--monthly-check", action="store_true", help="Verify saved monthly revisions without publishing")
    parser.add_argument("--monthly-execution", action="store_true", help="Verify one disposable current-month release through acceptance")
    parser.add_argument("--monthly-assembly", action="store_true", help="Save a synthetic yearly draft without publishing")
    parser.add_argument("--catalog-source-months", action="store_true", help="Check catalog month composition without saving")
    parser.add_argument("--annual-release", type=int, choices=(1440,390), metavar="WIDTH",
                         help="Verify one synthetic 730-task release at the selected viewport")
    parser.add_argument("--mixed-year", type=int, choices=(1440,390), metavar="WIDTH",
                        help="Upload twelve synthetic XLSX and assemble a mixed year using only UI writes")
    parser.add_argument("--documentation", action="store_true", help="Capture the release gallery on a new local test database")
    parser.add_argument("--readme", action="store_true", help="Capture the public README walkthrough with pinned local Ollama")
    parser.add_argument("--documentation-local-ai", action="store_true",
                        help="Also capture grounded v4 replies using an already pinned local Ollama model")
    parser.add_argument("--documentation-video", action="store_true", help="Also record the two main role journeys")
    args = parser.parse_args()
    if args.monthly_execution:
        if any(value for name, value in vars(args).items() if name not in ("pg_bin", "output", "monthly_execution")):
            parser.error("Monthly execution uses a separate fixture and fixed test selection")
        args.grep = "current monthly source to the same accepted task"
    if args.procurement_ui:
        if any(getattr(args,name,False) for name in ("shift_budget_ui","shift_policy_editor","common_planning_publish",
            "order_table","workbook_order","monthly_check","monthly_assembly","catalog_source_months",
            "annual_release","mixed_year","documentation","readme","documentation_local_ai","documentation_video")):
            parser.error("Procurement UI uses its own non-publishing common-planning fixture")
        args.common_planning=True
        args.grep=args.grep or "confirmed demand quantities"
    if (args.shift_budget_ui or args.shift_policy_editor) and (args.shift_budget_ui and args.shift_policy_editor or any(getattr(args,name,False) for name in (
        "grep","order_table","workbook_order","common_planning","common_planning_publish",
        "monthly_check","monthly_assembly","catalog_source_months","annual_release","mixed_year",
        "documentation","readme","documentation_local_ai","documentation_video"))):
        parser.error("Choose one isolated shift UI fixture with its own fixed test selection")
    output, logs = prepare_run(args.output)
    shift_source=shift_source_state() if args.shift_budget_ui or args.shift_policy_editor or args.monthly_execution else None
    if shift_source is not None:
        (output/"source-state.json").write_text(json.dumps(shift_source,indent=2)+"\n",encoding="utf-8")
    if args.mixed_year:
        # Record the effective code slice without copying the dirty diff or any
        # workbook content into the verification report.
        scope=["backend","frontend","database","scripts","tests"]
        tracked=subprocess.check_output(["git","diff","HEAD","--no-ext-diff","--binary","--",*scope],cwd=ROOT)
        untracked=subprocess.check_output(["git","ls-files","--others","--exclude-standard","--",*scope],cwd=ROOT,
                                          encoding="utf-8").splitlines()
        state=dict(head=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,encoding="utf-8").strip(),
                   tracked_diff_sha256=sha256(tracked).hexdigest(),
                   untracked_sha256={path:sha256((ROOT/path).read_bytes()).hexdigest() for path in untracked})
        (output/"source-state.json").write_text(json.dumps(state,indent=2)+"\n",encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT / "backend"), str(ROOT)]), PYTHONUTF8="1")
    env.pop("FIXRATE_DI_TEST_RELEASES",None)
    env.pop("FIXRATE_DI_TEST_FILES",None)
    if args.document_analysis:
        if any(value for key,value in vars(args).items() if key not in ("pg_bin","output","document_analysis")):
            parser.error("Run document analysis separately")
        args.grep="document intelligence synthetic package"
        env.update(FIXRATE_PERMISSION_PROFILE="mvp",FIXRATE_AGENT_LIVE="0",ASSISTANT_PROVIDER="ollama")
    if args.document_clarifications:
        if any(value for key,value in vars(args).items() if key not in ("pg_bin","output","document_clarifications")):
            parser.error("Run document clarifications separately")
        args.grep="document clarifications interactive"
        env.update(FIXRATE_DI_CALENDAR_TEST="1", FIXRATE_PERMISSION_PROFILE="mvp",
                   FIXRATE_AGENT_LIVE="0", ASSISTANT_PROVIDER="ollama",
                   FIXRATE_LLM_LOCAL_ONLY="1", MAINTENANCE_SCHEDULER="false",
                   OPTIMIZATION_WORKER="false")
    for key in ("DATABASE_URL", "TEST_DATABASE_URL", "INTEGRATION_DATABASE_URL", "VITE_DEMO_MODE"):
        env.pop(key, None)
    env["PHOTO_REVIEW_PROVIDER"] = "aitunnel"  # Without AITUNNEL_API_KEY, cloud photo review reports unavailable.
    env.pop("FIXRATE_ORDER_TABLE_E2E", None)
    env.pop("FIXRATE_WORKBOOK_ISSUED_ORDER", None)
    env.pop("FIXRATE_COMMON_PLANNING_FIXTURE", None)
    env.pop("FIXRATE_SHIFT_BUDGET_FIXTURE", None)
    env.pop("FIXRATE_SHIFT_POLICY_EDITOR_FIXTURE", None)
    env.pop("FIXRATE_MONTHLY_CHECK_FIXTURE", None)
    env.pop("FIXRATE_ANNUAL_RELEASE_FIXTURE", None)
    env.pop("FIXRATE_MIXED_YEAR_FIXTURE", None)
    env.pop("FIXRATE_MIXED_YEAR_TEST_DB", None)
    env.pop("FIXRATE_MIXED_YEAR_PYTHON", None)
    env.pop("FIXRATE_VERIFY_ANNUAL_GRANT", None)
    env.pop("FIXRATE_TEST_ASSEMBLY", None)
    env.pop("FIXRATE_TEST_SOURCE_MONTHS", None)
    env.pop("FIXRATE_TEST_PUBLISH", None)
    env.pop("FIXRATE_COMMON_PLANNING_TEST_DB", None)
    env.pop("FIXRATE_COMMON_PLANNING_TEST_PYTHON", None)
    env.pop("FIXRATE_DOCUMENTATION_CAPTURE", None)
    env.pop("FIXRATE_README_CAPTURE", None)
    for key in ("FIXRATE_MONTHLY_EXECUTION_FIXTURE", "FIXRATE_MONTHLY_EXECUTION_TEST_DB", "FIXRATE_MONTHLY_EXECUTION_PYTHON"):
        env.pop(key, None)
    if args.monthly_execution:
        for key in ("FIXRATE_UNDO_LOAD_E2E", "FIXRATE_CUSTOMER_XLSX_DIR", "FIXRATE_CUSTOMER_XLSX_TEST_DB"):
            env.pop(key, None)
        env.update(FIXRATE_ACTIVE_ROLES="admin,chief_engineer,executor,director",
                   FIXRATE_PERMISSION_PROFILE="legacy", FIXRATE_LLM_LOCAL_ONLY="1", FIXRATE_AGENT_LIVE="0",
                   AITUNNEL_API_KEY="", AI_TUNNEL_API_KEY="", MAINTENANCE_SCHEDULER="false", OPTIMIZATION_WORKER="true")
    if args.readme:
        args.documentation = args.documentation_local_ai = True
        args.grep = args.grep or "README product walkthrough"
        env["FIXRATE_README_CAPTURE"] = "1"
    if args.documentation:
        if args.order_table:
            parser.error("Documentation and worksheet E2E mutate the same fixture; run them separately")
        env.update(FIXRATE_DOCUMENTATION_CAPTURE="1", FIXRATE_PERMISSION_PROFILE="mvp", ASSISTANT_PROVIDER="ollama",
                   FIXRATE_ACTIVE_ROLES="chief_engineer,engineer,executor", FIXRATE_ASSISTANT_AGENT_VERSION="v4",
                   FIXRATE_LLM_LOCAL_ONLY="1", FIXRATE_AGENT_LIVE="0", AITUNNEL_API_KEY="", AI_TUNNEL_API_KEY="",
                   MAINTENANCE_SCHEDULER="false", OPTIMIZATION_WORKER="false")
        args.grep = args.grep or "documentation gallery"
    env.pop("FIXRATE_DOCS_LOCAL_AI", None)
    env.pop("FIXRATE_DOCS_VIDEO", None)
    if args.documentation_local_ai:
        if not args.documentation or not env.get("OLLAMA_CHAT_DIGEST") or not env.get("OLLAMA_CHAT_MODEL"):
            parser.error("Local AI capture requires --documentation and a pinned OLLAMA_CHAT_MODEL / OLLAMA_CHAT_DIGEST")
        env.update(FIXRATE_DOCS_LOCAL_AI="1", OLLAMA_CHAT_BASE_URL="http://127.0.0.1:11434")
    if args.documentation_video:
        if not args.documentation:
            parser.error("Video capture requires --documentation")
        env["FIXRATE_DOCS_VIDEO"] = "1"
    if args.order_table:
        env.update(FIXRATE_ORDER_TABLE_E2E="1", FIXRATE_LLM_LOCAL_ONLY="1", FIXRATE_AGENT_LIVE="0",
                   AITUNNEL_API_KEY="", AI_TUNNEL_API_KEY="", MAINTENANCE_SCHEDULER="false", OPTIMIZATION_WORKER="false")
    if args.common_planning_publish:
        if args.grep:
            parser.error("The synthetic publication gate selects its exact scenario")
        args.common_planning = True
        args.grep = "две книги"
        env["FIXRATE_TEST_PUBLISH"] = "1"
    if args.common_planning:
        if args.documentation:
            parser.error("Common planning uses separate authenticated fixtures; run without documentation capture")
        try:
            from ortools.sat.python import cp_model  # noqa: F401
        except ImportError:
            parser.error("Common planning needs the pinned requirements-solver.txt dependencies")
        args.grep = args.grep or "real common"
        env.update(FIXRATE_ACTIVE_ROLES="admin,chief_engineer,executor", FIXRATE_PERMISSION_PROFILE="legacy",
                   FIXRATE_LLM_LOCAL_ONLY="1", FIXRATE_AGENT_LIVE="0", MAINTENANCE_SCHEDULER="false",
                    OPTIMIZATION_WORKER="true")
    if args.procurement_ui:
        env.update(FIXRATE_ACTIVE_ROLES="admin,chief_engineer,executor,director",OPTIMIZATION_WORKER="false",
                   AITUNNEL_API_KEY="",AI_TUNNEL_API_KEY="")
    if args.monthly_check or args.monthly_assembly or args.catalog_source_months:
        if args.common_planning or args.documentation or args.workbook_order or args.order_table:
            parser.error("Monthly check uses its own non-publishing fixture")
        args.grep = ("catalog composition by source date" if args.catalog_source_months else
                     "annual monthly assembly" if args.monthly_assembly else "annual monthly reconciliation")
        if args.catalog_source_months:
            if args.monthly_check or args.monthly_assembly:
                parser.error("Choose either a monthly reconciliation gate or the catalog composition gate")
            env["FIXRATE_TEST_SOURCE_MONTHS"] = "1"
        if args.monthly_assembly:
            env["FIXRATE_TEST_ASSEMBLY"] = "1"
        env.update(FIXRATE_ACTIVE_ROLES="admin,chief_engineer,executor", FIXRATE_PERMISSION_PROFILE="legacy",
                   FIXRATE_LLM_LOCAL_ONLY="1", FIXRATE_AGENT_LIVE="0", AITUNNEL_API_KEY="", AI_TUNNEL_API_KEY="",
                   MAINTENANCE_SCHEDULER="false", OPTIMIZATION_WORKER="false")
    if args.annual_release:
        if args.grep or args.common_planning or args.documentation or args.monthly_check or args.monthly_assembly \
                or args.catalog_source_months or args.workbook_order or args.order_table:
            parser.error("Annual release uses a separate synthetic fixture and a fixed test selection")
        args.grep = "annual regulation release"
        env.update(FIXRATE_ACTIVE_ROLES="admin,chief_engineer,executor",FIXRATE_PERMISSION_PROFILE="legacy",
                   FIXRATE_LLM_LOCAL_ONLY="1",FIXRATE_AGENT_LIVE="0",AITUNNEL_API_KEY="",AI_TUNNEL_API_KEY="",
                    MAINTENANCE_SCHEDULER="false",OPTIMIZATION_WORKER="true")
    if args.mixed_year:
        if args.annual_release or args.grep or args.common_planning or args.documentation or args.monthly_check \
                or args.monthly_assembly or args.catalog_source_months or args.workbook_order or args.order_table:
            parser.error("Mixed year uses its own empty site and a fixed UI-only scenario")
        args.grep="mixed year from twelve XLSX"
        env.update(FIXRATE_ACTIVE_ROLES="admin,chief_engineer,executor",FIXRATE_PERMISSION_PROFILE="legacy",
                   FIXRATE_LLM_LOCAL_ONLY="1",FIXRATE_AGENT_LIVE="0",AITUNNEL_API_KEY="",AI_TUNNEL_API_KEY="",
                   MAINTENANCE_SCHEDULER="false",OPTIMIZATION_WORKER="true")
    if args.shift_budget_ui or args.shift_policy_editor:
        args.grep="shift policy editor" if args.shift_policy_editor else "shift budget read"
        for key in ("FIXRATE_UNDO_LOAD_E2E","FIXRATE_CUSTOMER_XLSX_DIR","FIXRATE_CUSTOMER_XLSX_TEST_DB"):
            env.pop(key,None)
        env.update(FIXRATE_ACTIVE_ROLES="admin,chief_engineer,executor,director",FIXRATE_PERMISSION_PROFILE="legacy",
                   FIXRATE_LLM_LOCAL_ONLY="1",FIXRATE_AGENT_LIVE="0",AITUNNEL_API_KEY="",AI_TUNNEL_API_KEY="",
                   MAINTENANCE_SCHEDULER="false",OPTIMIZATION_WORKER="false",COOKIE_SECURE="false",FORECAST_PROVIDER="rf")
    scratch = Path(tempfile.mkdtemp(prefix="fixrate-web-"))
    cluster = scratch / "postgres"
    dist = scratch / "dist"
    hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    postgres_hidden = hidden
    if os.name == "nt":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        postgres_hidden = dict(creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=startup, stdin=subprocess.DEVNULL)
    api = postgres = None
    shift_budget = None
    shift_policy_editor = None
    results = []

    def executable(name):
        return str(args.pg_bin / (name + (".exe" if os.name == "nt" else "")))

    def run(name, command, variables=env, cwd=ROOT):
        print(name, flush=True)
        log_path = logs / f"{name}.log"
        with log_path.open("w", encoding="utf-8") as log:
            result = subprocess.run(command, cwd=cwd, env=variables, stdout=log, stderr=subprocess.STDOUT, **hidden)
        results.append(dict(check=name, exit_code=result.returncode, log=log_reference(output, log_path)))
        if result.returncode:
            print(log_path.read_text(encoding="utf-8")[-5000:], flush=True)
            raise RuntimeError(f"{name} failed; see {log_path}")

    try:
        run("frontend_build", [shutil.which("npm.cmd" if os.name == "nt" else "npm"), "run", "build", "--",
                              "--outDir", str(dist)], cwd=ROOT / "frontend")
        run("initdb", [executable("initdb"), "-D", str(cluster), "-U", "postgres", "-A", "trust", "--encoding=UTF8", "--locale=C"])
        pg_port = unused_port()
        with (logs / "postgres.log").open("w", encoding="utf-8") as pg_log, (logs / "api.log").open("w", encoding="utf-8") as api_log:
            postgres = subprocess.Popen([executable("postgres"), "-D", str(cluster), "-p", str(pg_port), "-h", "127.0.0.1"], stdout=pg_log, stderr=subprocess.STDOUT, **postgres_hidden)
            import psycopg
            for _ in range(100):
                try:
                    with psycopg.connect(host="127.0.0.1", port=pg_port, user="postgres", dbname="postgres", connect_timeout=1) as conn:
                        if Path(conn.execute("SHOW data_directory").fetchone()[0]).resolve() != cluster.resolve():
                            raise RuntimeError("PostgreSQL port belongs to another cluster; no database was created")
                        break
                except psycopg.OperationalError:
                    if postgres.poll() is not None:
                        raise RuntimeError("PostgreSQL failed to start")
                    time.sleep(0.2)
            else:
                raise RuntimeError("PostgreSQL readiness timeout")
            run("createdb", [executable("createdb"), "-h", "127.0.0.1", "-p", str(pg_port), "-U", "postgres", "fixrate_test_browser"])
            from app.db.session import make_engine
            from app.manage import migrate, seed_demo
            url = f"postgresql+psycopg://postgres@127.0.0.1:{pg_port}/fixrate_test_browser"
            engine = make_engine(url)
            password = "Web-Verification-" + os.urandom(16).hex()
            try:
                migrate(engine)
                seed_demo(engine, password)
                if env.get("FIXRATE_DI_CALENDAR_TEST"):
                    from app.integration.training_site import prepare_school
                    assert engine.url.database=="fixrate_test_browser"
                    prepare_school(engine,password)
                if args.document_analysis:
                    from tests.fixtures.document_analysis_web import prepare
                    env["FIXRATE_DI_TEST_FILES"],env["FIXRATE_DI_TEST_RELEASES"]=prepare(engine,scratch)
                if args.document_clarifications:
                    from tests.fixtures.document_clarifications_web import prepare as prepare_clarifications
                    env["FIXRATE_E2E_CLARIFY_BOOK"]=prepare_clarifications(scratch)
                if args.readme:
                    from tests.fixtures.readme_capture import prepare_readme_capture

                    public_fixture = scratch / "readme"
                    prepare_readme_capture(engine, public_fixture)
                    env["FIXRATE_README_FIXTURE"] = str(public_fixture)
                if args.documentation:
                    from tests.fixtures.catalog_source import catalog_book

                    workbook = scratch / "Учебный каталог СВиК.xlsx"
                    workbook.write_bytes(catalog_book(8))
                    env["FIXRATE_DOCS_CATALOG"] = str(workbook)
                if args.order_table or args.documentation:
                    from app.integration.demo import demo_id
                    from sqlalchemy import text

                    with engine.begin() as conn:
                        conn.execute(text("""UPDATE maintenance_rules SET schedule_parameters =
                            schedule_parameters || '{"methodology_ref":"TEST: учебный регламент"}'::jsonb
                            WHERE maintenance_rule_id=:id"""), dict(id=demo_id("assignment-rule")))
                        if args.documentation:
                            # Forecast input, from the already typed synthetic planning fixture.
                            conn.execute(text("""UPDATE equipment AS target SET equipment_type_id=source.equipment_type_id
                                FROM equipment AS source WHERE target.equipment_id=:target AND source.equipment_id=:source
                                AND target.site_id=source.site_id"""), dict(target=demo_id("assignment-equipment"),
                                source=demo_id("planning-equipment")))
            finally:
                engine.dispose()
            api_port = unused_port()
            base_url = f"http://127.0.0.1:{api_port}"
            def start_api(**local_options):
                nonlocal api
                api = subprocess.Popen(
                    [sys.executable, "-m", "uvicorn", "scripts.verify_web:verification_app", "--factory",
                     "--host","127.0.0.1","--port",str(api_port)],cwd=ROOT,
                    env=dict(env,DATABASE_URL=url,PHOTO_STORAGE_ROOT=str(scratch / "photos"),
                             FIXRATE_VERIFY_WEB_DIST=str(dist),**local_options),
                    stdout=api_log,stderr=subprocess.STDOUT,**hidden)
                for _ in range(100):
                    try:
                        # Loopback readiness probe only.
                        with urllib.request.urlopen(base_url+"/api/health",timeout=1):  # nosec B310
                            return
                    except Exception:
                        if api.poll() is not None:
                            raise RuntimeError("API failed to start")
                        time.sleep(0.2)
                raise RuntimeError("API readiness timeout")
            start_api()
            if args.shift_budget_ui:
                from tests.fixtures.shift_budget_e2e import prepare_shift_budget

                engine=make_engine(url)
                try:
                    shift_budget=prepare_shift_budget(engine,base_url,password)
                    env["FIXRATE_SHIFT_BUDGET_FIXTURE"]=json.dumps({key:value for key,value in shift_budget.items() if key!="baseline"})
                finally:
                    engine.dispose()
            if args.shift_policy_editor:
                from tests.fixtures.shift_policy_editor_e2e import prepare_shift_policy_editor

                engine=make_engine(url)
                try:
                    shift_policy_editor=prepare_shift_policy_editor(engine,base_url,password)
                    env["FIXRATE_SHIFT_POLICY_EDITOR_FIXTURE"]=json.dumps({
                        key:value for key,value in shift_policy_editor.items() if key!="baseline"})
                finally:
                    engine.dispose()
            mixed_year = None
            if args.mixed_year:
                from tests.fixtures.mixed_year_e2e import prepare_mixed_year

                engine=make_engine(url)
                try:
                    mixed_year,fixture_path=prepare_mixed_year(engine,base_url,password,scratch/"mixed-year")
                    mixed_year["width"]=args.mixed_year
                    fixture_path.write_text(json.dumps(mixed_year),encoding="utf-8")
                    env["FIXRATE_MIXED_YEAR_FIXTURE"]=str(fixture_path)
                finally:
                    engine.dispose()
            annual_release = None
            if args.annual_release:
                from tests.fixtures.annual_release_e2e import prepare_annual_release

                print("prepare_annual_release",flush=True)
                with_engine=make_engine(url)
                try:
                    annual_release=prepare_annual_release(with_engine,base_url,password)
                finally:
                    with_engine.dispose()
                api.terminate()
                api.wait(timeout=10)
                start_api(FIXRATE_VERIFY_ANNUAL_GRANT=json.dumps([
                    annual_release["siteId"],annual_release["assembly"],annual_release["year"]]))
                env["FIXRATE_ANNUAL_RELEASE_FIXTURE"]=json.dumps(dict(annual_release,width=args.annual_release))
            common_planning = None
            monthly_check = None
            monthly_execution = None
            if args.monthly_execution:
                from tests.fixtures.monthly_execution_e2e import prepare_monthly_execution

                engine = make_engine(url)
                try:
                    monthly_execution = prepare_monthly_execution(engine, base_url, password)
                    env["FIXRATE_MONTHLY_EXECUTION_FIXTURE"] = json.dumps(monthly_execution)
                finally:
                    engine.dispose()
            if args.monthly_check or args.monthly_assembly or args.catalog_source_months:
                from tests.fixtures.monthly_check_e2e import prepare_monthly_check

                engine = make_engine(url)
                try:
                    monthly_check = prepare_monthly_check(engine, base_url, password,
                        source_months=args.catalog_source_months)
                    env["FIXRATE_MONTHLY_CHECK_FIXTURE"] = json.dumps(
                        {key: value for key, value in monthly_check.items() if key != "baseline"})
                finally:
                    engine.dispose()
            if args.workbook_order or args.common_planning:
                from tests.fixtures.workbook_order_e2e import prepare_order
                from tests.fixtures.common_planning_e2e import prepare_common_planning

                engine = make_engine(url)
                try:
                    if args.workbook_order:
                        env["FIXRATE_WORKBOOK_ISSUED_ORDER"] = json.dumps(prepare_order(engine, base_url, password))
                    if args.common_planning:
                        common_planning = prepare_common_planning(
                            engine, base_url, password, published=args.common_planning_publish,
                        )
                        env["FIXRATE_COMMON_PLANNING_FIXTURE"] = json.dumps(common_planning)
                finally:
                    engine.dispose()
            command = [shutil.which("npm.cmd" if os.name == "nt" else "npm"), "run", "test:e2e", "--", "--output", str(output / "playwright")]
            if args.grep:
                command += ["--grep", args.grep]
            browser_env = dict(env, FIXRATE_BASE_URL=base_url,
                               FIXRATE_TEST_PASSWORD=password, FIXRATE_E2E_OUTPUT=str(output))
            if env.get("FIXRATE_CUSTOMER_XLSX_DIR"):
                browser_env["FIXRATE_CUSTOMER_XLSX_TEST_DB"] = url
            if args.common_planning_publish:
                browser_env.update(FIXRATE_COMMON_PLANNING_TEST_DB=url, FIXRATE_COMMON_PLANNING_TEST_PYTHON=sys.executable)
            if args.procurement_ui:
                browser_env.update(FIXRATE_REMINDER_TEST_DB=url,FIXRATE_REMINDER_TEST_PYTHON=sys.executable)
            if args.monthly_execution:
                browser_env.update(FIXRATE_MONTHLY_EXECUTION_TEST_DB=url, FIXRATE_MONTHLY_EXECUTION_PYTHON=sys.executable)
            if mixed_year:
                browser_env.update(FIXRATE_MIXED_YEAR_TEST_DB=url,FIXRATE_MIXED_YEAR_PYTHON=sys.executable)
            try:
                run("browser_e2e", command, browser_env, ROOT / "frontend")
                if args.document_analysis:
                    from tests.fixtures.document_analysis_web import verify_database
                    engine=make_engine(url)
                    try:
                        outcome=verify_database(engine)
                        (output/"document-analysis-postgres.json").write_text(json.dumps(outcome,indent=2)+"\n",encoding="utf-8")
                        results.append(dict(check="document_analysis_postgres",exit_code=0))
                    finally:
                        engine.dispose()
                if args.document_clarifications:
                    from tests.fixtures.document_clarifications_web import verify_database as verify_clarifications
                    engine=make_engine(url)
                    try:
                        outcome=verify_clarifications(engine)
                        (output/"document-clarifications-postgres.json").write_text(
                            json.dumps(outcome,indent=2,default=str)+"\n",encoding="utf-8")
                        results.append(dict(check="document_clarifications_postgres",exit_code=0))
                    finally:
                        engine.dispose()
            finally:
                if shift_policy_editor is not None:
                    from tests.fixtures.shift_policy_editor_e2e import check_shift_policy_editor

                    engine=make_engine(url)
                    try:
                        outcome=check_shift_policy_editor(engine,shift_policy_editor)
                        (output/"shift-policy-editor-postgres.json").write_text(json.dumps(outcome,indent=2)+"\n",encoding="utf-8")
                        results.append(dict(check="shift_policy_editor_postgres",exit_code=0))
                    except Exception as exc:
                        (output/"shift-policy-editor-postgres.json").write_text(json.dumps(
                            dict(baseline_preserved=False,error_code=type(exc).__name__),indent=2)+"\n",encoding="utf-8")
                        results.append(dict(check="shift_policy_editor_postgres",exit_code=1))
                        raise
                    finally:
                        engine.dispose()
                        after_source=shift_source_state()
                        same_source=after_source==shift_source
                        (output/"source-state-after.json").write_text(json.dumps(
                            dict(unchanged=same_source,state=after_source),indent=2)+"\n",encoding="utf-8")
                        results.append(dict(check="shift_policy_editor_source_unchanged",exit_code=int(not same_source)))
                        if not same_source:
                            raise RuntimeError("Shift policy editor sources changed during verification")
                if shift_budget is not None:
                    from tests.fixtures.shift_budget_e2e import check_shift_budget

                    engine=make_engine(url)
                    try:
                        outcome=check_shift_budget(engine,shift_budget)
                        (output/"shift-budget-postgres.json").write_text(json.dumps(outcome,indent=2)+"\n",encoding="utf-8")
                        results.append(dict(check="shift_budget_postgres",exit_code=0))
                    except Exception as exc:
                        (output/"shift-budget-postgres.json").write_text(json.dumps(
                            dict(unchanged=False,error_code=type(exc).__name__),indent=2)+"\n",encoding="utf-8")
                        results.append(dict(check="shift_budget_postgres",exit_code=1))
                        raise
                    finally:
                        engine.dispose()
                        after_source=shift_source_state()
                        same_source=after_source==shift_source
                        (output/"source-state-after.json").write_text(json.dumps(
                            dict(unchanged=same_source,state=after_source),indent=2)+"\n",encoding="utf-8")
                        results.append(dict(check="shift_budget_source_unchanged",exit_code=int(not same_source)))
                        if not same_source:
                            raise RuntimeError("Shift-budget browser sources changed during verification")
            if monthly_execution:
                from tests.fixtures.monthly_execution_e2e import check_monthly_execution

                engine = make_engine(url)
                try:
                    outcome = check_monthly_execution(engine, monthly_execution)
                    (output/"monthly-execution-postgres.json").write_text(json.dumps(outcome, indent=2)+"\n", encoding="utf-8")
                    results.append(dict(check="monthly_execution_postgres", exit_code=0))
                finally:
                    engine.dispose()
                if shift_source_state() != shift_source:
                    raise RuntimeError("Monthly execution sources changed during verification")
                results.append(dict(check="monthly_execution_source_unchanged", exit_code=0))
            if mixed_year:
                from tests.fixtures.mixed_year_e2e import check_mixed_year

                print("mixed_year_postgres",flush=True)
                engine=make_engine(url)
                try:
                    outcome=check_mixed_year(engine,mixed_year)
                    (output/"mixed-year-postgres.json").write_text(json.dumps(outcome,indent=2)+"\n",encoding="utf-8")
                    results.append(dict(check="mixed_year_postgres",exit_code=0))
                except Exception:
                    results.append(dict(check="mixed_year_postgres",exit_code=1))
                    raise
                finally:
                    engine.dispose()
            if annual_release:
                from tests.fixtures.annual_release_e2e import check_browser_release

                print("annual_release_postgres",flush=True)
                engine=make_engine(url)
                try:
                    outcome=check_browser_release(engine,annual_release)
                    (output/"annual-release-postgres.json").write_text(json.dumps(outcome,indent=2)+"\n",encoding="utf-8")
                    results.append(dict(check="annual_release_postgres",exit_code=0))
                finally:
                    engine.dispose()
            if monthly_check:
                from tests.fixtures.monthly_check_e2e import check_browser_assemblies, snapshot_monthly_check

                engine = make_engine(url)
                try:
                    print("monthly_check_postgres", flush=True)
                    after = snapshot_monthly_check(engine, monthly_check["siteId"], without_assembly=args.monthly_assembly)
                    same = monthly_check["baseline"] == after
                    assembled = check_browser_assemblies(engine, monthly_check) if args.monthly_assembly and same else None
                    (output / "monthly-check-postgres.json").write_text(json.dumps(
                        dict(unchanged=same, before=monthly_check["baseline"], after=after, assemblies=assembled),
                        indent=2)+"\n", encoding="utf-8")
                    results.append(dict(check="monthly_check_postgres", exit_code=int(not same)))
                    if not same:
                        raise RuntimeError("Monthly check changed PostgreSQL rows")
                finally:
                    engine.dispose()
            if common_planning:
                from tests.fixtures.common_planning_e2e import read_common_planning_outcome

                engine = make_engine(url)
                try:
                    print("common_planning_postgres", flush=True)
                    try:
                        outcome = read_common_planning_outcome(
                            engine, common_planning, published=args.common_planning_publish,
                        )
                    except Exception:
                        results.append(dict(check="common_planning_postgres", exit_code=1))
                        raise
                    results.append(dict(check="common_planning_postgres", exit_code=0))
                    (output / "common-planning-postgres.json").write_text(json.dumps(outcome, indent=2) + "\n", encoding="utf-8")
                finally:
                    engine.dispose()
    finally:
        if api:
            api.terminate()
            api.wait(timeout=10)
        if postgres:
            subprocess.run([executable("pg_ctl"), "-D", str(cluster), "stop", "-m", "fast", "-w"], capture_output=True, **hidden)
            postgres.wait(timeout=10)
        assert scratch.resolve().parent == Path(tempfile.gettempdir()).resolve()
        assert scratch.name.startswith("fixrate-web-")
        shutil.rmtree(scratch)
        (output / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Results: {output / 'results.json'}", flush=True)
        print(f"Logs: {logs}", flush=True)


if __name__ == "__main__":
    main()
