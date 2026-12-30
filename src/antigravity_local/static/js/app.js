import {
  branchSession,
  deleteSession,
  fetchLmStudioStatus,
  fetchModels,
  fetchSession,
  fetchSessions,
  fetchSettings,
  fetchWorkspaceCapabilities,
  getSessionExportUrl,
  renameSession,
  respondToToolApproval,
  startLmStudio,
  stopChat,
  streamChat,
  truncateSession,
  updateSettings,
  validateOrchestration,
  validateWorkspace,
} from "./api.js";
import {
  appendUserMessage,
  createAssistantMessage,
  openInlineEdit,
  renderEmptyState,
  renderSavedAssistantMessage,
} from "./chat.js";

function newSessionId() {
  return crypto.randomUUID ? crypto.randomUUID() : `sess-${Date.now()}`;
}

const state = {
  settings: null,
  models: [],
  providers: [],
  mode: "single", // "single" | "orchestration"
  orchestrationRoles: [
    { role: "planner", model: "", provider: "", base_url: null },
    { role: "executor", model: "", provider: "", base_url: null },
  ],
  privacyMode: "local", // "local" | "hybrid" | "cloud"
  sessionId: newSessionId(),
  sessions: [],
  messages: [],
  sessionSearch: "",
  skills: [],
  mcpServers: [],
  enabledSkills: new Set(),
  enabledMcpServers: new Set(),
  isStreaming: false,
  abortController: null,
};

const els = {
  newChatBtn: document.getElementById("new-chat-btn"),
  sessionSearch: document.getElementById("session-search"),
  sessionList: document.getElementById("session-list"),
  sessionEmpty: document.getElementById("session-empty"),
  workspaceInput: document.getElementById("workspace-input"),
  workspaceStatus: document.getElementById("workspace-status"),
  refreshCapsBtn: document.getElementById("refresh-caps-btn"),
  skillsList: document.getElementById("skills-list"),
  mcpList: document.getElementById("mcp-list"),
  openHelpBtn: document.getElementById("open-help-btn"),
  openSettingsBtn: document.getElementById("open-settings-btn"),

  lmstudioBanner: document.getElementById("lmstudio-banner"),
  lmstudioBannerText: document.getElementById("lmstudio-banner-text"),
  startLmstudioBtn: document.getElementById("start-lmstudio-btn"),
  bannerHelpBtn: document.getElementById("banner-help-btn"),
  dismissLmstudioBtn: document.getElementById("dismiss-lmstudio-btn"),

  helpModal: document.getElementById("help-modal"),
  helpCloseBtn: document.getElementById("help-close-btn"),

  modeSingleBtn: document.getElementById("mode-single-btn"),
  modeOrchBtn: document.getElementById("mode-orchestration-btn"),
  singleControls: document.getElementById("single-model-controls"),
  modelSelect: document.getElementById("model-select"),
  refreshModelsBtn: document.getElementById("refresh-models-btn"),
  orchControls: document.getElementById("orchestration-controls"),
  editRolesBtn: document.getElementById("edit-roles-btn"),
  orchSummary: document.getElementById("orchestration-summary"),
  privacyBadge: document.getElementById("privacy-badge"),
  localOnlyLock: document.getElementById("local-only-lock"),
  toolApprovalToggle: document.getElementById("tool-approval-toggle"),

  statusLine: document.getElementById("status-line"),
  chatLog: document.getElementById("chat-log"),
  composer: document.getElementById("composer"),
  promptInput: document.getElementById("prompt-input"),
  sendBtn: document.getElementById("send-btn"),
  stopBtn: document.getElementById("stop-btn"),

  orchModal: document.getElementById("orchestration-modal"),
  roleRows: document.getElementById("role-rows"),
  orchError: document.getElementById("orchestration-error"),
  orchCancelBtn: document.getElementById("orchestration-cancel-btn"),
  orchConfirmBtn: document.getElementById("orchestration-confirm-btn"),

  settingsModal: document.getElementById("settings-modal"),
  settingLmstudio: document.getElementById("setting-lmstudio-url"),
  settingOllama: document.getElementById("setting-ollama-url"),
  settingGeminiKey: document.getElementById("setting-gemini-key"),
  settingHost: document.getElementById("setting-host"),
  settingPort: document.getElementById("setting-port"),
  settingLock: document.getElementById("setting-local-only-lock"),
  settingToolApproval: document.getElementById("setting-tool-approval"),
  settingLightweight: document.getElementById("setting-lightweight"),
  settingsError: document.getElementById("settings-error"),
  settingsCancelBtn: document.getElementById("settings-cancel-btn"),
  settingsSaveBtn: document.getElementById("settings-save-btn"),
};

function setStatus(text) {
  els.statusLine.textContent = text;
}

function modelKey(m) {
  return `${m.provider}::${m.id}`;
}

function findModelByKey(key) {
  return state.models.find((m) => modelKey(m) === key) || null;
}

function updatePrivacyBadge(mode) {
  state.privacyMode = mode;
  els.privacyBadge.classList.remove("badge-local", "badge-hybrid", "badge-cloud");
  if (mode === "hybrid") {
    els.privacyBadge.classList.add("badge-hybrid");
    els.privacyBadge.textContent = "Hybrid — Local + Cloud";
  } else if (mode === "cloud") {
    els.privacyBadge.classList.add("badge-cloud");
    els.privacyBadge.textContent = "Cloud";
  } else {
    els.privacyBadge.classList.add("badge-local");
    els.privacyBadge.textContent = "Local Only — 127.0.0.1";
  }
}

function renderModelSelect() {
  const prevValue = els.modelSelect.value;
  els.modelSelect.innerHTML = "";

  if (!state.models.length) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "No local models detected (start LM Studio or Ollama)";
    els.modelSelect.appendChild(opt);
    return;
  }

  const groups = new Map();
  for (const m of state.models) {
    if (!groups.has(m.provider)) groups.set(m.provider, []);
    groups.get(m.provider).push(m);
  }

  const labels = {
    lmstudio: "Local: LM Studio",
    ollama: "Local: Ollama",
    gemini: "Cloud: Gemini API",
    agy: "Google (agy CLI)",
  };

  for (const [provider, items] of groups.entries()) {
    const groupEl = document.createElement("optgroup");
    groupEl.label = labels[provider] || provider;
    for (const m of items) {
      const opt = document.createElement("option");
      opt.value = modelKey(m);
      opt.textContent = m.display_name;
      groupEl.appendChild(opt);
    }
    els.modelSelect.appendChild(groupEl);
  }

  if (prevValue && findModelByKey(prevValue)) {
    els.modelSelect.value = prevValue;
  }
  syncSingleModePrivacyBadge();
}

function syncSingleModePrivacyBadge() {
  if (state.mode !== "single") return;
  const selected = findModelByKey(els.modelSelect.value);
  if (!selected) {
    updatePrivacyBadge("local");
    return;
  }
  updatePrivacyBadge(selected.is_local ? "local" : "cloud");
}

function renderOrchestrationSummary() {
  const assigned = state.orchestrationRoles.filter((r) => r.model && r.provider);
  if (!assigned.length) {
    els.orchSummary.textContent = "No models selected";
    return;
  }
  els.orchSummary.textContent = assigned
    .map((r) => `${r.role}: ${r.model}`)
    .join(" · ");
}

function openOrchestrationModal(missingRoles = null) {
  els.orchError.textContent = "";
  els.roleRows.innerHTML = "";

  const rolesToRender =
    missingRoles && missingRoles.length
      ? missingRoles.map((roleName) => {
          const existing = state.orchestrationRoles.find((r) => r.role === roleName);
          return existing || { role: roleName, model: "", provider: "", base_url: null };
        })
      : state.orchestrationRoles;

  for (const r of rolesToRender) {
    const row = document.createElement("div");
    row.className = "role-row";

    const label = document.createElement("span");
    label.className = "role-label";
    label.textContent = r.role;

    const select = document.createElement("select");
    select.dataset.role = r.role;

    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Select a model…";
    select.appendChild(placeholder);

    for (const m of state.models) {
      const opt = document.createElement("option");
      opt.value = modelKey(m);
      opt.textContent = `[${m.provider}] ${m.display_name}`;
      if (r.provider === m.provider && r.model === m.id) {
        opt.selected = true;
      }
      select.appendChild(opt);
    }

    row.appendChild(label);
    row.appendChild(select);
    els.roleRows.appendChild(row);
  }

  els.orchModal.classList.remove("hidden");
}

async function confirmOrchestrationModal() {
  els.orchError.textContent = "";
  const selects = els.roleRows.querySelectorAll("select[data-role]");
  const updatedRoles = [];

  for (const sel of selects) {
    const role = sel.dataset.role;
    const model = findModelByKey(sel.value);
    if (!model) {
      els.orchError.textContent = `Please select a model for "${role}".`;
      return;
    }
    updatedRoles.push({
      role,
      model: model.id,
      provider: model.provider,
      base_url: model.base_url,
    });
  }

  try {
    const result = await validateOrchestration({
      enabled: true,
      roles: updatedRoles,
    });
    if (result.status === "model_selection_required") {
      els.orchError.textContent = `Missing models for: ${result.missing_roles.join(", ")}`;
      return;
    }
    state.orchestrationRoles = updatedRoles;
    updatePrivacyBadge(result.privacy_mode || "local");
    renderOrchestrationSummary();
    els.orchModal.classList.add("hidden");
  } catch (err) {
    els.orchError.textContent = err.message;
  }
}

function setMode(mode) {
  state.mode = mode;
  els.modeSingleBtn.classList.toggle("active", mode === "single");
  els.modeOrchBtn.classList.toggle("active", mode === "orchestration");
  els.singleControls.classList.toggle("hidden", mode !== "single");
  els.orchControls.classList.toggle("hidden", mode !== "orchestration");

  if (mode === "orchestration") {
    renderOrchestrationSummary();
    const hasUnassigned = state.orchestrationRoles.some((r) => !r.model || !r.provider);
    if (hasUnassigned) {
      openOrchestrationModal();
    }
  } else {
    syncSingleModePrivacyBadge();
  }
}

async function refreshModels(force = false) {
  setStatus("Probing local model providers…");
  try {
    const data = await fetchModels(force);
    state.models = data.models || [];
    state.providers = data.providers || [];
    renderModelSelect();

    const summary = state.providers
      .map((p) => `${p.provider}: ${p.online ? "online" : "offline"}`)
      .join(" | ");
    setStatus(summary || "Ready");
  } catch (err) {
    setStatus(err.message);
  }
}

async function refreshSessionList(query = state.sessionSearch) {
  try {
    const data = await fetchSessions(query);
    state.sessions = data.sessions || [];
    renderSessionList();
  } catch (err) {
    setStatus(err.message);
  }
}

function renderSessionList() {
  els.sessionList.innerHTML = "";
  const hasItems = state.sessions.length > 0;
  els.sessionEmpty.classList.toggle("hidden", hasItems);
  if (!hasItems) {
    els.sessionEmpty.textContent = state.sessionSearch
      ? "No matching conversations."
      : "No saved conversations yet.";
    return;
  }

  for (const s of state.sessions) {
    const li = document.createElement("li");
    li.className = "session-row";
    if (s.id === state.sessionId) li.classList.add("active");

    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "session-item";
    openBtn.title = s.title;

    const titleSpan = document.createElement("span");
    titleSpan.className = "session-title-text";
    titleSpan.textContent = s.title || "New Chat";

    const metaSpan = document.createElement("span");
    metaSpan.className = "session-meta";
    metaSpan.textContent = `${s.message_count} msg${s.message_count === 1 ? "" : "s"}`;
    if (s.parent_session_id) {
      const tag = document.createElement("span");
      tag.className = "branch-tag";
      tag.textContent = "branch";
      metaSpan.appendChild(tag);
    }

    openBtn.append(titleSpan, metaSpan);
    openBtn.addEventListener("click", () => {
      if (!state.isStreaming) loadSession(s.id);
    });

    const actions = document.createElement("div");
    actions.className = "session-actions";

    const renameBtn = document.createElement("button");
    renameBtn.type = "button";
    renameBtn.className = "session-action-btn";
    renameBtn.title = "Rename";
    renameBtn.textContent = "✎";
    renameBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const next = window.prompt("Rename conversation:", s.title);
      if (!next || !next.trim()) return;
      try {
        await renameSession(s.id, next.trim());
        await refreshSessionList();
      } catch (err) {
        setStatus(err.message);
      }
    });

    const exportMdLink = document.createElement("a");
    exportMdLink.className = "session-action-btn";
    exportMdLink.title = "Export Markdown";
    exportMdLink.href = getSessionExportUrl(s.id, "md");
    exportMdLink.download = "";
    exportMdLink.textContent = "⬇";
    exportMdLink.addEventListener("click", (e) => e.stopPropagation());

    const deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "session-action-btn danger-action";
    deleteBtn.title = "Delete";
    deleteBtn.textContent = "✕";
    deleteBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!window.confirm(`Delete "${s.title}"?`)) return;
      try {
        await deleteSession(s.id);
        if (s.id === state.sessionId) {
          startNewChat();
        }
        await refreshSessionList();
      } catch (err) {
        setStatus(err.message);
      }
    });

    actions.append(renameBtn, exportMdLink, deleteBtn);
    li.append(openBtn, actions);
    els.sessionList.appendChild(li);
  }
}

function renderSessionMessages() {
  els.chatLog.innerHTML = "";
  if (!state.messages.length) {
    renderEmptyState(els.chatLog);
    return;
  }
  state.messages.forEach((msg, index) => {
    if (msg.role === "user") {
      appendUserMessage(els.chatLog, msg.content, { id: msg.id, index });
    } else {
      renderSavedAssistantMessage(els.chatLog, msg, index, state.models);
    }
  });
}

async function loadSession(sessionId) {
  try {
    const session = await fetchSession(sessionId);
    state.sessionId = session.id;
    state.messages = session.messages || [];
    localStorage.setItem("agl_active_session", session.id);

    if (session.workspace) {
      els.workspaceInput.value = session.workspace;
      localStorage.setItem("agl_workspace", session.workspace);
      await refreshCapabilities();
    }
    if (session.model && session.provider) {
      const key = `${session.provider}::${session.model}`;
      if (findModelByKey(key)) {
        els.modelSelect.value = key;
        syncSingleModePrivacyBadge();
      }
    }

    renderSessionMessages();
    renderSessionList();
    setStatus(`Loaded: ${session.title}`);
  } catch (err) {
    setStatus(err.message);
  }
}

function startNewChat() {
  state.sessionId = newSessionId();
  state.messages = [];
  localStorage.removeItem("agl_active_session");
  renderEmptyState(els.chatLog);
  renderSessionList();
  setStatus("Started new conversation");
}

function setStreamingUI(streaming) {
  state.isStreaming = streaming;
  els.sendBtn.classList.toggle("hidden", streaming);
  els.stopBtn.classList.toggle("hidden", !streaming);
  els.promptInput.disabled = streaming;
}

async function sendPrompt(text, { saveUserMessage = true, modelOverride = null } = {}) {
  if (state.isStreaming) return;
  const trimmed = text.trim();
  if (!trimmed) return;

  const workspacePath = els.workspaceInput.value.trim() || null;
  const enabledSkills = Array.from(state.enabledSkills);
  const enabledMcpServers = Array.from(state.enabledMcpServers);

  let payload;
  let usedModel = null;
  let usedProvider = null;

  if (state.mode === "orchestration" && !modelOverride) {
    payload = {
      session_id: state.sessionId,
      message: trimmed,
      workspace: workspacePath,
      enabled_skills: enabledSkills,
      enabled_mcp_servers: enabledMcpServers,
      save_user_message: saveUserMessage,
      require_tool_approval: Boolean(els.toolApprovalToggle.checked),
      orchestration: {
        enabled: true,
        roles: state.orchestrationRoles,
      },
    };
    usedProvider = "orchestration";
  } else {
    const selected = modelOverride || findModelByKey(els.modelSelect.value);
    if (!selected) {
      setStatus("Select a model first (or start LM Studio / Ollama).");
      return;
    }
    usedModel = selected.id;
    usedProvider = selected.provider;
    payload = {
      session_id: state.sessionId,
      message: trimmed,
      model: selected.id,
      provider: selected.provider,
      base_url: selected.base_url,
      workspace: workspacePath,
      enabled_skills: enabledSkills,
      enabled_mcp_servers: enabledMcpServers,
      save_user_message: saveUserMessage,
      require_tool_approval: Boolean(els.toolApprovalToggle.checked),
    };
  }

  let userCard = null;
  if (saveUserMessage) {
    const userIndex = state.messages.length;
    userCard = appendUserMessage(els.chatLog, trimmed, { index: userIndex });
    state.messages.push({ role: "user", content: trimmed });
  }

  const assistantIndex = state.messages.length;
  const assistant = createAssistantMessage(els.chatLog, {
    index: assistantIndex,
    model: usedModel,
    provider: usedProvider,
    models: state.models,
  });

  state.abortController = new AbortController();
  setStreamingUI(true);
  setStatus("Streaming response…");

  try {
    await streamChat(
      payload,
      {
        onThought: (chunk) => assistant.appendThought(chunk),
        onToolStart: (data) => {
          assistant.addToolStart(data);
          setStatus(`Running tool: ${data.name}…`);
        },
        onToolApprovalRequired: (data) => {
          setStatus(`Approval required for tool: ${data.name}`);
          assistant.requestToolApproval(data, async (approved) => {
            try {
              await respondToToolApproval(
                data.approval_id,
                approved,
                approved ? null : "Denied by user in UI."
              );
              return true;
            } catch (err) {
              setStatus(err.message);
              const msg = String(err.message || "");
              return msg.includes("not found") || msg.includes("already resolved");
            }
          });
        },
        onToolApprovalResolved: (data) => {
          assistant.resolveToolApproval(data);
          setStatus(
            data.approved
              ? `Approved ${data.name}; continuing…`
              : `Denied ${data.name}; continuing…`
          );
        },
        onToolEnd: (data) => {
          assistant.completeToolCall(data);
          setStatus("Streaming response…");
        },
        onToken: (chunk) => assistant.appendToken(chunk),
        onSession: (info) => {
          localStorage.setItem("agl_active_session", info.session_id);
          if (userCard && info.user_message_id) {
            userCard.dataset.messageId = info.user_message_id;
          }
          if (info.assistant_message_id) {
            assistant.setMeta({ id: info.assistant_message_id, index: assistantIndex });
          }
          state.messages.push({
            id: info.assistant_message_id,
            role: "assistant",
            content: assistant.getAnswerText(),
            thoughts: assistant.getThoughtText() || null,
            tool_calls: assistant.getToolCalls(),
            model: usedModel,
            provider: usedProvider,
          });
          refreshSessionList();
        },
        onError: (msg) => {
          assistant.setError(msg);
          setStatus(`Error: ${msg}`);
        },
        onStopped: () => {
          assistant.finalize("Generation stopped.");
          setStatus("Stopped");
        },
        onDone: () => {
          assistant.finalize("Done.");
          setStatus("Ready");
        },
        onModelSelectionRequired: (info) => {
          assistant.finalize("Waiting for orchestration model selection…");
          openOrchestrationModal(info.missing_roles);
          setStatus("Select models for orchestration roles.");
        },
      },
      state.abortController.signal
    );
  } catch (err) {
    if (err.name === "AbortError") {
      assistant.finalize("Generation stopped.");
      setStatus("Stopped");
    } else {
      assistant.setError(err.message);
      setStatus(err.message);
    }
  } finally {
    state.abortController = null;
    setStreamingUI(false);
    els.promptInput.focus();
  }
}

async function handleSend(e) {
  e.preventDefault();
  if (state.isStreaming) return;
  const text = els.promptInput.value.trim();
  if (!text) return;
  els.promptInput.value = "";
  await sendPrompt(text, { saveUserMessage: true });
}

async function handleStop() {
  state.abortController?.abort();
  await stopChat(state.sessionId);
}

function openSettingsModal() {
  if (!state.settings) return;
  els.settingsError.textContent = "";
  els.settingLmstudio.value = state.settings.lmstudio_url;
  els.settingOllama.value = state.settings.ollama_url;
  els.settingGeminiKey.value = state.settings.gemini_api_key || "";
  els.settingHost.value = state.settings.host;
  els.settingPort.value = state.settings.port;
  els.settingLock.checked = state.settings.local_only_lock;
  els.settingToolApproval.checked = Boolean(state.settings.require_tool_approval);
  els.settingLightweight.checked = state.settings.use_lightweight_preset;
  els.settingsModal.classList.remove("hidden");
}

async function saveSettingsModal() {
  els.settingsError.textContent = "";
  const updated = {
    lmstudio_url: els.settingLmstudio.value.trim(),
    ollama_url: els.settingOllama.value.trim(),
    gemini_api_key: els.settingGeminiKey.value.trim() || null,
    host: els.settingHost.value.trim() || "127.0.0.1",
    port: Number(els.settingPort.value) || 8765,
    local_only_lock: els.settingLock.checked,
    require_tool_approval: els.settingToolApproval.checked,
    use_lightweight_preset: els.settingLightweight.checked,
  };
  try {
    state.settings = await updateSettings(updated);
    els.localOnlyLock.checked = state.settings.local_only_lock;
    els.toolApprovalToggle.checked = Boolean(state.settings.require_tool_approval);
    els.settingsModal.classList.add("hidden");
    await refreshModels(true);
  } catch (err) {
    els.settingsError.textContent = err.message;
  }
}

function renderCapabilities() {
  els.skillsList.innerHTML = "";
  if (!state.skills.length) {
    els.skillsList.innerHTML = `<span class="muted small">No skills found</span>`;
  } else {
    for (const s of state.skills) {
      const label = document.createElement("label");
      label.className = "cap-item";
      label.title = s.description || s.path;
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = state.enabledSkills.has(s.path);
      cb.addEventListener("change", () => {
        if (cb.checked) state.enabledSkills.add(s.path);
        else state.enabledSkills.delete(s.path);
      });
      const span = document.createElement("span");
      span.textContent = s.name;
      label.append(cb, span);
      els.skillsList.appendChild(label);
    }
  }

  els.mcpList.innerHTML = "";
  if (!state.mcpServers.length) {
    els.mcpList.innerHTML = `<span class="muted small">No MCP servers configured</span>`;
  } else {
    for (const m of state.mcpServers) {
      const label = document.createElement("label");
      label.className = "cap-item";
      label.title = `${m.transport}: ${m.detail}`;
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = state.enabledMcpServers.has(m.name);
      cb.addEventListener("change", () => {
        if (cb.checked) state.enabledMcpServers.add(m.name);
        else state.enabledMcpServers.delete(m.name);
      });
      const span = document.createElement("span");
      span.textContent = `${m.name} (${m.transport})`;
      label.append(cb, span);
      els.mcpList.appendChild(label);
    }
  }
}

async function refreshCapabilities() {
  const ws = els.workspaceInput.value.trim();
  if (ws) {
    const check = await validateWorkspace(ws);
    els.workspaceStatus.textContent = check.valid ? "Valid directory" : (check.error || "Invalid path");
  } else {
    els.workspaceStatus.textContent = "";
  }
  try {
    const caps = await fetchWorkspaceCapabilities(ws);
    state.skills = caps.skills || [];
    state.mcpServers = caps.mcp_servers || [];
    renderCapabilities();
  } catch (err) {
    setStatus(err.message);
  }
}

async function checkLmStudioOnStartup() {
  try {
    const status = await fetchLmStudioStatus();
    if (status.online) {
      els.lmstudioBanner.classList.add("hidden");
      return;
    }
    els.lmstudioBannerText.textContent = status.can_autostart
      ? `LM Studio is not running at ${status.url}. Start the local server now?`
      : `LM Studio is not running at ${status.url}. Start it manually or open Auth & Setup Help.`;
    els.startLmstudioBtn.classList.toggle("hidden", !status.can_autostart);
    els.lmstudioBanner.classList.remove("hidden");
  } catch {
    // Non-fatal startup check
  }
}

async function handleStartLmStudio() {
  els.startLmstudioBtn.disabled = true;
  els.lmstudioBannerText.textContent = "Starting LM Studio server…";
  try {
    const result = await startLmStudio();
    els.lmstudioBannerText.textContent = result.message;
    if (result.online) {
      els.lmstudioBanner.classList.add("hidden");
      await refreshModels(true);
    }
  } catch (err) {
    els.lmstudioBannerText.textContent = err.message;
  } finally {
    els.startLmstudioBtn.disabled = false;
  }
}

async function init() {
  renderEmptyState(els.chatLog);

  const savedWorkspace = localStorage.getItem("agl_workspace");
  if (savedWorkspace) els.workspaceInput.value = savedWorkspace;
  els.workspaceInput.addEventListener("change", async () => {
    localStorage.setItem("agl_workspace", els.workspaceInput.value.trim());
    await refreshCapabilities();
  });
  els.refreshCapsBtn.addEventListener("click", refreshCapabilities);

  // Copy code + Edit / Regenerate / Branch action delegation
  els.chatLog.addEventListener("click", async (e) => {
    const copyBtn = e.target.closest(".copy-code-btn");
    if (copyBtn) {
      const code = copyBtn.nextElementSibling?.textContent || "";
      navigator.clipboard?.writeText(code).then(() => {
        copyBtn.textContent = "Copied";
        setTimeout(() => (copyBtn.textContent = "Copy"), 1200);
      });
      return;
    }

    const actionBtn = e.target.closest("[data-action]");
    if (!actionBtn || state.isStreaming) return;
    const card = actionBtn.closest(".msg");
    if (!card) return;
    const action = actionBtn.dataset.action;
    const index = Number(card.dataset.messageIndex);
    const messageId = card.dataset.messageId || null;

    if (action === "edit" && Number.isInteger(index)) {
      openInlineEdit(card, async (newText) => {
        try {
          const updated = await truncateSession(state.sessionId, index);
          state.messages = updated.messages || [];
          renderSessionMessages();
          await sendPrompt(newText, { saveUserMessage: true });
        } catch (err) {
          setStatus(err.message);
        }
      });
      return;
    }

    if (action === "regenerate" && Number.isInteger(index)) {
      const userMsg = [...state.messages.slice(0, index)]
        .reverse()
        .find((m) => m.role === "user");
      if (!userMsg) return;
      try {
        const updated = await truncateSession(state.sessionId, index);
        state.messages = updated.messages || [];
        renderSessionMessages();
        await sendPrompt(userMsg.content, { saveUserMessage: false });
      } catch (err) {
        setStatus(err.message);
      }
      return;
    }

    if (action === "branch") {
      try {
        const payload = messageId
          ? { message_id: messageId }
          : Number.isInteger(index)
          ? { message_index: index }
          : {};
        const branched = await branchSession(state.sessionId, payload);
        await refreshSessionList();
        await loadSession(branched.id);
      } catch (err) {
        setStatus(err.message);
      }
    }
  });

  els.chatLog.addEventListener("change", async (e) => {
    const sel = e.target.closest(".regen-model-select");
    if (!sel || !sel.value || state.isStreaming) return;
    const modelOverride = findModelByKey(sel.value);
    sel.value = "";
    if (!modelOverride) return;

    const card = sel.closest(".msg");
    const index = Number(card?.dataset.messageIndex);
    if (!Number.isInteger(index)) return;
    const userMsg = [...state.messages.slice(0, index)]
      .reverse()
      .find((m) => m.role === "user");
    if (!userMsg) return;

    try {
      const updated = await truncateSession(state.sessionId, index);
      state.messages = updated.messages || [];
      renderSessionMessages();
      await sendPrompt(userMsg.content, {
        saveUserMessage: false,
        modelOverride,
      });
    } catch (err) {
      setStatus(err.message);
    }
  });

  let searchTimer = null;
  els.sessionSearch.addEventListener("input", () => {
    state.sessionSearch = els.sessionSearch.value.trim();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => refreshSessionList(state.sessionSearch), 180);
  });

  els.newChatBtn.addEventListener("click", () => {
    if (!state.isStreaming) startNewChat();
  });

  els.modeSingleBtn.addEventListener("click", () => setMode("single"));
  els.modeOrchBtn.addEventListener("click", () => setMode("orchestration"));
  els.modelSelect.addEventListener("change", syncSingleModePrivacyBadge);
  els.refreshModelsBtn.addEventListener("click", () => refreshModels(true));
  els.editRolesBtn.addEventListener("click", () => openOrchestrationModal());

  els.localOnlyLock.addEventListener("change", async () => {
    if (!state.settings) return;
    const next = { ...state.settings, local_only_lock: els.localOnlyLock.checked };
    state.settings = await updateSettings(next);
    await refreshModels(true);
  });

  els.toolApprovalToggle.addEventListener("change", async () => {
    if (!state.settings) return;
    const next = { ...state.settings, require_tool_approval: els.toolApprovalToggle.checked };
    state.settings = await updateSettings(next);
  });

  els.composer.addEventListener("submit", handleSend);
  els.stopBtn.addEventListener("click", handleStop);
  els.promptInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      els.composer.requestSubmit();
    }
  });

  els.orchCancelBtn.addEventListener("click", () => {
    els.orchModal.classList.add("hidden");
  });
  els.orchConfirmBtn.addEventListener("click", confirmOrchestrationModal);

  els.openHelpBtn.addEventListener("click", () => els.helpModal.classList.remove("hidden"));
  els.bannerHelpBtn.addEventListener("click", () => els.helpModal.classList.remove("hidden"));
  els.helpCloseBtn.addEventListener("click", () => els.helpModal.classList.add("hidden"));
  els.startLmstudioBtn.addEventListener("click", handleStartLmStudio);
  els.dismissLmstudioBtn.addEventListener("click", () => els.lmstudioBanner.classList.add("hidden"));

  els.openSettingsBtn.addEventListener("click", openSettingsModal);
  els.settingsCancelBtn.addEventListener("click", () => {
    els.settingsModal.classList.add("hidden");
  });
  els.settingsSaveBtn.addEventListener("click", saveSettingsModal);

  try {
    state.settings = await fetchSettings();
    els.localOnlyLock.checked = state.settings.local_only_lock;
    els.toolApprovalToggle.checked = Boolean(state.settings.require_tool_approval);
  } catch (err) {
    setStatus(err.message);
  }

  await Promise.all([
    refreshModels(false),
    refreshCapabilities(),
    checkLmStudioOnStartup(),
    refreshSessionList(),
  ]);

  const savedSessionId = localStorage.getItem("agl_active_session");
  if (savedSessionId && state.sessions.some((s) => s.id === savedSessionId)) {
    await loadSession(savedSessionId);
  }
}

init();
