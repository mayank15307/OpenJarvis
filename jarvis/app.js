(() => {
  "use strict";
  const TASKS_KEY = "jarvis.tasks.v1", NOTES_KEY = "jarvis.notes.v1";
  const $ = id => document.getElementById(id);
  let tasks = [], chatHistory = [];
  try {
    const saved = JSON.parse(localStorage.getItem(TASKS_KEY) || "[]");
    tasks = Array.isArray(saved) ? saved.filter(t => t && typeof t.text === "string") : [];
  } catch {}
  function renderTasks() {
    const list = $("taskList");
    list.replaceChildren();
    $("taskEmpty").hidden = tasks.length > 0;
    $("totalCount").textContent = String(tasks.length);
    $("doneCount").textContent = String(tasks.filter(t => t.done).length);
    $("remainingCount").textContent = String(tasks.filter(t => !t.done).length);
    for (const task of tasks) {
      const item = document.createElement("li");
      item.className = "task" + (task.done ? " done" : "");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox"; checkbox.checked = Boolean(task.done);
      checkbox.setAttribute("aria-label", "Mark task complete");
      checkbox.addEventListener("change", () => { task.done = checkbox.checked; saveTasks(); });
      const label = document.createElement("span");
      label.className = "task-text"; label.textContent = task.text;
      const remove = document.createElement("button");
      remove.type = "button"; remove.className = "delete"; remove.textContent = "Delete";
      remove.addEventListener("click", () => { tasks = tasks.filter(t => t.id !== task.id); saveTasks(); });
      item.append(checkbox, label, remove); list.append(item);
    }
  }
  function saveTasks() { localStorage.setItem(TASKS_KEY, JSON.stringify(tasks)); renderTasks(); }
  $("taskForm").addEventListener("submit", event => {
    event.preventDefault();
    const input = $("taskInput"), value = input.value.trim();
    if (!value) return;
    tasks.unshift({id: crypto.randomUUID ? crypto.randomUUID() : String(Date.now()), text:value, done:false});
    input.value = ""; saveTasks(); input.focus();
  });
  const notes = $("notes");
  try { notes.value = localStorage.getItem(NOTES_KEY) || ""; } catch {}
  notes.addEventListener("input", () => {
    try { localStorage.setItem(NOTES_KEY, notes.value); $("saveStatus").textContent = "Saved on this device"; }
    catch { $("saveStatus").textContent = "Could not save — browser storage may be full"; }
  });
  async function checkServerHealth() {
    const status = $("aiStatus");
    const answer = $("answer");
    try {
      const response = await fetch("/api/health", { cache: "no-store" });
      if (!response.ok) throw new Error("Health check failed (" + response.status + ").");
      const data = await response.json();
      if (!data.access_configured) {
        status.textContent = "Access password missing";
        status.className = "not-ready";
        answer.textContent = "Server online, but JARVIS_ACCESS_PASSWORD is not configured. Set it in your server environment.";
      } else if (!data.gemini_key_configured) {
        status.textContent = "Gemini key missing";
        status.className = "not-ready";
        answer.textContent = "Server online, but GEMINI_API_KEY is not available. Check the server secret.";
      } else {
        status.textContent = "Protected · " + data.model;
        status.className = "ready";
        answer.textContent = "Server online · Protected session required · " + data.model;
      }
      setAuthenticated(Boolean(data.authenticated));
    } catch (error) {
      status.textContent = "Server check failed";
      status.className = "not-ready";
      answer.textContent = error.message || "Could not check the JARVIS server.";
    }
  }

  function addChatMessage(role, text) {
    const line = document.createElement("div");
    line.style.cssText = "padding:10px 12px;margin:8px 0;border-radius:10px;white-space:pre-wrap;line-height:1.55;font-size:13px;background:" + (role === "user" ? "#20334e" : "#142238") + ";color:#edf3ff;";
    line.textContent = (role === "user" ? "YOU\n" : "JARVIS\n") + text;
    $("chatMessages").append(line); $("chatMessages").scrollTop = $("chatMessages").scrollHeight;
  }
  function setAuthenticated(yes) {
    $("loginPanel").hidden = yes;
    $("chatPanel").hidden = !yes;
    $("logoutButton").hidden = !yes;
    if (!yes) {
      chatHistory = [];
      $("chatMessages").replaceChildren();
      const welcome = document.createElement("div");
      welcome.className = "assistant-response";
      welcome.textContent = "JARVIS is locked. Unlock to start a private session.";
      $("chatMessages").append(welcome);
    }
  }
  $("authForm").addEventListener("submit", async event => {
    event.preventDefault();
    const password = $("accessPassword"), button = $("authForm").querySelector("button");
    button.disabled = true; button.textContent = "Unlocking…";
    $("authStatus").textContent = "Checking access…";
    try {
      const response = await fetch("/api/session", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({password: password.value})
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not unlock JARVIS.");
      password.value = ""; $("authStatus").textContent = "Session unlocked · expires in 12 hours.";
      setAuthenticated(true); $("askInput").focus();
    } catch (error) {
      $("authStatus").textContent = error.message || "Login failed.";
    } finally { button.disabled = false; button.textContent = "Unlock"; }
  });
  $("logoutButton").addEventListener("click", async () => {
    try { await fetch("/api/logout", {method:"POST"}); } finally {
      setAuthenticated(false); $("authStatus").textContent = "JARVIS locked.";
    }
  });
  $("askForm").addEventListener("submit", async event => {
    event.preventDefault();
    const input = $("askInput"), question = input.value.trim();
    if (!question) return;
    const button = $("askForm").querySelector("button"), status = $("answer");
    const pendingHistory = chatHistory.concat({role:"user", text:question}).slice(-12);
    input.value = ""; addChatMessage("user", question);
    button.disabled = true; button.textContent = "Thinking…"; status.textContent = "JARVIS is thinking…";
    try {
      const response = await fetch("/api/chat", {
        method:"POST", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({messages:pendingHistory})
      });
      const data = await response.json();
      if (response.status === 401) { setAuthenticated(false); throw new Error("Your session expired. Unlock JARVIS again."); }
      if (!response.ok) throw new Error(data.error || "Could not reach Gemini.");
      chatHistory = pendingHistory.concat({role:"model", text:data.reply}).slice(-12);
      addChatMessage("model", data.reply); status.textContent = "Response received from Gemini.";
    } catch (error) {
      const message = error.message || "Something went wrong. Please try again.";
      addChatMessage("model", message); status.textContent = message;
      // Failed user turns are not committed to chatHistory.
    } finally { button.disabled = false; button.textContent = "Ask"; input.focus(); }
  });
  renderTasks();
  setAuthenticated(false);
  checkServerHealth();
})();