/** Cover letter pipeline browser UI */

const state = {
  catalog: null,
  jobs: [],
  inboxRuns: [],
  selectedJob: null,
  selectedInbox: null,
  busy: false,
  activeCount: 0,
  selectedRunId: null,
  pendingJump: false,
  lastStatus: null,
};

const $ = (sel) => document.querySelector(sel);

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok && !data.status) {
    throw new Error(data.error || data.message || `HTTP ${res.status}`);
  }
  return data;
}

function appendLog(line) {
  const out = $("#log-output");
  out.textContent += line + (line.endsWith("\n") ? "" : "\n");
  if ($("#log-autoscroll").checked) {
    out.scrollTop = out.scrollHeight;
  }
}

function connectLogs() {
  const es = new EventSource("/events/logs");
  es.onmessage = (ev) => {
    try {
      const { line } = JSON.parse(ev.data);
      appendLog(line);
    } catch {
      appendLog(ev.data);
    }
  };
  es.onerror = () => {
    setTimeout(connectLogs, 2000);
    es.close();
  };
}

function jobIsRunning(job) {
  if (!state.lastStatus || !job) return false;
  const path = job.display_path || job.path;
  return (state.lastStatus.runs || []).some(
    (r) =>
      (r.state === "running" || r.state === "waiting_for_input") &&
      r.job_path &&
      (r.job_path === path || r.job_path === job.path),
  );
}

function setRunStatus(status) {
  state.lastStatus = status;
  const el = $("#run-status");
  const active = status.active_count || 0;
  state.activeCount = active;
  state.busy = active > 0;

  if (active > 1) {
    el.textContent = `${active} running`;
    el.className = "run-status running";
  } else {
    const s = status.state || "idle";
    el.textContent = s.replace(/_/g, " ");
    el.className = `run-status ${s}`;
  }

  $("#btn-stop").disabled = !state.busy;
  updatePipelineButtons();
  renderActiveRuns(status);
  renderActionPanel(status);
}

function updatePipelineButtons() {
  const hasJob = !!state.selectedJob;
  const sameJobBusy = jobIsRunning(state.selectedJob);
  $("#btn-run-to-cv").disabled = !hasJob || sameJobBusy;
  $("#btn-run-pipeline").disabled = !hasJob || sameJobBusy;
}

function renderActiveRuns(status) {
  const box = $("#active-runs");
  const list = $("#active-runs-list");
  const runs = (status.runs || []).filter(
    (r) => r.state === "running" || r.state === "waiting_for_input",
  );
  if (!runs.length) {
    box.classList.add("hidden");
    list.innerHTML = "";
    return;
  }
  box.classList.remove("hidden");
  list.innerHTML = "";
  for (const run of runs) {
    const li = document.createElement("li");
    li.innerHTML = `
      <span class="run-state ${escapeHtml(run.state)}">${escapeHtml(
        run.state.replace(/_/g, " "),
      )}</span>
      <span class="run-label" title="${escapeHtml(run.label)}">${escapeHtml(
        run.label,
      )}</span>
      <button class="btn btn-small" data-stop="${escapeHtml(run.id)}">Stop</button>`;
    if (run.state === "waiting_for_input") {
      li.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        state.selectedRunId = run.id;
        renderActionPanel(status);
      });
    }
    list.appendChild(li);
  }
  list.querySelectorAll("[data-stop]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      await api("/api/run/stop", {
        method: "POST",
        body: JSON.stringify({ run_id: btn.dataset.stop }),
      });
      await pollStatus();
    });
  });
}

async function pollStatus() {
  try {
    const status = await api("/api/run/status");
    setRunStatus(status);
    if (
      status.state === "done" ||
      status.state === "error" ||
      status.state === "stopped" ||
      (status.runs || []).some((r) =>
        ["done", "error", "stopped"].includes(r.state),
      )
    ) {
      await refreshJobs();
    }
  } catch (err) {
    console.error(err);
  }
}

function renderStepRail(steps) {
  const rail = $("#step-rail");
  rail.innerHTML = "";
  if (!state.catalog) return;
  for (const step of state.catalog.pipeline_steps) {
    if (step.num === "00") continue;
    const st = (steps && steps[step.num]) || "missing";
    const chip = document.createElement("div");
    chip.className = `step-chip ${st}`;
    chip.title = step.description;
    chip.innerHTML = `<span class="num">${step.num}</span><span>${step.title.split(" ")[0]}</span>`;
    chip.addEventListener("click", () => {
      $("#start-from").value = step.num;
    });
    rail.appendChild(chip);
  }
}

function renderJobs(filter = "") {
  const list = $("#job-list");
  list.innerHTML = "";
  const q = filter.trim().toLowerCase();
  const jobs = state.jobs.filter((j) => {
    if (!q) return true;
    return (
      j.display_path.toLowerCase().includes(q) ||
      j.company.toLowerCase().includes(q) ||
      j.job.toLowerCase().includes(q)
    );
  });

  for (const job of jobs) {
    const li = document.createElement("li");
    if (state.selectedJob && state.selectedJob.path === job.path) {
      li.classList.add("selected");
    }
    const costBit = formatCostShort(job.usage);
    const running = jobIsRunning(job);
    li.innerHTML = `
      <span class="job-name">${escapeHtml(job.company)} — ${escapeHtml(job.job)}${
        job.language === "en" ? ' <span class="lang-badge">EN</span>' : ""
      }${
        running ? ' <span class="job-cost">● running</span>' : ""
      }</span>
      <span class="job-meta">${escapeHtml(job.display_path)} · ${job.storage}${
        costBit ? ` · <span class="job-cost">${escapeHtml(costBit)}</span>` : ""
      }</span>`;
    li.addEventListener("click", () => selectJob(job));
    list.appendChild(li);
  }
}

function formatCostShort(usage) {
  if (!usage || !(usage.calls > 0)) return "";
  return `$${Number(usage.usd).toFixed(2)}`;
}

function formatCostDetail(usage) {
  if (!usage || !(usage.calls > 0)) return "";
  const parts = Object.entries(usage.by_provider || {})
    .sort((a, b) => b[1] - a[1])
    .map(([p, u]) => `${p} $${Number(u).toFixed(3)}`);
  const asOf = usage.pricing_as_of ? ` · prices as of ${usage.pricing_as_of}` : "";
  return `Est. cost $${Number(usage.usd).toFixed(3)} (${usage.calls} calls${
    parts.length ? ": " + parts.join(", ") : ""
  })${asOf}`;
}

function renderInbox() {
  const list = $("#inbox-list");
  list.innerHTML = "";
  for (const run of state.inboxRuns) {
    const li = document.createElement("li");
    if (state.selectedInbox && state.selectedInbox.path === run.path) {
      li.classList.add("selected");
    }
    li.innerHTML = `
      <span class="job-name">${escapeHtml(run.display_path)}</span>
      <span class="job-meta">${run.source || "inbox"} · ${run.job_count} jobs</span>`;
    li.addEventListener("click", () => selectInbox(run));
    list.appendChild(li);
  }
}

function renderPromoteJobs() {
  const list = $("#promote-jobs");
  list.innerHTML = "";
  const run = state.selectedInbox;
  $("#btn-promote").disabled = !run;
  if (!run) {
    $("#promote-hint").textContent = "Select an inbox run above.";
    return;
  }
  $("#promote-hint").textContent = `${run.display_path} — select jobs to promote:`;
  for (const job of run.jobs) {
    const li = document.createElement("li");
    li.innerHTML = `
      <input type="checkbox" value="${job.number}" id="promote-${job.number}">
      <label for="promote-${job.number}">
        <strong>#${job.number}</strong> ${escapeHtml(job.company)} — ${escapeHtml(job.title)}
      </label>`;
    list.appendChild(li);
  }
}

function selectJob(job) {
  state.selectedJob = job;
  $("#selected-job-title").textContent = `${job.company} — ${job.job}`;
  $("#selected-job-path").textContent = job.display_path;
  const costEl = $("#selected-job-cost");
  const detail = formatCostDetail(job.usage);
  if (detail) {
    costEl.textContent = detail;
    costEl.classList.remove("hidden");
  } else {
    costEl.textContent = "";
    costEl.classList.add("hidden");
  }
  renderStepRail(job.steps);
  $("#output-language").value = job.language === "en" ? "en" : "de";
  renderJobs($("#job-filter").value);
  updatePipelineButtons();
}

function selectInbox(run) {
  state.selectedInbox = run;
  renderInbox();
  renderPromoteJobs();
  document.querySelector('.tab[data-tab="promote"]').click();
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function respond(value) {
  const body = { value };
  if (state.selectedRunId) body.run_id = state.selectedRunId;
  await api("/api/prompt/respond", {
    method: "POST",
    body: JSON.stringify(body),
  });
  await pollStatus();
}

function waitingRun(status) {
  const runs = status.runs || [];
  if (state.selectedRunId) {
    const match = runs.find(
      (r) => r.id === state.selectedRunId && r.state === "waiting_for_input",
    );
    if (match) return match;
  }
  return (
    runs.find((r) => r.state === "waiting_for_input") ||
    (status.prompt && status.state === "waiting_for_input"
      ? { id: status.run_id, prompt: status.prompt, label: status.kind }
      : null)
  );
}

function renderActionPanel(status) {
  const panel = $("#action-panel");
  const buttons = $("#action-buttons");
  const form = $("#action-form");
  buttons.innerHTML = "";
  form.classList.add("hidden");

  const run = waitingRun(status || {});
  const prompt = run && run.prompt;

  if (!prompt) {
    panel.classList.add("hidden");
    state.pendingJump = false;
    return;
  }

  state.selectedRunId = run.id || state.selectedRunId;
  panel.classList.remove("hidden");
  const kind = prompt.kind;
  const title = titleForPrompt(prompt);
  $("#action-title").textContent = run.label
    ? `${title} — ${run.label}`
    : title;
  $("#action-desc").textContent = descForPrompt(prompt);

  if (kind === "step_confirm") {
    addBtn("Run step", "y", true);
    addBtn("Skip", "s");
    addBtn("Jump to step…", "j");
    addBtn("Quit", "q");
    return;
  }

  if (kind === "choice") {
    const menu = prompt.menu;
    const items =
      menu === "after_cv"
        ? state.catalog.after_cv_menu
        : menu === "after_letter"
          ? state.catalog.after_letter_menu
          : menu === "refine_target"
            ? state.catalog.refine_target_options
            : [];
    for (const item of items) {
      addBtn(item.label, item.key || item.value);
    }
    return;
  }

  if (kind === "jump_step") {
    showJumpPicker(true);
    return;
  }

  if (kind === "yes_no") {
    addBtn("Yes", "y", true);
    addBtn("No", "n");
    return;
  }

  if (kind === "opener") {
    addBtn("Option A", "a", true);
    if (prompt.has_b) {
      addBtn("Option B", "b");
      addBtn("Both (A + B)", "c");
    }
    return;
  }

  if (kind === "multiline" || kind === "line") {
    form.classList.remove("hidden");
    $("#action-text").value = "";
    $("#action-text").placeholder = prompt.message || "Enter text…";
    return;
  }

  addBtn("OK", "", true);

  function addBtn(label, value, primary = false) {
    const btn = document.createElement("button");
    btn.className = `btn${primary ? " btn-primary" : ""}`;
    btn.textContent = label;
    btn.addEventListener("click", async () => {
      if (value === "__jump__") {
        await respond("j");
        return;
      }
      await respond(value);
    });
    buttons.appendChild(btn);
  }
}

function showJumpPicker(standalone = false) {
  const buttons = $("#action-buttons");
  if (!standalone) buttons.innerHTML = "";
  const label = document.createElement("p");
  label.className = "hint";
  label.textContent = "Pick a step:";
  buttons.appendChild(label);
  for (const num of state.catalog.jump_steps) {
    const step = state.catalog.pipeline_steps.find((s) => s.num === num);
    const btn = document.createElement("button");
    btn.className = "btn";
    btn.textContent = `${num} ${step ? step.title : ""}`;
    btn.addEventListener("click", async () => {
      state.pendingJump = false;
      const value = standalone ? num : `jump:${num}`;
      await respond(value);
    });
    buttons.appendChild(btn);
  }
}

function titleForPrompt(prompt) {
  switch (prompt.kind) {
    case "step_confirm":
      return `Step ${prompt.step_num || ""} — ${prompt.title || "Confirm"}`;
    case "choice":
      if (prompt.menu === "after_cv") return "After CV — next step?";
      if (prompt.menu === "after_letter") return "After letter — next step?";
      if (prompt.menu === "refine_target") return "Apply feedback to?";
      return "Choose an option";
    case "jump_step":
      return "Jump to step";
    case "yes_no":
      return "Confirm";
    case "opener":
      return "Choose opening paragraph";
    case "multiline":
      return "Your feedback";
    default:
      return "Input required";
  }
}

function descForPrompt(prompt) {
  if (prompt.explanation) return prompt.explanation;
  if (prompt.message) return String(prompt.message).slice(0, 200);
  return "";
}

async function refreshJobs() {
  const [jobsRes, inboxRes, storageRes] = await Promise.all([
    api("/api/jobs"),
    api("/api/inbox"),
    api("/api/storage"),
  ]);
  state.jobs = jobsRes.jobs || [];
  state.inboxRuns = inboxRes.runs || [];
  $("#write-root").textContent = storageRes.write_root || "";
  if (inboxRes.defaults) {
    if (!$("#mode-b-urls").value) $("#mode-b-urls").value = inboxRes.defaults.links_txt || "";
    if (!$("#mode-c-url").value) $("#mode-c-url").value = inboxRes.defaults.search_url_txt || "";
    if (!$("#mode-stepstone-url").value) {
      $("#mode-stepstone-url").value = inboxRes.defaults.stepstone_url_txt || "";
    }
  }
  renderJobs($("#job-filter").value);
  renderInbox();
  renderPromoteJobs();
  if (state.selectedJob) {
    const updated = state.jobs.find((j) => j.path === state.selectedJob.path);
    if (updated) selectJob(updated);
  }
}

async function startPipeline({ until = null } = {}) {
  if (!state.selectedJob) return;
  const path = state.selectedJob.display_path || state.selectedJob.path;
  const mode = until ? `to CV (--until ${until})` : "interactive";
  appendLog(`\n>>> Starting pipeline (${mode}): ${path}\n`);
  const body = {
    job_path: path,
    start_from: $("#start-from").value,
    language: $("#output-language").value,
  };
  if (until) body.until = until;
  const data = await api("/api/run/pipeline", {
    method: "POST",
    body: JSON.stringify(body),
  });
  if (!data.ok) appendLog(`Error: ${data.message}\n`);
  await pollStatus();
}

async function init() {
  state.catalog = await api("/api/catalog");
  await refreshJobs();
  connectLogs();
  setInterval(pollStatus, 800);

  $("#job-filter").addEventListener("input", (e) => renderJobs(e.target.value));

  $("#btn-run-to-cv").addEventListener("click", () => startPipeline({ until: "04" }));
  $("#btn-run-pipeline").addEventListener("click", () => startPipeline());
  $("#output-language").addEventListener("change", async () => {
    const lang = $("#output-language").value;
    if (!state.selectedJob) return;
    const path = state.selectedJob.display_path || state.selectedJob.path;
    try {
      await api("/api/job/language", {
        method: "POST",
        body: JSON.stringify({ path, language: lang }),
      });
      state.selectedJob.language = lang;
      renderJobs($("#job-filter").value);
    } catch (err) {
      appendLog(`Language update failed: ${err.message}\n`);
    }
  });
  $("#btn-stop").addEventListener("click", async () => {
    await api("/api/run/stop", { method: "POST", body: "{}" });
    await pollStatus();
  });
  $("#btn-clear-log").addEventListener("click", () => {
    $("#log-output").textContent = "";
  });

  $("#btn-action-submit").addEventListener("click", async () => {
    await respond($("#action-text").value);
  });

  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      tab.classList.add("active");
      $(`#${tab.dataset.tab}`).classList.add("active");
    });
  });

  $("#btn-mode-a").addEventListener("click", async () => {
    const url = $("#mode-a-url").value.trim();
    if (!url) return alert("Enter a LinkedIn job URL.");
    const untilCv = $("#mode-a-until-cv").checked;
    appendLog(`\n>>> Mode A: ${url}${untilCv ? " (--until 04)" : ""}\n`);
    const body = {
      mode: "A",
      url,
      force: $("#mode-a-force").checked,
      language: $("#mode-a-language").value,
    };
    if (untilCv) body.until = "04";
    const data = await api("/api/run/scrape", {
      method: "POST",
      body: JSON.stringify(body),
    });
    if (!data.ok) appendLog(`Error: ${data.message}\n`);
    await pollStatus();
  });

  $("#btn-mode-b").addEventListener("click", async () => {
    const linksText = $("#mode-b-urls").value;
    const hasUrl = linksText
      .split("\n")
      .map((u) => u.trim())
      .some((u) => u && !u.startsWith("#"));
    if (!hasUrl) return alert("Enter at least one job URL (or keep URLs in scraper/links.txt).");
    appendLog("\n>>> Mode B batch scrape\n");
    const data = await api("/api/run/scrape", {
      method: "POST",
      body: JSON.stringify({
        mode: "B",
        links_text: linksText,
        visible: $("#mode-b-visible").checked,
        force: $("#mode-b-force").checked,
      }),
    });
    if (!data.ok) appendLog(`Error: ${data.message}\n`);
    await pollStatus();
  });

  $("#btn-mode-c").addEventListener("click", async () => {
    const url = $("#mode-c-url").value.trim();
    appendLog("\n>>> Mode C search scrape\n");
    const body = {
      mode: "C",
      url,
      visible: $("#mode-c-visible").checked,
    };
    const jobs = $("#mode-c-jobs").value;
    const pages = $("#mode-c-pages").value;
    if (jobs) body.max_jobs = parseInt(jobs, 10);
    if (pages) body.max_pages = parseInt(pages, 10);
    const data = await api("/api/run/scrape", { method: "POST", body: JSON.stringify(body) });
    if (!data.ok) appendLog(`Error: ${data.message}\n`);
    await pollStatus();
  });

  $("#btn-mode-stepstone").addEventListener("click", async () => {
    appendLog("\n>>> StepStone search scrape\n");
    const body = {
      mode: "stepstone",
      url: $("#mode-stepstone-url").value.trim(),
      visible: $("#mode-stepstone-visible").checked,
    };
    const jobs = $("#mode-stepstone-jobs").value;
    const pages = $("#mode-stepstone-pages").value;
    if (jobs) body.max_jobs = parseInt(jobs, 10);
    if (pages) body.max_pages = parseInt(pages, 10);
    const data = await api("/api/run/scrape", { method: "POST", body: JSON.stringify(body) });
    if (!data.ok) appendLog(`Error: ${data.message}\n`);
    await pollStatus();
  });

  $("#btn-mode-d").addEventListener("click", async () => {
    const company = $("#mode-d-company").value.trim();
    const job = $("#mode-d-job").value.trim();
    if (!company || !job) return alert("Enter company and job title.");
    appendLog(`\n>>> Mode D: ${company} / ${job}\n`);
    const data = await api("/api/run/new-application", {
      method: "POST",
      body: JSON.stringify({ company, job }),
    });
    if (!data.ok) appendLog(`Error: ${data.message}\n`);
    await pollStatus();
    await refreshJobs();
  });

  $("#btn-promote").addEventListener("click", async () => {
    if (!state.selectedInbox) return;
    const numbers = [...document.querySelectorAll("#promote-jobs input:checked")].map(
      (el) => parseInt(el.value, 10),
    );
    if (!numbers.length) return alert("Select at least one job.");
    appendLog(`\n>>> Promote: ${numbers.join(", ")}\n`);
    const data = await api("/api/run/promote", {
      method: "POST",
      body: JSON.stringify({
        inbox_path: state.selectedInbox.display_path || state.selectedInbox.path,
        numbers,
      }),
    });
    if (!data.ok) appendLog(`Error: ${data.message}\n`);
    await pollStatus();
    await refreshJobs();
  });

  await pollStatus();
}

init().catch((err) => {
  appendLog(`Init error: ${err.message}\n`);
  console.error(err);
});
