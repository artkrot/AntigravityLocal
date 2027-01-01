/** Conversation session list, loading, renaming, deleting, and parameters UI. */

import {
  deleteSession,
  fetchSession,
  fetchSessions,
  getSessionExportUrl,
  renameSession,
} from './api.js';
import {
  appendUserMessage,
  renderEmptyState,
  renderSavedAssistantMessage,
} from './chat.js';
import { els, findModelByKey, newSessionId, setStatus, state } from './state.js';
import { syncSingleModePrivacyBadge } from './models_panel.js';
import { refreshCapabilities, refreshCheckpoints } from './workspace_panel.js';

export async function refreshSessionList(query = state.sessionSearch) {
  try {
    const data = await fetchSessions(query);
    state.sessions = data.sessions || [];
    renderSessionList();
  } catch (err) {
    setStatus(err.message);
  }
}

export function renderSessionList() {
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

export function renderSessionMessages() {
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

export async function loadSession(sessionId) {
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
    await refreshCheckpoints();
    setStatus(`Loaded: ${session.title}`);
  } catch (err) {
    setStatus(err.message);
  }
}

export function syncSessionParamsUI() {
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

export function startNewChat() {
  state.sessionId = newSessionId();
  state.messages = [];
  state.sessionParams = { system_prompt: null, temperature: null, max_tokens: null };
  syncSessionParamsUI();
  localStorage.removeItem("agl_active_session");
  renderEmptyState(els.chatLog);
  renderSessionList();
  refreshCheckpoints();
  setStatus("Started new conversation");
}
