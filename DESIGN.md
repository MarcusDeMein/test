# DESIGN — approval-service

## Модель данных

Четыре таблицы (см. `migrations/versions/0001_initial.py`):

**approval_requests** — заявка на согласование.
`id` (UUID-строка), `workspace_id`, `source_type` (publication | scenario |
edit | external), `source_id`, `title`, `description`, `reviewer_user_ids`
(JSON-массив внешних ID), `status` (pending | approved | rejected | cancelled),
`created_by`, `decided_by`, `decided_at`, `decision_comment` (для approve),
`decision_reason` (для reject/cancel), `created_at`, `updated_at`.
Индексы: `(workspace_id, created_at)` для списков, `(workspace_id, status)`
для фильтров. Статусы хранятся строками, а не DB-enum — одна и та же миграция
работает на SQLite и PostgreSQL, добавление статуса не требует ALTER TYPE.

**audit_logs** — след изменений: `workspace_id`, `request_id`,
`actor_user_id`, `action` (created | approved | rejected | cancelled),
`details` (JSON: comment/reason), `created_at`. Каждая успешная мутация пишет
ровно одну запись в той же транзакции — всегда видно, кто и что изменил.

**outbox_events** — transactional outbox: `id` = eventId (UUID),
`event_type`, `payload` (JSON), `occurred_at`, `published_at` (NULL = ещё не
опубликовано). Индекс по `published_at` — для выборки неопубликованных.

**idempotency_keys** — сохранённые ответы: `workspace_id`, `key`, `endpoint`,
`request_hash` (SHA-256 канонизированного тела), `response_code`,
`response_body`. Unique-constraint `(workspace_id, key)`.

## Границы сервиса

Сервис владеет только процессом согласования. `sourceId`, `reviewerUserIds`,
`workspace_id` — непрозрачные внешние идентификаторы: сервис не проверяет их
существование и не ходит в соседние сервисы (publications, users, workspaces).
Консистентность с внешним миром — ответственность вызывающей стороны и/или
будущих событийных интеграций. Внутри сервиса нет FK на внешние сущности,
поэтому он деплоится и работает автономно.

Изоляция workspace обеспечивается на двух уровнях: auth-слой сверяет
workspace из креденшалов с workspace из пути (`403` при несовпадении), а все
запросы к БД дополнительно фильтруются по `workspace_id` (чужая заявка даёт
`404`, не раскрывая факт её существования).

## Обработка повторов

- `POST /approval-requests` требует `Idempotency-Key`. Первый запрос сохраняет
  сериализованный ответ; повтор с тем же ключом и телом возвращает его же
  байт-в-байт (тот же `id`, тот же код) без создания дубля, повторного аудита
  и повторного события.
- Тот же ключ с другим телом или эндпоинтом → `409 idempotency_conflict`
  (сравнение по SHA-256 канонизированного JSON).
- Гонка двух конкурентных запросов с одним ключом: оба пытаются вставить
  запись, unique-constraint отклоняет второго, он перечитывает и возвращает
  сохранённый ответ первого.
- Для решений ключ опционален: без него повтор не создаёт дублей благодаря
  state machine (`pending` → финальный статус, из финального переходов нет —
  повтор получает `409 invalid_state`). На PostgreSQL строка заявки берётся
  `SELECT ... FOR UPDATE`, чтобы два конкурентных решения не прошли оба.
- Финальность решений: любые approve/reject/cancel по заявке не в `pending`
  отклоняются `409` — финальное состояние изменить нельзя.

## События / интеграции

Паттерн transactional outbox: событие пишется в `outbox_events` в той же
транзакции, что и изменение данных — событие существует тогда и только тогда,
когда изменение зафиксировано. Публикацией занимался бы отдельный relay-процесс
(poll неопубликованных → publish в брокер → проставить `published_at`),
семантика at-least-once, потребители дедуплицируют по `eventId`.

Типы событий: `approval_request.created / .approved / .rejected / .cancelled`.
Payload собирается по whitelist и содержит только идентификаторы и статус:

```json
{
  "eventId": "…", "eventType": "approval_request.approved",
  "occurredAt": "…", "workspaceId": "ws_1", "actorUserId": "usr_1",
  "data": { "approvalRequestId": "…", "sourceType": "publication",
            "sourceId": "pub_123", "status": "approved" }
}
```

## Защита данных

- Whitelist-подход: в события попадают только ID и статус — `title`,
  `description`, комментарии и причины не попадают (проверено тестом).
- HTTP-логи содержат только метод, путь, статус, длительность и request id —
  ни тел, ни заголовков, ни query string.
- Ошибки валидации не echo-ят присланные значения (из ответа Pydantic
  вырезаются поля `input`/`ctx`/`url`).
- Секретов в репозитории нет; креденшлы Postgres в compose — локальные
  заглушки.

## Известные компромиссы

- **Синхронный SQLAlchemy** вместо async: проще, надёжнее тестируется, для
  данного профиля нагрузки достаточно; FastAPI выполняет sync-эндпоинты в
  threadpool.
- **Offset-пагинация** вместо cursor-based: проще, но на больших объёмах
  дороже; индекс `(workspace_id, created_at)` позволяет перейти на keyset без
  миграции.
- **`sa.JSON` вместо JSONB**: ради совместимости SQLite/PostgreSQL; на чистом
  PostgreSQL стоило бы JSONB + GIN-индекс при необходимости поиска по payload.
- **Relay для outbox не реализован** — сознательно вне скоупа; таблица и
  семантика готовы к его добавлению.
- **Нет ограничения «одна активная заявка на источник»** (частичный unique по
  `(workspace_id, source_type, source_id) WHERE status='pending'`): требование
  касалось только повторов клиентских запросов; при необходимости добавляется
  одной миграцией.
- **Правило «решает только назначенный ревьюер»** — интерпретация: действия
  `approval:decide` недостаточно, нужно входить в `reviewerUserIds`. Cancel
  намеренно не требует членства (типичный сценарий — отмена автором).
  Легко ослабить, если продуктовое правило другое.
- **Аудит-лог не выведен в API** — хранится и заполняется, эндпоинт чтения
  добавляется тривиально при необходимости.
- **Идемпотентные записи не имеют TTL** — в production стоило бы чистить
  старые ключи фоновой задачей.
