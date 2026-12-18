"""Проверка «Актуальные заметки» и размытых сроков на ИЗОЛИРОВАННОЙ БД.

Что проверяем:
  * ручная отметка is_actual: PATCH false/true, фильтр actual=true в ленте;
  * снятие не удаляет заметку из истории и не зависит от ИИ/задач;
  * чужая заметка недоступна (403/404), в ленте её нет;
  * размытые сроки: точный, перенос через декабрь, примерный период
    («в начале января», «на следующей неделе»), открытое условие
    («после Нового года», «после согласования»);
  * «созвониться после Нового года» — задача, «созвонились» — факт;
  * исходная фраза и точность сохраняются, due_date не выдумывается;
  * повторный разбор не плодит дубли.

Рабочая БД не используется: временный SQLite, AI выключен (локальные
правила), watcher/seed выключены. Пароль генерируется случайно.
Запуск: python _verify_actual_fuzzy.py
"""
from __future__ import annotations

import os
import secrets
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent


def _prepare_isolated_env(tmp: Path) -> None:
    os.environ["FORTEON_DATABASE_URL"] = "sqlite:///" + (tmp / "test-actual-fuzzy.db").as_posix()
    os.environ["FORTEON_AI_ENABLED"] = "false"
    os.environ["FORTEON_AI_API_KEY"] = ""
    os.environ["FORTEON_NOTE_WATCHER"] = "false"
    os.environ["FORTEON_DEMO_SEED"] = "false"
    os.environ["FORTEON_DEBUG"] = "false"
    os.environ["FORTEON_LOGIN_MAX_ATTEMPTS"] = "100"
    os.environ["FORTEON_API_LIMIT_PER_MINUTE"] = "10000"


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="forteon-actual-fuzzy-"))
    _prepare_isolated_env(tmp)
    sys.path.insert(0, str(BACKEND_DIR))

    from fastapi.testclient import TestClient  # noqa: E402

    from app.db import session_scope  # noqa: E402
    from app.main import app  # noqa: E402
    from app.models import User  # noqa: E402
    from app.security import hash_password  # noqa: E402

    email = f"check-{secrets.token_hex(4)}@example.invalid"
    password = secrets.token_urlsafe(18)
    failed: list[str] = []

    def check(name: str, ok: bool, extra: str = "") -> None:
        print(f"[{'OK ' if ok else 'FAIL'}] {name} {extra}")
        if not ok:
            failed.append(name)

    with TestClient(app) as client:
        with session_scope() as db:
            db.add(User(email=email, password_hash=hash_password(password),
                        full_name="Check Manager", role="admin", is_active=True))
        login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        check("login", login.status_code == 200, str(login.status_code))
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        created = client.post("/api/v1/clients", headers=headers,
                              json={"name": "Проверка заметок", "type": "legal"})
        check("client create", created.status_code == 201, str(created.status_code))
        client_id = created.json()["id"]

        def make_note(body: str, note_date: str | None = None) -> dict:
            payload: dict = {"body": body, "run_ai": False}
            if note_date:
                payload["note_date"] = note_date
            res = client.post(f"/api/v1/clients/{client_id}/notes", headers=headers, json=payload)
            assert res.status_code == 201, res.text
            note = res.json()
            if note_date:
                patched = client.patch(f"/api/v1/notes/{note['id']}", headers=headers,
                                       json={"note_date": note_date})
                assert patched.status_code == 200, patched.text
            return note

        def tasks_of(note_id: str) -> list[dict]:
            return client.get(f"/api/v1/notes/{note_id}/tasks", headers=headers).json()

        # ---------- 1. Актуальные заметки (ручной список) ----------
        n1 = make_note("Позвонить клиенту завтра.", "2026-12-30")
        n2 = make_note("Отправить смету в начале января.", "2026-12-17")
        check("is_actual default false", n1.get("is_actual") is False, str(n1.get("is_actual")))
        check("default has no marked_at", n1.get("actual_marked_at") is None, str(n1.get("actual_marked_at")))

        feed_actual_default = client.get("/api/v1/notes/feed?limit=50&actual=true", headers=headers).json()["items"]
        check("new notes not in actual by default",
              all(i["id"] not in {n1["id"], n2["id"]} for i in feed_actual_default),
              f"count={len(feed_actual_default)}")

        # Явная отметка true — попадает в «Актуальные».
        on = client.patch(f"/api/v1/notes/{n1['id']}", headers=headers, json={"is_actual": True})
        check("patch is_actual true", on.status_code == 200 and on.json().get("is_actual") is True
              and on.json().get("actual_marked_at") is not None,
              f"{on.json().get('is_actual')} {on.json().get('actual_marked_at')}")
        feed_actual = client.get("/api/v1/notes/feed?limit=50&actual=true", headers=headers).json()["items"]
        ids_actual = {item["id"] for item in feed_actual}
        check("actual filter includes marked", n1["id"] in ids_actual, f"count={len(ids_actual)}")
        check("actual filter excludes unmarked", n2["id"] not in ids_actual)

        # Снятие убирает из «Актуальных», но не из истории.
        off = client.patch(f"/api/v1/notes/{n1['id']}", headers=headers, json={"is_actual": False})
        check("patch is_actual false", off.status_code == 200 and off.json().get("is_actual") is False,
              str(off.json().get("is_actual")))
        feed_all = client.get("/api/v1/notes/feed?limit=50", headers=headers).json()["items"]
        ids_all = {item["id"] for item in feed_all}
        check("history keeps unmarked note", n1["id"] in ids_all and n2["id"] in ids_all, str(len(ids_all)))
        feed_actual2 = client.get("/api/v1/notes/feed?limit=50&actual=true", headers=headers).json()["items"]
        check("actual filter excludes removed", n1["id"] not in {i["id"] for i in feed_actual2})

        # Повторное чтение (перезагрузка) сохраняет явную отметку.
        again = client.patch(f"/api/v1/notes/{n1['id']}", headers=headers, json={"is_actual": True})
        check("explicit mark restored", again.status_code == 200 and again.json().get("is_actual") is True)
        reloaded = client.get("/api/v1/notes/feed?limit=50", headers=headers).json()["items"]
        by_id = {i["id"]: i for i in reloaded}
        check("explicit flag survives reload", by_id[n1["id"]].get("is_actual") is True
              and by_id[n2["id"]].get("is_actual") is False)

        # Старая схема: is_actual=1 по умолчанию (actual_marked_at IS NULL).
        # Не угадываем и не переписываем: такая запись НЕ считается актуальной,
        # а значение в БД остаётся нетронутым массово.
        from app.db import session_scope as _scope
        from app.models import Note as _Note

        with _scope() as db:
            legacy = _Note(
                client_id=client_id,
                author_id=db.get(User, (db.query(User).filter(User.email == email).first()).id).id,
                body="Старая заметка со значением по умолчанию.",
                source_type="text",
                ai_status="skipped",
                is_actual=True,
                actual_marked_at=None,
            )
            db.add(legacy)
            db.flush()
            legacy_id = legacy.id
        feed_old = {i["id"]: i for i in client.get("/api/v1/notes/feed?limit=50", headers=headers).json()["items"]}
        check("legacy default not treated as actual", feed_old[legacy_id].get("is_actual") is False,
              str(feed_old[legacy_id].get("is_actual")))
        actual_old = client.get("/api/v1/notes/feed?limit=50&actual=true", headers=headers).json()["items"]
        check("legacy default absent in actual filter", legacy_id not in {i["id"] for i in actual_old})
        with _scope() as db:
            raw = db.get(_Note, legacy_id)
            check("legacy DB value not mass-rewritten", bool(raw.is_actual) is True,
                  str(raw.is_actual))
        # Явная отметка поверх старой строки сохраняется и включает её в список.
        fix = client.patch(f"/api/v1/notes/{legacy_id}", headers=headers, json={"is_actual": True})
        check("legacy can be marked explicitly", fix.status_code == 200
              and fix.json().get("is_actual") is True and fix.json().get("actual_marked_at") is not None)
        actual_old2 = client.get("/api/v1/notes/feed?limit=50&actual=true", headers=headers).json()["items"]
        check("legacy explicit mark included", legacy_id in {i["id"] for i in actual_old2})
        client.patch(f"/api/v1/notes/{legacy_id}", headers=headers, json={"is_actual": False})

        # Чужой пользователь не может менять отметку и не видит заметку.
        other_email = f"other-{secrets.token_hex(4)}@example.invalid"
        other_password = secrets.token_urlsafe(18)
        with session_scope() as db:
            db.add(User(email=other_email, password_hash=hash_password(other_password),
                        full_name="Other", role="manager", is_active=True))
        other_login = client.post("/api/v1/auth/login",
                                  json={"email": other_email, "password": other_password})
        other_headers = {"Authorization": f"Bearer {other_login.json()['access_token']}"}
        foreign_patch = client.patch(f"/api/v1/notes/{n1['id']}", headers=other_headers,
                                     json={"is_actual": False})
        check("foreign note blocked", foreign_patch.status_code in (403, 404),
              str(foreign_patch.status_code))
        foreign_feed = client.get("/api/v1/notes/feed?limit=50", headers=other_headers).json()["items"]
        check("foreign notes absent in feed", all(i["client_id"] != client_id for i in foreign_feed),
              str(len(foreign_feed)))

        # Флаг «Актуальна» не зависит от статуса задач: разбираем снятую заметку.
        client.post(f"/api/v1/notes/{n2['id']}/reprocess", headers=headers)
        t2 = tasks_of(n2["id"])
        after_ai = {i["id"]: i for i in client.get("/api/v1/notes/feed?limit=50", headers=headers).json()["items"]}
        check("ai does not reset actual flag", after_ai[n2["id"]].get("is_actual") is False,
              str(after_ai[n2["id"]].get("is_actual")))
        check("tasks created from unmarked note", len(t2) >= 1, str(len(t2)))

        # ---------- 2. Точный срок ----------
        n_exact = make_note("Позвонить клиенту до 25.12.2026.", "2026-12-17")
        client.post(f"/api/v1/notes/{n_exact['id']}/reprocess", headers=headers)
        t_exact = tasks_of(n_exact["id"])
        te = t_exact[0] if t_exact else {}
        check("exact due_date", te.get("due_date") == "2026-12-25", str(te.get("due_date")))
        check("exact precision", te.get("due_precision") == "exact", str(te.get("due_precision")))
        check("exact phrase saved", te.get("due_phrase") == "25.12.2026", str(te.get("due_phrase")))

        # ---------- 3. Перенос через декабрь ----------
        client.post(f"/api/v1/notes/{n1['id']}/reprocess", headers=headers)
        t1 = tasks_of(n1["id"])
        check("december shift due_date", len(t1) == 1 and t1[0].get("due_date") == "2026-12-31",
              str([t.get("due_date") for t in t1]))
        # повторный разбор не создаёт дубль
        client.post(f"/api/v1/notes/{n1['id']}/reprocess", headers=headers)
        check("no duplicate on reprocess", len(tasks_of(n1["id"])) == 1,
              str(len(tasks_of(n1["id"]))))

        # ---------- 4. Примерный период ----------
        t2_now = tasks_of(n2["id"])
        tt = t2_now[0] if t2_now else {}
        check("approx due_date is empty", tt.get("due_date") is None, str(tt.get("due_date")))
        check("approx precision", tt.get("due_precision") == "approx", str(tt.get("due_precision")))
        check("approx phrase saved", tt.get("due_phrase") == "в начале января", str(tt.get("due_phrase")))
        check("approx period bounds",
              tt.get("due_period_start") == "2027-01-01" and tt.get("due_period_end") == "2027-01-10",
              f"{tt.get('due_period_start')}..{tt.get('due_period_end')}")

        n_week = make_note("Согласовать график на следующей неделе.", "2026-12-17")
        client.post(f"/api/v1/notes/{n_week['id']}/reprocess", headers=headers)
        tw = tasks_of(n_week["id"])
        tw0 = tw[0] if tw else {}
        check("next week period",
              tw0.get("due_date") is None
              and tw0.get("due_phrase") == "на следующей неделе"
              and tw0.get("due_period_start") == "2026-12-21"
              and tw0.get("due_period_end") == "2026-12-27",
              f"{tw0.get('due_phrase')} {tw0.get('due_period_start')}..{tw0.get('due_period_end')}")

        # ---------- 5. Открытые ограничения ----------
        n_open = make_note("Созвониться после Нового года.", "2026-12-17")
        client.post(f"/api/v1/notes/{n_open['id']}/reprocess", headers=headers)
        to = tasks_of(n_open["id"])
        to0 = to[0] if to else {}
        check("open future action is task", len(to) == 1, str(len(to)))
        check("open due_date not invented", to0.get("due_date") is None, str(to0.get("due_date")))
        check("open precision", to0.get("due_precision") == "open", str(to0.get("due_precision")))
        check("open phrase saved", to0.get("due_phrase") == "после Нового года", str(to0.get("due_phrase")))
        check("open conditional", to0.get("conditional") is True, str(to0.get("conditional")))

        n_past = make_note("Созвонились после Нового года.", "2026-12-17")
        client.post(f"/api/v1/notes/{n_past['id']}/reprocess", headers=headers)
        tp = tasks_of(n_past["id"])
        check("past fact creates no task", len(tp) == 0, str([t.get("title") for t in tp]))
        past_status = client.get(f"/api/v1/notes/{n_past['id']}/ai-status", headers=headers).json()
        check("past fact recorded in history",
              any("созвонились" in (c.get("description") or "").lower()
                  for c in past_status.get("completed", [])),
              str(past_status.get("completed")))

        n_agree = make_note("Проверить оплату после согласования.", "2026-12-17")
        client.post(f"/api/v1/notes/{n_agree['id']}/reprocess", headers=headers)
        t_agree = tasks_of(n_agree["id"])
        ta0 = t_agree[0] if t_agree else {}
        check("after approval condition",
              ta0.get("due_precision") == "open" and ta0.get("due_date") is None
              and "после согласования" in (ta0.get("due_phrase") or ""),
              f"{ta0.get('due_precision')} {ta0.get('due_phrase')}")

        # Лента отдаёт поля размытого срока для интерфейса.
        feed = client.get("/api/v1/notes/feed?limit=50", headers=headers).json()["items"]
        feed_by_id = {i["id"]: i for i in feed}
        open_tasks = feed_by_id[n_open["id"]].get("tasks") or []
        check("feed exposes fuzzy fields",
              bool(open_tasks) and open_tasks[0].get("due_precision") == "open"
              and open_tasks[0].get("due_phrase") == "после Нового года",
              str(open_tasks[:1]))

    print("DB used:", os.environ["FORTEON_DATABASE_URL"])
    print("RESULT:", "OK" if not failed else f"FAILED: {failed}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
