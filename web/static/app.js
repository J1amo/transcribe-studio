const form = document.querySelector("#jobForm");
const urlInput = document.querySelector("#urlInput");
const fileInput = document.querySelector("#fileInput");
const fileName = document.querySelector("#fileName");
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

let activeJobId = null;
let pollTimer = null;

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

function setResult(job) {
  setProgress(job.progress, job.stage);
  logOutput.textContent = job.logs?.length ? job.logs.join("\n") : "No log yet.";

  if (job.transcript) {
    transcriptOutput.value = job.transcript;
    copyButton.disabled = false;
  }

  if (job.downloadUrl) {
    downloadLink.href = job.downloadUrl;
    downloadLink.classList.remove("disabled");
    downloadLink.setAttribute("aria-disabled", "false");
  }

  if (job.error) {
    transcriptOutput.value = job.error;
  }
}

async function refreshHealth() {
  try {
    const response = await fetch("/api/health");
    const data = await response.json();
    if (data.wechatChannelsApiError) {
      systemState.textContent = "Bad WeChat API config";
      systemState.className = "system-state error";
    } else if (data.groqKey && data.ffmpeg && data.ffprobe) {
      systemState.textContent = data.cookiesBrowser ? `Ready · cookies: ${data.cookiesBrowser}` : "Ready";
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

async function pollJob(jobId) {
  const response = await fetch(`/api/jobs/${jobId}`);
  const job = await response.json();
  if (!response.ok) {
    throw new Error(job.error || "Job not found.");
  }

  setResult(job);
  if (job.status === "complete" || job.status === "error") {
    clearPolling();
    setBusy(false);
  }
}

function startPolling(jobId) {
  clearPolling();
  pollTimer = window.setInterval(() => {
    pollJob(jobId).catch((error) => {
      clearPolling();
      setBusy(false);
      stageTitle.textContent = "Failed";
      transcriptOutput.value = error.message;
    });
  }, 1200);
}

function resetOutput() {
  transcriptOutput.value = "";
  logOutput.textContent = "Queued.";
  copyButton.disabled = true;
  downloadLink.href = "#";
  downloadLink.classList.add("disabled");
  downloadLink.setAttribute("aria-disabled", "true");
  setProgress(5, "Queued");
}

function updateFileName() {
  const file = fileInput.files?.[0];
  fileName.textContent = file ? file.name : "Click to choose a file";
  if (file) {
    urlInput.value = "";
  }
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
  const files = event.dataTransfer?.files;
  if (!files?.length) {
    return;
  }

  const transfer = new DataTransfer();
  transfer.items.add(files[0]);
  fileInput.files = transfer.files;
  updateFileName();
});

copyButton.addEventListener("click", async () => {
  await navigator.clipboard.writeText(transcriptOutput.value);
  copyButton.textContent = "Copied";
  window.setTimeout(() => {
    copyButton.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>Copy`;
  }, 1200);
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const url = urlInput.value.trim();
  const file = fileInput.files?.[0];

  if (!url && !file) {
    stageTitle.textContent = "Add a URL or file";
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
    const job = await response.json();
    if (!response.ok) {
      throw new Error(job.error || "Could not start transcription.");
    }

    activeJobId = job.id;
    setResult(job);
    startPolling(activeJobId);
  } catch (error) {
    setBusy(false);
    stageTitle.textContent = "Failed";
    transcriptOutput.value = error.message;
    logOutput.textContent = error.message;
  }
});

refreshHealth();
setProgress(0, "Ready");
