import { $, request } from "./common.js";

const search = $("question-search");
const category = $("question-category");
const domain = $("question-domain");
const difficulty = $("question-difficulty");
const results = $("question-list");
const resultCount = $("question-result-count");
const empty = $("question-empty");
const emptyMessage = $("question-empty-message");
const collection = $("go-to-collection");
const clear = $("clear-question-filters");
const retry = $("retry-questions");
const pagination = $("question-pagination");
const previous = $("question-prev");
const next = $("question-next");
const levels = { basic: "基础", applied: "应用", advanced: "进阶" };
const sourceTypes = { interview: "面经", archive: "面经整理", discussion: "技术讨论", technical: "技术八股" };

let page = 1;
let pending;
let debounce;

function sourceLink(source) {
  const label = [sourceTypes[source.kind], source.platform, source.title, source.license].filter(Boolean).join(" · ");
  const element = document.createElement(/^https?:\/\//i.test(source.url) ? "a" : "span");
  element.className = "bank-source";
  element.textContent = label;
  if (element instanceof HTMLAnchorElement) {
    element.href = source.url;
    element.target = "_blank";
    element.rel = "noopener noreferrer";
    element.setAttribute("aria-label", `查看原文，${label}`);
  }
  return element;
}

function showQuestion({ text, domainName, topic, difficulty, source }) {
  const item = document.createElement("li");
  const heading = document.createElement("h3");
  heading.textContent = text;
  const meta = document.createElement("p");
  meta.className = "bank-question-meta";
  const level = document.createElement("span");
  level.className = "tag bank-level";
  level.textContent = levels[difficulty] || difficulty;
  const subject = document.createElement("span");
  subject.textContent = [...new Set([domainName, topic])].filter(Boolean).join(" · ");
  meta.append(subject, level);
  item.append(heading, meta, sourceLink(source));
  return item;
}

async function loadPage(target = 1, focusResults = false) {
  window.clearTimeout(debounce);
  pending?.abort();
  const controller = new AbortController();
  pending = controller;
  const keyword = search.value.trim();
  const filtered = Boolean(keyword || category.value || domain.value || difficulty.value);
  const params = new URLSearchParams({ page: String(target) });
  if (keyword) params.set("q", keyword);
  if (category.value) params.set("category", category.value);
  if (domain.value) params.set("domain", domain.value);
  if (difficulty.value) params.set("difficulty", difficulty.value);
  results.setAttribute("aria-busy", "true");
  clear.hidden = !filtered;
  retry.hidden = true;
  empty.hidden = true;
  previous.disabled = true;
  next.disabled = true;
  try {
    const data = await request(`/api/v1/question-bank/questions?${params}`, { signal: controller.signal });
    if (pending !== controller) return;
    page = data.page;
    const pages = Math.max(1, Math.ceil(data.total / data.pageSize));
    results.replaceChildren(...data.items.map(showQuestion));
    resultCount.textContent = data.total ? `共 ${data.total} 道${filtered ? "匹配题目" : "题"}` : "0 道题";
    empty.hidden = data.total !== 0;
    emptyMessage.textContent = filtered ? "没有找到匹配的题目。可以换个关键词或清空筛选。" : "题库暂无收录题目。";
    collection.hidden = filtered || data.total > 0;
    pagination.hidden = pages === 1;
    $("question-page").textContent = `第 ${page} / ${pages} 页`;
    previous.disabled = page <= 1;
    next.disabled = page >= pages;
    if (focusResults) $("question-list-title").focus();
  } catch (error) {
    if (pending !== controller || error.name === "AbortError") return;
    results.replaceChildren();
    resultCount.textContent = "题目加载失败";
    emptyMessage.textContent = error.message;
    collection.hidden = true;
    empty.hidden = false;
    pagination.hidden = true;
    retry.hidden = false;
  } finally {
    if (pending === controller) results.removeAttribute("aria-busy");
  }
}

search.addEventListener("input", (event) => {
  if (event.isComposing) return;
  window.clearTimeout(debounce);
  debounce = window.setTimeout(() => loadPage(), 180);
});
$("question-filters").addEventListener("submit", (event) => {
  event.preventDefault();
  loadPage();
});
domain.addEventListener("change", () => loadPage());
category.addEventListener("change", () => loadPage());
difficulty.addEventListener("change", () => loadPage());
clear.addEventListener("click", () => {
  $("question-filters").reset();
  search.focus();
  loadPage();
});
retry.addEventListener("click", () => loadPage(page));
previous.addEventListener("click", () => loadPage(page - 1, true));
next.addEventListener("click", () => loadPage(page + 1, true));
document.addEventListener("question-bank-updated", () => loadPage(page));

loadPage();
