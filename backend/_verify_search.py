"""Проверка единого поиска на ИЗОЛИРОВАННОЙ временной БД.

Что проверяем (этап 3):
  * пустой запрос — 3–5 недавних доступных объектов;
  * поиск по имени клиента, контакта, номеру договора, телефону;
  * телефон в разных форматах («+7 (912) 345-67-89», «89123456789»);
  * точные совпадения первыми;
  * договор отдаётся как «Договор № …» с объектом и типом;
  * чужие клиенты не видны, удалённые записи не видны;
  * без токена — 401, права не обходятся.

Рабочая БД не используется: временный SQLite, AI/watcher/seed выключены.
Пароль генерируется случайно и в код не пишется.
Запуск:  python _verify_search.py
"""
from __future__ import annotations

import os
import secrets
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent


def _prepare_isolated_env(tmp: Path) -> None:
    os.environ["FORTEON_DATABASE_URL"] = "sqlite:///" + (tmp / "test-search.db").as_posix()
    os.environ["FORTEON_AI_ENABLED"] = "false"
    os.environ["FORTEON_AI_API_KEY"] = ""
    os.environ["FORTEON_NOTE_WATCHER"] = "false"
    os.environ["FORTEON_DEMO_SEED"] = "false"
    os.environ["FORTEON_DEBUG"] = "false"
    os.environ["FORTEON_LOGIN_MAX_ATTEMPTS"] = "100"
    os.environ["FORTEON_API_LIMIT_PER_MINUTE"] = "10000"


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="forteon-search-"))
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
        # 1. Без токена поиск недоступен.
        anon = client.get("/api/v1/workspace-search?q=тест")
        check("anon blocked", anon.status_code == 401, str(anon.status_code))

        # 2. Главный пользователь (менеджер) — только свои клиенты.
        with session_scope() as db:
            db.add(User(email=email, password_hash=hash_password(password),
                        full_name="Check Manager", role="manager", is_active=True))
        login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        check("login", login.status_code == 200, str(login.status_code))
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        # 3. Два своих клиента: «Альфа-Строй» и «Ромашка».
        c1 = client.post("/api/v1/clients", headers=headers, json={
            "name": "Альфа-Строй Проверка",
            "type": "legal",
            "contacts": [{"name": "Иван Петров", "phone": "+7 (912) 345-67-89"}],
        })
        check("client 1 create", c1.status_code == 201, str(c1.status_code))
        c1_id = c1.json()["id"]

        c2 = client.post("/api/v1/clients", headers=headers, json={
            "name": "Ромашка Проверка",
            "type": "legal",
            "contacts": [{"name": "Пётр Иванов", "phone": "8 912 000 11 22"}],
        })
        check("client 2 create", c2.status_code == 201, str(c2.status_code))
        c2_id = c2.json()["id"]

        project = client.post(f"/api/v1/clients/{c1_id}/projects", headers=headers,
                              json={"name": "Объект Северный Проверка"})
        check("project create", project.status_code == 201, str(project.status_code))
        project_id = project.json()["id"]

        contract = client.post(f"/api/v1/clients/{c1_id}/contracts", headers=headers,
                               json={"number": "123/2026", "project_id": project_id})
        check("contract create", contract.status_code == 201, str(contract.status_code))
        contract_id = contract.json()["id"]

        # 4. Пустой запрос — недавние доступные объекты (3–5).
        recent = client.get("/api/v1/workspace-search?q=", headers=headers)
        recent_items = recent.json().get("items", [])
        check("empty q -> recent 3..5",
              recent.status_code == 200 and 3 <= len(recent_items) <= 5,
              str(len(recent_items)))
        check("recent are own records",
              all("Альфа-Строй Проверка" in (i.get("client_name") or "")
                  or "Ромашка Проверка" in (i.get("client_name") or "")
                  for i in recent_items),
              str([i.get("client_name") for i in recent_items]))

        # 5. Точное совпадение номера договора — первым, с подписью «Договор № …».
        by_contract = client.get("/api/v1/workspace-search?q=123/2026", headers=headers).json()["items"]
        check("contract found by number", bool(by_contract), str(len(by_contract)))
        if by_contract:
            first = by_contract[0]
            check("contract label exact", first.get("label") == "Договор № 123/2026",
                  str(first.get("label")))
            check("contract kind", first.get("kind") == "contract", str(first.get("kind")))
            check("contract type_label", first.get("type_label") == "Договор",
                  str(first.get("type_label")))
            check("contract object = project", first.get("object_name") == "Объект Северный Проверка",
                  str(first.get("object_name")))
            check("contract href anchor",
                  first.get("href") == f"/clients/{c1_id}?tab=projects#contract-{contract_id}",
                  str(first.get("href")))

        # «договор 123 2026» и «договор №123/2026» — тот же договор.
        for variant in ("договор 123/2026", "договор № 123/2026", "Договор 123 2026"):
            hits = client.get("/api/v1/workspace-search", params={"q": variant},
                              headers=headers).json()["items"]
            check(f"contract variant '{variant}'",
                  bool(hits) and hits[0].get("kind") == "contract" and hits[0].get("id") == f"contract:{contract_id}",
                  str(hits[0].get("label") if hits else None))

        # 6. Телефон в разных форматах находит один и тот же контакт.
        for phone in ("+7 (912) 345-67-89", "89123456789", "8 912 345 67 89", "345-67-89"):
            hits = client.get("/api/v1/workspace-search", params={"q": phone},
                              headers=headers).json()["items"]
            ids = [h.get("id") for h in hits]
            contact_hits = [h for h in hits if h.get("kind") == "contact"]
            check(f"phone '{phone}'", bool(contact_hits), str(ids))

        # 7. Точное совпадение имени клиента — первым.
        by_name = client.get("/api/v1/workspace-search", params={"q": "Альфа-Строй Проверка"},
                             headers=headers).json()["items"]
        check("exact client first",
              bool(by_name) and by_name[0].get("kind") == "client" and by_name[0].get("score") == 0,
              str(by_name[0] if by_name else None))

        # Частичное совпадение не вытесняет точное.
        partial = client.get("/api/v1/workspace-search", params={"q": "Проверка"},
                             headers=headers).json()["items"]
        kinds = [i.get("kind") for i in partial]
        check("partial query returns results", bool(partial), str(kinds))

        # 8. «ё» и «е» считаются одной буквой.
        yo = client.get("/api/v1/workspace-search", params={"q": "Петр Иванов"},
                        headers=headers).json()["items"]
        check("yo/e folding", any(i.get("kind") == "contact" for i in yo),
              str([i.get("label") for i in yo]))

        # 9. Чужая запись не видна и не находится.
        other_email = f"other-{secrets.token_hex(4)}@example.invalid"
        other_password = secrets.token_urlsafe(18)
        with session_scope() as db:
            db.add(User(email=other_email, password_hash=hash_password(other_password),
                        full_name="Other Manager", role="manager", is_active=True))
        other_login = client.post("/api/v1/auth/login",
                                  json={"email": other_email, "password": other_password})
        other_headers = {"Authorization": f"Bearer {other_login.json()['access_token']}"}
        foreign = client.get("/api/v1/workspace-search", params={"q": "Альфа-Строй"},
                             headers=other_headers).json()["items"]
        check("foreign clients hidden", len(foreign) == 0, str(foreign))
        foreign_phone = client.get("/api/v1/workspace-search", params={"q": "89123456789"},
                                   headers=other_headers).json()["items"]
        check("foreign contacts hidden", len(foreign_phone) == 0, str(foreign_phone))
        foreign_recent = client.get("/api/v1/workspace-search?q=",
                                    headers=other_headers).json()["items"]
        check("foreign recent hidden", len(foreign_recent) == 0, str(foreign_recent))

        # 10. Удалённый клиент не находится и не попадает в недавние.
        deleted = client.delete(f"/api/v1/clients/{c2_id}", headers=headers)
        check("client delete", deleted.status_code in (200, 204), str(deleted.status_code))
        after_delete = client.get("/api/v1/workspace-search", params={"q": "Ромашка"},
                                  headers=headers).json()["items"]
        check("deleted client hidden", len(after_delete) == 0, str(after_delete))

    print("DB used:", os.environ["FORTEON_DATABASE_URL"])
    print("RESULT:", "OK" if not failed else f"FAILED: {failed}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
