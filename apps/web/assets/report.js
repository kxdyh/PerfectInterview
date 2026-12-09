import { $, currentSession, list, quotes, request, scoreBars, sessionAPI, status } from "./common.js";

const id = currentSession(true);
const note = $("report-status");

function showTurns(turns, introduction, questionReviews = []) {
  const listElement = $("recap");
  const reviews = new Map(questionReviews.map((review) => [review.turn_id, review.reference_answer]));
  const reviewed = turns;
  listElement.replaceChildren(...reviewed.map((turn) => {
    const details = document.createElement("details");
    details.className = "recap-entry";
    const title = document.createElement("summary");
    const stage = turn.stage === "technical" ? "技术面试" : "项目追问";
    const latestFollowUp = [...(turn.exchanges || [])].reverse().find((event) => event.intent === "probe" && event.interviewer);
    title.textContent = stage + " · 第 " + turn.turn_index + " 题　" + (latestFollowUp?.interviewer || turn.question);
    const reply = document.createElement("p");
    reply.className = "recap-answer";
    const answerLabel = document.createElement("strong");
    answerLabel.textContent = "你的回答";
    const parts = (turn.exchanges || []).filter((event) => event.intent === "probe");
    reply.append(answerLabel, document.createTextNode("\n" + (turn.answer || parts.map(({ candidate }) => candidate).join("\n") || "尚未作答。")));
    details.append(title, reply);
    const reference = document.createElement("div");
    reference.className = "recap-reference";
    const referenceLabel = document.createElement("strong");
    referenceLabel.textContent = "参考回答";
    const referenceText = document.createElement("p");
    referenceText.textContent = reviews.get(turn.turn_id) || turn.reference_answer || turn.feedback?.improved_answer_example
      || "暂未生成参考回答，请点击「重新生成复盘」。";
    reference.append(referenceLabel, referenceText);
    details.append(reference);
    if (parts.length && !turn.answer) {
      const pending = document.createElement("p");
      pending.className = "quiet";
      pending.textContent = "本题作答待补充。";
      details.append(pending);
    }
    const source = turn.community_source;
    if (source?.url) {
      const attribution = document.createElement("p");
      attribution.className = "community-source";
      const link = document.createElement("a");
      link.href = source.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = source.platform + " · " + source.title;
      attribution.append(turn.stage === "technical" ? "参考八股　" : "参考面经　", link);
      details.append(attribution);
    }
    if (turn.score_card) {
      const comment = document.createElement("p");
      comment.className = "quiet";
      comment.textContent = turn.score_card.summary;
      const evidence = document.createElement("div");
      evidence.className = "evidence";
      quotes(evidence, turn.score_card.evidence);
      details.append(comment, evidence);
    } else if (turn.answer) {
      const state = document.createElement("p");
      state.className = "quiet";
      state.textContent = "本轮暂无评估。";
      details.append(state);
    }
    return details;
  }));
  if (introduction?.answer) {
    const details = document.createElement("details");
    details.className = "recap-entry";
    const title = document.createElement("summary");
    title.textContent = "自我介绍";
    const reply = document.createElement("p");
    reply.textContent = introduction.answer;
    details.append(title, reply);
    listElement.prepend(details);
  }
  if (listElement.firstElementChild) listElement.firstElementChild.open = true;
  else listElement.textContent = "提交自我介绍或回答后，这里会保留转写。";
}

async function loadReport() {
  if (!id) {
    status(note, "还没有可以复盘的面试。先在首页开始一场练习。");
    return;
  }
  status(note, "正在汇总问答、评分依据和训练建议…");
  $("retry-report").hidden = true;
  try {
    const path = sessionAPI(id);
    const initial = await request(path);
    $("report-role").textContent = initial.job_profile?.title || "模拟面试";
    const data = await request(path + "/report");
    const session = await request(path);
    const reviews = new Map((data.question_reviews || []).map((review) => [review.turn_id, review.reference_answer]));
    $("overall-score").textContent = data.overall_score ?? "—";
    $("report-count").textContent = "已回答 " + data.answered_count + " 题，其中 " + data.assessed_count + " 题已完成评估。";
    scoreBars($("report-scores"), data.score_breakdown);
    list($("training-plan"), data.next_training_plan, "完成面试后查看训练建议。");
    list($("strengths"), data.strengths, "暂无可引用的优势。");
    list($("weaknesses"), [...new Set([...(data.weaknesses || []), ...(data.follow_up_suggestions || [])])], "暂无需要复练的记录。");
    $("report-example").textContent = data.improved_answer_example || "";
    $("example-section").hidden = !data.improved_answer_example;
    showTurns(session.turns || [], session.introduction, data.question_reviews || []);
    $("report-content").hidden = false;
    status(note);
    const missingReferenceAnswer = (session.turns || []).some((turn) =>
      !(reviews.get(turn.turn_id) || turn.reference_answer || turn.feedback?.improved_answer_example));
    if (data.assessed_count < data.answered_count || missingReferenceAnswer) {
      $("retry-report").hidden = false;
    }
  } catch (error) {
    status(note, error.message, "error");
    $("retry-report").hidden = false;
  }
}

$("retry-report").addEventListener("click", loadReport);
loadReport();
