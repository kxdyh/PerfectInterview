import { $, jsonBody, rememberSession, request, sessionURL, status, tags, waveforms } from "./common.js";

const fileInput = $("resume-file");
const dropzone = $("dropzone");
const role = $("target-role");
const seniority = $("seniority");
const description = $("job-description");
const start = $("start-interview");
const analyze = $("analyze-job");
const mimeTypes = /\.(pdf|docx?|png|jpe?g|jpe|webp|heic|heif|avif|bmp|gif|tiff?|txt|md|csv|json)$/i;
const levels = { intern: "实习", junior: "初级", middle: "中级", senior: "高级" };

let resume;
let suggestedJob;
let job;
let analyzedDescription = "";
let currentImport;
let preparing = false;
let analyzing = false;

function updateSummary() {
  const title = role.value.trim() || suggestedJob?.title;
  const level = levels[seniority.value || job?.seniority || suggestedJob?.seniority];
  $("summary-role").textContent = title ? [title, level].filter(Boolean).join(" · ") : resume ? "按简历内容提问" : "从简历识别";
  $("summary-resume").textContent = currentImport ? "正在分析" : resume ? "已解析" : "待上传";
  start.disabled = !resume || Boolean(currentImport) || preparing || analyzing;
}

async function importFile(file) {
  if (!file) return;
  currentImport?.abort();
  currentImport = null;
  resume = null;
  suggestedJob = null;
  $("resume-preview").hidden = true;
  tags($("project-preview"), []);
  $("file-name").textContent = file.name;
  if (!mimeTypes.test(file.name) || !file.size || file.size > 20 * 1024 * 1024) {
    status($("resume-status"), "请选择支持的简历格式，单份文件应在 20 MB 以内。", "error");
    updateSummary();
    return;
  }
  currentImport = new AbortController();
  const controller = currentImport;
  status($("resume-status"), "正在读取并分析简历，扫描件和图片需要识别文字。");
  updateSummary();
  try {
    const data = await request("/api/v1/resumes/analyze?filename=" + encodeURIComponent(file.name), {
      method: "POST", body: file, headers: { "Content-Type": file.type || "application/octet-stream" },
      signal: controller.signal,
    });
    if (controller !== currentImport) return;
    resume = data.resumeProfile;
    suggestedJob = data.suggestedJobProfile;
    tags($("project-preview"), resume.projects?.map((project) => project.name));
    $("resume-text").textContent = data.extractedTextPreview || "";
    $("resume-preview").hidden = !data.extractedTextPreview;
    status($("resume-status"), ["简历已解析，可以开始面试。", ...(data.warnings || [])].join(" "), "success");
  } catch (error) {
    if (error.name !== "AbortError") {
      status($("resume-status"), error.message, "error");
    }
  } finally {
    if (currentImport === controller) currentImport = null;
    updateSummary();
  }
}

async function loadJob() {
  const text = description.value.trim();
  if (!text) {
    status($("job-status"), "粘贴岗位说明后即可提取要点。", "error");
    return;
  }
  analyzing = true;
  analyze.disabled = true;
  status($("job-status"), "正在提取岗位要点…");
  updateSummary();
  try {
    const data = await request("/api/v1/jobs/analyze", jsonBody({ job_text: text }));
    if (description.value.trim() !== text) return;
    job = data.jobProfile;
    analyzedDescription = text;
    if (!role.value.trim()) role.value = job.title;
    if (job.seniority in levels && !seniority.value) seniority.value = job.seniority;
    tags($("job-tags"), [...new Set([...(job.keywords || []), ...(job.focus_areas || [])])]);
    status($("job-status"), "岗位要点已更新。", "success");
  } finally {
    analyzing = false;
    analyze.disabled = false;
    updateSummary();
  }
}

fileInput.addEventListener("change", () => {
  const [file] = fileInput.files;
  fileInput.value = "";
  importFile(file);
});
for (const eventType of ["dragenter", "dragover"]) {
  dropzone.addEventListener(eventType, (event) => {
    event.preventDefault();
    dropzone.classList.add("dragging");
  });
}
dropzone.addEventListener("dragleave", (event) => {
  if (!dropzone.contains(event.relatedTarget)) dropzone.classList.remove("dragging");
});
dropzone.addEventListener("drop", (event) => {
  event.preventDefault();
  dropzone.classList.remove("dragging");
  importFile(event.dataTransfer.files[0]);
});
role.addEventListener("input", updateSummary);
seniority.addEventListener("change", updateSummary);
description.addEventListener("input", () => {
  if (description.value.trim() !== analyzedDescription) {
    $("job-tags").hidden = true;
    status($("job-status"));
  }
});
analyze.addEventListener("click", () => loadJob().catch((error) => status($("job-status"), error.message, "error")));

$("setup-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (start.disabled) return;
  preparing = true;
  status($("setup-status"), "正在准备面试房间…");
  updateSummary();
  try {
    if (description.value.trim() && description.value.trim() !== analyzedDescription) await loadJob();
    const sessionId = crypto.randomUUID();
    const source = description.value.trim() && description.value.trim() === analyzedDescription ? job : suggestedJob;
    const title = role.value.trim() || source?.title;
    await request("/api/v1/sessions", jsonBody({
      session_id: sessionId,
      resume_profile: resume,
      job_profile: title || seniority.value ? {
        job_id: source?.job_id || sessionId + "-job",
        title: title || "简历面试",
        seniority: seniority.value || source?.seniority || "junior",
        keywords: source?.keywords || [],
        focus_areas: source?.focus_areas || [],
        technical_stack: source?.technical_stack ?? null,
      } : null,
    }));
    rememberSession(sessionId);
    location.href = sessionURL("interview.html", sessionId) + "&start=1";
  } catch (error) {
    status($("setup-status"), error.message, "error");
  } finally {
    preparing = false;
    updateSummary();
  }
});

waveforms();
request("/healthz").then(() => {
  $("service-status").dataset.online = "true";
  $("service-status").lastChild.textContent = "服务已就绪";
}).catch(() => { $("service-status").lastChild.textContent = "服务暂不可用"; });
updateSummary();
