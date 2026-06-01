const form = document.querySelector("#jobForm");
const urlInput = document.querySelector("#urlInput");
const fileInput = document.querySelector("#fileInput");
const fileName = document.querySelector("#fileName");
const selectedFiles = document.querySelector("#selectedFiles");
const dropzone = document.querySelector("#dropzone");
const submitButton = document.querySelector("#submitButton");
const systemState = document.querySelector("#systemState");
const stageTitle = document.querySelector("#stageTitle");
const progressLabel = document.querySelector("#progressLabel");
const progressBar = document.querySelector("#progressBar");
const transcriptOutput = document.querySelector("#transcriptOutput");
const logOutput = document.querySelector("#logOutput");
const copyButton = document.querySelector("#copyButton");
const downloadLink = document.querySelector("#downloadLink");
const downloadAllLink = document.querySelector("#downloadAllLink");
const jobList = document.querySelector("#jobList");

const terminalStatuses = new Set(["complete", "error"]);
const copyButtonDefaultHTML = copyButton.innerHTML;
const selectedDownloadDefaultHTML = downloadLink.innerHTML;
const downloadAllDefaultHTML = downloadAllLink.innerHTML;

let activeJobIds = [];
let jobsById = new Map();
let selectedJobId = null;
let batchDownloadUrl = null;
let pollTimer = null;

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => (
    {
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[char]
  ));
}

function statusText(job) {
  if (job.status === "complete") {
    return "Complete";
  }
  if (job.status === "error") {
    return "Failed";
  }
  return `${Math.max(0, Math.min(100, Number(job.progress) || 0))}%`;
}

function renderHeaderStatus(selectedJob) {
  if (activeJobIds.length <= 1) {
    setProgress(selectedJob?.progress || 0, selectedJob?.stage || "Ready");
    return;
  }

  const batchJobs = activeJobIds.map((jobId) => jobsById.get(jobId)).filter(Boolean);
  const total = batchJobs.length;
  const completed = batchJobs.filter((job) => job.status === "complete").length;
  const failed = batchJobs.filter((job) => job.status === "error").length;
  const terminal = completed + failed;
  const overallProgress = total
    ? Math.round(batchJobs.reduce((sum, job) => sum + (Number(job.progress) || 0), 0) / total)
    : 0;

  if (terminal === total) {
    const label = failed
      ? `Batch complete · ${completed}/${total} ready · ${failed} failed`
      : `Batch complete · ${completed}/${total} ready`;
    setProgress(100, label);
    return;
  }

  setProgress(overallProgress, `Batch running · ${completed}/${total} ready`);
}

function setProgress(percent, stage) {
  const normalized = Math.max(0, Math.min(100, Number(percent) || 0));
  progressBar.style.width = `${normalized}%`;
  progressLabel.textContent = `${normalized}%`;
  stageTitle.textContent = stage || "Ready";
}

function setBusy(isBusy) {
  submitButton.disabled = isBusy;
  submitButton.innerHTML = isBusy
    ? `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2v4"/><path d="M12 18v4"/><path d="m4.93 4.93 2.83 2.83"/><path d="m16.24 16.24 2.83 2.83"/><path d="M2 12h4"/><path d="M18 12h4"/><path d="m4.93 19.07 2.83-2.83"/><path d="m16.24 7.76 2.83-2.83"/></svg>Running`
    : `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14"/><path d="m13 6 6 6-6 6"/></svg>Start Transcription`;
}

function renderJobList() {
  if (!activeJobIds.length) {
    jobList.hidden = true;
    jobList.innerHTML = "";
    return;
  }

  jobList.hidden = false;
  jobList.innerHTML = activeJobIds.map((jobId) => {
    const job = jobsById.get(jobId);
    if (!job) {
      return "";
    }

    const selectedClass = job.id === selectedJobId ? " selected" : "";
    const statusClass = ` ${job.status || "queued"}`;
    return `
      <button class="job-item${selectedClass}${statusClass}" type="button" data-job-id="${job.id}">
        <span class="job-name">${escapeHtml(job.sourceName || job.downloadName || job.id)}</span>
        <span class="job-meta">${escapeHtml(statusText(job))}</span>
      </button>
    `;
  }).join("");

  jobList.querySelectorAll("[data-job-id]").forEach((button) => {
    button.addEventListener("click", () => {
      selectedJobId = button.dataset.jobId;
      renderJobList();
      renderSelectedJob();
    });
  });
}

function renderDownloadLinks(job) {
  if (job?.downloadUrl) {
    downloadLink.href = job.downloadUrl;
    downloadLink.download = job.downloadName || "";
    downloadLink.classList.remove("disabled");
    downloadLink.setAttribute("aria-disabled", "false");
    downloadLink.innerHTML = selectedDownloadDefaultHTML;
  } else {
    downloadLink.href = "#";
    downloadLink.removeAttribute("download");
    downloadLink.classList.add("disabled");
    downloadLink.setAttribute("aria-disabled", "true");
    downloadLink.innerHTML = selectedDownloadDefaultHTML;
  }

  const hasBatch = activeJobIds.length > 1 && batchDownloadUrl;
  const allDone = activeJobIds.length > 0
    && activeJobIds.every((jobId) => terminalStatuses.has(jobsById.get(jobId)?.status));
  const hasCompleted = activeJobIds.some((jobId) => jobsById.get(jobId)?.status === "complete");

  downloadAllLink.hidden = !hasBatch;
  if (hasBatch && hasCompleted) {
    downloadAllLink.href = allDone ? batchDownloadUrl : `${batchDownloadUrl}?partial=1`;
    downloadAllLink.classList.remove("disabled");
    downloadAllLink.setAttribute("aria-disabled", "false");
    downloadAllLink.innerHTML = allDone
      ? downloadAllDefaultHTML
      : downloadAllDefaultHTML.replace("Download all", "Download completed");
  } else {
    downloadAllLink.href = "#";
    downloadAllLink.classList.add("disabled");
    downloadAllLink.setAttribute("aria-disabled", "true");
    downloadAllLink.innerHTML = downloadAllDefaultHTML.replace("Download all", "Waiting for files");
  }
}

function renderSelectedJob() {
  const selectedJob = jobsById.get(selectedJobId);
  if (!selectedJob) {
    setProgress(0, "Ready");
    transcriptOutput.value = "";
    logOutput.textContent = "No job running.";
    copyButton.disabled = true;
    renderDownloadLinks(null);
    return;
  }

  renderHeaderStatus(selectedJob);
  logOutput.textContent = selectedJob.logs?.length ? selectedJob.logs.join("\n") : "No log yet.";
  transcriptOutput.value = selectedJob.transcript || selectedJob.error || "";
  copyButton.disabled = !selectedJob.transcript;
  renderDownloadLinks(selectedJob);
}

function setJobs(jobs) {
  jobs.forEach((job) => {
    jobsById.set(job.id, job);
  });
  if (!selectedJobId && jobs.length) {
    selectedJobId = jobs[0].id;
  }
  renderJobList();
  renderSelectedJob();
}

async function refreshHealth() {
  try {
    const response = await fetch("/api/health");
    const data = await response.json();
    if (data.wechatChannelsApiError) {
      systemState.textContent = "Bad WeChat API config";
      systemState.className = "system-state error";
    } else if (data.groqKey && data.ffmpeg && data.ffprobe) {
      const parallel = data.groqLimits?.maxConcurrentRequests;
      const readyText = parallel ? `Ready · Groq ${parallel} parallel` : "Ready";
      systemState.textContent = data.cookiesBrowser
        ? `${readyText} · cookies: ${data.cookiesBrowser}`
        : readyText;
      systemState.className = "system-state ok";
    } else {
      systemState.textContent = data.groqKey ? "Missing ffmpeg" : "Missing Groq key";
      systemState.className = "system-state error";
    }
  } catch {
    systemState.textContent = "Server offline";
    systemState.className = "system-state error";
  }
}

function clearPolling() {
  if (pollTimer) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
}

async function pollJobs() {
  const jobs = await Promise.all(activeJobIds.map(async (jobId) => {
    const response = await fetch(`/api/jobs/${jobId}`);
    const job = await response.json();
    if (!response.ok) {
      throw new Error(job.error || "Job not found.");
    }
    return job;
  }));

  setJobs(jobs);
  if (jobs.every((job) => terminalStatuses.has(job.status))) {
    clearPolling();
    setBusy(false);
  }
}

function startPolling() {
  clearPolling();
  pollTimer = window.setInterval(() => {
    pollJobs().catch((error) => {
      clearPolling();
      setBusy(false);
      stageTitle.textContent = "Failed";
      transcriptOutput.value = error.message;
      logOutput.textContent = error.message;
    });
  }, 1200);
}

function resetOutput() {
  activeJobIds = [];
  jobsById = new Map();
  selectedJobId = null;
  batchDownloadUrl = null;
  transcriptOutput.value = "";
  logOutput.textContent = "Queued.";
  copyButton.disabled = true;
  renderJobList();
  renderDownloadLinks(null);
  setProgress(5, "Queued");
}

function updateFileName() {
  const files = Array.from(fileInput.files || []);
  if (!files.length) {
    fileName.textContent = "Click to choose files";
    selectedFiles.hidden = true;
    selectedFiles.textContent = "";
    return;
  }

  urlInput.value = "";
  fileName.textContent = files.length === 1 ? files[0].name : `${files.length} files selected`;
  selectedFiles.hidden = false;
  selectedFiles.textContent = files.map((file) => file.name).join("\n");
}

fileInput.addEventListener("change", updateFileName);

urlInput.addEventListener("input", () => {
  if (urlInput.value.trim()) {
    fileInput.value = "";
    updateFileName();
  }
});

["dragenter", "dragover"].forEach((eventName) => {
  dropzone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropzone.classList.add("dragover");
  });
});

["dragleave", "drop"].forEach((eventName) => {
  dropzone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropzone.classList.remove("dragover");
  });
});

dropzone.addEventListener("drop", (event) => {
  const files = Array.from(event.dataTransfer?.files || []);
  if (!files.length) {
    return;
  }

  const transfer = new DataTransfer();
  files.forEach((file) => transfer.items.add(file));
  fileInput.files = transfer.files;
  updateFileName();
});

copyButton.addEventListener("click", async () => {
  await navigator.clipboard.writeText(transcriptOutput.value);
  copyButton.textContent = "Copied";
  window.setTimeout(() => {
    copyButton.innerHTML = copyButtonDefaultHTML;
  }, 1200);
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const url = urlInput.value.trim();
  const files = Array.from(fileInput.files || []);

  if (!url && !files.length) {
    stageTitle.textContent = "Add a URL or file";
    return;
  }

  if (url && files.length) {
    stageTitle.textContent = "Use URL or files";
    return;
  }

  resetOutput();
  setBusy(true);

  const data = new FormData(form);
  data.set("url", url);

  try {
    const response = await fetch("/api/jobs", {
      method: "POST",
      body: data,
    });
    const payload = await response.json();
    if (!response.ok) {
      throw new Error(payload.error || "Could not start transcription.");
    }

    const jobs = Array.isArray(payload.jobs) ? payload.jobs : [payload];
    activeJobIds = jobs.map((job) => job.id);
    batchDownloadUrl = payload.batchDownloadUrl || null;
    setJobs(jobs);
    startPolling();
  } catch (error) {
    setBusy(false);
    stageTitle.textContent = "Failed";
    transcriptOutput.value = error.message;
    logOutput.textContent = error.message;
  }
});

refreshHealth();
renderJobList();
renderDownloadLinks(null);
setProgress(0, "Ready");
