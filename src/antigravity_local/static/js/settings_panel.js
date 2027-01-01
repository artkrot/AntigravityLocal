/** Settings modal, theme toggle, and prompt slash-command templates. */

import {
  deletePromptTemplate,
  fetchPromptTemplates,
  updateSettings,
} from './api.js';
import { els, state } from './state.js';
import { refreshModels } from './models_panel.js';
import { syncComfyUiStatus } from './workspace_panel.js';

export function renderCustomEndpointsList() {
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

export function openSettingsModal() {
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

export async function saveSettingsModal() {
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


export function applyTheme(theme) {
  const mode = theme === "light" ? "light" : "dark";
  document.documentElement.dataset.theme = mode;
  localStorage.setItem("antigravity_theme", mode);
  if (els.themeToggleBtn) {
    els.themeToggleBtn.textContent = mode === "light" ? "☾" : "☀";
    els.themeToggleBtn.title = mode === "light" ? "Switch to Dark Theme" : "Switch to Light Theme";
  }
}

export async function refreshPromptTemplates() {
  try {
    const data = await fetchPromptTemplates();
    state.promptTemplates = data.templates || [];
    renderTemplatesModalList();
  } catch {
    // Non-fatal
  }
}

export function closeSlashMenu() {
  state.slashMenuItems = [];
  state.slashMenuIndex = 0;
  els.slashCmdMenu?.classList.add("hidden");
}

export function renderSlashMenu() {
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

export function handleSlashCmdInput() {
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

export function selectSlashTemplate(tpl) {
  if (!tpl) return;
  els.promptInput.value = tpl.content;
  closeSlashMenu();
  els.promptInput.focus();
}

export function renderTemplatesModalList() {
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
