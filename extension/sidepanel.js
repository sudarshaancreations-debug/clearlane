const BASE = "http://127.0.0.1:18900";

document.getElementById("clipBtn").addEventListener("click", async () => {
  const statusEl = document.getElementById("clipStatus");
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.url) {
    statusEl.textContent = "No active tab URL found.";
    return;
  }
  statusEl.textContent = "Scraping & indexing...";
  try {
    const res = await fetch(`${BASE}/api/workspaces/default/scrape`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ urls: [tab.url] }),
    });
    const data = await res.json();
    statusEl.textContent = res.ok ? `Indexed: ${tab.url}` : `Error: ${data.detail || res.status}`;
  } catch (err) {
    statusEl.textContent = `Offline: ${err.message}`;
  }
});

document.getElementById("sendBtn").addEventListener("click", async () => {
  const prompt = document.getElementById("promptBox").value.trim();
  const replyEl = document.getElementById("replyBox");
  if (!prompt) return;
  replyEl.textContent = "Thinking...";
  try {
    const res = await fetch(`${BASE}/v1/chat/completions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model: "auto", messages: [{ role: "user", content: prompt }] }),
    });
    const data = await res.json();
    replyEl.textContent = data?.choices?.[0]?.message?.content || JSON.stringify(data);
  } catch (err) {
    replyEl.textContent = `Error: ${err.message}`;
  }
});
