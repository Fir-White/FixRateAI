"""Run device and HTTP integration checks against an isolated synthetic FixRate."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", type=Path, required=True, help="FixRate checkout with the current dev HTTP contract")
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--adb", type=Path, required=True)
    parser.add_argument("--serial", required=True, help="An isolated Android emulator, e.g. emulator-5564")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--photo-ui", action="store_true", help="Drive the native fallback with the real camera and picker.")
    mode.add_argument("--workspace", action="store_true", help="Run the WebView instrumentation on its own synthetic report.")
    args = parser.parse_args()
    if not re.fullmatch(r"emulator-\d+", args.serial):
        parser.error("An emulator serial is required; this test toggles airplane mode.")
    backend = args.backend.resolve()
    if not (backend / "backend/app/main.py").is_file():
        parser.error("--backend must be a FixRate repository root.")
    adb = [str(args.adb.resolve()), "-s", args.serial]
    if subprocess.check_output([*adb, "shell", "getprop", "ro.kernel.qemu"], text=True).strip() != "1":
        parser.error("Target is not an Android emulator.")
    artifacts = Path(__file__).resolve().parents[1] / "app/build/outputs/apk"
    apks = [artifacts / "debug/app-debug.apk"]
    if not args.photo_ui:
        apks.append(artifacts / "androidTest/debug/app-debug-androidTest.apk")
    for apk in apks:
        subprocess.run([*adb, "install", "-r", str(apk)], check=True)
    suffix = ".exe" if os.name == "nt" else ""
    def pg(name):
        return str((args.pg_bin / (name + suffix)).resolve())
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "AITUNNEL_API_KEY", "AI_TUNNEL_API_KEY")}
    env.update(PYTHONPATH=os.pathsep.join(map(str, (backend / "backend", backend))), COOKIE_SECURE="false",
               PHOTO_REVIEW_PROVIDER="aitunnel", FORECAST_PROVIDER="rf", AITUNNEL_API_KEY="", AI_TUNNEL_API_KEY="",
               FIXRATE_PERMISSION_PROFILE="legacy", PYTHONUTF8="1")
    password = "Synthetic-" + secrets.token_hex(18)
    with tempfile.TemporaryDirectory(prefix="fixrate-android-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp).resolve()
        data = root / "postgres"
        db_port, api_port = free_port(), free_port()
        while api_port == db_port:
            api_port = free_port()
        database = f"postgresql+psycopg://postgres@127.0.0.1:{db_port}/fixrate_test_android"
        env.update(DATABASE_URL=database, PHOTO_STORAGE_ROOT=str(root / "photos"))
        server = None
        with (root / "postgres.log").open("w", encoding="utf-8") as pglog, (root / "api.log").open("w", encoding="utf-8") as apilog:
            subprocess.run([pg("initdb"), "-D", str(data), "-U", "postgres", "-A", "trust", "--encoding=UTF8", "--locale=C"],
                           stdout=pglog, stderr=subprocess.STDOUT, check=True)
            try:
                subprocess.run([pg("pg_ctl"), "-D", str(data), "-l", str(root / "server.log"), "-o",
                                f"-h 127.0.0.1 -p {db_port}", "-w", "start"], check=True)
                cluster = subprocess.check_output([pg("psql"), "-XAt", "-h", "127.0.0.1", "-p", str(db_port),
                                                   "-U", "postgres", "-d", "postgres", "-c", "SHOW data_directory"],
                                                  text=True, encoding="utf-8")
                if Path(cluster.strip()).resolve() != data:
                    raise RuntimeError("PostgreSQL port does not belong to the temporary cluster.")
                subprocess.run([pg("createdb"), "-h", "127.0.0.1", "-p", str(db_port), "-U", "postgres", "fixrate_test_android"],
                               check=True)
                subprocess.run([sys.executable, "-c", """
import os
import sys
from pathlib import Path
from sqlalchemy import text
from app.db.session import make_engine
from app.manage import migrate, seed_demo
engine = make_engine(os.environ["DATABASE_URL"])
with engine.connect() as conn:
    assert Path(conn.scalar(text("SHOW data_directory"))).resolve() == Path(sys.argv[1]).resolve()
migrate(engine)
seed_demo(engine, os.environ["ANDROID_TEST_PASSWORD"])
engine.dispose()
""", str(data)], env=dict(env, ANDROID_TEST_PASSWORD=password), cwd=backend, stdout=pglog, stderr=subprocess.STDOUT, check=True)
                server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                                           "--port", str(api_port), "--no-access-log"],
                                          env=env, cwd=backend, stdout=apilog, stderr=subprocess.STDOUT)
                for _ in range(80):
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{api_port}/api/health", timeout=1) as response:
                            if response.status == 200:
                                break
                    except OSError:
                        if server.poll() is not None:
                            raise RuntimeError("Local API exited.")
                        time.sleep(0.25)
                else:
                    raise RuntimeError("Local API did not become ready.")
                if args.photo_ui:
                    from check_photo_ui import check_photo_ui

                    check_photo_ui(adb, api_port, password, root)
                    return
                try:
                    target = ("ru.fixrate.field.WebWorkspaceTest" if args.workspace else
                              "ru.fixrate.field.ExecutorScreenTest,ru.fixrate.field.LocalBackendTest,ru.fixrate.field.OfflineEvidenceTest")
                    result = subprocess.run([*adb, "shell", "am", "instrument", "-w", "-r",
                                             "-e", "class", target,
                                             "-e", "isolatedFixRatePort", str(api_port),
                                             "-e", "syntheticPassword", password,
                                             "ru.fixrate.field.debug.test/androidx.test.runner.AndroidJUnitRunner"],
                                            text=True, encoding="utf-8", errors="replace",
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=240)
                except subprocess.TimeoutExpired:
                    raise RuntimeError("Android instrumentation timed out.") from None
                print(result.stdout.replace(password, "[redacted]"))
                if result.returncode or not re.search(r"OK \(\d+ tests?\)", result.stdout) or \
                        "INSTRUMENTATION_STATUS_CODE: -4" in result.stdout or "INSTRUMENTATION_STATUS_CODE: -3" in result.stdout:
                    raise RuntimeError("Not all Android instrumentation tests passed.")
            except Exception:
                for log in ("postgres.log", "api.log", "server.log"):
                    path = root / log
                    if path.is_file():
                        print(path.read_text(encoding="utf-8", errors="replace")[-4000:].replace(password, "[redacted]"),
                              file=sys.stderr)
                raise
            finally:
                if server is not None and server.poll() is None:
                    server.terminate()
                    server.wait(timeout=20)
                subprocess.run([pg("pg_ctl"), "-D", str(data), "-m", "fast", "-w", "stop"], check=False)


if __name__ == "__main__":
    main()
