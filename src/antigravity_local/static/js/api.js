/**
 * Backend REST & SSE client for Antigravity Local.
 */

export async function fetchModels(refresh = false) {
  const url = refresh ? "/api/models/refresh" : "/api/models";
  const method = refresh ? "POST" : "GET";
  const res = await fetch(url, { method });
  if (!res.ok) {
    throw new Error(`Failed to load models (${res.status})`);
  }
  return res.json();
}

export async function fetchLmStudioStatus() {
  const res = await fetch("/api/models/lmstudio/status");
  if (!res.ok) {
    throw new Error(`Failed to check LM Studio status (${res.status})`);
  }
  return res.json();
}

export async function startLmStudio() {
  const res = await fetch("/api/models/lmstudio/start", { method: "POST" });
  if (!res.ok) {
    throw new Error(`Failed to start LM Studio (${res.status})`);
  }
  return res.json();
}

export async function fetchSettings() {
  const res = await fetch("/api/settings");
  if (!res.ok) {
    throw new Error(`Failed to load settings (${res.status})`);
  }
  return res.json();
}

export async function updateSettings(settings) {
  const res = await fetch("/api/settings", {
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
  const res = await fetch("/api/chat/orchestration/validate", {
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
  const res = await fetch("/api/chat/stop", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId }),
  });
  if (!res.ok) {
    return { stopped: false };
  }
  return res.json();
}

export async function respondToToolApproval(approvalId, approved, reason = null) {
  const res = await fetch("/api/chat/tool-approval", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      approval_id: approvalId,
      approved,
      reason,
    }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Tool approval failed (${res.status})`);
  }
  return res.json();
}

export async function fetchWorkspaceCapabilities(workspace = "") {
  const qs = workspace ? `?workspace=${encodeURIComponent(workspace)}` : "";
  const res = await fetch(`/api/workspace/capabilities${qs}`);
  if (!res.ok) {
    throw new Error(`Failed to load capabilities (${res.status})`);
  }
  return res.json();
}

export async function validateWorkspace(path) {
  const res = await fetch("/api/workspace/validate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path }),
  });
  if (!res.ok) {
    return { valid: false, resolved_path: null, error: `Validation failed (${res.status})` };
  }
  return res.json();
}

export async function fetchSessions(query = "") {
  const qs = query ? `?q=${encodeURIComponent(query)}` : "";
  const res = await fetch(`/api/sessions${qs}`);
  if (!res.ok) {
    throw new Error(`Failed to load sessions (${res.status})`);
  }
  return res.json();
}

export async function createSession(body = {}) {
  const res = await fetch("/api/sessions", {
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
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
  if (!res.ok) {
    throw new Error(`Failed to load session (${res.status})`);
  }
  return res.json();
}

export async function renameSession(sessionId, title) {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
  if (!res.ok) {
    throw new Error(`Failed to rename session (${res.status})`);
  }
  return res.json();
}

export async function deleteSession(sessionId) {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
  if (!res.ok) {
    throw new Error(`Failed to delete session (${res.status})`);
  }
  return res.json();
}

export async function truncateSession(sessionId, keepCount) {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/truncate`, {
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
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/branch`, {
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
  return `/api/sessions/${encodeURIComponent(sessionId)}/export?format=${encodeURIComponent(format)}`;
}

/**
 * Stream a chat turn. Handles both JSON `model_selection_required` responses
 * and `text/event-stream` SSE events (`thought`, `token`, `session`, `done`, `stopped`, `error`).
 */
export async function streamChat(payload, handlers, signal) {
  const res = await fetch("/api/chat/stream", {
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
      else if (eventName === "tool_end") handlers.onToolEnd?.(parsed);
      else if (eventName === "session") handlers.onSession?.(parsed);
      else if (eventName === "done") handlers.onDone?.(parsed);
      else if (eventName === "stopped") handlers.onStopped?.(parsed);
      else if (eventName === "error") handlers.onError?.(parsed.message || "Unknown error");
    }
  }
}
