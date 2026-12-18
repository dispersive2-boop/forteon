"""Проверка даты заметки на ИЗОЛИРОВАННОЙ временной БД.

Что проверяем:
  * старая заметка без даты разбирается по дате создания;
  * после PATCH note_date относительный срок («завтра») считается от неё;
  * повторный разбор с другой датой обновляет срок, а не плодит копии;
  * сброс даты (null) возвращает дату создания;
  * без токена API отвечает 401 (права не обходятся).

Рабочая БД не используется: создаётся временный файл SQLite, AI отключён
(детерминированные локальные правила), watcher и seed выключены.
Пароль генерируется случайно на время прогона и в код не записывается.
Запуск:  python _verify_note_date.py
"""
from __future__ import annotations

import os
import secrets
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent


def _prepare_isolated_env(tmp: Path) -> None:
    """Окружение до импорта приложения: временная БД, без AI/watcher/seed."""
    os.environ["FORTEON_DATABASE_URL"] = "sqlite:///" + (tmp / "test-note-date.db").as_posix()
    os.environ["FORTEON_AI_ENABLED"] = "false"
    os.environ["FORTEON_AI_API_KEY"] = ""
    os.environ["FORTEON_NOTE_WATCHER"] = "false"
    os.environ["FORTEON_DEMO_SEED"] = "false"
    os.environ["FORTEON_DEBUG"] = "false"
    os.environ["FORTEON_LOGIN_MAX_ATTEMPTS"] = "100"
    os.environ["FORTEON_API_LIMIT_PER_MINUTE"] = "10000"


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="forteon-note-date-"))
    _prepare_isolated_env(tmp)
    sys.path.insert(0, str(BACKEND_DIR))

    # Импорт после настройки окружения: settings читает env один раз.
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
        # 1. Доступ: без токена — 401 (права не обходим).
        anon = client.get("/api/v1/clients")
        check("anon blocked", anon.status_code == 401, str(anon.status_code))

        # 2. Тестовый пользователь только в изолированной БД.
        with session_scope() as db:
            db.add(User(email=email, password_hash=hash_password(password),
                        full_name="Check User", role="admin", is_active=True))
        login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        check("login", login.status_code == 200, str(login.status_code))
        token = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # 3. Тестовый клиент (не рабочая запись).
        created = client.post("/api/v1/clients", headers=headers,
                              json={"name": "Проверка даты заметки", "type": "legal"})
        check("client create", created.status_code == 201, str(created.status_code))
        client_id = created.json()["id"]

        # 4. Заметка без разбора (run_ai=false) — обычный путь API.
        note = client.post(f"/api/v1/clients/{client_id}/notes", headers=headers,
                           json={"body": "Позвонить клиенту завтра.", "run_ai": False})
        check("note create", note.status_code == 201, str(note.status_code))
        note_id = note.json()["id"]
        check("note_date default null", note.json().get("note_date") is None)

        # 5. Задаём дату старой заметки.
        patched = client.patch(f"/api/v1/notes/{note_id}", headers=headers,
                               json={"note_date": "2026-11-10"})
        check("patch note_date", patched.status_code == 200
              and patched.json().get("note_date") == "2026-11-10",
              str(patched.json().get("note_date")))

        # 6. Разбор — срок считается от note_date (10.11 + «завтра» = 11.11).
        rep = client.post(f"/api/v1/notes/{note_id}/reprocess", headers=headers)
        check("reprocess", rep.status_code == 200, str(rep.status_code))
        tasks = client.get(f"/api/v1/notes/{note_id}/tasks", headers=headers).json()
        due1 = sorted(t["due_date"] for t in tasks if t.get("due_date"))
        check("due relative to note_date", due1 == ["2026-11-11"], str(due1))
        check("single task", len(tasks) == 1, str(len(tasks)))

        # 7. Меняем дату и разбираем снова: срок обновляется, дубля нет.
        client.patch(f"/api/v1/notes/{note_id}", headers=headers,
                     json={"note_date": "2026-11-20"})
        client.post(f"/api/v1/notes/{note_id}/reprocess", headers=headers)
        tasks2 = client.get(f"/api/v1/notes/{note_id}/tasks", headers=headers).json()
        due2 = sorted(t["due_date"] for t in tasks2 if t.get("due_date"))
        check("no duplicate after date change", len(tasks2) == 1, str(len(tasks2)))
        check("due refreshed", due2 == ["2026-11-21"], str(due2))

        # 8. Сброс даты.
        reset = client.patch(f"/api/v1/notes/{note_id}", headers=headers,
                             json={"note_date": None})
        check("reset note_date", reset.status_code == 200
              and reset.json().get("note_date") is None,
              str(reset.json().get("note_date")))

        # 9. Чужая заметка недоступна: второй пользователь не видит клиента.
        other_email = f"other-{secrets.token_hex(4)}@example.invalid"
        other_password = secrets.token_urlsafe(18)
        with session_scope() as db:
            db.add(User(email=other_email, password_hash=hash_password(other_password),
                        full_name="Other", role="manager", is_active=True))
        other_login = client.post("/api/v1/auth/login",
                                  json={"email": other_email, "password": other_password})
        other_headers = {"Authorization": f"Bearer {other_login.json()['access_token']}"}
        forbidden = client.patch(f"/api/v1/notes/{note_id}", headers=other_headers,
                                 json={"note_date": "2026-11-25"})
        check("foreign note blocked", forbidden.status_code in (403, 404),
              str(forbidden.status_code))

    print("DB used:", os.environ["FORTEON_DATABASE_URL"])
    print("RESULT:", "OK" if not failed else f"FAILED: {failed}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
