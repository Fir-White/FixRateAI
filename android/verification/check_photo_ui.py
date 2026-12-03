"""Exercise FixRate's real Android activities and verify their saved bytes via HTTP."""
from __future__ import annotations

import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import time
import uuid
import xml.etree.ElementTree as ET

import httpx
from PIL import Image, ImageDraw


APP = "ru.fixrate.field.debug"
ACTIVITY = APP + "/ru.fixrate.field.MainActivity"
DEMO_TITLE = "DEMO — чистка учебного узла"
PREFIX = "/api/v1/maintenance"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def wait_for(check, description, seconds=30):
    deadline = time.monotonic() + seconds
    while True:
        value = check()
        if value is not None and value is not False:
            return value
        if time.monotonic() >= deadline:
            raise AssertionError(f"Timed out: {description}")
        time.sleep(0.25)


def label(node):
    return node.get("text", "") or node.get("content-desc", "")


class Phone:
    def __init__(self, adb):
        self.adb = adb
        self.nodes = []
        model = self.shell("wm", "size")
        self.size = tuple(map(int, re.findall(r"(\d+)x(\d+)", model)[-1]))

    def run(self, *args, binary=False, optional=False):
        try:
            result = subprocess.run([*self.adb, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=25)
        except subprocess.TimeoutExpired:
            if optional:
                return b"" if binary else ""
            raise RuntimeError("The emulator did not respond to an ADB command.") from None
        if result.returncode and not optional:
            # The command can contain a synthetic password. Never include arguments or stderr.
            raise RuntimeError(f"The emulator rejected an ADB {args[0]} command.")
        if result.returncode:
            return b"" if binary else ""
        return result.stdout if binary else result.stdout.decode("utf-8", errors="replace").strip()

    def shell(self, *args, optional=False):
        return self.run("shell", *args, optional=optional)

    def tree(self):
        output = self.run("exec-out", "uiautomator", "dump", "/dev/tty", optional=True)
        start, end = output.find("<hierarchy"), output.rfind("</hierarchy>")
        if start >= 0 and end > start:
            try:
                self.nodes = list(ET.fromstring(output[start:end + len("</hierarchy>")]).iter("node"))
                return self.nodes
            except ET.ParseError:
                pass
        return []

    def summary(self):
        return " | ".join(
            f"{node.get('package', '').split('.')[-1]}:{(node.get('resource-id', '').split('/')[-1] or label(node))[:90]}"
            for node in self.nodes if node.get("password") != "true" and (node.get("resource-id") or label(node))
        )[:1800]

    def find(self, predicate, description, seconds=20):
        try:
            return wait_for(lambda: next((n for n in self.tree() if predicate(n)), None), description, seconds)
        except AssertionError:
            raise AssertionError(f"Control not found: {description}. Visible: {self.summary()}") from None

    def tap(self, node):
        left, top, right, bottom = map(int, re.findall(r"\d+", node.get("bounds", "")))
        require(right > left and bottom > top, "The requested control has no visible hit area.")
        self.shell("input", "tap", str((left + right) // 2), str((top + bottom) // 2))

    def text(self, name, seconds=20):
        return self.find(lambda node: label(node) == name, name, seconds)

    def click(self, name, seconds=20):
        self.tap(self.text(name, seconds))

    def swipe(self, down):
        w, h = self.size
        a, b = (72, 37) if down else (37, 72)
        self.shell("input", "swipe", str(w // 2), str(h * a // 100), str(w // 2), str(h * b // 100), "350")

    def scroll_to(self, predicate, description, forward=True):
        for _ in range(10):
            node = next((n for n in self.tree() if predicate(n)), None)
            if node is not None:
                return node
            self.swipe(forward)
        raise AssertionError(f"Cannot scroll to: {description}. Visible: {self.summary()}")

    def type_field(self, name, text):
        self.tap(self.scroll_to(lambda n: label(n) == name, name))
        self.shell("input", "text", text)
        # The IME consumes enough height to hide later fields on a normal phone.
        if "mInputShown=true" in self.shell("dumpsys", "input_method"):
            self.shell("input", "keyevent", "KEYCODE_BACK")

    def launch(self):
        self.shell("am", "start", "-W", "-n", ACTIVITY)

    def stored_bytes(self, relative_path):
        return self.run("exec-out", "run-as", APP, "cat", relative_path, binary=True, optional=True)

    def airplane(self, enabled):
        self.shell("cmd", "connectivity", "airplane-mode", "enable" if enabled else "disable")
        require(self.shell("settings", "get", "global", "airplane_mode_on") == str(int(enabled)),
                "The emulator did not enter the requested airplane mode.")
        if enabled:
            wait_for(lambda: "Active default network: none" in self.shell("dumpsys", "connectivity"),
                     "no active network in airplane mode", 20)


def system_control(phone, predicate, description):
    """Disambiguate system consent dialogs from the external activity under test."""
    grants = {"Allow", "While using the app", "Only this time", "Разрешить", "При использовании приложения"}
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        for node in phone.tree():
            if label(node) in grants and "permissioncontroller" in node.get("package", ""):
                phone.tap(node)
                break
            if predicate(node):
                return node
    raise AssertionError(f"System control not found: {description}. Visible: {phone.summary()}")


def take_camera_photo(phone):
    phone.click("Снять фото")
    # The standard installed camera is launched by ACTION_IMAGE_CAPTURE, not stubbed.
    shutter = system_control(
        phone,
        lambda n: "camera" in n.get("package", "").lower() and (
            n.get("resource-id", "").endswith(("/shutter_button", "/shutter")) or label(n) in {"Take photo", "Take picture"}
        ),
        "camera shutter",
    )
    camera = shutter.get("package")
    phone.tap(shutter)
    accept = phone.find(
        lambda n: n.get("package") == camera and (
            n.get("resource-id", "").endswith(("/done_button", "/btn_done", "/review_done", "/button_done"))
            or label(n).lower() in {"done", "ok", "use photo", "confirm", "готово", "подтвердить"}
        ),
        "camera photo confirmation",
    )
    phone.tap(accept)
    print(f"PASS: штатная камера {camera} вернула снимок в FixRate", flush=True)


def choose_gallery_photo(phone, name):
    phone.click("Выбрать фото")
    selected = system_control(
        phone,
        lambda n: n.get("package") != APP and (
            name in label(n) or n.get("resource-id", "").endswith("/icon_thumbnail")
        ),
        "gallery image",
    )
    picker = selected.get("package")
    phone.tap(selected)
    print(f"PASS: фото выбрано системным приложением {picker}", flush=True)


def check_photo_ui(adb, port, password, working: Path):
    phone = Phone(adb)
    phone.shell("input", "keyevent", "KEYCODE_WAKEUP")
    phone.shell("wm", "dismiss-keyguard")
    phone.shell("am", "force-stop", APP)
    phone.airplane(True)
    device_origin = f"http://10.0.2.2:{port}"
    email = "fixrate-demo-1@example.test"
    fixture = working / f"FixRate-{uuid.uuid4().hex[:8]}.jpg"
    image = Image.new("RGB", (850, 630), "#315e83")
    ImageDraw.Draw(image).rectangle((100, 140, 650, 490), fill="#f6b644")
    image.save(fixture, quality=94)
    gallery_path = f"/sdcard/Pictures/{fixture.name}"
    phone.shell("mkdir", "-p", "/sdcard/Pictures")
    phone.run("push", str(fixture), gallery_path)
    phone.shell("am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE", "-d", f"file://{gallery_path}")

    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10, trust_env=False) as observer:
        response = observer.post("/api/v1/auth/login", json={"email": email, "password": password}).raise_for_status()
        profile = response.json()["profile"]
        task = next(t for t in observer.get(f"{PREFIX}/ui/tasks").raise_for_status().json() if t["title"] == DEMO_TITLE)
        task_path = f"{PREFIX}/ui/tasks/{task['id']}"
        account = "\0".join((device_origin, profile["userId"], profile["siteId"]))
        task_dir = f"no_backup/reports/{sha(account.encode())}/{sha(task['id'].encode())}"

        def entry():
            data = phone.stored_bytes(f"{task_dir}/report.json")
            return json.loads(data) if data else None

        def draft():
            return (entry() or {}).get("draft") or {}

        def verify_local_photos():
            photos = draft().get("photos", [])
            require(len(photos) == 2, "Expected exactly two local photos.")
            actual = {}
            for photo in photos:
                data = phone.stored_bytes(f"{task_dir}/{sha(photo['id'].encode())}.jpg")
                digest = sha(data)
                require(len(data) > 1000 and digest == photo["sha256"], "A local file is missing or its hash changed.")
                if photo["phase"] == "after":
                    with Image.open(BytesIO(data)) as imported:
                        pixel = imported.convert("RGB").getpixel((400, 300))
                        require(imported.size == (850, 630) and max(abs(a - b) for a, b in zip(pixel, (246, 182, 68))) < 15,
                                "The gallery did not return the expected local test image.")
                actual[photo["phase"]] = digest
            require(set(actual) == {"before", "after"} and len(set(actual.values())) == 2,
                    "The draft must contain two distinct photos for the same pair.")
            return actual

        try:
            # Prevent a leftover test session from crossing temporary backend instances.
            phone.launch()
            welcome = phone.find(lambda n: label(n) in {"Адрес сервера", "Профиль"} and n.get("enabled") == "true",
                                 "login or existing session")
            if label(welcome) == "Профиль":
                phone.tap(welcome)
                phone.click("Выйти")
                phone.find(lambda n: label(n) == "Выйти из FixRate?", "logout dialog")
                phone.click("Выйти")
                phone.text("Адрес сервера")
            phone.airplane(False)
            phone.type_field("Адрес сервера", device_origin)
            phone.type_field("Рабочая почта", email)
            phone.type_field("Пароль", password)
            phone.click("Войти")
            phone.click(DEMO_TITLE, 30)
            phone.text("Начать работу", 30)
            phone.airplane(True)
            print("PASS: режим полёта включён, активной сети нет", flush=True)
            phone.click("Начать работу")
            phone.scroll_to(lambda n: label(n) == "Снять фото", "camera button")
            take_camera_photo(phone)
            wait_for(lambda: len(draft().get("photos", [])) == 1, "camera image saved locally", 25)
            phone.text("Локальный черновик · 1 фото")

            phone.click("После работы")
            choose_gallery_photo(phone, fixture.name)
            wait_for(lambda: len(draft().get("photos", [])) == 2, "gallery image saved locally", 25)
            local = verify_local_photos()
            print("PASS: в офлайн-черновике два разных JPEG «до/после»", flush=True)

            checkbox = phone.scroll_to(
                lambda n: n.get("class") == "android.widget.CheckBox" and n.get("clickable") == "true",
                "required checklist item",
            )
            phone.tap(checkbox)
            wait_for(lambda: "done" in draft().get("answers", {}).values(), "checklist answer saved")
            phone.tap(phone.scroll_to(lambda n: label(n) == "Отправить инженеру", "submit button"))
            phone.click("Поставить в очередь")
            wait_for(lambda: draft().get("queued") and draft().get("submit"), "offline submission queued")
            before = phone.shell("pidof", APP)
            require(bool(before), "FixRate process was not running.")
            phone.shell("am", "force-stop", APP)
            require(not phone.shell("pidof", APP, optional=True), "The FixRate process did not stop.")
            phone.launch()
            after = phone.shell("pidof", APP)
            require(bool(after) and after != before, "FixRate did not cold-start a new process.")
            phone.click(DEMO_TITLE, 25)
            phone.text("Ожидает отправки инженеру")
            require(verify_local_photos() == local and draft().get("queued"), "The queue changed after the offline process restart.")
            untouched = observer.get(task_path).raise_for_status().json()
            require(untouched["task"]["state"] == "assigned" and untouched["execution"] is None, "The backend changed while Android was offline.")
            print("PASS: после полной остановки процесса черновик, оба файла и очередь сохранились; на сервере отчёта ещё нет", flush=True)

            phone.airplane(False)

            def submitted():
                bundle = observer.get(task_path).raise_for_status().json()
                return bundle if bundle["task"]["state"] == "submitted" else None

            result = wait_for(submitted, "background submission after reconnect", 100)
            report = result["execution"]
            photos = report["photos"]
            require(report["attemptNumber"] == 1 and len(photos) == 2 and len({p["id"] for p in photos}) == 2,
                    "The server has duplicate photos or an unexpected report attempt.")
            require(len({(p["viewKey"], p["checklistItemId"]) for p in photos}) == 1, "Photos are not paired by angle and checklist entry.")
            uploaded = {p["phase"]: sha(observer.get(f"{PREFIX}/photos/{p['id']}/content").raise_for_status().content) for p in photos}
            require(uploaded == local, "The server photos do not match the saved local bytes.")
            wait_for(lambda: entry() and not entry().get("draft"), "confirmed report removed from pending queue")
            print("PASS: автоматически отправлена одна попытка с двумя фото; SHA-256 каждого совпал, очередь пуста", flush=True)
        finally:
            phone.shell("am", "force-stop", APP, optional=True)
            phone.airplane(False)
            phone.shell("rm", "--", gallery_path, optional=True)
