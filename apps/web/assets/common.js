export const $ = (id) => document.getElementById(id);
export const dimensions = [
  ["completeness", "回答完整度"],
  ["star", "论述结构"],
  ["job_match", "岗位匹配"],
  ["clarity", "表达清晰度"],
  ["technical_accuracy", "技术准确性"],
];

export async function request(path, options = {}) {
  const response = await fetch(path, options);
  if (response.ok) return response.json();
  let detail;
  try { detail = (await response.json()).detail; } catch { /* The status code is still available. */ }
  throw new Error(typeof detail === "string" ? detail : "操作失败（HTTP " + response.status + "），请重试。");
}

export const jsonBody = (data) => ({
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
});

export function status(element, text = "", state = "") {
  element.textContent = text;
  element.dataset.state = state;
  element.hidden = !text;
}

export function list(element, items, empty = "暂无可显示的记录。") {
  element.replaceChildren(...(items?.length ? items : [empty]).map((item) => {
    const li = document.createElement("li");
    li.textContent = item;
    return li;
  }));
}

export function tags(element, items) {
  const pills = (items || []).filter(Boolean).map((item) => {
    const tag = document.createElement("span");
    tag.className = "tag";
    tag.textContent = item;
    return tag;
  });
  element.replaceChildren(...pills);
  element.hidden = !pills.length;
}

export function scoreBars(element, scores) {
  element.replaceChildren(...dimensions.flatMap(([key, label]) => {
    const score = scores?.[key];
    if (!Number.isFinite(score)) return [];
    const row = document.createElement("div");
    row.className = "score-row";
    const name = document.createElement("span");
    name.textContent = label;
    const bar = document.createElement("progress");
    bar.max = 100;
    bar.value = score;
    bar.setAttribute("aria-label", label);
    const number = document.createElement("strong");
    number.textContent = score;
    row.append(name, bar, number);
    return [row];
  }));
}

export function quotes(element, evidence) {
  element.replaceChildren(...(evidence || []).map(({ quote, comment }) => {
    const block = document.createElement("blockquote");
    const original = document.createElement("q");
    original.textContent = quote;
    const explanation = document.createElement("p");
    explanation.textContent = comment;
    block.append(original, explanation);
    return block;
  }));
}

export function waveforms() {
  for (const wave of document.querySelectorAll("[data-wave]")) {
    const hero = wave.dataset.wave === "hero";
    const count = hero ? 88 : 38;
    const bars = Array.from({ length: count }, (_, index) => {
      const t = index / (count - 1);
      const clusters = .15 + Math.exp(-((t - .55) ** 2) / .03) * .72 + Math.exp(-((t - .81) ** 2) / .006) * .48;
      const height = (3 + Math.abs(Math.sin(index * 2.21) * .64 + Math.sin(index * .66) * .36) * (hero ? 119 : 78)) * clusters;
      const bar = document.createElement("i");
      bar.style.setProperty("--height", Math.round(height) + "px");
      bar.style.setProperty("--opacity", (.24 + .62 * clusters).toFixed(2));
      bar.style.setProperty("--offset", (-index * .064) + "s");
      return bar;
    });
    wave.replaceChildren(...bars);
  }
}

export function currentSession(fallback = false) {
  const id = new URLSearchParams(location.search).get("sessionId");
  if (id || !fallback) return id || "";
  return localStorage.getItem("perfectinterview:lastSession")
    || localStorage.getItem("interviewflow:lastSession")
    || "";
}

export function rememberSession(id) {
  localStorage.setItem("perfectinterview:lastSession", id);
}

export function sessionURL(page, id) {
  return "./" + page + "?sessionId=" + encodeURIComponent(id);
}

export const sessionAPI = (id) => "/api/v1/sessions/" + encodeURIComponent(id);
