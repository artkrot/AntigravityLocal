/**
 * Backend REST & SSE client for Antigravity Local.
 */

export function getApiToken() {
  return (
    document.querySelector('meta[name="api-token"]')?.getAttribute("content") || ""
  );
}

async function refreshApiTokenFromIndex() {
  const res = await fetch("/", { cache: "no-store", credentials: "same-origin" });
  if (!res.ok) return "";
  const html = await res.text();
  const match = html.match(/<meta\s+name="api-token"\s+content="([^"]+)"/i);
  if (!match) return "";
  const freshToken = match[1];
  let meta = document.querySelector('meta[name="api-token"]');
  if (!meta) {
    meta = document.createElement("meta");
    meta.setAttribute("name", "api-token");
    document.head?.appendChild(meta);
  }
  meta.setAttribute("content", freshToken);
  return freshToken;
}

async function apiFetch(url, options = {}) {
  const makeHeaders = (tok) => {
    const headers = new Headers(options.headers || {});
    if (tok && !headers.has("Authorization")) {
      headers.set("Authorization", `Bearer ${tok}`);
    }
    return headers;
  };

  let res = await fetch(url, {
    ...options,
    credentials: "same-origin",
    headers: makeHeaders(getApiToken()),
  });
  if (res.status === 401) {
    const freshToken = await refreshApiTokenFromIndex();
    if (freshToken) {
      res = await fetch(url, {
        ...options,
        credentials: "same-origin",
        headers: makeHeaders(freshToken),
      });
    }
  }
  return res;
}

export async function fetchModels(refresh = false) {
  const url = refresh ? "/api/models/refresh" : "/api/models";
  const method = refresh ? "POST" : "GET";
  const res = await apiFetch(url, { method });
  if (!res.ok) {
    throw new Error(`Failed to load models (${res.status})`);
  }
  return res.json();
}

export async function fetchLmStudioStatus() {
  const res = await apiFetch("/api/models/lmstudio/status");
  if (!res.ok) {
    throw new Error(`Failed to check LM Studio status (${res.status})`);
  }
  return res.json();
}

export async function startLmStudio() {
  const res = await apiFetch("/api/models/lmstudio/start", { method: "POST" });
  if (!res.ok) {
    throw new Error(`Failed to start LM Studio (${res.status})`);
  }
  return res.json();
}

export async function fetchLmsModels() {
  const res = await apiFetch("/api/models/lmstudio/models");
  if (!res.ok) {
    throw new Error(`Failed to list LM Studio models (${res.status})`);
  }
  return res.json();
}

export async function loadLmsModel(modelId) {
  const res = await apiFetch("/api/models/lmstudio/load", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model_id: modelId }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to load model (${res.status})`);
  }
  return res.json();
}

export async function unloadLmsModel(modelId = null) {
  const res = await apiFetch("/api/models/lmstudio/unload", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model_id: modelId }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to unload model (${res.status})`);
  }
  return res.json();
}

export async function fetchOllamaStatus() {
  const res = await apiFetch("/api/models/ollama/status");
  if (!res.ok) {
    throw new Error(`Failed to check Ollama status (${res.status})`);
  }
  return res.json();
}

export async function startOllama() {
  const res = await apiFetch("/api/models/ollama/start", { method: "POST" });
  if (!res.ok) {
    throw new Error(`Failed to start Ollama (${res.status})`);
  }
  return res.json();
}

export async function pullOllamaModel(model) {
  const res = await apiFetch("/api/models/ollama/pull", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to pull Ollama model (${res.status})`);
  }
  return res.json();
}

export async function fetchSettings() {
  const res = await apiFetch("/api/settings");
  if (!res.ok) {
    throw new Error(`Failed to load settings (${res.status})`);
  }
  return res.json();
}

export async function updateSettings(settings) {
  const res = await apiFetch("/api/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(settings),
  });
  if (!res.ok) {
    const detail = await res.text();
    throw new Error(detail || `Failed to save settings (${res.status})`);
  }
  return res.json();
}

export async function validateOrchestration(orchestration) {
  const res = await apiFetch("/api/chat/orchestration/validate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(orchestration),
  });
  if (res.status === 403) {
    const body = await res.json().catch(() => ({}));
    const err = new Error(body.detail || "Blocked by Local-Only Lock");
    err.status = 403;
    throw err;
  }
  if (!res.ok) {
    throw new Error(`Orchestration validation failed (${res.status})`);
  }
  return res.json();
}

export async function stopChat(sessionId) {
  const res = await apiFetch("/api/chat/stop", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId }),
  });
  if (!res.ok) {
    return { stopped: false };
  }
  return res.json();
}

export async function respondToToolApproval(
  approvalId,
  approved,
  reason = null,
  acceptedHunkIds = null
) {
  const res = await apiFetch("/api/chat/tool-approval", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      approval_id: approvalId,
      approved,
      reason,
      accepted_hunk_ids: acceptedHunkIds,
    }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Tool approval failed (${res.status})`);
  }
  return res.json();
}

export async function fetchOrchestrationPresets() {
  const res = await apiFetch("/api/chat/orchestration/presets");
  if (!res.ok) {
    throw new Error(`Failed to load presets (${res.status})`);
  }
  return res.json();
}

export async function saveOrchestrationPreset(preset) {
  const res = await apiFetch("/api/chat/orchestration/presets", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(preset),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to save preset (${res.status})`);
  }
  return res.json();
}

export async function deleteOrchestrationPreset(presetId) {
  const res = await apiFetch(
    `/api/chat/orchestration/presets/${encodeURIComponent(presetId)}`,
    { method: "DELETE" }
  );
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to delete preset (${res.status})`);
  }
  return res.json();
}

export async function respondToPlanApproval(approvalId, approved, editedPlan = null) {
  const res = await apiFetch("/api/chat/orchestration/plan-approval", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      approval_id: approvalId,
      approved,
      edited_plan: editedPlan,
    }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Plan approval failed (${res.status})`);
  }
  return res.json();
}

export async function respondToRoleRecovery(recoveryId, action, override = {}) {
  const res = await apiFetch("/api/chat/orchestration/recover", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      recovery_id: recoveryId,
      action,
      model: override.model || null,
      provider: override.provider || null,
      base_url: override.base_url || null,
    }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Role recovery failed (${res.status})`);
  }
  return res.json();
}

export async function fetchWorkspaceCapabilities(workspace = "") {
  const qs = workspace ? `?workspace=${encodeURIComponent(workspace)}` : "";
  const res = await apiFetch(`/api/workspace/capabilities${qs}`);
  if (!res.ok) {
    throw new Error(`Failed to load capabilities (${res.status})`);
  }
  return res.json();
}

export async function fetchCapabilityBundles() {
  const res = await apiFetch("/api/workspace/bundles");
  if (!res.ok) {
    throw new Error(`Failed to load capability bundles (${res.status})`);
  }
  return res.json();
}

export async function saveCapabilityBundle(bundle) {
  const res = await apiFetch("/api/workspace/bundles", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(bundle),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to save bundle (${res.status})`);
  }
  return res.json();
}

export async function deleteCapabilityBundle(bundleId) {
  const res = await apiFetch(
    `/api/workspace/bundles/${encodeURIComponent(bundleId)}`,
    { method: "DELETE" }
  );
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to delete bundle (${res.status})`);
  }
  return res.json();
}

export async function fetchComfyUiStatus() {
  const res = await apiFetch("/api/models/comfyui/status");
  if (!res.ok) {
    throw new Error(`Failed to check ComfyUI status (${res.status})`);
  }
  return res.json();
}

export async function startComfyUi() {
  const res = await apiFetch("/api/models/comfyui/start", { method: "POST" });
  if (!res.ok) {
    throw new Error(`Failed to start ComfyUI (${res.status})`);
  }
  return res.json();
}

export function getLocalMediaUrl(path, workspace = "") {
  const qs = new URLSearchParams({ path });
  if (workspace) qs.set("workspace", workspace);
  const token = getApiToken();
  if (token) qs.set("token", token);
  return `/api/workspace/media?${qs.toString()}`;
}

export async function validateWorkspace(path, record = true) {
  const res = await apiFetch("/api/workspace/validate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path, record }),
  });
  if (!res.ok) {
    return { valid: false, resolved_path: null, error: `Validation failed (${res.status})` };
  }
  return res.json();
}

export async function fetchRecentWorkspaces() {
  const res = await apiFetch("/api/workspace/recent");
  if (!res.ok) {
    throw new Error(`Failed to load recent workspaces (${res.status})`);
  }
  return res.json();
}

export async function removeRecentWorkspace(path) {
  const res = await apiFetch(
    `/api/workspace/recent?path=${encodeURIComponent(path)}`,
    { method: "DELETE" }
  );
  if (!res.ok) {
    throw new Error(`Failed to remove recent workspace (${res.status})`);
  }
  return res.json();
}

export async function browseWorkspace(path = "") {
  const qs = path ? `?path=${encodeURIComponent(path)}` : "";
  const res = await apiFetch(`/api/workspace/browse${qs}`);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to browse folder (${res.status})`);
  }
  return res.json();
}

export async function fetchWorkspaceFiles(workspace, query = "", limit = 25) {
  const qs = new URLSearchParams({
    workspace,
    q: query,
    limit: String(limit),
  });
  const res = await apiFetch(`/api/workspace/files?${qs.toString()}`);
  if (!res.ok) {
    return { files: [] };
  }
  return res.json();
}

export async function fetchGitStatus(workspace) {
  const res = await apiFetch(
    `/api/workspace/git/status?workspace=${encodeURIComponent(workspace)}`
  );
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to load git status (${res.status})`);
  }
  return res.json();
}

export async function fetchGitDiff(workspace, path) {
  const qs = new URLSearchParams({ workspace, path });
  const res = await apiFetch(`/api/workspace/git/diff?${qs.toString()}`);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to load git diff (${res.status})`);
  }
  return res.json();
}

export async function revertGitFile(workspace, path) {
  const res = await apiFetch("/api/workspace/git/revert", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ workspace, path }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to revert file (${res.status})`);
  }
  return res.json();
}

export async function fetchCheckpoints(sessionId) {
  const res = await apiFetch(
    `/api/workspace/checkpoints?session_id=${encodeURIComponent(sessionId)}`
  );
  if (!res.ok) {
    return { checkpoints: [] };
  }
  return res.json();
}

export async function restoreCheckpoint(sessionId, checkpointId) {
  const res = await apiFetch(
    `/api/workspace/checkpoints/${encodeURIComponent(checkpointId)}/restore`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId }),
    }
  );
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to restore checkpoint (${res.status})`);
  }
  return res.json();
}

export async function fetchWorkspaceMemory(workspace) {
  if (!workspace) return { sources: [], combined_text: "" };
  const res = await apiFetch(
    `/api/workspace/memory?workspace=${encodeURIComponent(workspace)}`
  );
  if (!res.ok) return { sources: [], combined_text: "" };
  return res.json();
}

export async function indexWorkspaceRag(workspace, provider = "lmstudio", embeddingModel = null) {
  const res = await apiFetch("/api/workspace/rag/index", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      workspace,
      provider,
      embedding_model: embeddingModel,
    }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to index workspace RAG (${res.status})`);
  }
  return res.json();
}

export async function compactSession(sessionId) {
  const res = await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}/compact`, {
    method: "POST",
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to compact session (${res.status})`);
  }
  return res.json();
}

export async function fetchSessions(query = "", filters = {}) {
  const qs = new URLSearchParams();
  if (query) qs.set("q", query);
  if (filters.folder) qs.set("folder", filters.folder);
  if (filters.tag) qs.set("tag", filters.tag);
  if (filters.pinned_only) qs.set("pinned_only", "true");
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  const res = await apiFetch(`/api/sessions${suffix}`);
  if (!res.ok) {
    throw new Error(`Failed to load sessions (${res.status})`);
  }
  return res.json();
}

export async function fetchSessionMessagesPage(sessionId, { limit = 40, before = null } = {}) {
  const qs = new URLSearchParams({ limit: String(limit) });
  if (before !== null && before !== undefined) qs.set("before", String(before));
  const res = await apiFetch(
    `/api/sessions/${encodeURIComponent(sessionId)}/messages?${qs.toString()}`
  );
  if (!res.ok) {
    throw new Error(`Failed to load session messages (${res.status})`);
  }
  return res.json();
}

export async function createSession(body = {}) {
  const res = await apiFetch("/api/sessions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    throw new Error(`Failed to create session (${res.status})`);
  }
  return res.json();
}

export async function fetchSession(sessionId) {
  const res = await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
  if (!res.ok) {
    throw new Error(`Failed to load session (${res.status})`);
  }
  return res.json();
}

export async function renameSession(sessionId, title) {
  const res = await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
  if (!res.ok) {
    throw new Error(`Failed to rename session (${res.status})`);
  }
  return res.json();
}

export async function updateSessionParams(sessionId, params) {
  const res = await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to update session parameters (${res.status})`);
  }
  return res.json();
}

export async function fetchPromptTemplates() {
  const res = await apiFetch("/api/chat/templates");
  if (!res.ok) {
    throw new Error(`Failed to load prompt templates (${res.status})`);
  }
  return res.json();
}

export async function savePromptTemplate(template) {
  const res = await apiFetch("/api/chat/templates", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(template),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to save template (${res.status})`);
  }
  return res.json();
}

export async function deletePromptTemplate(templateId) {
  const res = await apiFetch(`/api/chat/templates/${encodeURIComponent(templateId)}`, {
    method: "DELETE",
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to delete template (${res.status})`);
  }
  return res.json();
}

export async function deleteSession(sessionId) {
  const res = await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
  if (!res.ok) {
    throw new Error(`Failed to delete session (${res.status})`);
  }
  return res.json();
}

export async function truncateSession(sessionId, keepCount) {
  const res = await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}/truncate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ keep_count: keepCount }),
  });
  if (!res.ok) {
    throw new Error(`Failed to truncate session (${res.status})`);
  }
  return res.json();
}

export async function branchSession(sessionId, options = {}) {
  const res = await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}/branch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(options),
  });
  if (!res.ok) {
    throw new Error(`Failed to branch session (${res.status})`);
  }
  return res.json();
}

export function getSessionExportUrl(sessionId, format = "md") {
  const qs = new URLSearchParams({ format });
  const token = getApiToken();
  if (token) qs.set("token", token);
  return `/api/sessions/${encodeURIComponent(sessionId)}/export?${qs.toString()}`;
}

/**
 * Stream a chat turn. Handles both JSON `model_selection_required` responses
 * and `text/event-stream` SSE events (`thought`, `token`, `session`, `done`, `stopped`, `error`).
 */
export async function streamChat(payload, handlers, signal) {
  const res = await apiFetch("/api/chat/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });

  if (res.status === 403) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || "Blocked by Local-Only Lock (403 Forbidden)");
  }
  if (!res.ok) {
    const body = await res.text();
    throw new Error(body || `Chat request failed (${res.status})`);
  }

  const contentType = res.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    const data = await res.json();
    if (data.status === "model_selection_required") {
      handlers.onModelSelectionRequired?.(data);
      return;
    }
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";

    for (const frame of frames) {
      if (!frame.trim()) continue;
      let eventName = "message";
      const dataLines = [];
      for (const line of frame.split("\n")) {
        if (line.startsWith("event:")) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trim());
        }
      }
      if (!dataLines.length) continue;
      let parsed;
      try {
        parsed = JSON.parse(dataLines.join("\n"));
      } catch {
        parsed = { text: dataLines.join("\n") };
      }

      if (eventName === "thought") handlers.onThought?.(parsed.text || "");
      else if (eventName === "token") handlers.onToken?.(parsed.text || "");
      else if (eventName === "tool_start") handlers.onToolStart?.(parsed);
      else if (eventName === "tool_approval_required") handlers.onToolApprovalRequired?.(parsed);
      else if (eventName === "tool_approval_resolved") handlers.onToolApprovalResolved?.(parsed);
      else if (eventName === "checkpoint_created") handlers.onCheckpointCreated?.(parsed);
      else if (eventName === "tool_end") handlers.onToolEnd?.(parsed);
      else if (eventName === "plan_approval_required") handlers.onPlanApprovalRequired?.(parsed);
      else if (eventName === "plan_approval_resolved") handlers.onPlanApprovalResolved?.(parsed);
      else if (eventName === "role_retry") handlers.onRoleRetry?.(parsed);
      else if (eventName === "role_fallback") handlers.onRoleFallback?.(parsed);
      else if (eventName === "role_error_recovery_required") handlers.onRoleRecoveryRequired?.(parsed);
      else if (eventName === "role_error_recovery_resolved") handlers.onRoleRecoveryResolved?.(parsed);
      else if (eventName === "telemetry") handlers.onTelemetry?.(parsed);
      else if (eventName === "context_compacted") handlers.onContextCompacted?.(parsed);
      else if (eventName === "heartbeat") handlers.onHeartbeat?.(parsed);
      else if (eventName === "session") handlers.onSession?.(parsed);
      else if (eventName === "done") handlers.onDone?.(parsed);
      else if (eventName === "stopped") handlers.onStopped?.(parsed);
      else if (eventName === "error") handlers.onError?.(parsed.message || "Unknown error");
    }
  }
}
