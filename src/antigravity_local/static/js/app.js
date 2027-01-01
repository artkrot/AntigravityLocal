import {
  branchSession,
  browseWorkspace,
  deleteCapabilityBundle,
  deleteOrchestrationPreset,
  deletePromptTemplate,
  deleteSession,
  fetchCapabilityBundles,
  fetchComfyUiStatus,
  fetchGitDiff,
  fetchGitStatus,
  fetchLmStudioStatus,
  fetchLmsModels,
  fetchModels,
  fetchOllamaStatus,
  fetchOrchestrationPresets,
  fetchPromptTemplates,
  fetchRecentWorkspaces,
  fetchSession,
  fetchSessions,
  fetchSettings,
  fetchWorkspaceCapabilities,
  fetchWorkspaceFiles,
  getSessionExportUrl,
  loadLmsModel,
  pullOllamaModel,
  renameSession,
  respondToPlanApproval,
  respondToRoleRecovery,
  respondToToolApproval,
  revertGitFile,
  saveCapabilityBundle,
  saveOrchestrationPreset,
  savePromptTemplate,
  startComfyUi,
  startLmStudio,
  startOllama,
  stopChat,
  streamChat,
  truncateSession,
  unloadLmsModel,
  updateSessionParams,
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
    {
      role: "planner",
      model: "",
      provider: "",
      base_url: null,
      system_prompt: null,
      timeout_seconds: null,
      max_retries: null,
      fallback_model: null,
      fallback_provider: null,
      fallback_base_url: null,
    },
    {
      role: "executor",
      model: "",
      provider: "",
      base_url: null,
      system_prompt: null,
      timeout_seconds: null,
      max_retries: null,
      fallback_model: null,
      fallback_provider: null,
      fallback_base_url: null,
    },
  ],
  orchestrationPresets: [],
  activePresetId: "",
  planApprovalGate: false,
  autoFallback: true,
  defaultTimeoutSeconds: 120,
  defaultMaxRetries: 1,
  privacyMode: "local", // "local" | "hybrid" | "cloud"
  sessionId: newSessionId(),
  sessions: [],
  messages: [],
  sessionSearch: "",
  skills: [],
  mcpServers: [],
  enabledSkills: new Set(),
  enabledMcpServers: new Set(),
  capabilitySearch: "",
  capabilityBundles: [],
  comfyuiBannerDismissed: false,
  isStreaming: false,
  abortController: null,
  recentWorkspaces: [],
  pendingAttachments: [],
  atMenuFiles: [],
  atMenuIndex: 0,
  atTokenRange: null,
  fbCurrentPath: "",
  fbParentPath: null,
  gitStatus: { is_git_repo: false, branch: null, files: [] },
  activeDiffPath: null,
  draftCustomEndpoints: [],
  sessionParams: { system_prompt: null, temperature: null, max_tokens: null },
  promptTemplates: [],
  slashMenuItems: [],
  slashMenuIndex: 0,
  quickModels: [],
  quickModelIndex: 0,
};

const els = {
  newChatBtn: document.getElementById("new-chat-btn"),
  sessionSearch: document.getElementById("session-search"),
  sessionList: document.getElementById("session-list"),
  sessionEmpty: document.getElementById("session-empty"),
  workspaceInput: document.getElementById("workspace-input"),
  browseWorkspaceBtn: document.getElementById("browse-workspace-btn"),
  recentWorkspacesSelect: document.getElementById("recent-workspaces-select"),
  workspaceStatus: document.getElementById("workspace-status"),
  gitBranchBadge: document.getElementById("git-branch-badge"),
  refreshGitBtn: document.getElementById("refresh-git-btn"),
  gitChangesList: document.getElementById("git-changes-list"),
  refreshCapsBtn: document.getElementById("refresh-caps-btn"),
  capSearch: document.getElementById("cap-search"),
  capBundlesBar: document.getElementById("cap-bundles-bar"),
  saveCapBundleBtn: document.getElementById("save-cap-bundle-btn"),
  clearCapsBtn: document.getElementById("clear-caps-btn"),
  comfyuiStatusRow: document.getElementById("comfyui-status-row"),
  comfyuiStatusBadge: document.getElementById("comfyui-status-badge"),
  sidebarStartComfyuiBtn: document.getElementById("sidebar-start-comfyui-btn"),
  skillsList: document.getElementById("skills-list"),
  mcpList: document.getElementById("mcp-list"),
  openHelpBtn: document.getElementById("open-help-btn"),
  openSettingsBtn: document.getElementById("open-settings-btn"),

  lmstudioBanner: document.getElementById("lmstudio-banner"),
  lmstudioBannerText: document.getElementById("lmstudio-banner-text"),
  startLmstudioBtn: document.getElementById("start-lmstudio-btn"),
  bannerHelpBtn: document.getElementById("banner-help-btn"),
  dismissLmstudioBtn: document.getElementById("dismiss-lmstudio-btn"),

  comfyuiBanner: document.getElementById("comfyui-banner"),
  comfyuiBannerText: document.getElementById("comfyui-banner-text"),
  startComfyuiBtn: document.getElementById("start-comfyui-btn"),
  refreshComfyuiBtn: document.getElementById("refresh-comfyui-btn"),
  dismissComfyuiBtn: document.getElementById("dismiss-comfyui-btn"),

  helpModal: document.getElementById("help-modal"),
  helpCloseBtn: document.getElementById("help-close-btn"),

  modeSingleBtn: document.getElementById("mode-single-btn"),
  modeOrchBtn: document.getElementById("mode-orchestration-btn"),
  singleControls: document.getElementById("single-model-controls"),
  modelSelect: document.getElementById("model-select"),
  refreshModelsBtn: document.getElementById("refresh-models-btn"),
  openModelMgrBtn: document.getElementById("open-model-mgr-btn"),
  orchControls: document.getElementById("orchestration-controls"),
  presetSelect: document.getElementById("preset-select"),
  editRolesBtn: document.getElementById("edit-roles-btn"),
  planGateToggle: document.getElementById("plan-gate-toggle"),
  orchSummary: document.getElementById("orchestration-summary"),
  privacyBadge: document.getElementById("privacy-badge"),
  localOnlyLock: document.getElementById("local-only-lock"),
  toolApprovalToggle: document.getElementById("tool-approval-toggle"),
  sessionParamsBtn: document.getElementById("session-params-btn"),
  openTemplatesBtn: document.getElementById("open-templates-btn"),
  themeToggleBtn: document.getElementById("theme-toggle-btn"),
  sessionParamsPanel: document.getElementById("session-params-panel"),
  sessionSystemPrompt: document.getElementById("session-system-prompt"),
  sessionTemperature: document.getElementById("session-temperature"),
  sessionTempReadout: document.getElementById("session-temp-readout"),
  sessionTempResetBtn: document.getElementById("session-temp-reset-btn"),
  sessionMaxTokens: document.getElementById("session-max-tokens"),
  sessionParamsStatus: document.getElementById("session-params-status"),
  saveSessionParamsBtn: document.getElementById("save-session-params-btn"),

  statusLine: document.getElementById("status-line"),
  chatLog: document.getElementById("chat-log"),
  hudTps: document.getElementById("hud-tps"),
  hudTtft: document.getElementById("hud-ttft"),
  hudCtxText: document.getElementById("hud-ctx-text"),
  hudCtxFill: document.getElementById("hud-ctx-fill"),
  hudCost: document.getElementById("hud-cost"),
  composer: document.getElementById("composer"),
  slashCmdMenu: document.getElementById("slash-cmd-menu"),
  atFileMenu: document.getElementById("at-file-menu"),
  attachmentBar: document.getElementById("attachment-bar"),
  fileUploadInput: document.getElementById("file-upload-input"),
  attachFileBtn: document.getElementById("attach-file-btn"),
  promptInput: document.getElementById("prompt-input"),
  sendBtn: document.getElementById("send-btn"),
  stopBtn: document.getElementById("stop-btn"),

  fbModal: document.getElementById("folder-browser-modal"),
  fbUpBtn: document.getElementById("fb-up-btn"),
  fbCurrentPath: document.getElementById("fb-current-path"),
  fbRoots: document.getElementById("fb-roots"),
  fbEntries: document.getElementById("fb-entries"),
  fbError: document.getElementById("fb-error"),
  fbCancelBtn: document.getElementById("fb-cancel-btn"),
  fbSelectBtn: document.getElementById("fb-select-btn"),

  diffModal: document.getElementById("git-diff-modal"),
  diffStatusPill: document.getElementById("diff-status-pill"),
  diffFilePath: document.getElementById("diff-file-path"),
  diffRevertBtn: document.getElementById("diff-revert-btn"),
  diffCloseBtn: document.getElementById("diff-close-btn"),
  diffContent: document.getElementById("diff-content"),

  orchModal: document.getElementById("orchestration-modal"),
  modalPresetSelect: document.getElementById("modal-preset-select"),
  modalDeletePresetBtn: document.getElementById("modal-delete-preset-btn"),
  modalPresetName: document.getElementById("modal-preset-name"),
  modalSavePresetBtn: document.getElementById("modal-save-preset-btn"),
  orchPlanGate: document.getElementById("orch-plan-gate"),
  orchAutoFallback: document.getElementById("orch-auto-fallback"),
  orchTimeout: document.getElementById("orch-timeout"),
  orchMaxRetries: document.getElementById("orch-max-retries"),
  roleRows: document.getElementById("role-rows"),
  addRoleBtn: document.getElementById("add-role-btn"),
  orchError: document.getElementById("orchestration-error"),
  orchCancelBtn: document.getElementById("orchestration-cancel-btn"),
  orchConfirmBtn: document.getElementById("orchestration-confirm-btn"),

  settingsModal: document.getElementById("settings-modal"),
  settingLmstudio: document.getElementById("setting-lmstudio-url"),
  settingOllama: document.getElementById("setting-ollama-url"),
  settingGeminiKey: document.getElementById("setting-gemini-key"),
  settingClearGeminiWrap: document.getElementById("setting-clear-gemini-wrap"),
  settingClearGeminiKey: document.getElementById("setting-clear-gemini-key"),
  settingHost: document.getElementById("setting-host"),
  settingPort: document.getElementById("setting-port"),
  settingLock: document.getElementById("setting-local-only-lock"),
  settingToolApproval: document.getElementById("setting-tool-approval"),
  settingLightweight: document.getElementById("setting-lightweight"),
  customEndpointsList: document.getElementById("custom-endpoints-list"),
  customEpName: document.getElementById("custom-ep-name"),
  customEpUrl: document.getElementById("custom-ep-url"),
  customEpKey: document.getElementById("custom-ep-key"),
  addCustomEpBtn: document.getElementById("add-custom-ep-btn"),
  settingLitertBackend: document.getElementById("setting-litert-backend"),
  settingLitertPaths: document.getElementById("setting-litert-paths"),
  settingComfyuiUrl: document.getElementById("setting-comfyui-url"),
  settingComfyuiDir: document.getElementById("setting-comfyui-dir"),
  settingMediaOutputDirs: document.getElementById("setting-media-output-dirs"),
  settingsError: document.getElementById("settings-error"),
  settingsCancelBtn: document.getElementById("settings-cancel-btn"),
  settingsSaveBtn: document.getElementById("settings-save-btn"),

  modelMgrModal: document.getElementById("model-manager-modal"),
  modelMgrCloseBtn: document.getElementById("model-mgr-close-btn"),
  mgrLmsStartBtn: document.getElementById("mgr-lms-start-btn"),
  mgrLmsUnloadAllBtn: document.getElementById("mgr-lms-unload-all-btn"),
  mgrLmsRefreshBtn: document.getElementById("mgr-lms-refresh-btn"),
  mgrLmsStatus: document.getElementById("mgr-lms-status"),
  mgrLmsList: document.getElementById("mgr-lms-list"),
  mgrOllamaStartBtn: document.getElementById("mgr-ollama-start-btn"),
  mgrOllamaStatus: document.getElementById("mgr-ollama-status"),
  mgrOllamaPullInput: document.getElementById("mgr-ollama-pull-input"),
  mgrOllamaPullBtn: document.getElementById("mgr-ollama-pull-btn"),
  mgrOllamaPullStatus: document.getElementById("mgr-ollama-pull-status"),

  quickModelModal: document.getElementById("quick-model-modal"),
  quickModelSearch: document.getElementById("quick-model-search"),
  quickModelList: document.getElementById("quick-model-list"),
  quickModelCloseBtn: document.getElementById("quick-model-close-btn"),

  templatesModal: document.getElementById("templates-modal"),
  templatesCloseBtn: document.getElementById("templates-close-btn"),
  templatesList: document.getElementById("templates-list"),
  tplName: document.getElementById("tpl-name"),
  tplCommand: document.getElementById("tpl-command"),
  tplDesc: document.getElementById("tpl-desc"),
  tplContent: document.getElementById("tpl-content"),
  tplError: document.getElementById("templates-error"),
  tplSaveBtn: document.getElementById("tpl-save-btn"),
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

function compareAlpha(a, b) {
  return String(a || "").localeCompare(String(b || ""), undefined, {
    sensitivity: "base",
    numeric: true,
  });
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
    litert: "Local: LiteRT",
    gemini: "Cloud: Gemini API",
    agy: "Google (agy CLI)",
  };

  const sortedGroups = Array.from(groups.entries()).sort(([provA, itemsA], [provB, itemsB]) => {
    const labelA = labels[provA] || itemsA[0]?.provider_label || provA;
    const labelB = labels[provB] || itemsB[0]?.provider_label || provB;
    return compareAlpha(labelA, labelB);
  });

  for (const [provider, items] of sortedGroups) {
    const groupEl = document.createElement("optgroup");
    const customLabel = items[0]?.provider_label;
    groupEl.label = labels[provider] || customLabel || provider;
    const sortedItems = [...items].sort((a, b) =>
      compareAlpha(a.display_name || a.id, b.display_name || b.id)
    );
    for (const m of sortedItems) {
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

function saveOrchestrationToStorage() {
  try {
    localStorage.setItem(
      "agl_orchestration_config",
      JSON.stringify({
        roles: state.orchestrationRoles,
        activePresetId: state.activePresetId,
        planApprovalGate: state.planApprovalGate,
        autoFallback: state.autoFallback,
        defaultTimeoutSeconds: state.defaultTimeoutSeconds,
        defaultMaxRetries: state.defaultMaxRetries,
      })
    );
  } catch {
    // Ignore storage quota errors
  }
}

function loadOrchestrationFromStorage() {
  try {
    const raw = localStorage.getItem("agl_orchestration_config");
    if (!raw) return;
    const saved = JSON.parse(raw);
    if (Array.isArray(saved.roles) && saved.roles.length) {
      state.orchestrationRoles = saved.roles;
    }
    if (typeof saved.activePresetId === "string") {
      state.activePresetId = saved.activePresetId;
    }
    if (typeof saved.planApprovalGate === "boolean") {
      state.planApprovalGate = saved.planApprovalGate;
    }
    if (typeof saved.autoFallback === "boolean") {
      state.autoFallback = saved.autoFallback;
    }
    if (Number(saved.defaultTimeoutSeconds) > 0) {
      state.defaultTimeoutSeconds = Number(saved.defaultTimeoutSeconds);
    }
    if (Number.isInteger(saved.defaultMaxRetries) && saved.defaultMaxRetries >= 0) {
      state.defaultMaxRetries = saved.defaultMaxRetries;
    }
  } catch {
    // Ignore malformed stored config
  }
}

function renderPresetSelects() {
  for (const select of [els.presetSelect, els.modalPresetSelect]) {
    if (!select) continue;
    select.innerHTML = "";
    const customOpt = document.createElement("option");
    customOpt.value = "";
    customOpt.textContent = "Custom pipeline…";
    select.appendChild(customOpt);

    for (const p of state.orchestrationPresets) {
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = p.builtin ? `${p.name} (Built-in)` : p.name;
      if (p.id === state.activePresetId) opt.selected = true;
      select.appendChild(opt);
    }
  }
  syncDeletePresetButton();
}

function syncDeletePresetButton() {
  if (!els.modalDeletePresetBtn) return;
  const current = state.orchestrationPresets.find((p) => p.id === els.modalPresetSelect.value);
  els.modalDeletePresetBtn.disabled = !current || Boolean(current.builtin);
}

async function refreshOrchestrationPresets() {
  try {
    const data = await fetchOrchestrationPresets();
    state.orchestrationPresets = data.presets || [];
    renderPresetSelects();
  } catch (err) {
    setStatus(err.message);
  }
}

function renderOrchestrationSummary() {
  if (els.planGateToggle) {
    els.planGateToggle.checked = Boolean(state.planApprovalGate);
  }
  const assigned = state.orchestrationRoles.filter((r) => r.model && r.provider);
  if (!assigned.length) {
    els.orchSummary.textContent = "No models selected";
    return;
  }
  const gateTag = state.planApprovalGate ? " [Plan Gate]" : "";
  els.orchSummary.textContent =
    assigned.map((r) => `${r.role}: ${r.model}`).join(" → ") + gateTag;
}

function populateModelOptions(selectEl, selectedProvider, selectedModel, placeholderText) {
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = placeholderText;
  selectEl.appendChild(placeholder);

  for (const m of state.models) {
    const opt = document.createElement("option");
    opt.value = modelKey(m);
    opt.textContent = `[${m.provider}] ${m.display_name}`;
    if (selectedProvider === m.provider && selectedModel === m.id) {
      opt.selected = true;
    }
    selectEl.appendChild(opt);
  }
}

function createRoleCardElement(r, index, total) {
  const card = document.createElement("div");
  card.className = "role-card";

  const head = document.createElement("div");
  head.className = "role-card-head";

  const nameInput = document.createElement("input");
  nameInput.type = "text";
  nameInput.className = "role-name-input";
  nameInput.value = r.role || "";
  nameInput.placeholder = "Role name";
  nameInput.setAttribute("aria-label", "Role name");

  const modelSelect = document.createElement("select");
  modelSelect.className = "role-model-select";
  modelSelect.setAttribute("aria-label", "Role primary model");
  populateModelOptions(modelSelect, r.provider, r.model, "Select a model…");

  const actions = document.createElement("div");
  actions.className = "role-card-actions";

  const upBtn = document.createElement("button");
  upBtn.type = "button";
  upBtn.className = "btn small-btn";
  upBtn.textContent = "↑";
  upBtn.title = "Move up";
  upBtn.disabled = index === 0;
  upBtn.addEventListener("click", () => {
    const current = collectRoleCardsFromModal();
    if (index <= 0) return;
    [current[index - 1], current[index]] = [current[index], current[index - 1]];
    renderRoleCardsInModal(current);
  });

  const downBtn = document.createElement("button");
  downBtn.type = "button";
  downBtn.className = "btn small-btn";
  downBtn.textContent = "↓";
  downBtn.title = "Move down";
  downBtn.disabled = index >= total - 1;
  downBtn.addEventListener("click", () => {
    const current = collectRoleCardsFromModal();
    if (index >= current.length - 1) return;
    [current[index], current[index + 1]] = [current[index + 1], current[index]];
    renderRoleCardsInModal(current);
  });

  const removeBtn = document.createElement("button");
  removeBtn.type = "button";
  removeBtn.className = "btn small-btn danger-action";
  removeBtn.textContent = "✕";
  removeBtn.title = "Remove role";
  removeBtn.disabled = total <= 1;
  removeBtn.addEventListener("click", () => {
    const current = collectRoleCardsFromModal();
    if (current.length <= 1) return;
    current.splice(index, 1);
    renderRoleCardsInModal(current);
  });

  actions.append(upBtn, downBtn, removeBtn);
  head.append(nameInput, modelSelect, actions);

  const adv = document.createElement("details");
  adv.className = "role-card-advanced";
  if (r.system_prompt || r.fallback_model || r.timeout_seconds) {
    adv.open = true;
  }

  const advSummary = document.createElement("summary");
  advSummary.textContent = "System prompt, fallback & timeout";

  const advBody = document.createElement("div");
  advBody.className = "role-card-advanced-body";

  const promptField = document.createElement("label");
  promptField.className = "field";
  const promptLabel = document.createElement("span");
  promptLabel.textContent = "Role system prompt (optional)";
  const promptArea = document.createElement("textarea");
  promptArea.className = "role-system-prompt";
  promptArea.rows = 2;
  promptArea.placeholder = "Custom instructions for this role…";
  promptArea.value = r.system_prompt || "";
  promptField.append(promptLabel, promptArea);

  const advRow = document.createElement("div");
  advRow.className = "role-advanced-row";

  const fallbackField = document.createElement("label");
  fallbackField.className = "field";
  const fallbackLabel = document.createElement("span");
  fallbackLabel.textContent = "Fallback model (optional)";
  const fallbackSelect = document.createElement("select");
  fallbackSelect.className = "role-fallback-select";
  populateModelOptions(
    fallbackSelect,
    r.fallback_provider,
    r.fallback_model,
    "No fallback"
  );
  fallbackField.append(fallbackLabel, fallbackSelect);

  const timeoutField = document.createElement("label");
  timeoutField.className = "field";
  const timeoutLabel = document.createElement("span");
  timeoutLabel.textContent = "Timeout (s)";
  const timeoutInput = document.createElement("input");
  timeoutInput.type = "number";
  timeoutInput.className = "role-timeout-input";
  timeoutInput.min = "5";
  timeoutInput.max = "1800";
  timeoutInput.placeholder = String(state.defaultTimeoutSeconds);
  if (r.timeout_seconds) timeoutInput.value = String(r.timeout_seconds);
  timeoutField.append(timeoutLabel, timeoutInput);

  advRow.append(fallbackField, timeoutField);
  advBody.append(promptField, advRow);
  adv.append(advSummary, advBody);

  card.append(head, adv);
  return card;
}

function renderRoleCardsInModal(roles) {
  els.roleRows.innerHTML = "";
  roles.forEach((r, idx) => {
    els.roleRows.appendChild(createRoleCardElement(r, idx, roles.length));
  });
}

function collectRoleCardsFromModal() {
  const cards = els.roleRows.querySelectorAll(".role-card");
  const collected = [];
  for (const card of cards) {
    const role = card.querySelector(".role-name-input").value.trim();
    const primaryModel = findModelByKey(card.querySelector(".role-model-select").value);
    const fallbackModel = findModelByKey(card.querySelector(".role-fallback-select").value);
    const sysPrompt = card.querySelector(".role-system-prompt").value.trim();
    const timeoutVal = Number(card.querySelector(".role-timeout-input").value);

    collected.push({
      role,
      model: primaryModel ? primaryModel.id : "",
      provider: primaryModel ? primaryModel.provider : "",
      base_url: primaryModel ? primaryModel.base_url : null,
      system_prompt: sysPrompt || null,
      timeout_seconds: timeoutVal > 0 ? timeoutVal : null,
      max_retries: null,
      fallback_model: fallbackModel ? fallbackModel.id : null,
      fallback_provider: fallbackModel ? fallbackModel.provider : null,
      fallback_base_url: fallbackModel ? fallbackModel.base_url : null,
    });
  }
  return collected;
}

function openOrchestrationModal(missingRoles = null) {
  els.orchError.textContent = "";
  els.orchPlanGate.checked = Boolean(state.planApprovalGate);
  els.orchAutoFallback.checked = Boolean(state.autoFallback);
  els.orchTimeout.value = String(state.defaultTimeoutSeconds || 120);
  els.orchMaxRetries.value = String(state.defaultMaxRetries ?? 1);
  renderPresetSelects();

  const rolesToRender =
    missingRoles && missingRoles.length
      ? missingRoles.map((roleName) => {
          const existing = state.orchestrationRoles.find((r) => r.role === roleName);
          return existing || { role: roleName, model: "", provider: "", base_url: null };
        })
      : state.orchestrationRoles;

  renderRoleCardsInModal(rolesToRender);
  els.orchModal.classList.remove("hidden");
}

function applyPresetToRoles(preset, { openIfIncomplete = true } = {}) {
  const existingByRole = new Map(
    state.orchestrationRoles
      .filter((r) => r.model && r.provider)
      .map((r) => [r.role.toLowerCase(), r])
  );

  const nextRoles = (preset.roles || []).map((r) => {
    const prev = existingByRole.get((r.role || "").toLowerCase());
    return {
      role: r.role,
      model: r.model || (prev ? prev.model : ""),
      provider: r.provider || (prev ? prev.provider : ""),
      base_url: r.base_url ?? (prev ? prev.base_url : null),
      system_prompt: r.system_prompt || null,
      timeout_seconds: r.timeout_seconds || null,
      max_retries: r.max_retries ?? null,
      fallback_model: r.fallback_model || null,
      fallback_provider: r.fallback_provider || null,
      fallback_base_url: r.fallback_base_url || null,
    };
  });

  state.activePresetId = preset.id;
  state.orchestrationRoles = nextRoles;
  state.planApprovalGate = Boolean(preset.plan_approval_gate);
  state.autoFallback = preset.auto_fallback !== false;
  state.defaultTimeoutSeconds = Number(preset.default_timeout_seconds) || 120;
  state.defaultMaxRetries = Number.isInteger(preset.default_max_retries)
    ? preset.default_max_retries
    : 1;

  renderPresetSelects();
  renderOrchestrationSummary();
  saveOrchestrationToStorage();

  if (openIfIncomplete && nextRoles.some((r) => !r.model || !r.provider)) {
    openOrchestrationModal();
  }
}

async function confirmOrchestrationModal() {
  els.orchError.textContent = "";
  const updatedRoles = collectRoleCardsFromModal();

  if (!updatedRoles.length) {
    els.orchError.textContent = "Add at least one role.";
    return;
  }
  for (const r of updatedRoles) {
    if (!r.role) {
      els.orchError.textContent = "Every role must have a name.";
      return;
    }
    if (!r.model || !r.provider) {
      els.orchError.textContent = `Please select a model for "${r.role}".`;
      return;
    }
  }

  const planGate = Boolean(els.orchPlanGate.checked);
  const autoFallback = Boolean(els.orchAutoFallback.checked);
  const timeoutS = Math.max(5, Number(els.orchTimeout.value) || 120);
  const maxRetries = Math.min(5, Math.max(0, Number(els.orchMaxRetries.value) || 0));

  try {
    const result = await validateOrchestration({
      enabled: true,
      roles: updatedRoles,
      plan_approval_gate: planGate,
      auto_fallback: autoFallback,
      default_timeout_seconds: timeoutS,
      default_max_retries: maxRetries,
    });
    if (result.status === "model_selection_required") {
      els.orchError.textContent = `Missing models for: ${result.missing_roles.join(", ")}`;
      return;
    }
    state.orchestrationRoles = updatedRoles;
    state.planApprovalGate = planGate;
    state.autoFallback = autoFallback;
    state.defaultTimeoutSeconds = timeoutS;
    state.defaultMaxRetries = maxRetries;
    updatePrivacyBadge(result.privacy_mode || "local");
    renderOrchestrationSummary();
    saveOrchestrationToStorage();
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
      appendUserMessage(els.chatLog, msg.content, {
        id: msg.id,
        index,
        attachments: msg.attachments || [],
      });
    } else {
      renderSavedAssistantMessage(
        els.chatLog,
        msg,
        index,
        state.models,
        els.workspaceInput.value.trim()
      );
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
    state.sessionParams = {
      system_prompt: session.system_prompt || null,
      temperature: session.temperature ?? null,
      max_tokens: session.max_tokens ?? null,
    };
    syncSessionParamsUI();
    setStatus(`Loaded: ${session.title}`);
  } catch (err) {
    setStatus(err.message);
  }
}

function syncSessionParamsUI() {
  if (!els.sessionSystemPrompt) return;
  els.sessionSystemPrompt.value = state.sessionParams.system_prompt || "";
  if (state.sessionParams.temperature !== null && state.sessionParams.temperature !== undefined) {
    els.sessionTemperature.value = String(state.sessionParams.temperature);
    els.sessionTempReadout.textContent = String(state.sessionParams.temperature);
  } else {
    els.sessionTemperature.value = "0.7";
    els.sessionTempReadout.textContent = "Default";
  }
  els.sessionMaxTokens.value =
    state.sessionParams.max_tokens !== null && state.sessionParams.max_tokens !== undefined
      ? String(state.sessionParams.max_tokens)
      : "";
  if (els.sessionParamsStatus) els.sessionParamsStatus.textContent = "";
}

function startNewChat() {
  state.sessionId = newSessionId();
  state.messages = [];
  state.sessionParams = { system_prompt: null, temperature: null, max_tokens: null };
  syncSessionParamsUI();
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
  const attachmentsSnapshot = saveUserMessage ? [...state.pendingAttachments] : [];
  if (!trimmed && !attachmentsSnapshot.length) return;

  const apiAttachments = attachmentsSnapshot.map((att) => ({
    kind: att.kind,
    name: att.name,
    mime_type: att.mime_type || null,
    data_base64: att.data_base64 || null,
    path: att.path || null,
    content: att.content ?? null,
  }));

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
      attachments: apiAttachments,
      orchestration: {
        enabled: true,
        roles: state.orchestrationRoles,
        plan_approval_gate: Boolean(state.planApprovalGate),
        auto_fallback: Boolean(state.autoFallback),
        default_timeout_seconds: Number(state.defaultTimeoutSeconds) || 120,
        default_max_retries: Number.isInteger(state.defaultMaxRetries)
          ? state.defaultMaxRetries
          : 1,
        interactive_recovery: true,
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
      attachments: apiAttachments,
      system_prompt: state.sessionParams.system_prompt,
      temperature: state.sessionParams.temperature,
      max_tokens: state.sessionParams.max_tokens,
    };
  }

  let userCard = null;
  if (saveUserMessage) {
    state.pendingAttachments = [];
    renderAttachmentBar();
    closeAtMenu();
    const userIndex = state.messages.length;
    const displayMsg = trimmed || `[${attachmentsSnapshot.length} attachment(s)]`;
    userCard = appendUserMessage(els.chatLog, displayMsg, {
      index: userIndex,
      attachments: attachmentsSnapshot,
    });
    state.messages.push({
      role: "user",
      content: displayMsg,
      attachments: attachmentsSnapshot.map((a) => ({
        kind: a.kind,
        name: a.name,
        mime_type: a.mime_type || null,
        path: a.path || null,
      })),
    });
  }

  const assistantIndex = state.messages.length;
  const assistant = createAssistantMessage(els.chatLog, {
    index: assistantIndex,
    model: usedModel,
    provider: usedProvider,
    models: state.models,
    workspace: workspacePath || "",
  });

  state.abortController = new AbortController();
  setStreamingUI(true);
  let activeStatusBase = "Streaming response…";
  const turnStartWallMs = Date.now();

  function formatTurnElapsed(ms) {
    const sec = Math.max(0, Math.floor(ms / 1000));
    if (sec < 60) return `${sec}s`;
    const mins = Math.floor(sec / 60);
    const rem = sec % 60;
    return `${mins}m ${String(rem).padStart(2, "0")}s`;
  }

  function updateElapsedStatus(elapsedMs = Date.now() - turnStartWallMs) {
    if (elapsedMs >= 5000) {
      setStatus(`${activeStatusBase} (${formatTurnElapsed(elapsedMs)})`);
    } else {
      setStatus(activeStatusBase);
    }
  }

  setStatus(activeStatusBase);
  const elapsedTimerId = setInterval(() => updateElapsedStatus(), 1000);

  const streamStartMs = performance.now();
  let firstTokenMs = null;
  let approxChars = 0;
  let lastHudUpdateMs = 0;

  function updateLiveHud() {
    if (!els.hudTps) return;
    const now = performance.now();
    if (now - lastHudUpdateMs < 150) return;
    lastHudUpdateMs = now;
    const elapsedSec = Math.max((now - (firstTokenMs || streamStartMs)) / 1000, 0.05);
    const estTokens = Math.max(1, Math.round(approxChars / 4));
    els.hudTps.textContent = `${(estTokens / elapsedSec).toFixed(1)} tok/s`;
    if (firstTokenMs !== null) {
      els.hudTtft.textContent = `TTFT ${Math.round(firstTokenMs - streamStartMs)} ms`;
    }
  }

  function applyFinalTelemetry(data) {
    if (!data || !els.hudTps) return;
    els.hudTps.textContent = `${data.tokens_per_sec ?? 0} tok/s`;
    els.hudTtft.textContent =
      data.ttft_ms !== null && data.ttft_ms !== undefined ? `TTFT ${data.ttft_ms} ms` : "TTFT --";
    const ctxWin = data.context_window || 32768;
    const ctxLabel = ctxWin >= 1000000 ? `${(ctxWin / 1000000).toFixed(1)}M` : `${Math.round(ctxWin / 1024)}k`;
    const pct = Math.min(100, Math.max(0, Number(data.context_used_pct || 0)));
    els.hudCtxText.textContent = `${data.total_tokens || 0} / ${ctxLabel} (${pct}%)`;
    els.hudCtxFill.style.width = `${pct}%`;
    if (data.is_local) {
      const saved = data.cloud_equivalent_cost_usd
        ? ` (saved ~$${Number(data.cloud_equivalent_cost_usd).toFixed(4)})`
        : "";
      els.hudCost.textContent = `Local $0.00${saved}`;
    } else {
      els.hudCost.textContent = `Cloud ~$${Number(data.estimated_cost_usd || 0).toFixed(4)}`;
    }
  }

  try {
    await streamChat(
      payload,
      {
        onThought: (chunk) => {
          if (firstTokenMs === null) firstTokenMs = performance.now();
          approxChars += chunk.length;
          updateLiveHud();
          assistant.appendThought(chunk);
        },
        onToolStart: (data) => {
          assistant.addToolStart(data);
          activeStatusBase = `Running tool: ${data.name}…`;
          updateElapsedStatus();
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
          activeStatusBase = "Streaming response…";
          updateElapsedStatus();
        },
        onPlanApprovalRequired: (data) => {
          setStatus(`Review plan before ${data.next_role || "executor"}…`);
          assistant.requestPlanApproval(data, async (approved, editedPlan) => {
            try {
              await respondToPlanApproval(
                data.approval_id,
                approved,
                approved ? editedPlan : null
              );
              return true;
            } catch (err) {
              setStatus(err.message);
              const msg = String(err.message || "");
              return msg.includes("not found") || msg.includes("already resolved");
            }
          });
        },
        onPlanApprovalResolved: (data) => {
          assistant.resolvePlanApproval(data);
          setStatus(
            data.approved
              ? `Plan approved; handing off to ${data.next_role || "executor"}…`
              : "Plan rejected; stopped."
          );
        },
        onRoleRetry: (data) => {
          const msg = `Retrying ${data.role} (${data.attempt}/${data.max_retries}): ${data.reason}`;
          assistant.addOrchestrationNotice(msg, "warn");
          setStatus(msg);
        },
        onRoleFallback: (data) => {
          const msg = `Fallback for ${data.role}: ${data.from_provider}:${data.from_model} → ${data.to_provider}:${data.to_model} (${data.reason})`;
          assistant.addOrchestrationNotice(msg, "warn");
          setStatus(msg);
        },
        onRoleRecoveryRequired: (data) => {
          setStatus(`Role "${data.role}" failed — choose Retry, Fallback, or Abort`);
          assistant.requestRoleRecovery(
            data,
            state.models,
            async (action, override) => {
              try {
                await respondToRoleRecovery(data.recovery_id, action, override);
                return true;
              } catch (err) {
                setStatus(err.message);
                const msg = String(err.message || "");
                return msg.includes("not found") || msg.includes("already resolved");
              }
            }
          );
        },
        onRoleRecoveryResolved: (data) => {
          assistant.resolveRoleRecovery(data);
          setStatus(
            data.action === "abort"
              ? `Aborted after ${data.role} failed`
              : `Recovering ${data.role} (${data.action})…`
          );
        },
        onToken: (chunk) => {
          if (firstTokenMs === null) firstTokenMs = performance.now();
          approxChars += chunk.length;
          updateLiveHud();
          assistant.appendToken(chunk);
        },
        onTelemetry: (data) => {
          applyFinalTelemetry(data);
          assistant.setTelemetry(data);
        },
        onHeartbeat: (data) => {
          updateElapsedStatus(data?.elapsed_ms);
        },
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
          refreshGitChanges();
        },
        onDone: () => {
          assistant.finalize("Done.");
          setStatus("Ready");
          refreshGitChanges();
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
    clearInterval(elapsedTimerId);
    state.abortController = null;
    setStreamingUI(false);
    els.promptInput.focus();
  }
}

async function handleSend(e) {
  e.preventDefault();
  if (state.isStreaming) return;
  const text = els.promptInput.value.trim();
  if (!text && !state.pendingAttachments.length) return;
  els.promptInput.value = "";
  await sendPrompt(text, { saveUserMessage: true });
}

async function handleStop() {
  state.abortController?.abort();
  await stopChat(state.sessionId);
}

function renderCustomEndpointsList() {
  if (!els.customEndpointsList) return;
  els.customEndpointsList.innerHTML = "";
  if (!state.draftCustomEndpoints.length) {
    els.customEndpointsList.innerHTML = `<p class="muted small">No custom endpoints configured.</p>`;
    return;
  }
  state.draftCustomEndpoints.forEach((ep, idx) => {
    const row = document.createElement("div");
    row.className = "custom-ep-row";
    const info = document.createElement("span");
    info.className = "custom-ep-info";
    info.textContent = `${ep.name} — ${ep.base_url}${ep.has_api_key || ep.api_key ? " (Key saved)" : ""}`;
    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn small-btn danger";
    rmBtn.textContent = "Remove";
    rmBtn.addEventListener("click", () => {
      state.draftCustomEndpoints.splice(idx, 1);
      renderCustomEndpointsList();
    });
    row.append(info, rmBtn);
    els.customEndpointsList.appendChild(row);
  });
}

function openSettingsModal() {
  if (!state.settings) return;
  els.settingsError.textContent = "";
  els.settingLmstudio.value = state.settings.lmstudio_url;
  els.settingOllama.value = state.settings.ollama_url;
  els.settingGeminiKey.value = "";
  els.settingGeminiKey.placeholder = state.settings.has_gemini_api_key
    ? "Saved (enter new key to replace)"
    : "AIza...";
  if (els.settingClearGeminiWrap && els.settingClearGeminiKey) {
    els.settingClearGeminiWrap.classList.toggle("hidden", !state.settings.has_gemini_api_key);
    els.settingClearGeminiKey.checked = false;
  }
  els.settingHost.value = state.settings.host;
  els.settingPort.value = state.settings.port;
  els.settingLock.checked = state.settings.local_only_lock;
  els.settingToolApproval.checked = Boolean(state.settings.require_tool_approval);
  els.settingLightweight.checked = state.settings.use_lightweight_preset;
  state.draftCustomEndpoints = (state.settings.custom_endpoints || []).map((ep) => ({ ...ep }));
  renderCustomEndpointsList();
  if (els.settingLitertBackend) {
    els.settingLitertBackend.value = state.settings.litert_backend || "gpu";
  }
  if (els.settingLitertPaths) {
    els.settingLitertPaths.value = (state.settings.litert_model_paths || []).join("\n");
  }
  if (els.settingComfyuiUrl) {
    els.settingComfyuiUrl.value = state.settings.comfyui_url || "http://127.0.0.1:8188";
  }
  if (els.settingComfyuiDir) {
    els.settingComfyuiDir.value = state.settings.comfyui_dir || "";
  }
  if (els.settingMediaOutputDirs) {
    els.settingMediaOutputDirs.value = (state.settings.media_output_dirs || []).join("\n");
  }
  els.settingsModal.classList.remove("hidden");
}

async function saveSettingsModal() {
  els.settingsError.textContent = "";
  const litertPaths = (els.settingLitertPaths?.value || "")
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean);
  const mediaOutputDirs = (els.settingMediaOutputDirs?.value || "")
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean);
  const updated = {
    lmstudio_url: els.settingLmstudio.value.trim(),
    ollama_url: els.settingOllama.value.trim(),
    gemini_api_key: els.settingGeminiKey.value.trim() || null,
    clear_gemini_api_key: Boolean(els.settingClearGeminiKey?.checked),
    host: els.settingHost.value.trim() || "127.0.0.1",
    port: Number(els.settingPort.value) || 8765,
    local_only_lock: els.settingLock.checked,
    require_tool_approval: els.settingToolApproval.checked,
    use_lightweight_preset: els.settingLightweight.checked,
    custom_endpoints: state.draftCustomEndpoints.map((ep) => ({
      id: ep.id,
      name: ep.name,
      base_url: ep.base_url,
      enabled: ep.enabled ?? true,
      ...(ep.api_key ? { api_key: ep.api_key } : {}),
    })),
    litert_backend: els.settingLitertBackend?.value || "gpu",
    litert_model_paths: litertPaths,
    comfyui_url: els.settingComfyuiUrl?.value.trim() || "http://127.0.0.1:8188",
    comfyui_dir: els.settingComfyuiDir?.value.trim() || "",
    media_output_dirs: mediaOutputDirs,
  };
  try {
    state.settings = await updateSettings(updated);
    els.localOnlyLock.checked = state.settings.local_only_lock;
    els.toolApprovalToggle.checked = Boolean(state.settings.require_tool_approval);
    els.settingsModal.classList.add("hidden");
    await Promise.all([refreshModels(true), syncComfyUiStatus()]);
  } catch (err) {
    els.settingsError.textContent = err.message;
  }
}

async function refreshModelManagerModal() {
  if (!els.modelMgrModal) return;
  els.mgrLmsStatus.textContent = "Checking LM Studio…";
  els.mgrOllamaStatus.textContent = "Checking Ollama…";
  try {
    const [lmsStatus, lmsModels, ollamaStatus] = await Promise.all([
      fetchLmStudioStatus(),
      fetchLmsModels(),
      fetchOllamaStatus(),
    ]);
    els.mgrLmsStatus.textContent = lmsStatus.online
      ? `Online at ${lmsStatus.url}`
      : `Offline (${lmsStatus.url})`;
    els.mgrLmsList.innerHTML = "";
    if (!lmsModels.available) {
      els.mgrLmsList.innerHTML = `<p class="muted small">${lmsModels.error || "lms CLI not found"}</p>`;
    } else if (!lmsModels.models.length) {
      els.mgrLmsList.innerHTML = `<p class="muted small">${lmsModels.error || "No LM Studio models found."}</p>`;
    } else {
      for (const m of lmsModels.models) {
        const row = document.createElement("div");
        row.className = "mgr-model-row";
        const nameSpan = document.createElement("span");
        nameSpan.className = "mgr-model-name";
        nameSpan.textContent = `${m.display_name}${m.loaded ? " [Loaded]" : ""}`;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = m.loaded ? "btn small-btn" : "btn primary small-btn";
        btn.textContent = m.loaded ? "Unload" : "Load";
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          els.mgrLmsStatus.textContent = `${m.loaded ? "Unloading" : "Loading"} ${m.id}…`;
          try {
            const res = m.loaded ? await unloadLmsModel(m.id) : await loadLmsModel(m.id);
            els.mgrLmsStatus.textContent = res.message || "Done.";
            await Promise.all([refreshModelManagerModal(), refreshModels(true)]);
          } catch (err) {
            els.mgrLmsStatus.textContent = err.message;
            btn.disabled = false;
          }
        });
        row.append(nameSpan, btn);
        els.mgrLmsList.appendChild(row);
      }
    }
    els.mgrOllamaStatus.textContent = ollamaStatus.online
      ? `Online at ${ollamaStatus.url}`
      : `Offline (${ollamaStatus.url})`;
  } catch (err) {
    els.mgrLmsStatus.textContent = err.message;
  }
}

function openModelManagerModal() {
  if (!els.modelMgrModal) return;
  els.mgrOllamaPullStatus.textContent = "";
  els.modelMgrModal.classList.remove("hidden");
  refreshModelManagerModal();
}

function isComfyUiMcpEnabled() {
  for (const name of state.enabledMcpServers) {
    if (String(name).toLowerCase() === "comfyui") return true;
  }
  return false;
}

async function syncComfyUiStatus() {
  const enabled = isComfyUiMcpEnabled();
  if (!enabled) {
    els.comfyuiStatusRow?.classList.add("hidden");
    els.comfyuiBanner?.classList.add("hidden");
    return;
  }
  els.comfyuiStatusRow?.classList.remove("hidden");
  if (els.comfyuiStatusBadge) {
    els.comfyuiStatusBadge.textContent = "ComfyUI: checking…";
    els.comfyuiStatusBadge.className = "comfyui-status-pill";
  }
  try {
    const status = await fetchComfyUiStatus();
    if (status.online) {
      if (els.comfyuiStatusBadge) {
        els.comfyuiStatusBadge.textContent = "ComfyUI: online";
        els.comfyuiStatusBadge.className = "comfyui-status-pill online";
      }
      els.sidebarStartComfyuiBtn?.classList.add("hidden");
      els.comfyuiBanner?.classList.add("hidden");
      return;
    }
    if (els.comfyuiStatusBadge) {
      els.comfyuiStatusBadge.textContent = "ComfyUI: offline";
      els.comfyuiStatusBadge.className = "comfyui-status-pill offline";
    }
    els.sidebarStartComfyuiBtn?.classList.toggle("hidden", !status.can_autostart);
    if (!state.comfyuiBannerDismissed && els.comfyuiBanner) {
      els.comfyuiBannerText.textContent = status.can_autostart
        ? `ComfyUI is offline at ${status.url}. Start ComfyUI now?`
        : `ComfyUI is offline at ${status.url}. Start ComfyUI manually or configure its folder in Settings.`;
      els.startComfyuiBtn?.classList.toggle("hidden", !status.can_autostart);
      els.comfyuiBanner.classList.remove("hidden");
    }
  } catch {
    if (els.comfyuiStatusBadge) {
      els.comfyuiStatusBadge.textContent = "ComfyUI: unknown";
      els.comfyuiStatusBadge.className = "comfyui-status-pill";
    }
  }
}

async function handleStartComfyUi() {
  if (els.startComfyuiBtn) els.startComfyuiBtn.disabled = true;
  if (els.sidebarStartComfyuiBtn) els.sidebarStartComfyuiBtn.disabled = true;
  if (els.comfyuiBannerText) {
    els.comfyuiBannerText.textContent = "Starting ComfyUI…";
  }
  try {
    const res = await startComfyUi();
    setStatus(res.message || "ComfyUI start requested.");
    if (els.comfyuiBannerText) {
      els.comfyuiBannerText.textContent = res.message || "ComfyUI start requested.";
    }
    await syncComfyUiStatus();
  } catch (err) {
    setStatus(err.message);
    if (els.comfyuiBannerText) els.comfyuiBannerText.textContent = err.message;
  } finally {
    if (els.startComfyuiBtn) els.startComfyuiBtn.disabled = false;
    if (els.sidebarStartComfyuiBtn) els.sidebarStartComfyuiBtn.disabled = false;
  }
}

function applyCapabilityBundle(bundle) {
  if (!bundle) return;
  state.enabledSkills.clear();
  state.enabledMcpServers.clear();

  const skillTargets = new Set(
    (bundle.skills || []).map((s) => String(s).trim().toLowerCase()).filter(Boolean)
  );
  for (const s of state.skills) {
    if (
      skillTargets.has(String(s.name).toLowerCase()) ||
      skillTargets.has(String(s.path).toLowerCase())
    ) {
      state.enabledSkills.add(s.path);
    }
  }

  const mcpTargets = new Set(
    (bundle.mcp_servers || []).map((m) => String(m).trim().toLowerCase()).filter(Boolean)
  );
  for (const m of state.mcpServers) {
    if (mcpTargets.has(String(m.name).toLowerCase())) {
      state.enabledMcpServers.add(m.name);
    }
  }

  renderCapabilities();
  syncComfyUiStatus();
  setStatus(`Applied bundle: ${bundle.name}`);
}

function renderCapabilityBundles() {
  if (!els.capBundlesBar) return;
  els.capBundlesBar.innerHTML = "";
  const sortedBundles = [...state.capabilityBundles].sort((a, b) =>
    compareAlpha(a.name, b.name)
  );
  for (const b of sortedBundles) {
    const wrap = document.createElement("span");
    wrap.className = "cap-bundle-pill-wrap";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "cap-bundle-pill";
    btn.textContent = b.name;
    btn.title = b.description || `${(b.skills || []).length} skills, ${(b.mcp_servers || []).length} MCP`;
    btn.addEventListener("click", () => applyCapabilityBundle(b));
    wrap.appendChild(btn);

    if (!b.builtin) {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "cap-bundle-del";
      delBtn.textContent = "×";
      delBtn.title = `Delete bundle "${b.name}"`;
      delBtn.addEventListener("click", async (e) => {
        e.stopPropagation();
        try {
          await deleteCapabilityBundle(b.id);
          await refreshCapabilityBundles();
        } catch (err) {
          setStatus(err.message);
        }
      });
      wrap.appendChild(delBtn);
    }

    els.capBundlesBar.appendChild(wrap);
  }
}

async function refreshCapabilityBundles() {
  try {
    const data = await fetchCapabilityBundles();
    state.capabilityBundles = data.bundles || [];
    renderCapabilityBundles();
  } catch {
    // Non-fatal
  }
}

function filterAndSortCapabilities(
  items,
  { query, getName, getFallbackText, isChecked }
) {
  const tokens = String(query || "")
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean);

  let matched = items;
  if (tokens.length > 0) {
    const byName = items.filter((item) => {
      const name = String(getName(item) || "").toLowerCase();
      const normalized = name.replace(/[-_]+/g, " ");
      return tokens.every(
        (tok) => name.includes(tok) || normalized.includes(tok)
      );
    });
    if (byName.length > 0) {
      matched = byName;
    } else {
      matched = items.filter((item) => {
        const haystack = `${getName(item) || ""} ${getFallbackText(item) || ""}`.toLowerCase();
        return tokens.every((tok) => haystack.includes(tok));
      });
    }
  }

  return [...matched].sort((a, b) => {
    const checkedDiff = Number(Boolean(isChecked(b))) - Number(Boolean(isChecked(a)));
    if (checkedDiff !== 0) return checkedDiff;
    return compareAlpha(getName(a), getName(b));
  });
}

function renderCapabilities() {
  const liveQuery = els.capSearch ? els.capSearch.value : state.capabilitySearch;
  state.capabilitySearch = liveQuery;

  els.skillsList.innerHTML = "";
  const filteredSkills = filterAndSortCapabilities(state.skills, {
    query: liveQuery,
    getName: (s) => s.name,
    getFallbackText: (s) => `${s.description || ""} ${s.path || ""}`,
    isChecked: (s) => state.enabledSkills.has(s.path),
  });
  if (!state.skills.length) {
    els.skillsList.innerHTML = `<span class="muted small">No skills found</span>`;
  } else if (!filteredSkills.length) {
    els.skillsList.innerHTML = `<span class="muted small">No matching skills</span>`;
  } else {
    for (const s of filteredSkills) {
      const checked = state.enabledSkills.has(s.path);
      const label = document.createElement("label");
      label.className = checked ? "cap-item cap-item-checked" : "cap-item";
      label.title = s.description || s.path;
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = checked;
      cb.addEventListener("change", () => {
        if (cb.checked) state.enabledSkills.add(s.path);
        else state.enabledSkills.delete(s.path);
        renderCapabilities();
      });
      const span = document.createElement("span");
      span.textContent = s.name;
      label.append(cb, span);
      els.skillsList.appendChild(label);
    }
  }

  els.mcpList.innerHTML = "";
  const filteredMcp = filterAndSortCapabilities(state.mcpServers, {
    query: liveQuery,
    getName: (m) => m.name,
    getFallbackText: (m) => m.detail || "",
    isChecked: (m) => state.enabledMcpServers.has(m.name),
  });
  if (!state.mcpServers.length) {
    els.mcpList.innerHTML = `<span class="muted small">No MCP servers configured</span>`;
  } else if (!filteredMcp.length) {
    els.mcpList.innerHTML = `<span class="muted small">No matching MCP servers</span>`;
  } else {
    for (const m of filteredMcp) {
      const checked = state.enabledMcpServers.has(m.name);
      const label = document.createElement("label");
      label.className = checked ? "cap-item cap-item-checked" : "cap-item";
      label.title = `${m.transport}: ${m.detail}`;
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = checked;
      cb.addEventListener("change", () => {
        if (cb.checked) state.enabledMcpServers.add(m.name);
        else state.enabledMcpServers.delete(m.name);
        renderCapabilities();
        syncComfyUiStatus();
      });
      const span = document.createElement("span");
      span.textContent = `${m.name} (${m.transport})`;
      label.append(cb, span);
      els.mcpList.appendChild(label);
    }
  }
}

function renderRecentWorkspaces() {
  if (!els.recentWorkspacesSelect) return;
  const current = els.workspaceInput.value.trim();
  els.recentWorkspacesSelect.innerHTML = "";
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = state.recentWorkspaces.length
    ? "Recent workspaces…"
    : "No recent workspaces";
  els.recentWorkspacesSelect.appendChild(placeholder);

  for (const item of state.recentWorkspaces) {
    const opt = document.createElement("option");
    opt.value = item.path;
    opt.textContent = item.exists ? `${item.name} — ${item.path}` : `${item.name} (missing)`;
    if (current && item.path.toLowerCase() === current.toLowerCase()) {
      opt.selected = true;
    }
    els.recentWorkspacesSelect.appendChild(opt);
  }
}

async function refreshRecentWorkspaces() {
  try {
    const data = await fetchRecentWorkspaces();
    state.recentWorkspaces = data.recent || [];
    renderRecentWorkspaces();
  } catch {
    // Non-fatal
  }
}

async function setWorkspacePath(newPath) {
  const cleaned = (newPath || "").trim();
  els.workspaceInput.value = cleaned;
  localStorage.setItem("agl_workspace", cleaned);
  await refreshCapabilities();
}

async function loadFolderBrowser(path = "") {
  els.fbError.textContent = "";
  try {
    const data = await browseWorkspace(path);
    state.fbCurrentPath = data.current_path || "";
    state.fbParentPath = data.parent_path;
    els.fbCurrentPath.value = state.fbCurrentPath || "This PC / Roots";
    els.fbUpBtn.disabled = data.parent_path === null || data.parent_path === undefined;
    els.fbSelectBtn.disabled = !state.fbCurrentPath;

    els.fbRoots.innerHTML = "";
    for (const r of data.roots || []) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn small-btn";
      btn.textContent = r.name;
      btn.addEventListener("click", () => loadFolderBrowser(r.path));
      els.fbRoots.appendChild(btn);
    }

    els.fbEntries.innerHTML = "";
    if (!data.entries || !data.entries.length) {
      const empty = document.createElement("div");
      empty.className = "muted small fb-empty";
      empty.textContent = "No subdirectories";
      els.fbEntries.appendChild(empty);
      return;
    }

    for (const entry of data.entries) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "fb-entry";
      const label = document.createElement("span");
      label.textContent = `📁 ${entry.name}`;
      row.appendChild(label);
      if (entry.is_git) {
        const tag = document.createElement("span");
        tag.className = "git-tag";
        tag.textContent = "git";
        row.appendChild(tag);
      }
      row.addEventListener("click", () => loadFolderBrowser(entry.path));
      els.fbEntries.appendChild(row);
    }
  } catch (err) {
    els.fbError.textContent = err.message;
  }
}

function renderAttachmentBar() {
  if (!els.attachmentBar) return;
  els.attachmentBar.innerHTML = "";
  if (!state.pendingAttachments.length) {
    els.attachmentBar.classList.add("hidden");
    return;
  }
  els.attachmentBar.classList.remove("hidden");

  state.pendingAttachments.forEach((att, idx) => {
    const chip = document.createElement("div");
    chip.className = "attachment-chip";

    if (att.kind === "image" && att.previewUrl) {
      const img = document.createElement("img");
      img.className = "attachment-thumb";
      img.src = att.previewUrl;
      img.alt = att.name;
      chip.appendChild(img);
    } else {
      const icon = document.createElement("span");
      icon.textContent = att.kind === "image" ? "🖼" : "📄";
      chip.appendChild(icon);
    }

    const nameEl = document.createElement("span");
    nameEl.className = "attachment-name";
    nameEl.textContent = att.path || att.name;
    nameEl.title = att.path || att.name;

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "attachment-remove";
    removeBtn.textContent = "×";
    removeBtn.title = "Remove attachment";
    removeBtn.addEventListener("click", () => {
      state.pendingAttachments.splice(idx, 1);
      renderAttachmentBar();
    });

    chip.append(nameEl, removeBtn);
    els.attachmentBar.appendChild(chip);
  });
}

function addFileAttachment(file) {
  if (!file) return;
  const reader = new FileReader();
  if (file.type && file.type.startsWith("image/")) {
    reader.onload = () => {
      const dataUrl = String(reader.result || "");
      const commaIdx = dataUrl.indexOf(",");
      const b64 = commaIdx >= 0 ? dataUrl.slice(commaIdx + 1) : dataUrl;
      state.pendingAttachments.push({
        kind: "image",
        name: file.name || "pasted-image.png",
        mime_type: file.type || "image/png",
        data_base64: b64,
        previewUrl: dataUrl,
      });
      renderAttachmentBar();
    };
    reader.readAsDataURL(file);
  } else {
    reader.onload = () => {
      state.pendingAttachments.push({
        kind: "file",
        name: file.name || "file.txt",
        mime_type: file.type || "text/plain",
        content: String(reader.result || ""),
      });
      renderAttachmentBar();
    };
    reader.readAsText(file);
  }
}

function addWorkspaceFileAttachment(relPath, name) {
  const already = state.pendingAttachments.some(
    (a) => a.kind === "file" && a.path === relPath
  );
  if (!already) {
    state.pendingAttachments.push({
      kind: "file",
      name: name || relPath,
      mime_type: "text/plain",
      path: relPath,
    });
    renderAttachmentBar();
  }
}

function closeAtMenu() {
  state.atMenuFiles = [];
  state.atMenuIndex = 0;
  state.atTokenRange = null;
  if (els.atFileMenu) {
    els.atFileMenu.classList.add("hidden");
    els.atFileMenu.innerHTML = "";
  }
}

function renderAtMenu() {
  if (!els.atFileMenu) return;
  if (!state.atMenuFiles.length) {
    closeAtMenu();
    return;
  }
  els.atFileMenu.innerHTML = "";
  state.atMenuFiles.forEach((f, idx) => {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "at-file-item" + (idx === state.atMenuIndex ? " active" : "");
    item.setAttribute("role", "option");

    const pathSpan = document.createElement("span");
    pathSpan.className = "at-file-path";
    pathSpan.textContent = `@${f.path}`;

    const sizeSpan = document.createElement("span");
    sizeSpan.className = "muted small";
    sizeSpan.textContent = f.size >= 1024 ? `${(f.size / 1024).toFixed(1)} KB` : `${f.size} B`;

    item.append(pathSpan, sizeSpan);
    item.addEventListener("mousedown", (e) => {
      e.preventDefault();
      selectAtMenuFile(f);
    });
    els.atFileMenu.appendChild(item);
  });
  els.atFileMenu.classList.remove("hidden");
}

function selectAtMenuFile(fileEntry) {
  if (!fileEntry || !state.atTokenRange) return;
  const { start, end } = state.atTokenRange;
  const val = els.promptInput.value;
  const replacement = `@${fileEntry.path} `;
  els.promptInput.value = val.slice(0, start) + replacement + val.slice(end);
  const nextCaret = start + replacement.length;
  els.promptInput.setSelectionRange(nextCaret, nextCaret);
  addWorkspaceFileAttachment(fileEntry.path, fileEntry.name);
  closeAtMenu();
  els.promptInput.focus();
}

let atSearchTimer = null;
function handleAtFileInput() {
  const ws = els.workspaceInput.value.trim();
  if (!ws) {
    closeAtMenu();
    return;
  }
  const caret = els.promptInput.selectionStart ?? els.promptInput.value.length;
  const before = els.promptInput.value.slice(0, caret);
  const match = before.match(/(?:^|\s)@([^\s]*)$/);
  if (!match) {
    closeAtMenu();
    return;
  }
  const query = match[1];
  const atStart = before.lastIndexOf("@");
  state.atTokenRange = { start: atStart, end: caret };

  clearTimeout(atSearchTimer);
  atSearchTimer = setTimeout(async () => {
    const data = await fetchWorkspaceFiles(ws, query, 12);
    state.atMenuFiles = data.files || [];
    state.atMenuIndex = 0;
    renderAtMenu();
  }, 80);
}

function renderGitChanges() {
  if (!els.gitChangesList || !els.gitBranchBadge) return;
  const { is_git_repo, branch, files } = state.gitStatus;

  if (!is_git_repo) {
    els.gitBranchBadge.classList.add("hidden");
    els.gitChangesList.innerHTML = `<span class="muted small">Not a Git repository</span>`;
    return;
  }

  els.gitBranchBadge.textContent = branch || "HEAD";
  els.gitBranchBadge.classList.remove("hidden");

  els.gitChangesList.innerHTML = "";
  if (!files || !files.length) {
    els.gitChangesList.innerHTML = `<span class="muted small">Working tree clean</span>`;
    return;
  }

  for (const f of files) {
    const row = document.createElement("div");
    row.className = "git-file-row";

    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "git-file-btn";
    openBtn.title = `View diff for ${f.path}`;

    const badge = document.createElement("span");
    badge.className = `git-status-badge status-${f.status === "??" ? "U" : f.status}`;
    badge.textContent = f.status;

    const pathSpan = document.createElement("span");
    pathSpan.className = "git-file-path";
    pathSpan.textContent = f.path;

    openBtn.append(badge, pathSpan);
    if (f.additions || f.deletions) {
      const stats = document.createElement("span");
      stats.className = "git-stats";
      stats.textContent = `+${f.additions}/-${f.deletions}`;
      openBtn.appendChild(stats);
    }
    openBtn.addEventListener("click", () => openGitDiffModal(f.path));

    const revertBtn = document.createElement("button");
    revertBtn.type = "button";
    revertBtn.className = "git-revert-btn";
    revertBtn.title = `Revert ${f.path}`;
    revertBtn.textContent = "↩";
    revertBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      handleRevertFile(f.path);
    });

    row.append(openBtn, revertBtn);
    els.gitChangesList.appendChild(row);
  }
}

async function refreshGitChanges() {
  const ws = els.workspaceInput.value.trim();
  if (!ws) {
    state.gitStatus = { is_git_repo: false, branch: null, files: [] };
    renderGitChanges();
    return;
  }
  try {
    state.gitStatus = await fetchGitStatus(ws);
    renderGitChanges();
  } catch {
    state.gitStatus = { is_git_repo: false, branch: null, files: [] };
    renderGitChanges();
  }
}

async function openGitDiffModal(relPath) {
  const ws = els.workspaceInput.value.trim();
  if (!ws) return;
  try {
    const data = await fetchGitDiff(ws, relPath);
    state.activeDiffPath = data.path;
    els.diffFilePath.textContent = data.path;
    els.diffStatusPill.textContent = data.status;
    els.diffStatusPill.className = `git-status-badge status-${data.status === "??" ? "U" : data.status}`;
    els.diffContent.innerHTML = "";

    if (data.is_binary) {
      els.diffContent.innerHTML = `<div class="muted small diff-empty">Binary file — diff preview unavailable.</div>`;
    } else if (!data.diff) {
      els.diffContent.innerHTML = `<div class="muted small diff-empty">No textual diff available.</div>`;
    } else {
      const frag = document.createDocumentFragment();
      for (const line of data.diff.split("\n")) {
        const div = document.createElement("div");
        div.className = "diff-line";
        if (line.startsWith("+") && !line.startsWith("+++")) div.classList.add("diff-add");
        else if (line.startsWith("-") && !line.startsWith("---")) div.classList.add("diff-del");
        else if (line.startsWith("@@")) div.classList.add("diff-hunk");
        else if (
          line.startsWith("diff ") ||
          line.startsWith("index ") ||
          line.startsWith("---") ||
          line.startsWith("+++")
        ) {
          div.classList.add("diff-meta");
        }
        div.textContent = line || " ";
        frag.appendChild(div);
      }
      els.diffContent.appendChild(frag);
    }

    els.diffModal.classList.remove("hidden");
  } catch (err) {
    setStatus(err.message);
  }
}

async function handleRevertFile(relPath) {
  const ws = els.workspaceInput.value.trim();
  if (!ws || !relPath) return;
  if (!window.confirm(`Revert changes to "${relPath}"? This cannot be undone.`)) return;
  try {
    await revertGitFile(ws, relPath);
    if (state.activeDiffPath === relPath) {
      els.diffModal.classList.add("hidden");
      state.activeDiffPath = null;
    }
    await refreshGitChanges();
    setStatus(`Reverted ${relPath}`);
  } catch (err) {
    setStatus(err.message);
  }
}

async function refreshCapabilities() {
  const ws = els.workspaceInput.value.trim();
  if (ws) {
    const check = await validateWorkspace(ws);
    els.workspaceStatus.textContent = check.valid ? "Valid directory" : (check.error || "Invalid path");
    if (Array.isArray(check.recent)) {
      state.recentWorkspaces = check.recent;
      renderRecentWorkspaces();
    }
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
  await refreshGitChanges();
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
  els.recentWorkspacesSelect?.addEventListener("change", async () => {
    const chosen = els.recentWorkspacesSelect.value;
    if (chosen) {
      await setWorkspacePath(chosen);
    }
  });
  els.browseWorkspaceBtn?.addEventListener("click", async () => {
    const startPath = els.workspaceInput.value.trim();
    els.fbModal.classList.remove("hidden");
    await loadFolderBrowser(startPath);
  });
  els.fbUpBtn?.addEventListener("click", () => {
    if (state.fbParentPath !== null && state.fbParentPath !== undefined) {
      loadFolderBrowser(state.fbParentPath);
    }
  });
  els.fbCancelBtn?.addEventListener("click", () => els.fbModal.classList.add("hidden"));
  els.fbSelectBtn?.addEventListener("click", async () => {
    if (!state.fbCurrentPath) return;
    els.fbModal.classList.add("hidden");
    await setWorkspacePath(state.fbCurrentPath);
  });

  els.refreshGitBtn?.addEventListener("click", refreshGitChanges);
  els.diffCloseBtn?.addEventListener("click", () => {
    els.diffModal.classList.add("hidden");
    state.activeDiffPath = null;
  });
  els.diffRevertBtn?.addEventListener("click", () => {
    if (state.activeDiffPath) {
      handleRevertFile(state.activeDiffPath);
    }
  });

  els.attachFileBtn?.addEventListener("click", () => els.fileUploadInput?.click());
  els.fileUploadInput?.addEventListener("change", () => {
    for (const file of els.fileUploadInput.files || []) {
      addFileAttachment(file);
    }
    els.fileUploadInput.value = "";
  });
  els.promptInput.addEventListener("paste", (e) => {
    const items = e.clipboardData?.items;
    if (!items) return;
    for (const item of items) {
      if (item.kind === "file" && item.type.startsWith("image/")) {
        const file = item.getAsFile();
        if (file) {
          e.preventDefault();
          addFileAttachment(file);
        }
      }
    }
  });
  els.composer.addEventListener("dragover", (e) => {
    e.preventDefault();
    els.composer.classList.add("drag-over");
  });
  els.composer.addEventListener("dragleave", () => {
    els.composer.classList.remove("drag-over");
  });
  els.composer.addEventListener("drop", (e) => {
    e.preventDefault();
    els.composer.classList.remove("drag-over");
    for (const file of e.dataTransfer?.files || []) {
      addFileAttachment(file);
    }
  });
  els.promptInput.addEventListener("input", handleAtFileInput);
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

  els.planGateToggle.addEventListener("change", () => {
    state.planApprovalGate = Boolean(els.planGateToggle.checked);
    renderOrchestrationSummary();
    saveOrchestrationToStorage();
  });

  els.presetSelect.addEventListener("change", () => {
    const preset = state.orchestrationPresets.find((p) => p.id === els.presetSelect.value);
    if (preset) {
      applyPresetToRoles(preset, { openIfIncomplete: true });
    } else {
      state.activePresetId = "";
      saveOrchestrationToStorage();
    }
  });

  els.modalPresetSelect.addEventListener("change", () => {
    syncDeletePresetButton();
    const preset = state.orchestrationPresets.find((p) => p.id === els.modalPresetSelect.value);
    if (!preset) return;
    applyPresetToRoles(preset, { openIfIncomplete: false });
    els.orchPlanGate.checked = Boolean(state.planApprovalGate);
    els.orchAutoFallback.checked = Boolean(state.autoFallback);
    els.orchTimeout.value = String(state.defaultTimeoutSeconds);
    els.orchMaxRetries.value = String(state.defaultMaxRetries);
    renderRoleCardsInModal(state.orchestrationRoles);
  });

  els.addRoleBtn.addEventListener("click", () => {
    const current = collectRoleCardsFromModal();
    current.push({
      role: `role-${current.length + 1}`,
      model: "",
      provider: "",
      base_url: null,
      system_prompt: null,
      timeout_seconds: null,
      max_retries: null,
      fallback_model: null,
      fallback_provider: null,
      fallback_base_url: null,
    });
    renderRoleCardsInModal(current);
  });

  els.modalSavePresetBtn.addEventListener("click", async () => {
    els.orchError.textContent = "";
    const name = els.modalPresetName.value.trim();
    if (!name) {
      els.orchError.textContent = "Enter a preset name before saving.";
      return;
    }
    const roles = collectRoleCardsFromModal();
    if (!roles.length || roles.some((r) => !r.role)) {
      els.orchError.textContent = "Every role must have a name.";
      return;
    }
    try {
      const saved = await saveOrchestrationPreset({
        name,
        plan_approval_gate: Boolean(els.orchPlanGate.checked),
        auto_fallback: Boolean(els.orchAutoFallback.checked),
        default_timeout_seconds: Math.max(5, Number(els.orchTimeout.value) || 120),
        default_max_retries: Math.min(5, Math.max(0, Number(els.orchMaxRetries.value) || 0)),
        roles,
      });
      els.modalPresetName.value = "";
      state.activePresetId = saved.id;
      await refreshOrchestrationPresets();
      saveOrchestrationToStorage();
    } catch (err) {
      els.orchError.textContent = err.message;
    }
  });

  els.modalDeletePresetBtn.addEventListener("click", async () => {
    const id = els.modalPresetSelect.value;
    if (!id) return;
    try {
      await deleteOrchestrationPreset(id);
      if (state.activePresetId === id) state.activePresetId = "";
      await refreshOrchestrationPresets();
      saveOrchestrationToStorage();
    } catch (err) {
      els.orchError.textContent = err.message;
    }
  });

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

  els.promptInput.addEventListener("input", handleSlashCmdInput);
  els.composer.addEventListener("submit", handleSend);
  els.stopBtn.addEventListener("click", handleStop);
  els.promptInput.addEventListener("keydown", (e) => {
    if (state.slashMenuItems.length && els.slashCmdMenu && !els.slashCmdMenu.classList.contains("hidden")) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        state.slashMenuIndex = (state.slashMenuIndex + 1) % state.slashMenuItems.length;
        renderSlashMenu();
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        state.slashMenuIndex =
          (state.slashMenuIndex - 1 + state.slashMenuItems.length) % state.slashMenuItems.length;
        renderSlashMenu();
        return;
      }
      if (e.key === "Enter" || e.key === "Tab") {
        e.preventDefault();
        selectSlashTemplate(state.slashMenuItems[state.slashMenuIndex]);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        closeSlashMenu();
        return;
      }
    }
    if (state.atMenuFiles.length && !els.atFileMenu.classList.contains("hidden")) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        state.atMenuIndex = (state.atMenuIndex + 1) % state.atMenuFiles.length;
        renderAtMenu();
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        state.atMenuIndex =
          (state.atMenuIndex - 1 + state.atMenuFiles.length) % state.atMenuFiles.length;
        renderAtMenu();
        return;
      }
      if (e.key === "Enter" || e.key === "Tab") {
        e.preventDefault();
        selectAtMenuFile(state.atMenuFiles[state.atMenuIndex]);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        closeAtMenu();
        return;
      }
    }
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

  const handleCapSearch = () => {
    state.capabilitySearch = els.capSearch ? els.capSearch.value : "";
    renderCapabilities();
  };
  els.capSearch?.addEventListener("input", handleCapSearch);
  els.capSearch?.addEventListener("search", handleCapSearch);
  els.capSearch?.addEventListener("keyup", handleCapSearch);
  els.clearCapsBtn?.addEventListener("click", () => {
    state.enabledSkills.clear();
    state.enabledMcpServers.clear();
    renderCapabilities();
    syncComfyUiStatus();
  });
  els.saveCapBundleBtn?.addEventListener("click", async () => {
    const name = window.prompt("Save current Skills & MCP selection as bundle:");
    if (!name || !name.trim()) return;
    const skillNames = state.skills
      .filter((s) => state.enabledSkills.has(s.path))
      .map((s) => s.name);
    const mcpNames = Array.from(state.enabledMcpServers);
    try {
      await saveCapabilityBundle({
        name: name.trim(),
        skills: skillNames,
        mcp_servers: mcpNames,
      });
      await refreshCapabilityBundles();
      setStatus(`Saved bundle "${name.trim()}"`);
    } catch (err) {
      setStatus(err.message);
    }
  });
  els.sidebarStartComfyuiBtn?.addEventListener("click", handleStartComfyUi);
  els.startComfyuiBtn?.addEventListener("click", handleStartComfyUi);
  els.refreshComfyuiBtn?.addEventListener("click", syncComfyUiStatus);
  els.dismissComfyuiBtn?.addEventListener("click", () => {
    state.comfyuiBannerDismissed = true;
    els.comfyuiBanner?.classList.add("hidden");
  });

  els.openSettingsBtn.addEventListener("click", openSettingsModal);
  els.settingsCancelBtn.addEventListener("click", () => {
    els.settingsModal.classList.add("hidden");
  });
  els.settingsSaveBtn.addEventListener("click", saveSettingsModal);

  els.addCustomEpBtn?.addEventListener("click", () => {
    const name = els.customEpName.value.trim();
    const base_url = els.customEpUrl.value.trim();
    const api_key = els.customEpKey.value.trim() || null;
    if (!name || !base_url) {
      els.settingsError.textContent = "Custom endpoint requires both Name and Base URL.";
      return;
    }
    state.draftCustomEndpoints.push({
      id: Math.random().toString(16).slice(2, 10),
      name,
      base_url,
      api_key,
      enabled: true,
    });
    els.customEpName.value = "";
    els.customEpUrl.value = "";
    els.customEpKey.value = "";
    renderCustomEndpointsList();
  });

  els.openModelMgrBtn?.addEventListener("click", openModelManagerModal);
  els.modelMgrCloseBtn?.addEventListener("click", () => {
    els.modelMgrModal.classList.add("hidden");
  });
  els.mgrLmsRefreshBtn?.addEventListener("click", refreshModelManagerModal);
  els.mgrLmsStartBtn?.addEventListener("click", async () => {
    els.mgrLmsStatus.textContent = "Starting LM Studio…";
    const res = await startLmStudio();
    els.mgrLmsStatus.textContent = res.message;
    await Promise.all([refreshModelManagerModal(), refreshModels(true)]);
  });
  els.mgrLmsUnloadAllBtn?.addEventListener("click", async () => {
    els.mgrLmsStatus.textContent = "Unloading all LM Studio models…";
    const res = await unloadLmsModel(null);
    els.mgrLmsStatus.textContent = res.message;
    await Promise.all([refreshModelManagerModal(), refreshModels(true)]);
  });
  els.mgrOllamaStartBtn?.addEventListener("click", async () => {
    els.mgrOllamaStatus.textContent = "Starting Ollama…";
    const res = await startOllama();
    els.mgrOllamaStatus.textContent = res.message;
    await Promise.all([refreshModelManagerModal(), refreshModels(true)]);
  });
  els.mgrOllamaPullBtn?.addEventListener("click", async () => {
    const modelName = els.mgrOllamaPullInput.value.trim();
    if (!modelName) return;
    els.mgrOllamaPullBtn.disabled = true;
    els.mgrOllamaPullStatus.textContent = `Pulling ${modelName}… (this may take a while)`;
    try {
      const res = await pullOllamaModel(modelName);
      els.mgrOllamaPullStatus.textContent = `Pulled ${res.model}: ${res.status}`;
      els.mgrOllamaPullInput.value = "";
      await refreshModels(true);
    } catch (err) {
      els.mgrOllamaPullStatus.textContent = err.message;
    } finally {
      els.mgrOllamaPullBtn.disabled = false;
    }
  });

  try {
    state.settings = await fetchSettings();
    els.localOnlyLock.checked = state.settings.local_only_lock;
    els.toolApprovalToggle.checked = Boolean(state.settings.require_tool_approval);
  } catch (err) {
    setStatus(err.message);
  }

  loadOrchestrationFromStorage();
  renderOrchestrationSummary();

  await Promise.all([
    refreshModels(false),
    refreshRecentWorkspaces(),
    refreshCapabilities(),
    refreshCapabilityBundles(),
    refreshSessionList(),
    refreshOrchestrationPresets(),
    refreshPromptTemplates(),
  ]);

  const lmsProvider = state.providers.find((p) => p.provider === "lmstudio");
  if (lmsProvider?.online) {
    els.lmstudioBanner?.classList.add("hidden");
  } else {
    await checkLmStudioOnStartup();
  }

  const savedTheme = localStorage.getItem("antigravity_theme") || "dark";
  applyTheme(savedTheme);

  const savedSessionId = localStorage.getItem("agl_active_session");
  if (savedSessionId && state.sessions.some((s) => s.id === savedSessionId)) {
    await loadSession(savedSessionId);
  }
}

function applyTheme(theme) {
  const mode = theme === "light" ? "light" : "dark";
  document.documentElement.dataset.theme = mode;
  localStorage.setItem("antigravity_theme", mode);
  if (els.themeToggleBtn) {
    els.themeToggleBtn.textContent = mode === "light" ? "☾" : "☀";
    els.themeToggleBtn.title = mode === "light" ? "Switch to Dark Theme" : "Switch to Light Theme";
  }
}

async function refreshPromptTemplates() {
  try {
    const data = await fetchPromptTemplates();
    state.promptTemplates = data.templates || [];
    renderTemplatesModalList();
  } catch {
    // Non-fatal
  }
}

function closeSlashMenu() {
  state.slashMenuItems = [];
  state.slashMenuIndex = 0;
  els.slashCmdMenu?.classList.add("hidden");
}

function renderSlashMenu() {
  if (!els.slashCmdMenu) return;
  if (!state.slashMenuItems.length) {
    closeSlashMenu();
    return;
  }
  els.slashCmdMenu.innerHTML = "";
  state.slashMenuItems.forEach((tpl, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `at-file-item${idx === state.slashMenuIndex ? " active" : ""}`;
    btn.textContent = `/${tpl.command} — ${tpl.name}`;
    btn.addEventListener("mousedown", (e) => {
      e.preventDefault();
      selectSlashTemplate(tpl);
    });
    els.slashCmdMenu.appendChild(btn);
  });
  els.slashCmdMenu.classList.remove("hidden");
}

function handleSlashCmdInput() {
  const val = els.promptInput.value;
  if (!val.startsWith("/") || val.includes("\n") || val.includes(" ")) {
    closeSlashMenu();
    return;
  }
  const needle = val.slice(1).toLowerCase();
  state.slashMenuItems = state.promptTemplates.filter(
    (t) =>
      t.command.toLowerCase().includes(needle) ||
      t.name.toLowerCase().includes(needle)
  );
  state.slashMenuIndex = 0;
  renderSlashMenu();
}

function selectSlashTemplate(tpl) {
  if (!tpl) return;
  els.promptInput.value = tpl.content;
  closeSlashMenu();
  els.promptInput.focus();
}

function renderTemplatesModalList() {
  if (!els.templatesList) return;
  els.templatesList.innerHTML = "";
  for (const tpl of state.promptTemplates) {
    const row = document.createElement("div");
    row.className = "mgr-model-row";
    const info = document.createElement("div");
    const cmdStrong = document.createElement("strong");
    cmdStrong.textContent = `/${tpl.command}`;
    const nameText = document.createTextNode(` — ${tpl.name} `);
    const descSpan = document.createElement("span");
    descSpan.className = "muted small";
    descSpan.textContent = tpl.description || "";
    info.append(cmdStrong, nameText, descSpan);
    const actions = document.createElement("div");
    actions.className = "mgr-head-actions";
    const useBtn = document.createElement("button");
    useBtn.type = "button";
    useBtn.className = "btn small-btn";
    useBtn.textContent = "Insert";
    useBtn.addEventListener("click", () => {
      selectSlashTemplate(tpl);
      els.templatesModal.classList.add("hidden");
    });
    actions.appendChild(useBtn);
    if (!tpl.builtin) {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn small-btn danger";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async () => {
        await deletePromptTemplate(tpl.id);
        await refreshPromptTemplates();
      });
      actions.appendChild(delBtn);
    }
    row.append(info, actions);
    els.templatesList.appendChild(row);
  }
}

function openQuickModelSwitcher() {
  if (!els.quickModelModal) return;
  els.quickModelSearch.value = "";
  state.quickModelIndex = 0;
  renderQuickModelList("");
  els.quickModelModal.classList.remove("hidden");
  els.quickModelSearch.focus();
}

function renderQuickModelList(query) {
  if (!els.quickModelList) return;
  const needle = (query || "").trim().toLowerCase();
  state.quickModels = state.models
    .filter((m) => {
      if (!needle) return true;
      return (
        (m.display_name || "").toLowerCase().includes(needle) ||
        (m.id || "").toLowerCase().includes(needle) ||
        (m.provider || "").toLowerCase().includes(needle)
      );
    })
    .sort((a, b) => compareAlpha(a.display_name || a.id, b.display_name || b.id));
  els.quickModelList.innerHTML = "";
  if (!state.quickModels.length) {
    els.quickModelList.innerHTML = `<p class="muted small">No matching models.</p>`;
    return;
  }
  if (state.quickModelIndex >= state.quickModels.length) state.quickModelIndex = 0;
  state.quickModels.forEach((m, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `quick-model-item${idx === state.quickModelIndex ? " active" : ""}`;
    const leftSpan = document.createElement("span");
    leftSpan.textContent = m.display_name || m.id;
    const rightSpan = document.createElement("span");
    rightSpan.className = "muted small";
    rightSpan.textContent = m.provider_label || m.provider;
    btn.append(leftSpan, rightSpan);
    btn.addEventListener("click", () => selectQuickModel(m));
    els.quickModelList.appendChild(btn);
  });
}

function selectQuickModel(model) {
  if (!model) return;
  els.modelSelect.value = modelKey(model);
  syncSingleModePrivacyBadge();
  els.quickModelModal.classList.add("hidden");
  setStatus(`Switched model to ${model.provider}:${model.id}`);
}

// Feature 6 event listeners
els.themeToggleBtn?.addEventListener("click", () => {
  const cur = document.documentElement.dataset.theme === "light" ? "light" : "dark";
  applyTheme(cur === "light" ? "dark" : "light");
});

els.sessionParamsBtn?.addEventListener("click", () => {
  els.sessionParamsPanel?.classList.toggle("hidden");
});

els.sessionTemperature?.addEventListener("input", () => {
  const val = Number(els.sessionTemperature.value);
  state.sessionParams.temperature = val;
  if (els.sessionTempReadout) els.sessionTempReadout.textContent = String(val);
});

els.sessionTempResetBtn?.addEventListener("click", () => {
  state.sessionParams.temperature = null;
  if (els.sessionTemperature) els.sessionTemperature.value = "0.7";
  if (els.sessionTempReadout) els.sessionTempReadout.textContent = "Default";
});

els.saveSessionParamsBtn?.addEventListener("click", async () => {
  const sys = els.sessionSystemPrompt?.value.trim() || null;
  const maxRaw = els.sessionMaxTokens?.value.trim();
  const maxTok = maxRaw ? Number(maxRaw) : null;
  state.sessionParams.system_prompt = sys;
  state.sessionParams.max_tokens = maxTok && maxTok > 0 ? maxTok : null;
  if (els.sessionParamsStatus) els.sessionParamsStatus.textContent = "Applied";
  if (state.sessions.some((s) => s.id === state.sessionId)) {
    try {
      await updateSessionParams(state.sessionId, state.sessionParams);
    } catch (err) {
      if (els.sessionParamsStatus) els.sessionParamsStatus.textContent = err.message;
    }
  }
});

els.openTemplatesBtn?.addEventListener("click", () => {
  if (els.tplError) els.tplError.textContent = "";
  renderTemplatesModalList();
  els.templatesModal?.classList.remove("hidden");
});

els.templatesCloseBtn?.addEventListener("click", () => {
  els.templatesModal?.classList.add("hidden");
});

els.tplSaveBtn?.addEventListener("click", async () => {
  els.tplError.textContent = "";
  try {
    await savePromptTemplate({
      name: els.tplName.value.trim(),
      command: els.tplCommand.value.trim(),
      description: els.tplDesc.value.trim(),
      content: els.tplContent.value,
    });
    els.tplName.value = "";
    els.tplCommand.value = "";
    els.tplDesc.value = "";
    els.tplContent.value = "";
    await refreshPromptTemplates();
  } catch (err) {
    els.tplError.textContent = err.message;
  }
});

els.quickModelCloseBtn?.addEventListener("click", () => {
  els.quickModelModal?.classList.add("hidden");
});

els.quickModelSearch?.addEventListener("input", () => {
  state.quickModelIndex = 0;
  renderQuickModelList(els.quickModelSearch.value);
});

els.quickModelSearch?.addEventListener("keydown", (e) => {
  if (!state.quickModels.length) return;
  if (e.key === "ArrowDown") {
    e.preventDefault();
    state.quickModelIndex = (state.quickModelIndex + 1) % state.quickModels.length;
    renderQuickModelList(els.quickModelSearch.value);
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    state.quickModelIndex =
      (state.quickModelIndex - 1 + state.quickModels.length) % state.quickModels.length;
    renderQuickModelList(els.quickModelSearch.value);
  } else if (e.key === "Enter") {
    e.preventDefault();
    selectQuickModel(state.quickModels[state.quickModelIndex]);
  }
});

document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    openQuickModelSwitcher();
    return;
  }
  if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "n") {
    e.preventDefault();
    if (!state.isStreaming) startNewChat();
    return;
  }
  if (e.key === "Escape") {
    const modals = [
      els.quickModelModal,
      els.templatesModal,
      els.modelMgrModal,
      els.settingsModal,
      els.orchModal,
      els.helpModal,
      els.fbModal,
      els.diffModal,
    ];
    let closedAny = false;
    for (const m of modals) {
      if (m && !m.classList.contains("hidden")) {
        m.classList.add("hidden");
        closedAny = true;
      }
    }
    if (els.slashCmdMenu && !els.slashCmdMenu.classList.contains("hidden")) {
      closeSlashMenu();
      closedAny = true;
    }
    if (els.atFileMenu && !els.atFileMenu.classList.contains("hidden")) {
      closeAtMenu();
      closedAny = true;
    }
    if (!closedAny && state.isStreaming) {
      handleStop();
    }
  }
});

init();
