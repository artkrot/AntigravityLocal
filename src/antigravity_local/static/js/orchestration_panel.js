/** Multi-role hybrid orchestration modal, presets, and mode switching. */

import {
  fetchOrchestrationPresets,
  validateOrchestration,
} from './api.js';
import { els, findModelByKey, modelKey, setStatus, state, updatePrivacyBadge } from './state.js';
import { syncSingleModePrivacyBadge } from './models_panel.js';

export function saveOrchestrationToStorage() {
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

export function loadOrchestrationFromStorage() {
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

export function renderPresetSelects() {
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

export function syncDeletePresetButton() {
  if (!els.modalDeletePresetBtn) return;
  const current = state.orchestrationPresets.find((p) => p.id === els.modalPresetSelect.value);
  els.modalDeletePresetBtn.disabled = !current || Boolean(current.builtin);
}

export async function refreshOrchestrationPresets() {
  try {
    const data = await fetchOrchestrationPresets();
    state.orchestrationPresets = data.presets || [];
    renderPresetSelects();
  } catch (err) {
    setStatus(err.message);
  }
}

export function renderOrchestrationSummary() {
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

export function populateModelOptions(selectEl, selectedProvider, selectedModel, placeholderText) {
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

export function createRoleCardElement(r, index, total) {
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

export function renderRoleCardsInModal(roles) {
  els.roleRows.innerHTML = "";
  roles.forEach((r, idx) => {
    els.roleRows.appendChild(createRoleCardElement(r, idx, roles.length));
  });
}

export function collectRoleCardsFromModal() {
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

export function openOrchestrationModal(missingRoles = null) {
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

export function applyPresetToRoles(preset, { openIfIncomplete = true } = {}) {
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

export async function confirmOrchestrationModal() {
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

export function setMode(mode) {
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
