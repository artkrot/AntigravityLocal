/**
 * Safe Markdown rendering and streaming chat DOM helpers.
 */

function escapeHtml(text) {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/**
 * Lightweight, XSS-safe Markdown renderer supporting fenced code blocks,
 * inline code, headings, bold/italic, and bullet lists.
 */
export function renderMarkdown(raw) {
  const codeBlocks = [];
  const withPlaceholders = raw.replace(/```([\w-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = codeBlocks.length;
    const escapedCode = escapeHtml(code.replace(/\n$/, ""));
    const langAttr = lang ? ` class="language-${escapeHtml(lang)}"` : "";
    codeBlocks.push(
      `<pre><button type="button" class="copy-code-btn">Copy</button><code${langAttr}>${escapedCode}</code></pre>`
    );
    return `\u0000CODEBLOCK_${idx}\u0000`;
  });

  let html = escapeHtml(withPlaceholders);

  // Headings
  html = html.replace(/^### (.+)$/gm, "<h3>$1</h3>");
  html = html.replace(/^## (.+)$/gm, "<h2>$1</h2>");
  html = html.replace(/^# (.+)$/gm, "<h1>$1</h1>");

  // Inline code, bold, italic
  html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
  html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/\*([^*]+)\*/g, "<em>$1</em>");

  // Paragraphs & line breaks
  html = html
    .split(/\n{2,}/)
    .map((block) => {
      const trimmed = block.trim();
      if (!trimmed) return "";
      if (/^<(h[1-3]|pre|ul|ol)/.test(trimmed) || trimmed.startsWith("\u0000CODEBLOCK_")) {
        return trimmed;
      }
      return `<p>${trimmed.replace(/\n/g, "<br />")}</p>`;
    })
    .join("\n");

  // Restore code blocks
  html = html.replace(/\u0000CODEBLOCK_(\d+)\u0000/g, (_, idx) => codeBlocks[Number(idx)] || "");
  return html;
}

export function renderEmptyState(container) {
  container.innerHTML = `
    <div class="empty-state">
      <h2>Antigravity Local</h2>
      <p>Select a local model (LM Studio / Ollama) or switch to <strong>Orchestration Mode</strong> to combine local and Google models.</p>
    </div>
  `;
}

export function appendUserMessage(container, text, meta = {}) {
  const empty = container.querySelector(".empty-state");
  if (empty) empty.remove();

  const card = document.createElement("div");
  card.className = "msg msg-user";
  if (meta.id) card.dataset.messageId = meta.id;
  if (meta.index !== undefined && meta.index !== null) {
    card.dataset.messageIndex = String(meta.index);
  }
  card.dataset.rawText = text;

  card.innerHTML = `
    <div class="msg-header">
      <div class="msg-role">You</div>
      <div class="msg-actions">
        <button type="button" class="msg-action-btn" data-action="edit" title="Edit and resend from here">Edit</button>
        <button type="button" class="msg-action-btn" data-action="branch" title="Branch conversation from here">Branch</button>
      </div>
    </div>
    <div class="msg-body"></div>
  `;
  card.querySelector(".msg-body").innerHTML = renderMarkdown(text);
  container.appendChild(card);
  container.scrollTop = container.scrollHeight;
  return card;
}

function buildRegenModelOptions(models = []) {
  const opts = ['<option value="">Regenerate with…</option>'];
  for (const m of models) {
    const key = escapeHtml(`${m.provider}::${m.id}`);
    const label = escapeHtml(`[${m.provider}] ${m.display_name || m.id}`);
    opts.push(`<option value="${key}">${label}</option>`);
  }
  return opts.join("");
}

function formatModelTag(provider, model) {
  if (!model && !provider) return "";
  const label = [provider, model].filter(Boolean).join(":");
  return `<span class="msg-model-tag">${escapeHtml(label)}</span>`;
}

export function createAssistantMessage(container, meta = {}) {
  const empty = container.querySelector(".empty-state");
  if (empty) empty.remove();

  const card = document.createElement("div");
  card.className = "msg msg-assistant";
  if (meta.id) card.dataset.messageId = meta.id;
  if (meta.index !== undefined && meta.index !== null) {
    card.dataset.messageIndex = String(meta.index);
  }

  const modelTagHtml = formatModelTag(meta.provider, meta.model);
  const regenOptionsHtml = buildRegenModelOptions(meta.models || []);

  card.innerHTML = `
    <div class="msg-header">
      <div class="msg-role">Assistant ${modelTagHtml}</div>
      <div class="msg-actions">
        <button type="button" class="msg-action-btn" data-action="regenerate" title="Regenerate response">Regenerate</button>
        <select class="regen-model-select" aria-label="Regenerate with another model">${regenOptionsHtml}</select>
        <button type="button" class="msg-action-btn" data-action="branch" title="Branch conversation from here">Branch</button>
      </div>
    </div>
    <details class="thoughts-box hidden">
      <summary>Thinking / Reasoning</summary>
      <div class="thoughts-content"></div>
    </details>
    <div class="tool-calls-list hidden"></div>
    <div class="msg-body"><span class="muted">Waiting for response…</span></div>
  `;
  container.appendChild(card);
  container.scrollTop = container.scrollHeight;

  const thoughtsBox = card.querySelector(".thoughts-box");
  const thoughtsContent = card.querySelector(".thoughts-content");
  const toolCallsList = card.querySelector(".tool-calls-list");
  const bodyEl = card.querySelector(".msg-body");

  let thoughtText = "";
  let answerText = "";
  const toolCardMap = new Map();
  const toolRecords = [];

  const ALLOWED_TOOL_STATUSES = new Set([
    "running",
    "approval",
    "completed",
    "error",
    "denied",
  ]);

  function normalizeStatus(status, fallback = "completed") {
    return ALLOWED_TOOL_STATUSES.has(status) ? status : fallback;
  }

  function formatDuration(durationMs) {
    if (durationMs === null || durationMs === undefined) return "";
    if (durationMs < 1000) return `${durationMs} ms`;
    return `${(durationMs / 1000).toFixed(2)} s`;
  }

  function statusLabel(status) {
    if (status === "running") return "Running";
    if (status === "approval") return "Awaiting Approval";
    if (status === "completed") return "Done";
    if (status === "error") return "Error";
    if (status === "denied") return "Denied";
    return status || "Done";
  }

  function updateStatusPill(pill, status) {
    const safeStatus = normalizeStatus(status);
    pill.className = `tool-status-pill ${safeStatus}`;
    pill.textContent = statusLabel(safeStatus);
  }

  function createToolCardElement(data) {
    const details = document.createElement("details");
    details.className = "tool-card";
    details.dataset.callId = data.call_id;

    const serverTag = data.server_name
      ? `<span class="tool-server-tag">${escapeHtml(data.server_name)}</span>`
      : "";
    const roleTag = data.role
      ? `<span class="tool-server-tag">${escapeHtml(data.role)}</span>`
      : "";

    const argsJson = JSON.stringify(data.args || {}, null, 2);
    const initialStatus = normalizeStatus(
      data.status || (data.approval_required ? "approval" : "running"),
      "running"
    );

    details.innerHTML = `
      <summary class="tool-card-summary">
        <span class="tool-status-pill ${escapeHtml(initialStatus)}">${escapeHtml(statusLabel(initialStatus))}</span>
        <span class="tool-name">${escapeHtml(data.name || "tool")}</span>
        ${serverTag}
        ${roleTag}
        <span class="tool-duration">${escapeHtml(formatDuration(data.duration_ms))}</span>
      </summary>
      <div class="tool-card-body">
        <div class="tool-approval-bar hidden"></div>
        <div class="tool-section">
          <div class="tool-section-label">Arguments</div>
          <pre class="tool-pre"><code>${escapeHtml(argsJson)}</code></pre>
        </div>
        <div class="tool-section tool-output-section hidden">
          <div class="tool-section-label">Output</div>
          <pre class="tool-pre"><code></code></pre>
        </div>
      </div>
    `;
    return details;
  }

  function ensureToolEntry(data) {
    const callId = data.call_id || `tool-${toolRecords.length + 1}`;
    let entry = toolCardMap.get(callId);
    if (entry) return entry;

    const record = {
      call_id: callId,
      name: data.name || "tool",
      server_name: data.server_name || null,
      args: data.args || {},
      output: data.output ?? null,
      error: data.error ?? null,
      status: data.status || "running",
      duration_ms: data.duration_ms ?? null,
      approval_required: Boolean(data.approval_required),
      approved: data.approved ?? null,
    };
    const el = createToolCardElement({ ...data, call_id: callId });
    toolCallsList.classList.remove("hidden");
    toolCallsList.appendChild(el);
    entry = { el, record };
    toolCardMap.set(callId, entry);
    toolRecords.push(record);
    container.scrollTop = container.scrollHeight;
    return entry;
  }

  return {
    card,
    setMeta({ id, index } = {}) {
      if (id) card.dataset.messageId = id;
      if (index !== undefined && index !== null) {
        card.dataset.messageIndex = String(index);
      }
    },
    appendThought(chunk) {
      thoughtText += chunk;
      thoughtsBox.classList.remove("hidden");
      thoughtsContent.textContent = thoughtText;
      container.scrollTop = container.scrollHeight;
    },
    addToolStart(data) {
      ensureToolEntry({ ...data, status: data.approval_required ? "approval" : "running" });
    },
    requestToolApproval(data, onDecision) {
      const entry = ensureToolEntry({ ...data, approval_required: true, status: "approval" });
      entry.el.open = true;
      const pill = entry.el.querySelector(".tool-status-pill");
      updateStatusPill(pill, "approval");

      const bar = entry.el.querySelector(".tool-approval-bar");
      bar.classList.remove("hidden");
      bar.innerHTML = `
        <span class="tool-approval-prompt">Approval required before running this tool.</span>
        <div class="tool-approval-actions">
          <button type="button" class="btn small-btn tool-approve-btn">Approve</button>
          <button type="button" class="btn small-btn tool-deny-btn">Deny</button>
        </div>
      `;

      const approveBtn = bar.querySelector(".tool-approve-btn");
      const denyBtn = bar.querySelector(".tool-deny-btn");
      const handleChoice = async (approved) => {
        approveBtn.disabled = true;
        denyBtn.disabled = true;
        const ok = await onDecision(approved);
        if (ok === false) {
          approveBtn.disabled = false;
          denyBtn.disabled = false;
        }
      };
      approveBtn.addEventListener("click", () => handleChoice(true));
      denyBtn.addEventListener("click", () => handleChoice(false));
      container.scrollTop = container.scrollHeight;
    },
    resolveToolApproval(data) {
      const entry = toolCardMap.get(data.call_id);
      if (!entry) return;
      entry.record.approved = Boolean(data.approved);
      const pill = entry.el.querySelector(".tool-status-pill");
      updateStatusPill(pill, data.approved ? "running" : "denied");
      const bar = entry.el.querySelector(".tool-approval-bar");
      bar.classList.remove("hidden");
      bar.innerHTML = data.approved
        ? `<span class="tool-status-pill completed">Approved</span>`
        : `<span class="tool-status-pill denied">Denied</span>`;
    },
    completeToolCall(data) {
      const entry = ensureToolEntry(data);
      const finalStatus = data.status || (data.error ? "error" : "completed");
      entry.record.status = finalStatus;
      entry.record.output = data.output ?? null;
      entry.record.error = data.error ?? null;
      entry.record.duration_ms = data.duration_ms ?? null;

      const pill = entry.el.querySelector(".tool-status-pill");
      updateStatusPill(pill, finalStatus);

      const durEl = entry.el.querySelector(".tool-duration");
      durEl.textContent = formatDuration(data.duration_ms);

      const outSection = entry.el.querySelector(".tool-output-section");
      const outLabel = outSection.querySelector(".tool-section-label");
      const outCode = outSection.querySelector("code");

      if (data.error) {
        outSection.classList.remove("hidden");
        outLabel.textContent = finalStatus === "denied" ? "Denied" : "Error";
        outCode.textContent = data.error;
        outCode.classList.add("error-text");
      } else if (data.output !== null && data.output !== undefined && data.output !== "") {
        outSection.classList.remove("hidden");
        outLabel.textContent = "Output";
        outCode.textContent = data.output;
        outCode.classList.remove("error-text");
      }
      container.scrollTop = container.scrollHeight;
    },
    appendToken(chunk) {
      answerText += chunk;
      bodyEl.innerHTML = renderMarkdown(answerText);
      container.scrollTop = container.scrollHeight;
    },
    setError(message) {
      bodyEl.innerHTML = `<p class="error-text">${escapeHtml(message)}</p>`;
    },
    finalize(fallbackNote) {
      if (!answerText && fallbackNote) {
        bodyEl.innerHTML = `<p class="muted">${escapeHtml(fallbackNote)}</p>`;
      }
    },
    getAnswerText() {
      return answerText;
    },
    getThoughtText() {
      return thoughtText;
    },
    getToolCalls() {
      return toolRecords.map((r) => ({ ...r }));
    },
  };
}

export function renderSavedAssistantMessage(container, msg, index, models = []) {
  const controller = createAssistantMessage(container, {
    id: msg.id,
    index,
    model: msg.model,
    provider: msg.provider,
    models,
  });
  if (msg.thoughts) {
    controller.appendThought(msg.thoughts);
  }
  if (Array.isArray(msg.tool_calls)) {
    for (const tc of msg.tool_calls) {
      controller.addToolStart(tc);
      if (tc.approval_required && tc.approved !== null && tc.approved !== undefined) {
        controller.resolveToolApproval(tc);
      }
      controller.completeToolCall(tc);
    }
  }
  if (msg.content) {
    controller.appendToken(msg.content);
  } else {
    controller.finalize("(empty response)");
  }
  return controller;
}

export function openInlineEdit(card, onSave) {
  const bodyEl = card.querySelector(".msg-body");
  if (!bodyEl || card.querySelector(".inline-edit-box")) return;

  const originalText = card.dataset.rawText || "";
  const box = document.createElement("div");
  box.className = "inline-edit-box";

  const textarea = document.createElement("textarea");
  textarea.className = "inline-edit-textarea";
  textarea.value = originalText;

  const actions = document.createElement("div");
  actions.className = "inline-edit-actions";

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn small-btn";
  cancelBtn.textContent = "Cancel";

  const saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "btn primary small-btn";
  saveBtn.textContent = "Save & Resend";

  cancelBtn.addEventListener("click", () => {
    bodyEl.innerHTML = renderMarkdown(originalText);
  });

  saveBtn.addEventListener("click", async () => {
    const nextText = textarea.value.trim();
    if (!nextText) return;
    await onSave(nextText);
  });

  actions.append(cancelBtn, saveBtn);
  box.append(textarea, actions);
  bodyEl.innerHTML = "";
  bodyEl.appendChild(box);
  textarea.focus();
}
