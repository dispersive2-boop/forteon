"""Проверка редизайна и «Актуальных заметок» в браузере (изолированно).

Поднимает временный API (8091, временная БД с вымышленными данными) и
проверочную сборку фронтенда (.next-verify, порт 8082). Рабочие 8080/8081
не затрагиваются, сервисы не перезапускаются.

Приёмка 18.12.2026:
  * «Актуальные» — ручной список: новая заметка НЕ отмечена по умолчанию;
    явная отметка «Актуальна» -> чип «Актуальна» и «Снять отметку»;
    снятие -> «Актуальна» (кнопка); перезагрузка сохраняет; второй
    браузерный контекст видит ту же отметку (общая);
  * /login 1366/1920: фирменная панель с крупным телефоном (высота >= 380),
    пропорции 390/844, нет горизонтального скролла; 390px — форма без
    телефона; тёмная тема 1366/1920/390 без горизонтального скролла;
  * размытые сроки в ленте: «период:» / «условие:», без ложной просрочки;
  * /planner: один ряд периода, фильтры без дублей.

Запуск: python _verify_redesign_ui.py
"""
from __future__ import annotations

import os
import secrets
import subprocess
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
ROOT = BACKEND_DIR.parent
FRONTEND_DIR = ROOT / "frontend"
API_PORT = 8091
WEB_PORT = 8082
WEB = f"http://127.0.0.1:{WEB_PORT}"
API_REAL = "http://127.0.0.1:8081"


def _prepare_isolated_env(tmp: Path) -> None:
    os.environ["FORTEON_DATABASE_URL"] = "sqlite:///" + (tmp / "redesign-ui.db").as_posix()
    os.environ["FORTEON_AI_ENABLED"] = "false"
    os.environ["FORTEON_AI_API_KEY"] = ""
    os.environ["FORTEON_NOTE_WATCHER"] = "false"
    os.environ["FORTEON_DEMO_SEED"] = "false"
    os.environ["FORTEON_DEBUG"] = "false"
    os.environ["FORTEON_LOGIN_MAX_ATTEMPTS"] = "100"
    os.environ["FORTEON_API_LIMIT_PER_MINUTE"] = "10000"
    os.environ["FORTEON_CORS_ORIGINS"] = WEB


def _wait_server(url: str, timeout: float = 60.0) -> bool:
    import urllib.request

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status < 500:
                    return True
        except Exception:
            time.sleep(0.4)
    return False


def _route_api(context) -> None:
    context.route(API_REAL + "/**", lambda route: route.continue_(
        url=route.request.url.replace(API_REAL, f"http://127.0.0.1:{API_PORT}")
    ))


def _login_form(page, email: str, password: str) -> None:
    page.fill("#email", email)
    page.fill("#password", password)
    page.keyboard.press("Enter")


def _no_hscroll(page) -> bool:
    return bool(page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1"))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="forteon-redesign-ui-"))
    _prepare_isolated_env(tmp)
    sys.path.insert(0, str(BACKEND_DIR))

    failed: list[str] = []

    def check(name: str, ok: bool, extra: str = "") -> None:
        print(f"[{'OK ' if ok else 'FAIL'}] {name} {extra}")
        if not ok:
            failed.append(name)

    env = dict(os.environ)
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
         "--port", str(API_PORT), "--log-level", "warning"],
        cwd=str(BACKEND_DIR), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    web_env = dict(os.environ)
    web_env["FORTEON_NEXT_DIST_DIR"] = ".next-verify"
    next_bin = FRONTEND_DIR / "node_modules" / "next" / "dist" / "bin" / "next"
    web = subprocess.Popen(
        ["node", str(next_bin), "start", "-H", "127.0.0.1", "-p", str(WEB_PORT)],
        cwd=str(FRONTEND_DIR), env=web_env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        if not _wait_server(f"http://127.0.0.1:{API_PORT}/health"):
            print("API did not start")
            return 1
        if not _wait_server(f"{WEB}/login"):
            print("Web did not start")
            return 1

        from app.db import session_scope
        from app.models import User
        from app.security import hash_password

        email = f"ui-{secrets.token_hex(4)}@example.invalid"
        password = secrets.token_urlsafe(18)
        with session_scope() as db:
            db.add(User(email=email, password_hash=hash_password(password),
                        full_name="Проверка Интерфейса", role="admin", is_active=True))

        import httpx

        api = f"http://127.0.0.1:{API_PORT}/api/v1"
        today = date.today()
        with httpx.Client(base_url=api, timeout=20) as client:
            token = client.post("/auth/login", json={"email": email, "password": password}).json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}
            for name, body_text, shift in [
                ("ООО «Демо Один»", "Отправить смету в начале января.", 5),
                ("ООО «Демо Два»", "Созвониться после Нового года.", 6),
                ("ООО «Демо Три»", "Позвонить клиенту до 25.12.2026.", 0),
            ]:
                c = client.post("/clients", headers=headers, json={
                    "name": name, "type": "legal", "status": "active", "contacts": [],
                }).json()
                due = (today + timedelta(days=shift)).isoformat()
                note = client.post(f"/clients/{c['id']}/notes", headers=headers,
                                   json={"body": body_text, "run_ai": False, "note_date": due}).json()
                client.post(f"/notes/{note['id']}/reprocess", headers=headers)

        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)

            # ---------- /login 1366 ----------
            ctx = browser.new_context(viewport={"width": 1366, "height": 768})
            _route_api(ctx)
            page = ctx.new_page()
            page.goto(f"{WEB}/login", wait_until="domcontentloaded")
            page.wait_for_timeout(1000)
            metrics = page.evaluate("""() => ({
                docW: document.documentElement.scrollWidth,
                winW: window.innerWidth,
                docH: document.documentElement.scrollHeight,
                winH: window.innerHeight,
            })""")
            check("login 1366 no horizontal scroll", metrics["docW"] <= metrics["winW"] + 1, str(metrics))
            check("login 1366 fits without vertical scroll", metrics["docH"] <= metrics["winH"] + 2, str(metrics))
            phone = page.locator("img[src='/login-phone-demo.png']")
            check("login phone mockup visible", phone.count() == 1 and phone.first.is_visible())
            box = phone.first.bounding_box() or {}
            ratio = (box.get("width") or 0) / (box.get("height") or 1)
            check("phone proportions preserved", 0.44 <= ratio <= 0.49, f"ratio={ratio:.3f}")
            check("phone is large on 1366", (box.get("height") or 0) >= 380,
                  f"h={box.get('height')} w={box.get('width')}")
            panel_bg = page.locator("aside[aria-label='О ForteOn']").evaluate(
                "el => getComputedStyle(el).backgroundColor")
            check("brand panel is dark", panel_bg in ("rgb(15, 34, 51)",), panel_bg)
            check("kept heading text", page.locator("text=Работа с клиентами без хаоса").count() == 1)
            check("kept benefits text",
                  page.locator("text=Заметки сами превращаются в задачи и сроки").count() == 1)

            # Неверный пароль — ошибка, ввод не теряется.
            page.fill("#email", email)
            page.fill("#password", "wrong-password-123")
            page.keyboard.press("Enter")
            page.wait_for_timeout(1200)
            alert = page.locator("[role=alert]")
            check("wrong password shows error", alert.count() >= 1 and alert.first.is_visible())
            check("email kept after error", page.input_value("#email") == email)

            # Show/hide пароля.
            page.click("button[aria-controls=password]")
            check("password toggle to text", page.get_attribute("#password", "type") == "text")
            page.click("button[aria-controls=password]")
            check("password toggle back", page.get_attribute("#password", "type") == "password")

            # Успешный вход по Enter.
            page.fill("#password", password)
            page.keyboard.press("Enter")
            page.wait_for_url("**/today", timeout=20000)
            page.wait_for_timeout(1200)
            check("login by Enter redirects to /today", "/today" in page.url)

            # ---------- /notes: Актуальные (ручной список) ----------
            page.goto(f"{WEB}/notes", wait_until="domcontentloaded")
            page.wait_for_timeout(1400)
            page.locator("button", has_text="ООО «Демо Один»").first.click()
            page.wait_for_timeout(1200)
            card = page.locator("article", has_text="Отправить смету").first
            actual_btn = card.locator("button", has_text="Актуальна").first
            check("new note is not actual by default",
                  actual_btn.get_attribute("aria-pressed") == "false"
                  and card.locator("button", has_text="Снять отметку").count() == 0
                  and card.locator("span.rounded-full", has_text="Актуальна").count() == 0)
            check("fuzzy approx shown as period", card.locator("text=период:").count() >= 1,
                  card.inner_text()[:140].replace("\n", " | "))

            # Явная отметка «Актуальна».
            card.locator("button", has_text="Актуальна").click()
            page.wait_for_timeout(900)
            check("explicit mark shows chip",
                  card.locator("text=Актуальна").count() >= 1
                  and card.locator("button", has_text="Снять отметку").count() == 1)

            # Второй браузерный контекст (другое устройство) видит ту же отметку.
            ctx_b = browser.new_context(viewport={"width": 1366, "height": 768})
            _route_api(ctx_b)
            pb = ctx_b.new_page()
            pb.goto(f"{WEB}/login", wait_until="domcontentloaded")
            pb.wait_for_timeout(700)
            _login_form(pb, email, password)
            pb.wait_for_url("**/today", timeout=20000)
            pb.wait_for_timeout(800)
            pb.goto(f"{WEB}/notes", wait_until="domcontentloaded")
            pb.wait_for_timeout(1400)
            pb.locator("button", has_text="ООО «Демо Один»").first.click()
            pb.wait_for_timeout(1200)
            card_b = pb.locator("article", has_text="Отправить смету").first
            check("second context sees shared mark",
                  card_b.locator("button", has_text="Снять отметку").count() == 1)
            pb.close()
            ctx_b.close()

            # Перезагрузка — отметка сохранилась.
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(1400)
            page.locator("button", has_text="ООО «Демо Один»").first.click()
            page.wait_for_timeout(1200)
            card = page.locator("article", has_text="Отправить смету").first
            check("mark persists after reload",
                  card.locator("button", has_text="Снять отметку").count() == 1)

            # Снятие отметки.
            card.locator("button", has_text="Снять отметку").click()
            page.wait_for_timeout(900)
            check("after unmark no chip and button back",
                  card.locator("span.rounded-full", has_text="Актуальна").count() == 0
                  and card.locator("button", has_text="Актуальна").first.get_attribute("aria-pressed") == "false")

            # Фильтр «Актуальные» скрывает немаркированную заметку.
            filter_group = page.get_by_role("group", name="Фильтр заметок")
            filter_group.get_by_role("button", name="Актуальные", exact=True).click()
            page.wait_for_timeout(1400)
            check("actual filter hides unmarked",
                  page.locator("article", has_text="Отправить смету").count() == 0)
            filter_group.get_by_role("button", name="Все", exact=True).click()
            page.wait_for_timeout(1400)
            check("all filter returns unmarked",
                  page.locator("article", has_text="Отправить смету").count() == 1,
                  str(page.locator("article").count()))

            # Возвращаем отметку обратно.
            page.locator("article", has_text="Отправить смету").first.locator(
                "button", has_text="Актуальна").click()
            page.wait_for_timeout(800)
            check("mark back to actual",
                  page.locator("article", has_text="Отправить смету").first.locator(
                      "button", has_text="Снять отметку").count() == 1)

            # Открытый термин «после Нового года» у второго клиента: условие, не просрочка.
            page.locator("button", has_text="ООО «Демо Два»").first.click()
            page.wait_for_timeout(1200)
            card2 = page.locator("article", has_text="Созвониться после").first
            check("fuzzy open shown as condition", card2.locator("text=условие:").count() >= 1,
                  card2.inner_text()[:160].replace("\n", " | "))
            check("fuzzy open not overdue", card2.locator("text=просрочено").count() == 0
                  and card2.locator("text=Просрочено").count() == 0)

            # ---------- /planner ----------
            page.goto(f"{WEB}/planner", wait_until="domcontentloaded")
            page.wait_for_timeout(1400)
            check("planner filters closed initially",
                  page.locator("#planner-filters").count() == 0)
            page.locator("button", has_text="Фильтры").first.click()
            page.wait_for_timeout(400)
            check("planner filters panel opens", page.locator("#planner-filters").count() == 1)
            selects = page.locator("#planner-filters select").count()
            check("filters not duplicated", selects == 4, str(selects))
            check("planner 1366 no horizontal scroll", _no_hscroll(page))
            ctx.close()

            # ---------- /login 1920 и тёмная тема 1366/1920 ----------
            for width, height, suffix in ((1920, 1080, "1920"), (1366, 768, "1366")):
                dctx = browser.new_context(viewport={"width": width, "height": height})
                _route_api(dctx)
                dp = dctx.new_page()
                dp.add_init_script("try{localStorage.setItem('forteon.theme','dark')}catch(e){}")
                dp.goto(f"{WEB}/login", wait_until="domcontentloaded")
                dp.wait_for_timeout(1000)
                check(f"login dark {suffix} no horizontal scroll", _no_hscroll(dp))
                theme = dp.evaluate("() => document.documentElement.dataset.theme || ''")
                check(f"login dark {suffix} theme applied", theme == "dark", theme)
                dbox = dp.locator("img[src='/login-phone-demo.png']").first.bounding_box() or {}
                check(f"login dark {suffix} phone visible", (dbox.get("height") or 0) >= 380,
                      f"h={dbox.get('height')}")
                form_bg = dp.locator("section[aria-labelledby=login-title]").evaluate(
                    "el => getComputedStyle(el).backgroundColor")
                check(f"login dark {suffix} form is dark surface", form_bg == "rgb(22, 35, 47)", form_bg)
                dctx.close()

            # ---------- /login 1920 светлая ----------
            lctx = browser.new_context(viewport={"width": 1920, "height": 1080})
            _route_api(lctx)
            lp = lctx.new_page()
            lp.goto(f"{WEB}/login", wait_until="domcontentloaded")
            lp.wait_for_timeout(900)
            check("login 1920 no horizontal scroll", _no_hscroll(lp))
            lb = lp.locator("img[src='/login-phone-demo.png']").first.bounding_box() or {}
            check("login 1920 phone large", (lb.get("height") or 0) >= 380, f"h={lb.get('height')}")
            lctx.close()

            # ---------- 390px ----------
            mctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            _route_api(mctx)
            mp = mctx.new_page()
            mp.goto(f"{WEB}/login", wait_until="domcontentloaded")
            mp.wait_for_timeout(900)
            check("login 390 no horizontal scroll", _no_hscroll(mp))
            check("login 390 phone hidden (mobile layout kept)",
                  mp.locator("img[src='/login-phone-demo.png']").count() == 0
                  or not mp.locator("img[src='/login-phone-demo.png']").first.is_visible())
            mp.fill("#email", email)
            mp.fill("#password", password)
            mp.click("button[type=submit]")
            mp.wait_for_url("**/today", timeout=20000)
            mp.wait_for_timeout(1000)
            mp.goto(f"{WEB}/notes", wait_until="domcontentloaded")
            mp.wait_for_timeout(1200)
            mp.locator("button", has_text="Смотреть ленту заметок").click()
            mp.wait_for_timeout(1000)
            check("notes 390 no horizontal scroll", _no_hscroll(mp))
            check("notes 390 actual filter visible",
                  mp.get_by_role("group", name="Фильтр заметок").get_by_role(
                      "button", name="Актуальные", exact=True).is_visible())
            mobile_cards = mp.locator("article").count()
            check("notes 390 feed renders", mobile_cards >= 1, str(mobile_cards))
            if mobile_cards:
                # Заметка «Демо Один» уже отмечена в первом контексте — видна общая отметка.
                marked_mobile = mp.locator("article", has_text="Отправить смету").first
                check("notes 390 shared mark visible",
                      marked_mobile.locator("button", has_text="Снять отметку").count() == 1)
                marked_mobile.locator("button", has_text="Снять отметку").click()
                mp.wait_for_timeout(800)
                check("notes 390 toggle works",
                      marked_mobile.locator("button", has_text="Актуальна").count() == 1)
                marked_mobile.locator("button", has_text="Актуальна").click()
                mp.wait_for_timeout(800)
                check("notes 390 mark back works",
                      marked_mobile.locator("button", has_text="Снять отметку").count() == 1)
            mctx.close()

            # ---------- 390px тёмная тема ----------
            d390 = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            _route_api(d390)
            dmp = d390.new_page()
            dmp.add_init_script("try{localStorage.setItem('forteon.theme','dark')}catch(e){}")
            dmp.goto(f"{WEB}/login", wait_until="domcontentloaded")
            dmp.wait_for_timeout(900)
            check("login dark 390 no horizontal scroll", _no_hscroll(dmp))
            # На 390 левая панель скрыта (hidden lg:flex), поэтому берём надпись
            # из видимой формы: у скрытого сайдбарного варианта цвет #F4F7FB.
            word_color = dmp.locator(
                "section[aria-labelledby='login-title'] .forteon-wordmark span"
            ).first.evaluate("el => getComputedStyle(el).color")
            check("login dark 390 wordmark readable", word_color == "rgb(240, 245, 248)", word_color)
            d390.close()
            browser.close()

    finally:
        for proc in (web, server):
            if os.name == "nt" and proc.pid:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()

    print("DB used:", os.environ["FORTEON_DATABASE_URL"])
    print("RESULT:", "OK" if not failed else f"FAILED: {failed}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
