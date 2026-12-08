import { $, jsonBody, list, request, status } from "./common.js";

const path = "/api/v1/question-bank";
const tagInput = $("community-tag");
const tagStatus = $("community-status");
const syncStatus = $("automation-status");
const enabled = $("auto-sync-enabled");
const time = $("sync-time");
const sync = $("sync-bank-now");
const syncCategory = $("sync-category");
const add = $("add-community-tag");
const suggestions = ["后端", "前端", "AI", "LangGraph", "LangChain", "RAG", "Python", "Java", "Redis", "MySQL", "Go", "C++", "数据"];
let refreshTimer;
let saving = false;
let questionCount;
let displayedTags;

function printDate(value) {
  return new Intl.DateTimeFormat("zh-CN", { dateStyle: "short", timeStyle: "short" }).format(new Date(value));
}

function renderTags(active) {
  const serialized = JSON.stringify(active);
  if (serialized === displayedTags) return;
  displayedTags = serialized;
  $("community-tags").replaceChildren(...active.map((value) => {
    const item = document.createElement("span");
    item.className = "tag";
    item.append(value);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "tag-remove";
    remove.textContent = "×";
    remove.setAttribute("aria-label", "删除标签 " + value);
    remove.addEventListener("click", () => changeTag(value, true));
    item.append(remove);
    return item;
  }));
  const taken = new Set(active.map((value) => value.toLowerCase()));
  $("community-suggestions").replaceChildren(...suggestions.filter((value) => !taken.has(value.toLowerCase())).map((value) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "tag-suggestion";
    button.textContent = "+ " + value;
    button.setAttribute("aria-label", "添加标签 " + value);
    button.addEventListener("click", () => changeTag(value));
    return button;
  }));
}

function renderSources(run, running) {
  const element = $("collection-sources");
  if (!element || !run?.sources?.length) return;
  const waiting = run.sources.reduce((total, source) => total + source.pending, 0);
  $("coverage-summary").textContent = waiting ? `还有 ${waiting} 个候选待处理或重试。`
    : running ? "正在查找公开候选。" : "已处理本轮可读取的候选。";
  element.replaceChildren(...run.sources.map((source) => {
    const row = document.createElement("li");
    const heading = document.createElement("strong");
    const metrics = document.createElement("p");
    heading.textContent = source.name + (source.category === "technical" ? " · 八股" : "");
    metrics.textContent = source.indexes || source.discovered || source.read || source.failed || source.pending
      ? `索引 ${source.indexes} · 候选 ${source.discovered} · 已读 ${source.read} · 入库 ${source.inserted}`
      : "本轮未发现公开候选";
    row.append(heading);
    if (source.entry) {
      const entry = document.createElement("p");
      entry.textContent = source.entry;
      row.append(entry);
    }
    row.append(metrics);
    const detail = [source.matched ? `匹配 ${source.matched} 页` : "", source.pending ? `待处理 ${source.pending}` : "",
      source.fallback_read ? `补读正文 ${source.fallback_read} 页` : "",
      source.failed ? `读取失败 ${source.failed}` : "", source.note,
      source.cooldown_until ? `采集暂停至 ${printDate(source.cooldown_until)}` : ""].filter(Boolean);
    if (detail.length) {
      const note = document.createElement("p");
      note.textContent = detail.join(" · ");
      row.append(note);
    }
    return row;
  }));
}

function renderAutomation(config, lastSync, progress) {
  if (!config) return;
  if (!saving) {
    enabled.checked = config.enabled;
    time.value = config.dailyTime;
  }
  time.disabled = !enabled.checked;
  sync.disabled = config.running;
  syncCategory.disabled = config.running;
  sync.textContent = config.running ? "正在采集…" : "立即采集";
  renderSources(config.running && progress ? progress : lastSync, config.running);
  if (config.running) {
    status(syncStatus, progress ? `已读 ${progress.scanned} 页，新增 ${progress.inserted} 题。正在继续采集…` : "正在读取公开来源…");
    return;
  }
  const upcoming = config.nextRunAt ? "下次 " + printDate(config.nextRunAt) : "每日采集已关闭。";
  const previous = lastSync ? `上次读取 ${lastSync.scanned} 页，新增 ${lastSync.inserted} 题。` : "";
  const error = config.lastRun?.status === "failed" ? config.lastRun.message : lastSync?.error;
  status(syncStatus, [upcoming, previous, error].filter(Boolean).join(" · "), error ? "error" : "");
}

async function refresh() {
  window.clearTimeout(refreshTimer);
  try {
    const bank = await request(path);
    $("bank-count").textContent = `${bank.questions} 道`;
    $("bank-interview-count").textContent = `${bank.questionCounts.interview} 道`;
    $("bank-technical-count").textContent = `${bank.questionCounts.technical} 道`;
    $("bank-posts").textContent = `${bank.posts} 篇`;
    $("bank-updated").textContent = bank.lastSync ? printDate(bank.lastSync.finishedAt) : "等待首次更新";
    list($("bank-platforms"), bank.platforms.map(({ name, questions }) => `${name} · ${questions} 道`), "等待首次采集。");
    if (tagInput) {
      renderTags(bank.tags || []);
      renderAutomation(bank.automation, bank.lastSync, bank.syncProgress);
    }
    if (questionCount !== undefined && questionCount !== bank.questions) {
      document.dispatchEvent(new Event("question-bank-updated"));
    }
    questionCount = bank.questions;
    refreshTimer = window.setTimeout(refresh, bank.automation?.running ? 2500 : 20000);
  } catch (error) {
    if (syncStatus) status(syncStatus, error.message, "error");
    else $("bank-updated").textContent = "暂时无法读取";
    refreshTimer = window.setTimeout(refresh, 20000);
  }
}

async function changeTag(value, remove = false) {
  const tag = value.trim();
  if (!tag || saving) return;
  saving = true;
  add.disabled = true;
  try {
    await request(remove ? path + "/tags?tag=" + encodeURIComponent(tag) : path + "/tags",
      remove ? { method: "DELETE" } : jsonBody({ tag }));
    if (!remove) tagInput.value = "";
    status(tagStatus, remove ? `已移除「${tag}」的采集标签。` : `已加入「${tag}」，下次采集生效。`, "success");
  } catch (error) {
    status(tagStatus, error.message, "error");
  } finally {
    saving = false;
    add.disabled = false;
    await refresh();
  }
}

async function saveAutomation(update) {
  if (saving) return;
  saving = true;
  try {
    await request(path + "/automation", jsonBody(update));
  } catch (error) {
    status(syncStatus, error.message, "error");
  } finally {
    saving = false;
    await refresh();
  }
}

if (tagInput) {
  add.addEventListener("click", () => changeTag(tagInput.value));
  tagInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.isComposing) {
      event.preventDefault();
      changeTag(tagInput.value);
    }
  });
  enabled.addEventListener("change", () => saveAutomation({ enabled: enabled.checked }));
  time.addEventListener("change", () => { if (time.value) saveAutomation({ dailyTime: time.value }); });
  sync.addEventListener("click", async () => {
    sync.disabled = true;
    try {
      const filter = syncCategory.value ? "?category=" + encodeURIComponent(syncCategory.value) : "";
      await request(path + "/sync" + filter, { method: "POST" });
      await refresh();
    } catch (error) {
      status(syncStatus, error.message, "error");
      sync.disabled = false;
    }
  });
}

refresh();
