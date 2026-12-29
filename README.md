# XrayPulse

Мониторинг JSON-подписок Xray: проверки по расписанию, история задержек и уведомления через Telegram или webhook. [API разовых проверок](docs/API.md) · [MIT](LICENSE)

## Установка

Ubuntu 24.04, amd64 или arm64. Направьте домен на сервер и откройте порты 80 и 443. Caddy работает на хосте и передаёт запросы в Docker по `127.0.0.1:8080`.

```sh
sudo apt update
sudo apt install -y git openssl docker.io docker-compose-v2 caddy
git clone https://github.com/Khfdd/xray-pulse.git
cd xray-pulse
install -m 600 .env.examples .env
for key in SECRET_KEY POSTGRES_PASSWORD ADMIN_PASSWORD; do
  sed -i "s/^$key=$/$key=$(openssl rand -hex 32)/" .env
done
```

Укажите свой домен в `DOMAIN` в `.env` и сохраните пароль `ADMIN_PASSWORD`. Все параметры описаны в [`.env.examples`](.env.examples). Генерируйте секреты только при первой установке.

```sh
sudo docker compose up -d --build
```

## Уведомления Telegram

Добавьте бота в супергруппу и разрешите ему отправлять сообщения. В канале Telegram укажите полный **Chat ID** (например, `-1001234567890`). Для отправки в тему укажите **Topic ID** — число из `message_thread_id`, например `123`. Без него бот отправляет сообщение в сам чат.

По умолчанию используется `https://api.telegram.org`. В **Telegram API URL** можно указать базовый адрес своего сервера, например `https://example.org/tg`, без `/bot<токен>/sendMessage`. Сервер получает токен бота: используйте доверенный адрес и HTTPS за пределами защищённой сети. При смене адреса введите токен повторно.

## Caddy на хосте

Добавьте в `/etc/caddy/Caddyfile` блок с доменом из `DOMAIN`. Если меняли `PORT`, укажите тот же порт здесь.

```caddyfile
pulse.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

```sh
sudo caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy
```

Откройте `https://ваш-домен/login/`. Логин и пароль — `ADMIN_USERNAME` и `ADMIN_PASSWORD`. При `FORWARDED_ALLOW_IPS=*` оставьте `BIND_HOST=127.0.0.1` и подключайте к сети проекта только доверенные контейнеры.

## Обновление и резервная копия

Сохраните `.env` с исходным `SECRET_KEY`, локальные ядра и дамп базы в защищённом месте:

```sh
sudo docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > pulse.dump
git pull --ff-only
sudo docker compose up -d --build
```

После изменения `.env` выполните `sudo docker compose up -d`. Для своей версии Xray положите `xray`, `geoip.dat` и `geosite.dat` в `xray-bins/<версия>/` и пересоберите сервисы. Без локальных ядер загружается Xray `26.11.9`.

Для восстановления на новом сервере верните `.env` и локальные ядра, затем загрузите дамп в пустую базу:

```sh
sudo docker compose up -d --wait db
sudo docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < pulse.dump
sudo docker compose up -d --build
```
