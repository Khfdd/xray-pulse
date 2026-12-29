const headers = document.querySelector("#header-list");
if (headers) {
  const clearRow = row => row.querySelectorAll("input").forEach(input => {
    input.value = "";
    input.defaultValue = "";
  });
  document.querySelector("#add-header").addEventListener("click", () => {
    const row = headers.firstElementChild.cloneNode(true);
    clearRow(row);
    headers.append(row);
    row.querySelector("input").focus();
  });
  headers.addEventListener("click", event => {
    const button = event.target.closest("button");
    if (!button) return;
    const row = button.closest(".header-row");
    if (headers.children.length === 1) clearRow(row);
    else row.remove();
  });
}

const kind = document.querySelector("#id_kind");
if (kind) {
  const guide = document.querySelector(".webhook-guide");
  const status = document.querySelector("#example-status");
  const url = document.querySelector("#id_webhook_url");
  const template = document.querySelector("#id_template");
  const samples = {
    UP: [5, 5, 120, "Соединение установлено"],
    DEGRADED: [3, 5, 280, "ReadTimeout"],
    DOWN: [0, 5, "—", "ConnectionError"],
    ERROR: [0, 0, "—", "Xray отклонил конфигурацию"],
    source: [0, 0, "—", "Ошибка загрузки: TimeoutError"],
    recovered: [0, 0, "—", "Загрузка восстановлена"],
    test: [5, 5, 100, "Тестовое сообщение"],
  };
  function preview() {
    const key = status.value;
    const [success, total, latency, message] = samples[key];
    const source = key === "source" || key === "recovered";
    const test = key === "test";
    const payload = {
      node_id: test ? undefined : source ? 0 : 42,
      status: source ? (key === "source" ? "ERROR" : "UP") : test ? "UP" : key,
      message,
      subscription: test ? "Pulse" : "Европа",
      name: test ? "Тест" : source ? "Загрузка подписки" : "🇫🇮 Helsinki",
      position: source ? "—" : 1,
      latency, success, total,
    };
    payload.text = template.value.trim().replace(/\{\{|\}\}|\{(\w+)\}/g, (token, field) =>
      field ? payload[field] ?? token : token[0]);
    document.querySelector("#webhook-preview").textContent =
      `POST ${url.value || "https://example.com/events"}\nContent-Type: application/json\n\n${JSON.stringify(payload, null, 2)}`;
  }
  function toggle() {
    const webhook = kind.value === "webhook";
    for (const id of ["bot_token", "chat_id", "topic_id", "api_url", "webhook_url"]) {
      const field = document.querySelector("#id_" + id);
      field.disabled = (id === "webhook_url") !== webhook;
      field.closest(".field").hidden = field.disabled;
    }
    guide.hidden = !webhook;
    if (webhook) preview();
  }
  kind.addEventListener("change", toggle);
  for (const input of [status, url, template]) input.addEventListener("input", preview);
  toggle();
}
