/** Application entrypoint: chat streaming, event wiring, and initialization. */

import {
  branchSession,
  compactSession,
  deleteOrchestrationPreset,
  fetchSettings,
  pullOllamaModel,
  respondToPlanApproval,
  respondToRoleRecovery,
  respondToToolApproval,
  saveCapabilityBundle,
  saveOrchestrationPreset,
  savePromptTemplate,
  startLmStudio,
  startOllama,
  stopChat,
  streamChat,
  truncateSession,
  unloadLmsModel,
  updateSessionParams,
  updateSettings,
} from './api.js';
import {
  appendUserMessage,
  createAssistantMessage,
  openInlineEdit,
  renderEmptyState,
} from './chat.js';
import { els, findModelByKey, setStatus, state } from './state.js';
import {
  checkLmStudioOnStartup,
  handleStartLmStudio,
  openModelManagerModal,
  openQuickModelSwitcher,
  refreshModelManagerModal,
  refreshModels,
  renderQuickModelList,
  selectQuickModel,
  syncSingleModePrivacyBadge,
} from './models_panel.js';
import {
  applyPresetToRoles,
  collectRoleCardsFromModal,
  confirmOrchestrationModal,
  loadOrchestrationFromStorage,
  openOrchestrationModal,
  refreshOrchestrationPresets,
  renderOrchestrationSummary,
  renderRoleCardsInModal,
  saveOrchestrationToStorage,
  setMode,
  syncDeletePresetButton,
} from './orchestration_panel.js';
import {
  loadSession,
  refreshSessionList,
  renderSessionMessages,
  startNewChat,
} from './sessions_panel.js';
import {
  addFileAttachment,
  closeAtMenu,
  handleAtFileInput,
  handleIndexWorkspaceRag,
  handleRevertFile,
  handleStartComfyUi,
  loadFolderBrowser,
  refreshCapabilities,
  refreshCapabilityBundles,
  refreshCheckpoints,
  refreshGitChanges,
  refreshRecentWorkspaces,
  renderAtMenu,
  renderAttachmentBar,
  renderCapabilities,
  selectAtMenuFile,
  setWorkspacePath,
  syncComfyUiStatus,
} from './workspace_panel.js';
import {
  applyTheme,
  closeSlashMenu,
  handleSlashCmdInput,
  openSettingsModal,
  refreshPromptTemplates,
  renderCustomEndpointsList,
  renderSlashMenu,
  renderTemplatesModalList,
  saveSettingsModal,
  selectSlashTemplate,
} from './settings_panel.js';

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
      use_workspace_rag: Boolean(els.ragToggle?.checked),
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
          assistant.requestToolApproval(data, async (approved, acceptedHunkIds = null) => {
            try {
              await respondToToolApproval(
                data.approval_id,
                approved,
                approved ? null : "Denied by user in UI.",
                acceptedHunkIds
              );
              return true;
            } catch (err) {
              setStatus(err.message);
              const msg = String(err.message || "");
              return msg.includes("not found") || msg.includes("already resolved");
            }
          });
        },
        onCheckpointCreated: () => {
          refreshCheckpoints();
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
        onContextCompacted: (meta) => {
          setStatus(
            `Context compacted: condensed ${meta.condensed_turns} earlier turn(s), kept ${meta.kept_recent} recent.`
          );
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
  els.refreshCheckpointsBtn?.addEventListener("click", refreshCheckpoints);
  els.indexRagBtn?.addEventListener("click", handleIndexWorkspaceRag);
  els.compactSessionBtn?.addEventListener("click", async () => {
    if (!state.sessionId || state.isStreaming) return;
    try {
      const res = await compactSession(state.sessionId);
      if (res.compacted) {
        await loadSession(state.sessionId);
        setStatus(`Compacted ${res.condensed_turns} earlier turn(s).`);
      } else {
        setStatus("Conversation is already compact.");
      }
    } catch (err) {
      setStatus(err.message);
    }
  });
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

  els.sessionFolderFilter?.addEventListener("change", () => {
    state.sessionFolderFilter = els.sessionFolderFilter.value;
    refreshSessionList(state.sessionSearch);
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
    refreshCheckpoints(),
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
