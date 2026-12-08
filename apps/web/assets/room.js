import { $, currentSession, list, quotes, request, scoreBars, sessionAPI, sessionURL, status, waveforms } from "./common.js";
import { InterviewAudio, pcmBase64 } from "./audio.js";

const sessionId = currentSession();
const stage = document.querySelector(".live-stage");
const mic = $("mic");
const connect = $("connect");
const finish = $("finish");
const skipIntroduction = $("skip-introduction");
const introductionStage = $("introduction-stage");
const autoSubmit = $("auto-submit");
const transcript = $("transcript");
const stageItems = document.querySelectorAll("[data-interview-stage]");
const stageLabels = { introduction: "自我介绍", technical: "技术面试", project: "项目追问" };
const stageDescriptions = {
  introduction: "请用 1–2 分钟做自我介绍。",
  technical: "回答与简历或岗位说明相关的技术基础题。",
  project: "结合项目经历说明你的做法、取舍和验证过程。",
};
const entries = new Map();
const phases = {
  idle: "未连接", connecting: "连接中", listening: "等你回答",
  transcribing: "正在转写", thinking: "正在回应", speaking: "面试官在说",
};
const exchangeLabels = {
  greeting: "你 · 交流", audio_check: "你 · 确认声音", think: "你 · 请求思考",
  repeat: "你 · 请求复述", clarify: "你 · 澄清问题", unclear: "你 · 待确认", probe: "你的回答 · 待补充",
};
let socket;
let connected = false;
let phase = "idle";
let playing = false;
let muted = false;
let recording = false;
let startingMic = false;
let flushing = false;
let waitingTranscript = false;
let awaitingQuestion = false;
let questionReady = false;
let finished = false;
let finishing = false;
let ready = false;
let introducing = true;
let skippingIntroduction = false;
let questionCount = 0;
let draftQuestion = "";
let draftReply;
let replying = false;
let sameQuestion = false;
let pendingEntry;
let assessmentTurn = "";
let quietMs = 0;
let voicedMs = 0;
let overlapMs = 0;

const audio = new InterviewAudio((active) => {
  playing = active;
  renderState();
});

function renderState() {
  const stageState = $("stage-state");
  stageState.lastElementChild.textContent = recording ? "正在录音"
    : playing ? phases.speaking
    : waitingTranscript ? phases.transcribing
    : phase === "listening" && introducing ? "等你介绍"
    : phases[phase] || phases.idle;
  stageState.dataset.live = String(recording || playing);
  stage.dataset.voice = recording ? "user" : playing ? "ai" : "idle";
  const connection = $("connection");
  connection.dataset.online = String(connected);
  connection.lastElementChild.textContent = connected ? "房间已连接" : phase === "connecting" ? "正在连接" : "房间未连接";
  connect.hidden = connected || finished;
  connect.disabled = !ready || phase === "connecting";
  connect.textContent = phase === "connecting" ? "连接中…" : "连接房间";
  mic.hidden = !connected || finished;
  mic.disabled = startingMic || flushing || waitingTranscript || awaitingQuestion || skippingIntroduction || (!recording && !questionReady);
  const action = introducing ? "介绍" : "回答";
  mic.textContent = recording ? "结束" + action : startingMic ? "正在打开麦克风…" : (sameQuestion ? "继续" : "开始") + action;
  skipIntroduction.hidden = !connected || finished || !introducing;
  skipIntroduction.disabled = startingMic || flushing || waitingTranscript || skippingIntroduction || finishing;
  $("interrupt").disabled = !connected || skippingIntroduction || (!playing && phase !== "speaking");
  finish.disabled = !ready || finished || finishing || recording || startingMic || flushing || waitingTranscript;
}

function scrollTranscript() { transcript.scrollTop = transcript.scrollHeight; }

function newEntry(role, label, text) {
  $("transcript-empty").hidden = true;
  const entry = document.createElement("article");
  entry.className = "transcript-entry";
  entry.dataset.role = role;
  const title = document.createElement("strong");
  title.textContent = label;
  const content = document.createElement("p");
  content.textContent = text;
  entry.append(title, content);
  transcript.append(entry);
  scrollTranscript();
  return content;
}

function setInterviewStage(step) {
  introducing = step === "introduction";
  autoSubmit.closest("label").hidden = introducing;
  $("room-description").textContent = stageDescriptions[step];
  for (const item of stageItems) {
    if (item.dataset.interviewStage === step) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
  }
  if (!introducing && !questionCount) {
    $("focus-label").textContent = "等待首题";
    $("live-question").textContent = "面试官正在准备第一道题。";
  }
}

function showIntroduction(prompt) {
  if (!entries.has("introduction")) entries.set("introduction", newEntry("interviewer", "面试官 · 开场", prompt));
  if (introducing) {
    $("focus-label").textContent = "自我介绍";
    $("live-question").textContent = prompt;
  }
}

function showIntroductionAnswer(text) {
  const entry = entries.get("introduction-answer") || pendingEntry || newEntry("candidate", "你的自我介绍", "");
  entry.textContent = text;
  entries.set("introduction-answer", entry);
  scrollTranscript();
}

function showQuestion(turnId, index, focus, text, step = "project") {
  setInterviewStage(step);
  const key = turnId || "question-" + index;
  if (entries.has(key)) entries.get(key).textContent = text;
  else entries.set(key, newEntry("interviewer", stageLabels[step] + " · 第 " + index + " 题", text));
  questionCount = Math.max(questionCount, index);
  $("turn-count").textContent = questionCount + " 轮";
  $("focus-label").textContent = focus || "当前问题";
  $("live-question").textContent = text;
}

function showScore(score, metrics) {
  const element = $("assessment-results");
  element.hidden = false;
  status($("assessment-status"));
  $("score-summary").textContent = score.summary;
  scoreBars($("scores"), {
    ...score, job_match: score.jobMatch ?? score.job_match,
    technical_accuracy: score.technicalAccuracy ?? score.technical_accuracy,
  });
  quotes($("evidence"), score.evidence);
  list($("tips"), score.improvementTips || score.improvement_tips);
  const audioText = metrics ? [
    "录音 " + metrics.duration_seconds + " 秒",
    "长停顿 " + metrics.pause_count + " 次",
    metrics.characters_per_minute && "约 " + metrics.characters_per_minute + " 字符/分钟",
  ].filter(Boolean).join(" · ") : "";
  status($("audio-metrics"), audioText);
}

function send(payload) {
  if (socket?.readyState !== WebSocket.OPEN) return false;
  socket.send(JSON.stringify(payload));
  return true;
}

function interrupt(reason = "manual_stop") {
  muted = true;
  audio.stopPlayback();
  send({ type: "assistant.interrupt", reason });
  status($("room-status"), introducing ? "已停播，可以开始介绍。" : "已停播，可以继续回答。", "success");
}

function onFrame(pcm, level) {
  if (!recording && !flushing) return;
  if (socket?.bufferedAmount > 1_000_000) {
    if (introducing) {
      status($("room-status"), "录音上传中断，请重新连接房间后再介绍。", "error");
      socket.close();
    } else if (recording) finishAnswer(false);
    return;
  }
  send({ type: "audio.chunk", payloadBase64: pcmBase64(pcm) });
  if (!recording) return;
  const frameMs = pcm.length / 16;
  stage.style.setProperty("--input-gain", Math.min(.88, .24 + level * 6).toFixed(2));
  if (level >= .018) {
    voicedMs += frameMs;
    quietMs = 0;
    overlapMs = playing ? overlapMs + frameMs : 0;
    if (overlapMs >= 200) interrupt("speech_detected");
  } else {
    quietMs += frameMs;
    overlapMs = 0;
  }
  if (!introducing && autoSubmit.checked && voicedMs >= 360 && quietMs >= 1600) finishAnswer(true);
}

async function startAnswer() {
  startingMic = true;
  renderState();
  try {
    if (await audio.startCapture(onFrame) && connected) {
      quietMs = 0;
      voicedMs = 0;
      overlapMs = 0;
      recording = true;
      status($("room-status"), introducing ? "正在收音，说完点击「结束介绍」。" : "正在收音，说完点击「结束回答」。");
    }
  } catch (error) {
    const message = error.name === "NotAllowedError"
      ? "请允许网页使用麦克风，然后重试。"
      : error.name === "NotFoundError" ? "未找到麦克风，请连接设备后重试。" : error.message;
    status($("room-status"), message, "error");
  } finally {
    startingMic = false;
    renderState();
  }
}

async function finishAnswer(automatic) {
  if (!recording) return;
  recording = false;
  flushing = true;
  renderState();
  try {
    await audio.stopCapture(true);
    if (!send({ type: "answer.commit" })) return;
    waitingTranscript = true;
    awaitingQuestion = true;
    questionReady = false;
    const message = introducing ? "介绍已提交，正在转写。" : "回答已提交，正在转写。";
    status($("room-status"), automatic ? "检测到停顿，回答已提交。" : message);
  } finally {
    flushing = false;
    renderState();
  }
}

function receiveIntroductionAnswer(event) {
  if (event.text && !event.intent && !event.failed) {
    showIntroductionAnswer(event.text);
    setInterviewStage("technical");
    status($("room-status"), "自我介绍已提交。", "success");
  } else {
    pendingEntry?.closest("article").remove();
    phase = "listening";
    awaitingQuestion = false;
    questionReady = true;
    sameQuestion = true;
    if (!event.text || event.intent === "unclear") {
      status($("room-status"), "没有识别到自我介绍，请再说一次。", "error");
    } else {
      const message = event.intent === "audio_check" ? "可以听到你的声音，准备好后请继续介绍。" : "准备好后，点击「继续介绍」。";
      status($("room-status"), message);
    }
  }
  pendingEntry = null;
}


function receive(event) {
  switch (event.type) {
    case "session.connected":
      connected = true;
      phase = "listening";
      setInterviewStage(event.stage || (event.introductionPending ? "introduction" : "technical"));
      if (event.introductionAnswer) showIntroductionAnswer(event.introductionAnswer);
      if (event.introductionSkipped) introductionStage.textContent = "自我介绍（已跳过）";
      status($("room-status"), introducing ? "已连接，正在等待面试官开场。" : "已连接，正在等待面试官提问。", "success");
      break;
    case "room.phase.changed":
      phase = event.phase;
      break;
    case "assistant.response.created":
      if (event.purpose === "introduction" && (!introducing || skippingIntroduction)) break;
      muted = false;
      draftQuestion = "";
      draftReply = null;
      replying = event.purpose === "exchange";
      if (!recording) status($("room-status"), replying ? "面试官正在回应，稍后继续当前题。" : "");
      break;
    case "assistant.transcript.delta":
      if (!muted) {
        if (replying) {
          draftReply ||= newEntry("interviewer-exchange", "面试官 · 回应", "");
          draftReply.textContent += event.delta;
          scrollTranscript();
        } else {
          draftQuestion += event.delta;
          $("live-question").textContent = draftQuestion;
        }
      }
      break;
    case "assistant.audio.delta":
      if (!muted) audio.play(event.deltaBase64);
      break;
    case "interviewer.introduction":
      if (skippingIntroduction) break;
      showIntroduction(event.text);
      questionReady = true;
      awaitingQuestion = false;
      status($("room-status"), "准备好后点击「开始介绍」，说完点击「结束介绍」。");
      break;
    case "introduction.skipped":
      skippingIntroduction = false;
      questionReady = false;
      awaitingQuestion = true;
      sameQuestion = false;
      phase = "thinking";
      introductionStage.textContent = "自我介绍（已跳过）";
      setInterviewStage("technical");
      status($("room-status"), "已跳过自我介绍，面试官正在准备第一道题。");
      break;
    case "interviewer.question":
      showQuestion(event.turnId, event.turnIndex || questionCount + 1, event.focus, event.text, event.stage);
      sameQuestion = Boolean(event.activeQuestion && event.activeQuestion !== event.text);
      if (sameQuestion) $("live-question").textContent = event.activeQuestion;
      if (event.communitySource) {
        const message = event.stage === "technical" ? "本题来自技术八股题库。" : "本题参考公开面经，结合了你的简历项目。";
        status($("room-status"), message, "success");
      } else if (event.technicalSkipped) {
        status($("room-status"), "简历和岗位说明里的技术栈待确认，本场进入项目追问。");
      }
      questionReady = true;
      awaitingQuestion = false;
      break;
    case "interviewer.replied":
      if (event.text) {
        draftReply ||= newEntry("interviewer-exchange", "面试官 · 回应", "");
        draftReply.textContent = event.text;
        if (event.intent === "probe") {
          draftReply.previousElementSibling.textContent = "面试官 · 补问";
          $("live-question").textContent = event.text;
        }
      }
      draftReply = null;
      replying = false;
      sameQuestion = true;
      questionReady = true;
      awaitingQuestion = false;
      status($("room-status"), event.intent === "probe"
        ? "准备好后，点击「继续回答」补充这个细节。" : "原题待回答，准备好后点击「继续回答」。", "success");
      break;
    case "transcript.partial":
      if (skippingIntroduction) break;
      if (!pendingEntry) pendingEntry = newEntry("candidate", introducing ? "你的自我介绍" : "你", "");
      pendingEntry.textContent = event.text;
      scrollTranscript();
      break;
    case "transcript.final":
      waitingTranscript = false;
      if (event.stage === "introduction") {
        receiveIntroductionAnswer(event);
        break;
      }
      if (!event.text) {
        if (pendingEntry) pendingEntry.closest("article").remove();
        if (event.intent === "unclear") {
          sameQuestion = true;
        } else {
          awaitingQuestion = false;
          questionReady = questionCount > 0;
          status($("room-status"), "没有识别到文字，请重新回答。", "error");
        }
      } else {
        if (!pendingEntry) pendingEntry = newEntry("candidate", "你", "");
        pendingEntry.previousElementSibling.textContent = exchangeLabels[event.intent] || "你的回答";
        if (event.intent) {
          pendingEntry.parentElement.dataset.role = event.intent === "probe" ? "candidate-probe" : "candidate-exchange";
          sameQuestion = true;
        }
        if (event.intent === "probe") {
          assessmentTurn = event.turnId;
          $("assessment-results").hidden = true;
          $("score-turn").textContent = "第 " + questionCount + " 轮";
          status($("assessment-status"), "补充本题后会合并评估。");
        }
        pendingEntry.textContent = event.text;
        status($("room-status"));
        scrollTranscript();
      }
      pendingEntry = null;
      break;
    case "interrupt.confirmed":
      muted = true;
      audio.stopPlayback();
      if (!questionReady && !waitingTranscript) {
        status($("room-status"), "已停播。听到题目后可以开始回答。", "success");
      }
      break;
    case "turn.evaluation.started":
      assessmentTurn = event.turnId;
      $("score-turn").textContent = "第 " + questionCount + " 轮";
      $("assessment-results").hidden = true;
      status($("assessment-status"), "正在根据回答原文评估这一轮。");
      break;
    case "score.updated":
      if (event.turnId === assessmentTurn) showScore(event.scoreCard, event.audioMetrics);
      break;
    case "turn.evaluation.failed":
      if (event.turnId === assessmentTurn) status($("assessment-status"), event.message, "error");
      break;
    case "provider.error":
      waitingTranscript = false;
      awaitingQuestion = false;
      replying = false;
      questionReady = introducing ? entries.has("introduction") : questionCount > 0;
      status($("room-status"), event.message, "error");
      break;
  }
  renderState();
}

async function connectRoom(autoStart = false) {
  if (!sessionId || socket || finished || phase === "connecting") return;
  phase = "connecting";
  questionReady = false;
  renderState();
  status($("room-status"), "正在连接面试官…");
  try {
    if (autoStart) {
      const unlocked = await Promise.race([
        audio.unlock().then(() => true),
        new Promise((resolve) => setTimeout(() => resolve(false), 300)),
      ]);
      if (!unlocked) {
        phase = "idle";
        status($("room-status"), "点击「连接房间」启用语音。");
        renderState();
        return;
      }
    } else await audio.unlock();
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(protocol + "//" + location.host + "/ws/interview/" + encodeURIComponent(sessionId));
    socket = ws;
    ws.addEventListener("message", ({ data }) => {
      const event = JSON.parse(data);
      receive(event);
    });
    ws.addEventListener("close", () => {
      if (socket !== ws) return;
      socket = null;
      connected = false;
      recording = false;
      phase = "idle";
      waitingTranscript = false;
      awaitingQuestion = false;
      skippingIntroduction = false;
      pendingEntry?.closest("article").remove();
      pendingEntry = null;
      audio.stopCapture();
      audio.stopPlayback();
      if (!finishing && !finished && $("room-status").dataset.state !== "error") {
        status($("room-status"), "房间已断开，可以重新连接。", "error");
      }
      renderState();
    });
  } catch (error) {
    phase = "idle";
    status($("room-status"), error.message, "error");
    renderState();
  }
}

connect.addEventListener("click", () => connectRoom());

mic.addEventListener("click", () => recording ? finishAnswer(false) : startAnswer());
skipIntroduction.addEventListener("click", () => {
  if (!introducing || !send({ type: "introduction.skip" })) return;
  skippingIntroduction = true;
  muted = true;
  recording = false;
  audio.stopCapture();
  audio.stopPlayback();
  pendingEntry?.closest("article").remove();
  pendingEntry = null;
  status($("room-status"), "正在跳过自我介绍…");
  renderState();
});
$("interrupt").addEventListener("click", () => interrupt());
finish.addEventListener("click", async () => {
  finishing = true;
  renderState();
  try {
    await request(sessionAPI(sessionId) + "/finish", { method: "POST" });
    finished = true;
    socket?.close();
    audio.stopPlayback();
    location.href = sessionURL("report.html", sessionId);
  } catch (error) {
    status($("room-status"), error.message, "error");
    finishing = false;
    renderState();
  }
});

window.addEventListener("pagehide", () => {
  audio.stopCapture();
  audio.stopPlayback();
  socket?.close();
});

async function initialize() {
  if (!sessionId) {
    status($("room-status"), "请先在首页创建一场面试。", "error");
    return;
  }
  $("report-link").href = sessionURL("report.html", sessionId);
  try {
    const session = await request(sessionAPI(sessionId));
    ready = true;
    finished = session.status === "finished";
    $("room-title").textContent = session.job_profile?.title || "模拟面试";
    const introduction = session.introduction;
    const introductionComplete = introduction?.answer || introduction?.skipped;
    setInterviewStage(session.turns.length ? session.turns[0].stage || "project"
      : introductionComplete ? "technical" : "introduction");
    if (introduction?.skipped) introductionStage.textContent = "自我介绍（已跳过）";
    else if (introduction) {
      showIntroduction(introduction.prompt);
      if (introduction.answer) showIntroductionAnswer(introduction.answer);
    }
    for (const turn of session.turns) {
      showQuestion(turn.turn_id, turn.turn_index, turn.focus, turn.question, turn.stage);
      for (const exchange of turn.exchanges || []) {
        const probe = exchange.intent === "probe";
        if (exchange.candidate) newEntry(probe ? "candidate-probe" : "candidate-exchange", exchangeLabels[exchange.intent] || "你 · 交流", exchange.candidate);
        if (exchange.interviewer) {
          newEntry("interviewer-exchange", probe ? "面试官 · 补问" : "面试官 · 回应", exchange.interviewer);
          if (probe && turn.turn_id === session.current_turn?.turn_id && !turn.answer) {
            $("live-question").textContent = exchange.interviewer;
            status($("assessment-status"), "补充本题后会合并评估。");
          }
        }
      }
      if (turn.answer) {
        const recorded = (turn.exchanges || []).filter(({ intent }) => intent === "probe").map(({ candidate }) => candidate).join("\n");
        const reply = recorded && turn.answer.startsWith(recorded + "\n") ? turn.answer.slice(recorded.length + 1) : turn.answer;
        newEntry("candidate", "你的回答", reply);
      }
      if (turn.score_card) {
        showScore(turn.score_card, turn.audio_metrics);
        $("score-turn").textContent = "第 " + turn.turn_index + " 轮";
      }
    }
    questionReady = Boolean(session.current_turn && !session.current_turn.answer);
    sameQuestion = questionReady && Boolean(session.current_turn.exchanges?.length);
    if (finished) status($("room-status"), "本场已结束，从导航栏查看复盘。", "success");
  } catch (error) {
    status($("room-status"), "找不到这个面试房间，请回到首页创建一场新面试。", "error");
  }
  renderState();
  if (ready && !finished && new URLSearchParams(location.search).get("start") === "1") {
    const url = new URL(location.href);
    url.searchParams.delete("start");
    history.replaceState(null, "", url);
    connectRoom(true);
  }
}

waveforms();
initialize();
