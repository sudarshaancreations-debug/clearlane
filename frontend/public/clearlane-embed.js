(function () {
  var script = document.currentScript;
  if (!script) return;
  var embedId = script.getAttribute("data-embed-id") || "default";
  var baseUrl = (script.getAttribute("data-base-url") || "http://127.0.0.1:18900").replace(/\/$/, "");
  var threadsEnabled = script.getAttribute("data-threads") !== "off";

  var container = document.createElement("div");
  container.style.position = "fixed";
  container.style.bottom = "20px";
  container.style.right = "20px";
  container.style.zIndex = "99999";
  container.style.fontFamily = "-apple-system, BlinkMacSystemFont, Inter, sans-serif";

  var btn = document.createElement("button");
  btn.textContent = "Clearlane Chat";
  btn.style.background = "#D9A44E";
  btn.style.color = "#FFFFFF";
  btn.style.border = "1px solid rgba(255,255,255,0.9)";
  btn.style.borderRadius = "16px";
  btn.style.padding = "10px 16px";
  btn.style.fontWeight = "600";
  btn.style.cursor = "pointer";
  btn.style.boxShadow = "0 8px 24px rgba(29,33,41,0.12)";

  var panel = document.createElement("div");
  panel.style.display = "none";
  panel.style.width = "340px";
  panel.style.marginBottom = "10px";
  panel.style.background = "rgba(255,255,255,0.88)";
  panel.style.backdropFilter = "blur(32px)";
  panel.style.border = "1px solid rgba(255,255,255,0.95)";
  panel.style.borderRadius = "20px";
  panel.style.padding = "14px";
  panel.style.color = "#1D2129";
  panel.style.boxShadow = "0 12px 32px rgba(29,33,41,0.12)";

  var header = document.createElement("div");
  header.style.display = "flex";
  header.style.justifyContent = "space-between";
  header.style.alignItems = "center";
  header.style.marginBottom = "8px";
  header.innerHTML = "<strong style='font-size:13px;'>Clearlane Assistant</strong>" +
    (threadsEnabled ? "<span style='font-size:11px;color:#6B7280;'>Threads On</span>" : "");

  var log = document.createElement("div");
  log.style.height = "210px";
  log.style.overflowY = "auto";
  log.style.fontSize = "12px";
  log.style.marginBottom = "8px";
  log.style.padding = "6px";
  log.style.background = "#F5F6F8";
  log.style.borderRadius = "12px";

  var row = document.createElement("div");
  row.style.display = "flex";
  row.style.gap = "6px";

  var input = document.createElement("input");
  input.placeholder = "Ask anything...";
  input.style.flex = "1";
  input.style.borderRadius = "10px";
  input.style.border = "1px solid #E5E7EB";
  input.style.padding = "6px 8px";
  input.style.fontSize = "12px";

  var send = document.createElement("button");
  send.textContent = "Send";
  send.style.background = "#D9A44E";
  send.style.color = "#FFFFFF";
  send.style.border = "none";
  send.style.borderRadius = "10px";
  send.style.padding = "6px 12px";
  send.style.fontSize = "12px";
  send.style.cursor = "pointer";

  send.onclick = function () {
    var txt = input.value.trim();
    if (!txt) return;
    input.value = "";
    var u = document.createElement("p");
    u.textContent = "You: " + txt;
    u.style.margin = "4px 0";
    log.appendChild(u);

    fetch(baseUrl + "/api/embeds/" + encodeURIComponent(embedId) + "/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: txt }),
    })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var a = document.createElement("p");
        a.textContent = "Assistant: " + (d.reply || d.detail || "No reply");
        a.style.margin = "4px 0";
        a.style.color = "#1D2129";
        log.appendChild(a);
        log.scrollTop = log.scrollHeight;
      })
      .catch(function () {
        var e = document.createElement("p");
        e.textContent = "Error connecting to Clearlane.";
        e.style.color = "#C83A32";
        log.appendChild(e);
      });
  };

  row.appendChild(input);
  row.appendChild(send);
  panel.appendChild(header);
  panel.appendChild(log);
  panel.appendChild(row);

  btn.onclick = function () {
    panel.style.display = panel.style.display === "none" ? "block" : "none";
  };

  container.appendChild(panel);
  container.appendChild(btn);
  document.body.appendChild(container);
})();
