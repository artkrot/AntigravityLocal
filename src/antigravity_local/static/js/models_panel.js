/** Model discovery, model manager modal, LM Studio startup, and quick switcher. */

import {
  fetchLmStudioStatus,
  fetchLmsModels,
  fetchModels,
  fetchOllamaStatus,
  loadLmsModel,
  startLmStudio,
  unloadLmsModel,
} from './api.js';
import {
  compareAlpha,
  els,
  findModelByKey,
  modelKey,
  setStatus,
  state,
  updatePrivacyBadge,
} from './state.js';
import { renderOrchestrationSummary } from './orchestration_panel.js';

export function renderModelSelect() {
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

export function syncSingleModePrivacyBadge() {
  if (state.mode !== "single") return;
  const selected = findModelByKey(els.modelSelect.value);
  if (!selected) {
    updatePrivacyBadge("local");
    return;
  }
  updatePrivacyBadge(selected.is_local ? "local" : "cloud");
}


export async function refreshModels(force = false) {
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


export async function refreshModelManagerModal() {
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

export function openModelManagerModal() {
  if (!els.modelMgrModal) return;
  els.mgrOllamaPullStatus.textContent = "";
  els.modelMgrModal.classList.remove("hidden");
  refreshModelManagerModal();
}


export async function checkLmStudioOnStartup() {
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

export async function handleStartLmStudio() {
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


export function openQuickModelSwitcher() {
  if (!els.quickModelModal) return;
  els.quickModelSearch.value = "";
  state.quickModelIndex = 0;
  renderQuickModelList("");
  els.quickModelModal.classList.remove("hidden");
  els.quickModelSearch.focus();
}

export function renderQuickModelList(query) {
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

export function selectQuickModel(model) {
  if (!model) return;
  els.modelSelect.value = modelKey(model);
  syncSingleModePrivacyBadge();
  els.quickModelModal.classList.add("hidden");
  setStatus(`Switched model to ${model.provider}:${model.id}`);
}
