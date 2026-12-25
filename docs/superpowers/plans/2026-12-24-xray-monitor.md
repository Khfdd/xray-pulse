# Xray Monitor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Администратор отслеживает доступность каждого конфига по исходному маршруту и получает уведомления о сменах состояния.

**Architecture:** Независимые сервисы загрузки, Xray и доставки. Django хранит состояние, показывает панель и запускает отдельный worker с очередью в PostgreSQL.

**Tech Stack:** Python, Django, HTMX, PostgreSQL, Xray, Docker Compose.

**Spec:** [Согласованный дизайн](../specs/2026-12-24-xray-monitor-design.md)

## Global Constraints

- Один словарь на запуск; исходная валидация, замена только `inbounds`, сохранение `routing`. Успех — HTTP 2xx.
- После загрузки сохранять позицию из массива и `remarks`, включая дубликаты. При ошибке продолжать проверки последнего успешного состава.
- По умолчанию: интервал 5 мин, 5 запросов по 10 с, порог 1000 мс, 4 одновременных ядра, история 30 дней.
- Только администраторы. Секреты зашифрованы ключом окружения и исключены из журналов и уведомлений.

## Review Focus

1. Маршрут `direct` или блокировка из исходного конфига остаются действующими.
2. Одинаковые названия после перестановки не смешивают историю.
3. Потеря источника не прерывает мониторинг сохранённых узлов.
4. Временная ошибка одного канала не вызывает повторную отправку во все каналы.
5. Редактирование с пустым полем пароля сохраняет секрет без раскрытия в HTML.

---

### Task 1: Валидатор и загрузчик

**Files:** `services/xray.py`, `services/subscription.py`, `tests/test_services.py`, `pyproject.toml`.

**Interfaces:** `load(url, headers, proxy) -> list[dict]`; `XrayValidator.get_versions() -> list[str]`, `validate_config(version, config) -> None` либо `ValidationError`, `check_connection(version, url, config, count=5, timeout=10) -> list[dict]` с полями number, elapsed_ms, status_code, error.

- [ ] Написать тесты локального HTTP-источника, отказа на объект вместо списка, неверного исходного inbound и реальных Xray с direct и блокировкой:
  `assert len(results) == 5; assert all(r["status_code"] == 200 for r in results); assert blocked[0]["error"]; assert config == original`. Проверить завершение процесса после таймаута.
- [ ] `python -m unittest tests.test_services` → ошибка импорта.
- [ ] Реализовать ограниченную загрузку (10 МиБ, 30 с), выбор ядра из каталога, проверку оригинала, временный SOCKS, последовательные попытки, гарантированную очистку. Не принимать путь вместо версии.
- [ ] `python -m unittest tests.test_services` → OK с установленным Xray.
- [ ] `git add services tests pyproject.toml` и `git commit -m "Add subscription loading and isolated Xray checks"`.

### Task 2: Состояние подписки

**Files:** `manage.py`, `config/settings.py`, `monitor/models.py`, `monitor/fields.py`, `monitor/sync.py`, `monitor/migrations/`, `monitor/tests/test_sync.py`.

**Interfaces:** `sync_nodes(subscription, configs: list[dict]) -> list[Node]`; модели Proxy, Channel, Subscription, Node, Cycle, Measurement, Delivery. Node хранит позицию, ссылку на подписку, зашифрованный конфиг и статус. Measurement уникален по узлу и циклу.

- [ ] Для одинаковых `remarks` и разных серверов проверить `assert [n.pk for n in sync_nodes(s,[b,a])] == [second.pk,first.pk]`. Проверить одинаковые копии, переименование, смену параметров при уникальном имени, архив при `[]`, отсутствие открытых секретов в БД.
- [ ] `python -m unittest monitor.tests.test_sync` → нет модуля моделей.
- [ ] Создать настройки, модели, миграции, защищённые ссылки на прокси. В транзакции сначала сопоставить все точные совпадения без remarks, затем уникальные имена среди оставшихся. Присвоить позиции с единицы.
- [ ] `python manage.py test monitor.tests.test_sync` → OK на PostgreSQL.
- [ ] `git add manage.py config monitor` и `git commit -m "Persist ordered subscription snapshots and independent histories"`.

### Task 3: Мониторинг и доставка

**Files:** `monitor/worker.py`, `monitor/events.py`, `monitor/management/commands/worker.py`, `services/notifications.py`, `monitor/tests/test_worker.py`.

**Interfaces:** `enqueue(subscription) -> bool`, `run_cycle(cycle) -> None`, `deliver_pending() -> None`, `BaseNotifier.send(proxy, type, msg, name, template, context) -> None`. Использовать сервисы задачи 1 и модели задачи 2.

- [ ] Проверить `assert classify([1000]*5,1000) == "UP"` и `assert classify([1001]*5,1000) == "DEGRADED"`; частичный отказ, DOWN, ERROR, восстановление, отсутствие повторных событий. При ошибке загрузки `assert stale_node.measurements.count() == 2` после двух циклов; при временном отказе webhook `assert telegram.call_count == 1`. Проверить гонку двух запусков и возврат просроченной аренды.
- [ ] `python manage.py test monitor.tests.test_worker` → нет worker.
- [ ] Реализовать захват с блокировкой строки, продлением аренды и проверкой владельца при записи. Ограничить параллелизм, сохранять попытки и события атомарно, чистить историю. Независимые доставки Telegram и webhook с белым списком полей, повторами временных ошибок через 1, 5 и 15 мин.
- [ ] `python manage.py test monitor.tests.test_worker` → OK.
- [ ] `git add monitor services` и `git commit -m "Schedule checks and deliver status transitions"`.

### Task 4: Панель и запуск

**Files:** `config/urls.py`, `config/wsgi.py`, `monitor/views.py`, `monitor/forms.py`, `monitor/templates/`, `monitor/static/`, `monitor/tests/test_panel.py`, `Dockerfile`, `compose.yaml`, `.env.example`, `.dockerignore`, `README.md`.

**Interfaces:** `/` обзор, `/subscriptions/`, `/proxies/`, `/channels/` управление, `/nodes/<id>/` история; POST для запуска через `enqueue` и теста канала через `send`.

- [ ] Проверить отказ гостю и обычному пользователю, CSRF, CRUD, включение прокси, защиту удаления, `assert secret not in response.content.decode()` и `assert proxy.password == secret` после пустого ввода. Проверить порядок строк после завершения проверок в обратном порядке.
- [ ] `python manage.py test monitor.tests.test_panel` → нет представлений.
- [ ] Реализовать русские страницы, вход и выход, график медиан, uptime, детализацию попыток, ошибки источника и журнал доставок. Собрать непривилегированный образ с закреплённым Xray, отдельными web и worker, ограничить доступ ядра к файлам и внутренней сети. Документировать запуск и смысл проверки direct.
- [ ] `python manage.py test` → OK; `python manage.py makemigrations --check` → без изменений; `docker compose up --build -d` → доступна страница входа, worker завершает цикл на тестовой подписке.
- [ ] `git add config monitor Dockerfile compose.yaml .env.example .dockerignore README.md` и `git commit -m "Ship authenticated monitoring dashboard and Compose deployment"`.
