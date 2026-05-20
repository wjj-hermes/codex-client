/* ============================================================
   Codex Desktop - 前端逻辑
   ============================================================ */

const API_BASE = "";

// 状态
let state = {
  conversations: [],
  currentConvId: null,
  isStreaming: false,
  currentAssistantMsg: null, // 当前流式中的助理消息元素
};

// DOM 引用
const els = {
  convList: document.getElementById("conversation-list"),
  messages: document.getElementById("messages"),
  chatArea: document.getElementById("chat-area"),
  welcome: document.getElementById("welcome"),
  promptInput: document.getElementById("prompt-input"),
  sendBtn: document.getElementById("send-btn"),
  loading: document.getElementById("loading-overlay"),
  newChatBtn: document.getElementById("new-chat-btn"),
  welcomeNewBtn: document.getElementById("welcome-new-btn"),
};

// ============================================================
// API 调用
// ============================================================

async function api(method, path, body) {
  const opts = { method, headers: { "Content-Type": "application/json" } };
  if (body) opts.body = JSON.stringify(body);
  const res = await fetch(`${API_BASE}${path}`, opts);
  if (!res.ok) {
    const err = await res.text();
    throw new Error(`API error ${res.status}: ${err}`);
  }
  return res.json();
}

// ============================================================
// 对话列表
// ============================================================

async function loadConversations() {
  try {
    state.conversations = await api("GET", "/api/conversations");
    renderConversationList();
  } catch (e) {
    console.error("加载对话列表失败:", e);
  }
}

function renderConversationList() {
  els.convList.innerHTML = "";
  for (const conv of state.conversations) {
    const item = document.createElement("div");
    item.className = "conv-item" + (conv.id === state.currentConvId ? " active" : "");
    item.dataset.id = conv.id;

    const title = document.createElement("span");
    title.className = "conv-title";
    title.textContent = conv.title || "新对话";
    title.addEventListener("click", () => switchConversation(conv.id));

    const delBtn = document.createElement("button");
    delBtn.className = "conv-delete";
    delBtn.innerHTML = "✕";
    delBtn.title = "删除对话";
    delBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      deleteConversation(conv.id);
    });

    item.appendChild(title);
    item.appendChild(delBtn);
    els.convList.appendChild(item);
  }
}

async function switchConversation(convId) {
  if (state.isStreaming) return;
  state.currentConvId = convId;
  renderConversationList();
  await loadMessages(convId);
  showChatArea();
}

async function loadMessages(convId) {
  els.messages.innerHTML = "";
  state.currentAssistantMsg = null;
  try {
    const msgs = await api("GET", `/api/conversations/${convId}/messages`);
    for (const msg of msgs) {
      appendMessage(msg.role, msg.content);
    }
    scrollToBottom();
  } catch (e) {
    console.error("加载消息失败:", e);
  }
}

async function createNewConversation() {
  if (state.isStreaming) return;
  try {
    const conv = await api("POST", "/api/conversations", { title: "新对话" });
    state.conversations.unshift(conv);
    state.currentConvId = conv.id;
    state.currentAssistantMsg = null;
    renderConversationList();
    els.messages.innerHTML = "";
    showChatArea();
    els.promptInput.focus();
  } catch (e) {
    console.error("创建对话失败:", e);
  }
}

async function deleteConversation(convId) {
  if (state.isStreaming) return;
  try {
    await api("DELETE", `/api/conversations/${convId}`);
    state.conversations = state.conversations.filter((c) => c.id !== convId);
    if (state.currentConvId === convId) {
      state.currentConvId = null;
      state.currentAssistantMsg = null;
      if (state.conversations.length > 0) {
        switchConversation(state.conversations[0].id);
      } else {
        showWelcome();
      }
    }
    renderConversationList();
  } catch (e) {
    console.error("删除对话失败:", e);
  }
}

// ============================================================
// 界面切换
// ============================================================

function showWelcome() {
  els.welcome.classList.add("visible");
  els.chatArea.classList.add("hidden");
}

function showChatArea() {
  els.welcome.classList.remove("visible");
  els.chatArea.classList.remove("hidden");
}

// ============================================================
// 消息渲染
// ============================================================

function createMessageElement(role) {
  const msgDiv = document.createElement("div");
  msgDiv.className = `message ${role}`;
  msgDiv.dataset.role = role;

  const header = document.createElement("div");
  header.className = "message-header";
  if (role === "user") header.innerHTML = `<span>🙋 你</span>`;
  else if (role === "assistant") header.innerHTML = `<span>🤖 Codex</span>`;
  else if (role === "system") header.innerHTML = `<span>⚙️ 系统</span>`;

  const contentDiv = document.createElement("div");
  contentDiv.className = "message-content";

  msgDiv.appendChild(header);
  msgDiv.appendChild(contentDiv);
  return msgDiv;
}

function appendMessage(role, content) {
  const msgEl = createMessageElement(role);
  msgEl.querySelector(".message-content").textContent = content;
  els.messages.appendChild(msgEl);
  scrollToBottom();
  return msgEl;
}

function appendStreamText(text) {
  // 获取或创建当前助理消息
  let msgEl = state.currentAssistantMsg;
  if (!msgEl || msgEl.dataset.role !== "assistant") {
    msgEl = createMessageElement("assistant");
    els.messages.appendChild(msgEl);
    state.currentAssistantMsg = msgEl;
  }
  const contentDiv = msgEl.querySelector(".message-content");
  contentDiv.textContent += text;
  scrollToBottom();
}

function appendToolBlock(data) {
  let msgEl = state.currentAssistantMsg;
  if (!msgEl || msgEl.dataset.role !== "assistant") {
    msgEl = createMessageElement("assistant");
    els.messages.appendChild(msgEl);
    state.currentAssistantMsg = msgEl;
  }
  const contentDiv = msgEl.querySelector(".message-content");

  const toolDiv = document.createElement("div");
  toolDiv.className = "tool-block";
  let name = data.name || "工具";
  let input = typeof data.input === "string" ? data.input : JSON.stringify(data.input || "", null, 2);
  toolDiv.innerHTML = `<div class="tool-name">🔧 ${escapeHtml(name)}</div>`;
  if (input && input !== '""' && input !== "{}") {
    toolDiv.innerHTML += `<div class="tool-input">${escapeHtml(input)}</div>`;
  }
  contentDiv.appendChild(toolDiv);
  scrollToBottom();
}

function appendToolResult(content) {
  let msgEl = state.currentAssistantMsg;
  if (!msgEl || msgEl.dataset.role !== "assistant") {
    msgEl = createMessageElement("assistant");
    els.messages.appendChild(msgEl);
    state.currentAssistantMsg = msgEl;
  }
  const contentDiv = msgEl.querySelector(".message-content");

  const resultDiv = document.createElement("div");
  resultDiv.className = "tool-block";
  resultDiv.innerHTML = `<div class="tool-result">${escapeHtml(content)}</div>`;
  contentDiv.appendChild(resultDiv);
  scrollToBottom();
}

function scrollToBottom() {
  requestAnimationFrame(() => {
    els.messages.scrollTop = els.messages.scrollHeight;
  });
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text;
  return div.innerHTML;
}

// ============================================================
// 发送消息（Fetch 流式读取 SSE）
// ============================================================

async function sendMessage(prompt) {
  if (!state.currentConvId || !prompt.trim() || state.isStreaming) return;

  state.isStreaming = true;
  state.currentAssistantMsg = null;
  els.sendBtn.disabled = true;
  els.promptInput.disabled = true;
  els.loading.classList.remove("hidden");

  // 立即显示用户消息
  appendMessage("user", prompt);

  try {
    const response = await fetch(`${API_BASE}/api/chat/${state.currentConvId}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt }),
    });

    if (!response.ok) {
      throw new Error(`HTTP ${response.status}: ${response.statusText}`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";

      for (const line of lines) {
        if (!line.startsWith("data: ")) continue;
        const jsonStr = line.slice(6).trim();
        if (!jsonStr) continue;

        try {
          const data = JSON.parse(jsonStr);

          if (data.error) {
            appendMessage("system", `❌ ${data.error}`);
            continue;
          }

          switch (data.type) {
            case "text":
              appendStreamText(data.content);
              break;
            case "tool":
              appendToolBlock(data);
              break;
            case "tool_result":
              appendToolResult(data.content);
              break;
            case "finish":
              // 完成，不额外处理
              break;
          }
        } catch (e) {
          // 偶发的 JSON 解析错，忽略
        }
      }
    }
  } catch (e) {
    appendMessage("system", `❌ 错误: ${e.message}`);
  } finally {
    state.isStreaming = false;
    state.currentAssistantMsg = null;
    els.sendBtn.disabled = false;
    els.promptInput.disabled = false;
    els.loading.classList.add("hidden");
    els.promptInput.focus();
    // 刷新列表（标题可能变了）
    await loadConversations();
  }
}

// ============================================================
// 输入处理
// ============================================================

els.promptInput.addEventListener("input", () => {
  els.sendBtn.disabled = !els.promptInput.value.trim() || state.isStreaming;
  els.promptInput.style.height = "auto";
  els.promptInput.style.height = Math.min(els.promptInput.scrollHeight, 200) + "px";
});

els.promptInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    sendCurrentMessage();
  }
});

els.sendBtn.addEventListener("click", sendCurrentMessage);

function sendCurrentMessage() {
  const prompt = els.promptInput.value.trim();
  if (!prompt || state.isStreaming) return;
  els.promptInput.value = "";
  els.promptInput.style.height = "auto";
  els.sendBtn.disabled = true;
  sendMessage(prompt);
}

els.newChatBtn.addEventListener("click", createNewConversation);
els.welcomeNewBtn.addEventListener("click", createNewConversation);

// ============================================================
// 初始化
// ============================================================

async function init() {
  await loadConversations();

  if (state.conversations.length > 0) {
    await switchConversation(state.conversations[0].id);
  } else {
    showWelcome();
  }

  els.promptInput.focus();
}

init();