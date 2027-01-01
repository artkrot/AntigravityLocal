/** Conversation session list, loading, renaming, deleting, and parameters UI. */

import {
  deleteSession,
  fetchSession,
  fetchSessions,
  getSessionExportUrl,
  renameSession,
  updateSessionParams,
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
    const data = await fetchSessions(query, {
      folder: state.sessionFolderFilter || undefined,
    });
    state.sessions = data.sessions || [];
    renderSessionList();
  } catch (err) {
    setStatus(err.message);
  }
}

function syncFolderFilterOptions() {
  if (!els.sessionFolderFilter) return;
  const current = state.sessionFolderFilter || "";
  const folders = Array.from(
    new Set(state.sessions.map((s) => s.folder).filter(Boolean))
  ).sort();
  if (current && !folders.includes(current)) {
    folders.unshift(current);
  }
  els.sessionFolderFilter.innerHTML = `<option value="">All folders</option>`;
  for (const f of folders) {
    const opt = document.createElement("option");
    opt.value = f;
    opt.textContent = f;
    els.sessionFolderFilter.appendChild(opt);
  }
  els.sessionFolderFilter.value = current;
}

export function renderSessionList() {
  syncFolderFilterOptions();
  els.sessionList.innerHTML = "";
  const hasItems = state.sessions.length > 0;
  els.sessionEmpty.classList.toggle("hidden", hasItems);
  if (!hasItems) {
    els.sessionEmpty.textContent = state.sessionSearch || state.sessionFolderFilter
      ? "No matching conversations."
      : "No saved conversations yet.";
    return;
  }

  for (const s of state.sessions) {
    const li = document.createElement("li");
    li.className = "session-row";
    if (s.pinned) li.classList.add("pinned");
    if (s.id === state.sessionId) li.classList.add("active");

    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "session-item";
    openBtn.title = s.title;

    const titleSpan = document.createElement("span");
    titleSpan.className = "session-title-text";
    titleSpan.textContent = `${s.pinned ? "📌 " : ""}${s.title || "New Chat"}`;

    const metaSpan = document.createElement("span");
    metaSpan.className = "session-meta";
    metaSpan.textContent = `${s.message_count} msg${s.message_count === 1 ? "" : "s"}`;
    if (s.folder) {
      const fChip = document.createElement("span");
      fChip.className = "session-meta-chip";
      fChip.textContent = s.folder;
      metaSpan.appendChild(fChip);
    }
    for (const t of (s.tags || []).slice(0, 2)) {
      const tChip = document.createElement("span");
      tChip.className = "session-meta-chip";
      tChip.textContent = `#${t}`;
      metaSpan.appendChild(tChip);
    }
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

    const pinBtn = document.createElement("button");
    pinBtn.type = "button";
    pinBtn.className = "session-action-btn";
    pinBtn.title = s.pinned ? "Unpin" : "Pin";
    pinBtn.textContent = "📌";
    pinBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      try {
        await updateSessionParams(s.id, { pinned: !s.pinned });
        await refreshSessionList();
      } catch (err) {
        setStatus(err.message);
      }
    });

    const orgBtn = document.createElement("button");
    orgBtn.type = "button";
    orgBtn.className = "session-action-btn";
    orgBtn.title = "Set folder & tags";
    orgBtn.textContent = "🏷";
    orgBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const folderInput = window.prompt("Folder (leave blank to clear):", s.folder || "");
      if (folderInput === null) return;
      const tagsInput = window.prompt(
        "Tags (comma-separated):",
        (s.tags || []).join(", ")
      );
      if (tagsInput === null) return;
      const parsedTags = tagsInput
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean);
      try {
        await updateSessionParams(s.id, {
          folder: folderInput.trim() || null,
          tags: parsedTags,
        });
        await refreshSessionList();
      } catch (err) {
        setStatus(err.message);
      }
    });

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

    actions.append(pinBtn, orgBtn, renameBtn, exportMdLink, deleteBtn);
    li.append(openBtn, actions);
    els.sessionList.appendChild(li);
  }
}

const TRANSCRIPT_PAGE_SIZE = 40;

export function renderSessionMessages(startIndex = null) {
  els.chatLog.innerHTML = "";
  if (!state.messages.length) {
    state.sessionRenderedStart = 0;
    renderEmptyState(els.chatLog);
    return;
  }
  const total = state.messages.length;
  const effectiveStart =
    startIndex !== null && startIndex !== undefined
      ? Math.max(0, startIndex)
      : Math.max(0, total - TRANSCRIPT_PAGE_SIZE);
  state.sessionRenderedStart = effectiveStart;

  if (effectiveStart > 0) {
    const loadBtn = document.createElement("button");
    loadBtn.type = "button";
    loadBtn.className = "btn small-btn load-earlier-btn";
    loadBtn.textContent = `Load earlier messages (${effectiveStart} remaining)`;
    loadBtn.addEventListener("click", () => {
      renderSessionMessages(Math.max(0, effectiveStart - TRANSCRIPT_PAGE_SIZE));
    });
    els.chatLog.appendChild(loadBtn);
  }

  for (let index = effectiveStart; index < total; index++) {
    const msg = state.messages[index];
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
  }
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
