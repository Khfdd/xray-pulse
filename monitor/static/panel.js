const menu = document.getElementById("menu");
const mobile = matchMedia("(max-width: 760px)");
document.body.classList.toggle("compact", localStorage.getItem("compact") === "1");
menu?.addEventListener("click", () => {
  if (mobile.matches) document.body.classList.toggle("drawer");
  else localStorage.setItem("compact", document.body.classList.toggle("compact") ? "1" : "0");
});
document.addEventListener("click", e => {
  if (!e.target.closest("#rail,#menu")) document.body.classList.remove("drawer");
});
document.addEventListener("change", e => {
  if (e.target.id === "all")
    document.querySelectorAll("[name=nodes]").forEach(box => box.checked = e.target.checked);
});
function countdown() {
  document.querySelectorAll("[data-due]").forEach(el => {
    let sec = Math.ceil(Number(el.dataset.due) - Date.now()/1000);
    el.textContent = sec <= 0 ? "В очереди" : `Через ${Math.floor(sec/60)} мин ${sec%60} с`;
  });
}
countdown();
setInterval(countdown, 1000);
let selected = [], offsets = [], opened = [];
document.addEventListener("htmx:beforeSwap", e => {
  if (e.detail.target.id !== "live") return;
  const filters = document.querySelector(".filters");
  if (filters?.contains(document.activeElement)) {
    e.detail.shouldSwap = false;
    return;
  }
  selected = Array.from(document.querySelectorAll("[name=nodes]:checked"), el => el.value);
  opened = Array.from(document.querySelectorAll("details[open]"), el => el.id);
  offsets = Array.from(document.querySelectorAll(".history,.scroll"), el => [el.scrollLeft, el.scrollTop]);
});
document.addEventListener("htmx:afterSwap", e => {
  if (e.detail.target.id !== "live") return;
  document.querySelectorAll("[name=nodes]").forEach(el => el.checked = selected.includes(el.value));
  const all = document.querySelector("#all");
  if (all) all.checked = selected.length > 0 && !document.querySelector("[name=nodes]:not(:checked)");
  document.querySelectorAll("details").forEach(el => el.open = opened.includes(el.id));
  document.querySelectorAll(".history,.scroll").forEach((el,i) => {if (offsets[i]) el.scrollTo(...offsets[i]);});
  countdown();
});
