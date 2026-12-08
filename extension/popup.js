const API = "http://127.0.0.1:8010";
const statusEl = document.getElementById("status");
const fillBtn = document.getElementById("fillBtn");
const copyPathBtn = document.getElementById("copyPathBtn");
const openDashBtn = document.getElementById("openDashBtn");

let cachedData = null;

async function getActiveTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab;
}

async function loadData() {
  try {
    const tab = await getActiveTab();
    const q = encodeURIComponent(tab?.url || "");
    const res = await fetch(`${API}/api/extension/profile?url=${q}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    cachedData = await res.json();
    const p = cachedData.profile;
    statusEl.textContent = "";
    const line1 = document.createElement("div");
    line1.className = "ok";
    line1.textContent = `✓ Connected — ${p.full_name} (${p.email})`;
    statusEl.appendChild(line1);
    if (cachedData.matched_job) {
      const line2 = document.createElement("div");
      line2.style.marginTop = "4px";
      line2.textContent = `Matched job: ${cachedData.matched_job.company_name} — ${cachedData.matched_job.title} (tailored cover note ready!)`;
      statusEl.appendChild(line2);
    }
  } catch (e) {
    statusEl.textContent = "";
    const err = document.createElement("div");
    err.className = "err";
    err.textContent = "JobPilot backend offline. Start it on http://127.0.0.1:8010 first.";
    statusEl.appendChild(err);
  }
}

fillBtn.addEventListener("click", async () => {
  if (!cachedData) await loadData();
  if (!cachedData) return;
  fillBtn.disabled = true;
  fillBtn.textContent = "Filling fields...";
  try {
    const tab = await getActiveTab();
    await chrome.scripting.executeScript({
      target: { tabId: tab.id, allFrames: true },
      files: ["content.js"],
    });
    const results = await chrome.tabs.sendMessage(tab.id, {
      type: "JOBPILOT_FILL",
      payload: cachedData,
    });
    const count = results?.filled || 0;
    const files = results?.fileInputs || 0;
    statusEl.textContent = "";
    const d = document.createElement("div");
    d.className = count > 0 ? "ok" : "warn";
    d.textContent =
      `Filled ${count} field(s). ` +
      (files > 0 ? `Highlighted ${files} resume upload box(es) — select your PDF manually. ` : "") +
      "Review everything & click Submit yourself!";
    statusEl.appendChild(d);
  } catch (err) {
    statusEl.textContent = "";
    const d = document.createElement("div");
    d.className = "err";
    d.textContent = `Could not fill this page: ${err.message || err}`;
    statusEl.appendChild(d);
  } finally {
    fillBtn.disabled = false;
    fillBtn.textContent = "⚡ Fill This Application Form";
  }
});

copyPathBtn.addEventListener("click", async () => {
  const path = cachedData?.profile?.resume_path || "C:\\Users\\amaan\\Downloads\\Amaan_Chandiwala_Resume_AI_Engineer.pdf";
  await navigator.clipboard.writeText(path);
  copyPathBtn.textContent = "✓ Copied PDF Path!";
  setTimeout(() => (copyPathBtn.textContent = "📄 Copy Resume PDF Path"), 1500);
});

openDashBtn.addEventListener("click", () => {
  chrome.tabs.create({ url: API });
});

loadData();
