"""Проверка интерфейса в браузере на ИЗОЛИРОВАННЫХ данных.

Поднимает отдельный API на временной SQLite (порт 8091), а браузер
перенаправляет запросы с рабочего 8081 на тестовый 8091. Рабочая БД и
рабочий API не затрагиваются. Фронтенд берётся собранный (127.0.0.1:8080).

Проверяем:
  * «Сегодня»: Готово, Перенести (завтра), Жду до…, отмена (undo);
  * ошибка сохранения показывается, данные не пропадают;
  * узкий экран 390px: вторичные действия видны без наведения, нет
    горизонтальной прокрутки;
  * палитра поиска: открывается с клавиатуры, пустое поле — недавние,
    «Договор № …» с типом и объектом, Enter открывает договор, Esc закрывает;
  * возврат в список клиентов: тот же запрос, фильтр и прокрутка;
  * чужие клиенты в поиске не показываются.

Пароль генерируется случайно и в код не записывается.
Запуск:  python _verify_ui_local.py
"""
from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
API_PORT = 8091
WEB = "http://127.0.0.1:8080"
API_REAL = "http://127.0.0.1:8081"


def _prepare_isolated_env(tmp: Path) -> None:
    os.environ["FORTEON_DATABASE_URL"] = "sqlite:///" + (tmp / "ui-test.db").as_posix()
    os.environ["FORTEON_AI_ENABLED"] = "false"
    os.environ["FORTEON_AI_API_KEY"] = ""
    os.environ["FORTEON_NOTE_WATCHER"] = "false"
    os.environ["FORTEON_DEMO_SEED"] = "false"
    os.environ["FORTEON_DEBUG"] = "false"
    os.environ["FORTEON_LOGIN_MAX_ATTEMPTS"] = "100"
    os.environ["FORTEON_API_LIMIT_PER_MINUTE"] = "10000"
    os.environ["FORTEON_CORS_ORIGINS"] = WEB


def _wait_server(url: str, timeout: float = 40.0) -> bool:
    import urllib.request

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return True
        except Exception:
            time.sleep(0.4)
    return False


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="forteon-ui-"))
    _prepare_isolated_env(tmp)
    sys.path.insert(0, str(BACKEND_DIR))

    failed: list[str] = []

    def check(name: str, ok: bool, extra: str = "") -> None:
        print(f"[{'OK ' if ok else 'FAIL'}] {name} {extra}")
        if not ok:
            failed.append(name)

    # 1. Отдельный API на временной БД — в подпроцессе.
    env = dict(os.environ)
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
         "--port", str(API_PORT), "--log-level", "warning"],
        cwd=str(BACKEND_DIR), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        if not _wait_server(f"http://127.0.0.1:{API_PORT}/health"):
            print("RESULT: FAILED: test API did not start")
            return 1

        # 2. Данные в изолированной БД.
        from app.db import session_scope
        from app.models import User
        from app.security import hash_password

        email = f"ui-{secrets.token_hex(4)}@example.invalid"
        password = secrets.token_urlsafe(18)
        other_email = f"other-{secrets.token_hex(4)}@example.invalid"
        other_password = secrets.token_urlsafe(18)
        with session_scope() as db:
            # Менеджер, не админ: проверяем, что чужие клиенты не видны
            # и в интерфейсе (границы доступа не менялись).
            db.add(User(email=email, password_hash=hash_password(password),
                        full_name="Проверка Интерфейса", role="manager", is_active=True))
            db.add(User(email=other_email, password_hash=hash_password(other_password),
                        full_name="Чужой Менеджер", role="manager", is_active=True))

        import httpx

        api = f"http://127.0.0.1:{API_PORT}/api/v1"
        with httpx.Client(base_url=api, timeout=20) as client:
            login = client.post("/auth/login", json={"email": email, "password": password})
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

            main_client = client.post("/clients", headers=headers, json={
                "name": "Альфа-Строй Проверка", "type": "legal",
                "contacts": [{"name": "Иван Петров", "phone": "+7 (912) 345-67-89"}],
            }).json()
            client_id = main_client["id"]
            project = client.post(f"/clients/{client_id}/projects", headers=headers,
                                  json={"name": "Объект Северный Проверка"}).json()
            contract = client.post(f"/clients/{client_id}/contracts", headers=headers,
                                   json={"number": "123/2026", "project_id": project["id"]}).json()
            for i in range(25):
                client.post("/clients", headers=headers, json={
                    "name": f"Проверка клиент {i + 1}", "type": "legal", "status": "active",
                })
            note = client.post(f"/clients/{client_id}/notes", headers=headers,
                               json={"body": "Позвонить клиенту сегодня.", "run_ai": False}).json()
            client.post(f"/notes/{note['id']}/reprocess", headers=headers)

            other_login = client.post("/auth/login",
                                      json={"email": other_email, "password": other_password}).json()
            other_headers = {"Authorization": f"Bearer {other_login['access_token']}"}
            client.post("/clients", headers=other_headers, json={
                "name": "Чужой Секретный Клиент", "type": "legal"})

        # 3. Браузер: всё, что идёт на рабочий 8081, уходит на тестовый 8091.
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900})
            context.route(API_REAL + "/**", lambda route: route.continue_(
                url=route.request.url.replace(API_REAL, f"http://127.0.0.1:{API_PORT}")
            ))
            page = context.new_page()

            page.goto(f"{WEB}/login", wait_until="domcontentloaded")
            page.fill("#email", email)
            page.fill("#password", password)
            page.click("button[type=submit]")
            page.wait_for_url("**/today", timeout=20000)
            check("login -> /today", page.url.endswith("/today"), page.url)

            page.wait_for_selector("button[aria-label^='Готово: ']", timeout=20000)
            check("today task row present", page.locator("button[aria-label^='Готово: ']").count() >= 1)

            # Вторичные действия видны без наведения (десктоп).
            check("move action visible", page.get_by_role("button", name="Перенести").first.is_visible())
            check("waiting action visible", page.get_by_role("button", name="Жду до…").first.is_visible())

            # «Жду до…» + отмена.
            page.get_by_role("button", name="Жду до…").first.click()
            wait_date = (date.today() + timedelta(days=5)).isoformat()
            page.fill("input[aria-label='Жду до даты']", wait_date)
            page.locator("button", has_text="Жду до").last.click()
            badge = page.locator("span", has_text=re.compile(r"жду до", re.IGNORECASE))
            badge.first.wait_for(timeout=15000)
            check("waiting badge shown", badge.count() >= 1)
            page.get_by_role("button", name="Отменить").click()
            badge.first.wait_for(state="detached", timeout=15000)
            check("undo waiting cleared", badge.count() == 0)

            # «Перенести» на завтра + отмена.
            page.get_by_role("button", name="Перенести").first.click()
            page.get_by_role("button", name="Завтра").first.click()
            page.wait_for_selector("text=Задача перенесена", timeout=15000)
            check("reschedule toast", page.locator("text=Задача перенесена").count() == 1)
            page.wait_for_timeout(600)
            check("task moved out of today", page.locator("button[aria-label^='Готово: ']").count() == 0)
            page.get_by_role("button", name="Отменить").click()
            page.wait_for_selector("button[aria-label^='Готово: ']", timeout=15000)
            check("undo reschedule returned task", page.locator("button[aria-label^='Готово: ']").count() == 1)

            # «Готово» + отмена.
            page.locator("button[aria-label^='Готово: ']").first.click()
            page.wait_for_selector("text=Задача закрыта", timeout=15000)
            check("complete toast", page.locator("text=Задача закрыта").count() == 1)
            page.get_by_role("button", name="Отменить").click()
            page.wait_for_selector("button[aria-label^='Готово: ']", timeout=15000)
            check("undo complete returned task", page.locator("button[aria-label^='Готово: ']").count() == 1)

            # Повторный клик не должен ломать строку (защита in-flight на клиенте).
            page.locator("button[aria-label^='Готово: ']").first.click()
            page.wait_for_selector("text=Задача закрыта", timeout=15000)
            page.get_by_role("button", name="Отменить").click()
            page.wait_for_selector("button[aria-label^='Готово: ']", timeout=15000)

            # 4. Поиск с клавиатуры.
            page.keyboard.press("/")
            page.wait_for_selector("input[aria-label='Поиск по CRM']", timeout=10000)
            check("palette opens by /", page.locator("input[aria-label='Поиск по CRM']").is_visible())

            # Пустое поле — недавние (3–5) из своих записей.
            page.wait_for_selector("text=Недавние объекты", timeout=15000)
            dialog_text = page.locator("div[role='dialog']").inner_text()
            recent_hints = page.locator("div[role='dialog'] button span.mt-0\\.5")
            recent_count = recent_hints.count()
            check("recent list 3..5", 3 <= recent_count <= 5, str(recent_count))
            check("recent excludes foreign", "Чужой Секретный" not in dialog_text)

            # Запрос: договор.
            page.fill("input[aria-label='Поиск по CRM']", "123/2026")
            page.wait_for_selector("text=Договор № 123/2026", timeout=15000)
            first_row = page.locator("div[role='dialog'] button", has_text="Договор № 123/2026").first
            hint = first_row.inner_text()
            check("contract row has type and object",
                  "Договор" in hint and "Объект Северный Проверка" in hint, hint.replace("\n", " | "))

            # Esc закрывает палитру.
            page.keyboard.press("Escape")
            page.wait_for_selector("input[aria-label='Поиск по CRM']", state="detached", timeout=10000)
            check("palette closes by Esc", page.locator("input[aria-label='Поиск по CRM']").count() == 0)

            # Повторное открытие сохраняет запрос.
            page.keyboard.press("Control+k")
            page.wait_for_selector("input[aria-label='Поиск по CRM']", timeout=10000)
            check("palette restores query",
                  page.input_value("input[aria-label='Поиск по CRM']") == "123/2026",
                  page.input_value("input[aria-label='Поиск по CRM']"))
            page.wait_for_selector("text=Договор № 123/2026", timeout=15000)

            # Enter по выделенному результату открывает договор.
            # Навигация клиентская (SPA), поэтому ждём появления якоря
            # в адресе, а не события load.
            page.locator("input[aria-label='Поиск по CRM']").focus()
            page.keyboard.press("Enter")
            try:
                page.wait_for_function(
                    "(frag) => location.hash.includes(frag)",
                    arg=f"contract-{contract['id']}",
                    timeout=15000,
                )
            except Exception:
                print("DEBUG url after Enter:", page.url)
                print("DEBUG active:", page.evaluate(
                    "() => ({tag: document.activeElement?.tagName, aria: document.activeElement?.getAttribute('aria-label'), text: document.activeElement?.textContent?.slice(0,80)})"))
            check("enter opens contract anchor",
                  f"#contract-{contract['id']}" in page.url, page.url)
            page.wait_for_timeout(1200)
            page.wait_for_timeout(500)
            contract_visible = page.evaluate(
                "(id) => { const el = document.getElementById(id); if (!el) return false;"
                " const r = el.getBoundingClientRect(); return r.top >= -50 && r.top < window.innerHeight; }",
                f"contract-{contract['id']}",
            )
            check("contract anchor scrolled into view", bool(contract_visible))

            # 5. Возврат в список клиентов: тот же запрос, фильтр, прокрутка.
            page.goto(f"{WEB}/clients", wait_until="domcontentloaded")
            page.fill("#client-search", "Проверка")
            page.select_option("select[aria-label='Статус клиента']", "active")
            page.wait_for_timeout(700)
            page.evaluate("window.scrollTo(0, 400)")
            page.wait_for_timeout(400)
            before_scroll = page.evaluate("window.scrollY")
            card_href = page.evaluate(
                "() => document.querySelector(\"a[href^='/clients/']\")?.getAttribute('href')"
            )
            check("client card link found", bool(card_href), str(card_href))
            # Переход напрямую (без авто-прокрутки Playwright к ссылке),
            # чтобы позиция прокрутки не сбилась перед сохранением.
            page.goto(f"{WEB}{card_href}", wait_until="domcontentloaded")
            page.wait_for_timeout(500)
            page.go_back()
            page.wait_for_selector("#client-search", timeout=15000)
            page.wait_for_timeout(1200)
            after_query = page.input_value("#client-search")
            after_status = page.eval_on_selector("select[aria-label='Статус клиента']", "el => el.value")
            after_scroll = page.evaluate("window.scrollY")
            check("query restored", after_query == "Проверка", after_query)
            check("status filter restored", after_status == "active", after_status)
            check("scroll restored", abs(after_scroll - before_scroll) <= 20,
                  f"{before_scroll} -> {after_scroll}")

            # 6. Чужие результаты не показываются.
            page.keyboard.press("Control+k")
            page.wait_for_selector("input[aria-label='Поиск по CRM']", timeout=10000)
            page.fill("input[aria-label='Поиск по CRM']", "Чужой Секретный")
            page.wait_for_timeout(900)
            dialog_text = page.locator("div[role='dialog']").inner_text()
            check("foreign client hidden in search", "Чужой Секретный" not in dialog_text)
            page.keyboard.press("Escape")

            # 7. Узкий экран 390px.
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto(f"{WEB}/today", wait_until="domcontentloaded")
            page.wait_for_selector("button[aria-label^='Готово: ']", timeout=20000)
            check("narrow: complete visible",
                  page.locator("button[aria-label^='Готово: ']").first.is_visible())
            check("narrow: move visible without hover",
                  page.get_by_role("button", name="Перенести").first.is_visible())
            check("narrow: waiting visible without hover",
                  page.get_by_role("button", name="Жду до…").first.is_visible())
            overflow = page.evaluate(
                "() => ({ sw: document.documentElement.scrollWidth, iw: window.innerWidth })"
            )
            check("narrow: no horizontal overflow", overflow["sw"] <= overflow["iw"] + 1, str(overflow))

            # Палитра на узком экране: открывается и помещается.
            page.keyboard.press("Control+k")
            page.wait_for_selector("input[aria-label='Поиск по CRM']", timeout=10000)
            box = page.locator("div[role='dialog']").bounding_box()
            check("narrow: palette fits width", bool(box) and box["width"] <= 390, str(box))
            page.keyboard.press("Escape")

            # 8. Ошибка сохранения: имитируем сбой /tasks/*/waiting и проверяем,
            # что ошибка показана, а строка и данные остались на месте.
            page.set_viewport_size({"width": 1280, "height": 900})
            page.goto(f"{WEB}/today", wait_until="domcontentloaded")
            page.wait_for_selector("button[aria-label^='Готово: ']", timeout=20000)

            def fail_waiting(route):
                route.fulfill(status=500, content_type="application/json",
                              body=json.dumps({"detail": {"code": "test", "message": "Сбой сохранения (проверка)"}}))

            context.route("**/tasks/*/waiting", fail_waiting)
            page.get_by_role("button", name="Жду до…").first.click()
            page.fill("input[aria-label='Жду до даты']", wait_date)
            page.locator("button", has_text="Жду до").last.click()
            page.wait_for_selector("text=Сбой сохранения", timeout=15000)
            check("error shown in row", page.locator("text=Сбой сохранения").count() >= 1)
            check("row data kept after error",
                  page.locator("button[aria-label^='Готово: ']").count() >= 1)
            context.unroute("**/tasks/*/waiting")

            context.close()
            browser.close()

    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()

    print("DB used:", os.environ["FORTEON_DATABASE_URL"])
    print("RESULT:", "OK" if not failed else f"FAILED: {failed}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
