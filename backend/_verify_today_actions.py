"""Проверка быстрых действий «Сегодня» на ИЗОЛИРОВАННОЙ временной БД.

Что проверяем (этап 2):
  * «Готово» (complete) и отмена (reopen);
  * «Перенести» (reschedule) на дату и возврат на сегодня;
  * «Жду до…» (waiting) и снятие ожидания (null);
  * повторный клик не создаёт дублей и не ломает состояние;
  * без токена — 401, чужая задача — 403/404 (права не обходятся).

Рабочая БД не используется: временный файл SQLite, AI отключён,
watcher и seed выключены. Пароль генерируется случайно и в код не пишется.
Запуск:  python _verify_today_actions.py
"""
from __future__ import annotations

import os
import secrets
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent


def _prepare_isolated_env(tmp: Path) -> None:
    os.environ["FORTEON_DATABASE_URL"] = "sqlite:///" + (tmp / "test-today-actions.db").as_posix()
    os.environ["FORTEON_AI_ENABLED"] = "false"
    os.environ["FORTEON_AI_API_KEY"] = ""
    os.environ["FORTEON_NOTE_WATCHER"] = "false"
    os.environ["FORTEON_DEMO_SEED"] = "false"
    os.environ["FORTEON_DEBUG"] = "false"
    os.environ["FORTEON_LOGIN_MAX_ATTEMPTS"] = "100"
    os.environ["FORTEON_API_LIMIT_PER_MINUTE"] = "10000"


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="forteon-today-actions-"))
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
        # 1. Доступ: без токена — 401.
        anon = client.get("/api/v1/tasks/today")
        check("anon blocked", anon.status_code == 401, str(anon.status_code))

        # 2. Тестовый пользователь только в изолированной БД.
        with session_scope() as db:
            db.add(User(email=email, password_hash=hash_password(password),
                        full_name="Check User", role="admin", is_active=True))
        login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        check("login", login.status_code == 200, str(login.status_code))
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        # 3. Тестовый клиент и заметка -> задача через разбор.
        created = client.post("/api/v1/clients", headers=headers,
                              json={"name": "Проверка действий", "type": "legal"})
        check("client create", created.status_code == 201, str(created.status_code))
        client_id = created.json()["id"]

        note = client.post(f"/api/v1/clients/{client_id}/notes", headers=headers,
                           json={"body": "Позвонить клиенту сегодня.", "run_ai": False})
        check("note create", note.status_code == 201, str(note.status_code))
        note_id = note.json()["id"]
        rep = client.post(f"/api/v1/notes/{note_id}/reprocess", headers=headers)
        check("reprocess", rep.status_code == 200, str(rep.status_code))
        tasks = client.get(f"/api/v1/notes/{note_id}/tasks", headers=headers).json()
        check("task extracted", len(tasks) == 1, str(len(tasks)))
        if not tasks:
            print("RESULT: FAILED: no task")
            return 1
        task_id = tasks[0]["id"]
        today = date.today()
        tomorrow = (today + timedelta(days=1)).isoformat()

        # 4. «Готово» и отмена.
        done = client.post(f"/api/v1/tasks/{task_id}/complete", headers=headers,
                           json={"result_note": "созвонились"})
        check("complete", done.status_code == 200 and done.json().get("status") == "done",
              str(done.status_code))
        done2 = client.post(f"/api/v1/tasks/{task_id}/complete", headers=headers,
                            json={"result_note": "повторный клик"})
        check("repeat complete idempotent",
              done2.status_code == 200 and done2.json().get("status") == "done",
              str(done2.status_code))
        tasks_after = client.get(f"/api/v1/notes/{note_id}/tasks", headers=headers).json()
        check("no duplicate tasks", len(tasks_after) == 1, str(len(tasks_after)))
        reopened = client.post(f"/api/v1/tasks/{task_id}/reopen", headers=headers)
        check("undo complete (reopen)",
              reopened.status_code == 200 and reopened.json().get("status") == "open",
              str(reopened.status_code))

        # 5. «Перенести» на завтра и обратно на сегодня.
        resched = client.post(f"/api/v1/tasks/{task_id}/reschedule", headers=headers,
                              json={"due_date": tomorrow, "due_at": None, "reason": "завтра"})
        check("reschedule tomorrow",
              resched.status_code == 200 and resched.json().get("due_date") == tomorrow,
              str(resched.json().get("due_date")))
        today_list = client.get("/api/v1/tasks/today", headers=headers).json()
        ids_today = {t["id"] for t in today_list.get("items", [])}
        check("tomorrow task not in today", task_id not in ids_today)

        back = client.post(f"/api/v1/tasks/{task_id}/reschedule", headers=headers,
                           json={"due_date": today.isoformat(), "due_at": None, "reason": "сегодня"})
        check("reschedule back today",
              back.status_code == 200 and back.json().get("due_date") == today.isoformat(),
              str(back.json().get("due_date")))
        today_list2 = client.get("/api/v1/tasks/today", headers=headers).json()
        check("task back in today",
              task_id in {t["id"] for t in today_list2.get("items", [])})

        # 6. «Жду до…» и снятие.
        waiting_date = (today + timedelta(days=5)).isoformat()
        waited = client.post(f"/api/v1/tasks/{task_id}/waiting", headers=headers,
                             json={"waiting_until": waiting_date})
        body = waited.json()
        check("waiting set",
              waited.status_code == 200
              and body.get("waiting_until") == waiting_date
              and body.get("event_kind") == "waiting",
              f"{waited.status_code} {body.get('waiting_until')} {body.get('event_kind')}")
        check("waiting keeps due_date", body.get("due_date") == today.isoformat(),
              str(body.get("due_date")))

        cleared = client.post(f"/api/v1/tasks/{task_id}/waiting", headers=headers,
                              json={"waiting_until": None})
        check("waiting cleared",
              cleared.status_code == 200 and cleared.json().get("waiting_until") is None,
              str(cleared.json().get("waiting_until")))
        check("waiting cleared leaves waiting filter",
              cleared.json().get("event_kind") != "waiting",
              str(cleared.json().get("event_kind")))

        # 7. Чужой пользователь не может менять задачу.
        other_email = f"other-{secrets.token_hex(4)}@example.invalid"
        other_password = secrets.token_urlsafe(18)
        with session_scope() as db:
            db.add(User(email=other_email, password_hash=hash_password(other_password),
                        full_name="Other", role="manager", is_active=True))
        other_login = client.post("/api/v1/auth/login",
                                  json={"email": other_email, "password": other_password})
        other_headers = {"Authorization": f"Bearer {other_login.json()['access_token']}"}
        forbidden = client.post(f"/api/v1/tasks/{task_id}/waiting", headers=other_headers,
                                json={"waiting_until": waiting_date})
        check("foreign task blocked", forbidden.status_code in (403, 404),
              str(forbidden.status_code))

    print("DB used:", os.environ["FORTEON_DATABASE_URL"])
    print("RESULT:", "OK" if not failed else f"FAILED: {failed}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
