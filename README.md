# XrayPulse — мониторинг JSON-подписок Xray

**XrayPulse** — панель мониторинга JSON-подписок Xray со встроенной авторизацией, историей проверок каждой локации и уведомлениями в Telegram или через webhook. Для каждой подписки можно выбрать версию ядра Xray, адрес для проверки и допустимую задержку.

- Проверка всех локаций по расписанию и выборочная проверка вручную.
- Графики задержки, uptime и история инцидентов за период от часа до 30 дней.
- Избранные подписки с индикаторами проблем в боковом меню.
- Отдельные HTTP- и SOCKS5-прокси для загрузки подписок и отправки уведомлений.
- API для разовой проверки конфигурации без добавления в мониторинг.

## Оглавление

- [Установка](#установка)
- [HTTPS через Caddy](#https-через-caddy)
- [Переменные окружения](#переменные-окружения)
- [Версии Xray](#версии-xray)
- [Проверка конфигурации через API](#проверка-конфигурации-через-api)
- [Обновление и резервная копия](#обновление-и-резервная-копия)
  - [Восстановление из резервной копии](#восстановление-из-резервной-копии)
- [Лицензия](#лицензия)

## Установка

### 1. Установка зависимостей

Ubuntu 24.04 LTS (amd64 / arm64):

```sh
sudo apt update
sudo apt install -y git curl nano openssl sed docker.io docker-compose-v2
```

### 2. Клонирование репозитория

```sh
git clone https://github.com/Khfdd/xray-pulse.git
cd xray-pulse
cp .env.example .env
```

### 3. Генерация секретов

```sh
sed -i "s/^SECRET_KEY=.*/SECRET_KEY=$(openssl rand -hex 64)/" .env && sed -i "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(openssl rand -hex 64)/" .env && sed -i "s/^ADMIN_PASSWORD=.*/ADMIN_PASSWORD=$(openssl rand -hex 64)/" .env && sed -i "s/^API_TOKEN=.*/API_TOKEN=$(openssl rand -hex 64)/" .env
```

### 4. Настройка `.env`

```sh
nano .env
```

Скопируйте пароль из `ADMIN_PASSWORD` или задайте свой. Пример настроек для локального запуска:

```dotenv
ADMIN_USERNAME=admin
PORT=127.0.0.1:8080
ALLOWED_HOSTS=127.0.0.1,localhost
TZ=Europe/Moscow
```

Для доступа по домену см. [HTTPS через Caddy](#https-через-caddy). Остальные параметры — в [таблице переменных](#переменные-окружения).

### 5. Запуск

```sh
sudo docker compose up --build
```

- **Панель:** [http://127.0.0.1:8080/login/](http://127.0.0.1:8080/login/)
- **Логин и пароль:** `ADMIN_USERNAME` и `ADMIN_PASSWORD` из `.env`.

Остановка — `Ctrl+C`. Повторный запуск и применение изменений `.env` — `sudo docker compose up`.

## HTTPS через Caddy

Пример для Caddy 2 на сервере с XrayPulse. Направьте домен на IP сервера, откройте порты `80` и `443` и замените `pulse.example.com` на свой домен.

**`.env`**

```dotenv
PORT=127.0.0.1:8080
ALLOWED_HOSTS=pulse.example.com,127.0.0.1,localhost
```

**`compose.override.yaml`** рядом с `compose.yaml`:

```yaml
services:
  web:
    environment:
      FORWARDED_ALLOW_IPS: "*"
```

При `FORWARDED_ALLOW_IPS: "*"` оставьте порт панели на `127.0.0.1` и используйте доверенную сеть контейнеров.

**`/etc/caddy/Caddyfile`**

```caddyfile
pulse.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

**Применение настроек** после остановки панели:

```sh
sudo caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy
sudo docker compose up
```

Адрес панели: `https://pulse.example.com/login/`.

## Переменные окружения

| Параметр | Назначение |
|---|---|
| `ADMIN_USERNAME` | Логин администратора. По умолчанию `admin`. |
| `ADMIN_PASSWORD` | Пароль для входа в панель. Обязателен. |
| `PORT` | Адрес панели. `8080` открывает порт на всех интерфейсах, `127.0.0.1:8080` — только на этом компьютере. |
| `ALLOWED_HOSTS` | Домены и IP-адреса, по которым можно открыть панель. Перечислите через запятую. По умолчанию `*`. |
| `TZ` | Часовой пояс для отображения времени проверок и инцидентов. По умолчанию `UTC`. |
| `PARALLELISM` | Сколько конфигураций можно проверять одновременно. По умолчанию `4`. |
| `HISTORY_DAYS` | Сколько дней хранить историю проверок. По умолчанию `30`. |
| `API_TOKEN` | Токен для разовых проверок через API. Пустое значение отключает API. |
| `API_WAIT_SECONDS` | Сколько секунд ждать результата API, включая время в очереди. По умолчанию `120`. |
| `SECRET_KEY` | Ключ для доступа к зашифрованным данным. Сохраните его вместе с резервной копией. |
| `POSTGRES_PASSWORD` | Пароль базы данных. Задайте перед первым запуском. |

## Версии Xray

По умолчанию XrayPulse загружает Xray `26.11.9`. Для установки своих версий разместите файлы в `xray-bins/<версия>/`:

```text
xray-bins/
└── 26.11.9/
    ├── xray
    ├── geoip.dat
    └── geosite.dat
```

Используйте ядра для Linux под архитектуру сервера. При наличии локальных ядер автоматическая загрузка отключается. Выполните `sudo docker compose up --build` и выберите версию в настройках подписки.

## Проверка конфигурации через API

`POST /api/v1/check` принимает одну конфигурацию Xray и возвращает результат в том же ответе. Проверка не попадает в историю и не вызывает уведомлений.

**Запрос** из каталога проекта:

```sh
API_TOKEN=$(sed -n 's/^API_TOKEN=//p' .env)
curl -sS http://127.0.0.1:8080/api/v1/check \
  -H "Authorization: Bearer $API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"config":{"outbounds":[{"protocol":"freedom"}]},"count":1}'
```

**Параметры запроса**

| Поле | Что можно изменить | По умолчанию |
|---|---|---|
| `config` | JSON-объект Xray | Обязательное поле |
| `version` | Версия ядра из списка на Home | `26.11.9` или первая доступная |
| `test_url` | Адрес для проверки | `https://www.gstatic.com/generate_204` |
| `count` | Количество попыток, от 1 до 100 | `5` |
| `timeout` | Таймаут одной попытки, от 1 до 120 секунд | `10` |

**Ответ**

```json
{
  "status": "UP",
  "valid": true,
  "success": 1,
  "total": 1,
  "latency_ms": 84.2,
  "message": "Соединение установлено",
  "attempts": [
    {"number": 1, "elapsed_ms": 84.2, "status_code": 204, "error": ""}
  ]
}
```

При HTTP `200` смотрите `status` для оценки доступности и `valid` для проверки конфигурации. `valid: false` — ядро отклонило конфигурацию, `valid: null` — валидация не завершилась. Порог задержки — 1000 мс.

| Код | Что проверить |
|---|---|
| `400` | Формат `config`, версию ядра и значения параметров. |
| `401` | Совпадает ли токен в заголовке с `API_TOKEN` в `.env`. |
| `415` | Указан ли заголовок `Content-Type: application/json`. |
| `503` | Задан ли `API_TOKEN`, работает ли сервис проверок и доступно ли ядро на Home. |
| `504` | Хватает ли `API_WAIT_SECONDS` на ожидание в очереди и все попытки. Установите таймауты клиента и обратного прокси выше этого значения. |

## Обновление и резервная копия

Сохраните `.env`, локальные ядра и `compose.override.yaml`. Для старых версий с отдельной учётной записью администратора добавьте `ADMIN_PASSWORD` в `.env`.

**Резервная копия** при работающей панели:

```sh
sudo docker compose exec -T db pg_dump -U postgres -Fc postgres > pulse.dump
```

**Обновление** после остановки панели (`Ctrl+C`):

```sh
git pull --ff-only
sudo docker compose up --build
```

### Восстановление из резервной копии

Верните `.env` с исходным `SECRET_KEY`. На новой установке запустите `sudo docker compose up db`. После запуска пустой базы выполните во втором терминале:

```sh
sudo docker compose exec -T db pg_restore -U postgres -d postgres < pulse.dump
```

После восстановления остановите `db` через `Ctrl+C` и запустите XrayPulse командой `sudo docker compose up --build`.

## Лицензия

[MIT](LICENSE) © 2026 Khfdd
