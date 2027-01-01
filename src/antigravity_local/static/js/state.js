/** Shared application state, DOM element references, and small UI helpers. */

export function newSessionId() {
  return crypto.randomUUID ? crypto.randomUUID() : `sess-${Date.now()}`;
}

export const state = {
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
  sessionFolderFilter: "",
  sessionRenderedStart: 0,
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
  checkpoints: [],
  activeDiffPath: null,
  draftCustomEndpoints: [],
  sessionParams: { system_prompt: null, temperature: null, max_tokens: null },
  promptTemplates: [],
  slashMenuItems: [],
  slashMenuIndex: 0,
  quickModels: [],
  quickModelIndex: 0,
};

export const els = {
  newChatBtn: document.getElementById("new-chat-btn"),
  sessionSearch: document.getElementById("session-search"),
  sessionFolderFilter: document.getElementById("session-folder-filter"),
  sessionList: document.getElementById("session-list"),
  sessionEmpty: document.getElementById("session-empty"),
  workspaceInput: document.getElementById("workspace-input"),
  browseWorkspaceBtn: document.getElementById("browse-workspace-btn"),
  recentWorkspacesSelect: document.getElementById("recent-workspaces-select"),
  workspaceStatus: document.getElementById("workspace-status"),
  workspaceMemoryStatus: document.getElementById("workspace-memory-status"),
  ragToggle: document.getElementById("rag-toggle"),
  indexRagBtn: document.getElementById("index-rag-btn"),
  compactSessionBtn: document.getElementById("compact-session-btn"),
  gitBranchBadge: document.getElementById("git-branch-badge"),
  refreshGitBtn: document.getElementById("refresh-git-btn"),
  gitChangesList: document.getElementById("git-changes-list"),
  refreshCheckpointsBtn: document.getElementById("refresh-checkpoints-btn"),
  checkpointsList: document.getElementById("checkpoints-list"),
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

export function setStatus(text) {
  els.statusLine.textContent = text;
}

export function modelKey(m) {
  return `${m.provider}::${m.id}`;
}

export function findModelByKey(key) {
  return state.models.find((m) => modelKey(m) === key) || null;
}

export function updatePrivacyBadge(mode) {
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

export function compareAlpha(a, b) {
  return String(a || "").localeCompare(String(b || ""), undefined, {
    sensitivity: "base",
    numeric: true,
  });
}
