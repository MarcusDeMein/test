# approval-service

Backend-сервис согласования контента перед публикацией: принимает заявки на
согласование, ведёт их жизненный цикл (pending → approved / rejected / cancelled)
и фиксирует итоговое решение с полным аудит-следом.

## Стек

- Python 3.11+ / FastAPI
- SQLAlchemy 2.0 + Alembic (миграции)
- SQLite для локального запуска, PostgreSQL в docker-compose
- pytest

## Быстрый старт (Docker)

```bash
docker compose up --build
```

Сервис поднимется на `http://localhost:8000` (PostgreSQL внутри compose,
миграции применяются автоматически при старте). OpenAPI-документация:
`http://localhost:8000/docs`.

## Локальный запуск (без Docker)

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux/macOS:
source .venv/bin/activate

pip install -r requirements.txt

# применить миграции (по умолчанию SQLite-файл ./approval.db)
alembic upgrade head

# запустить сервис
uvicorn app.main:app --reload
```

Конфигурация через переменные окружения (см. `.env.example`):

| Переменная         | По умолчанию            | Описание                    |
|--------------------|-------------------------|-----------------------------|
| `APP_DATABASE_URL` | `sqlite:///./approval.db` | Строка подключения к БД   |
| `APP_LOG_LEVEL`    | `INFO`                  | Уровень логирования         |

## Тесты

```bash
pip install -r requirements-dev.txt
pytest
```

Тесты покрывают: auth-заглушку и права, изоляцию workspace, идемпотентность,
state machine решений, правило «решает только назначенный ревьюер»,
аудит-лог, outbox-события (включая проверку, что в события не попадает
пользовательский контент) и прогон миграций up/down.

## Auth-заглушка

Аутентификация для локального запуска — три обязательных заголовка:

| Заголовок        | Пример                            | Описание                          |
|------------------|-----------------------------------|-----------------------------------|
| `X-User-Id`      | `usr_1`                           | ID пользователя                   |
| `X-Workspace-Id` | `ws_1`                            | Workspace, к которому есть доступ |
| `X-Actions`      | `approval:read,approval:create`   | Список разрешённых действий       |

Правила:

- без всех трёх заголовков — `401`;
- `X-Workspace-Id` должен совпадать с `{workspace_id}` из пути, иначе `403`
  (данные чужого workspace недоступны);
- для каждого эндпоинта требуется своё действие:

| Действие          | Эндпоинты                        |
|-------------------|----------------------------------|
| `approval:read`   | список заявок, одна заявка       |
| `approval:create` | создание заявки                  |
| `approval:decide` | approve / reject                 |
| `approval:cancel` | cancel                           |

Дополнительное доменное правило: **approve/reject может выполнить только
пользователь из `reviewerUserIds` заявки** (иначе `403 not_a_reviewer`).
Cancel доступен любому пользователю workspace с действием `approval:cancel`.

В production заглушка заменяется проверкой токена (JWT / introspection на
gateway), которая выдаёт тот же `AuthContext {user_id, workspace_id, actions}`.

## Идемпотентность

- `POST /approval-requests` **требует** заголовок `Idempotency-Key`
  (без него — `400 missing_idempotency_key`).
- Повтор с тем же ключом и тем же телом возвращает сохранённый ответ
  (тот же `id`, тот же статус-код) и не создаёт дубль.
- Тот же ключ с другим телом или другим эндпоинтом — `409 idempotency_conflict`.
- Для approve/reject/cancel заголовок опционален: с ключом повтор вернёт тот же
  ответ; без ключа повтор безопасен за счёт state machine (вторая попытка
  получит `409 invalid_state`, дублей и повторных событий не будет).
- Ключи уникальны в пределах workspace; гонка конкурентных запросов с одним
  ключом разрешается unique-constraint'ом в БД.

## API

```
GET  /health
GET  /ready

POST /api/v1/workspaces/{workspace_id}/approval-requests
GET  /api/v1/workspaces/{workspace_id}/approval-requests
GET  /api/v1/workspaces/{workspace_id}/approval-requests/{request_id}

POST /api/v1/workspaces/{workspace_id}/approval-requests/{request_id}/approve
POST /api/v1/workspaces/{workspace_id}/approval-requests/{request_id}/reject
POST /api/v1/workspaces/{workspace_id}/approval-requests/{request_id}/cancel
```

Параметры списка: `status`, `sourceType`, `limit` (1–200, по умолчанию 50),
`offset`. Сортировка — новые сверху.

### Примеры (curl)

Создание заявки:

```bash
curl -X POST http://localhost:8000/api/v1/workspaces/ws_1/approval-requests \
  -H "Content-Type: application/json" \
  -H "X-User-Id: usr_author" \
  -H "X-Workspace-Id: ws_1" \
  -H "X-Actions: approval:create" \
  -H "Idempotency-Key: create-req-001" \
  -d '{
    "sourceType": "publication",
    "sourceId": "pub_123",
    "title": "Instagram reel draft",
    "description": "Needs final approval",
    "reviewerUserIds": ["usr_1", "usr_2"]
  }'
```

Список заявок:

```bash
curl "http://localhost:8000/api/v1/workspaces/ws_1/approval-requests?status=pending&limit=20" \
  -H "X-User-Id: usr_1" \
  -H "X-Workspace-Id: ws_1" \
  -H "X-Actions: approval:read"
```

Одна заявка:

```bash
curl http://localhost:8000/api/v1/workspaces/ws_1/approval-requests/{request_id} \
  -H "X-User-Id: usr_1" \
  -H "X-Workspace-Id: ws_1" \
  -H "X-Actions: approval:read"
```

Approve (только назначенный ревьюер):

```bash
curl -X POST http://localhost:8000/api/v1/workspaces/ws_1/approval-requests/{request_id}/approve \
  -H "Content-Type: application/json" \
  -H "X-User-Id: usr_1" \
  -H "X-Workspace-Id: ws_1" \
  -H "X-Actions: approval:decide" \
  -H "Idempotency-Key: approve-req-001" \
  -d '{"comment": "Approved"}'
```

Reject:

```bash
curl -X POST http://localhost:8000/api/v1/workspaces/ws_1/approval-requests/{request_id}/reject \
  -H "Content-Type: application/json" \
  -H "X-User-Id: usr_2" \
  -H "X-Workspace-Id: ws_1" \
  -H "X-Actions: approval:decide" \
  -d '{"reason": "Brand tone is wrong"}'
```

Cancel:

```bash
curl -X POST http://localhost:8000/api/v1/workspaces/ws_1/approval-requests/{request_id}/cancel \
  -H "Content-Type: application/json" \
  -H "X-User-Id: usr_author" \
  -H "X-Workspace-Id: ws_1" \
  -H "X-Actions: approval:cancel" \
  -d '{"reason": "Draft was removed"}'
```

### Формат ошибок

```json
{ "error": { "code": "invalid_state", "message": "Approval request is already approved" } }
```

| HTTP | code                      | Когда                                             |
|------|---------------------------|---------------------------------------------------|
| 400  | `missing_idempotency_key` | Создание без `Idempotency-Key`                    |
| 401  | `unauthorized`            | Нет auth-заголовков                               |
| 403  | `workspace_forbidden`     | Заголовок workspace ≠ workspace из пути           |
| 403  | `missing_action`          | Нет нужного действия в `X-Actions`                |
| 403  | `not_a_reviewer`          | approve/reject не назначенным ревьюером           |
| 404  | `not_found`               | Заявка не найдена (в т.ч. из другого workspace)   |
| 409  | `invalid_state`           | Решение по заявке в финальном статусе             |
| 409  | `idempotency_conflict`    | Тот же ключ с другим телом/эндпоинтом             |
| 422  | `validation_error`        | Невалидное тело/параметры (ввод не echo-ится)     |

Подробности архитектуры — в [DESIGN.md](DESIGN.md).
