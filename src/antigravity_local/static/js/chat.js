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

  const attachments = Array.isArray(meta.attachments) ? meta.attachments : [];
  let attachmentsHtml = "";
  if (attachments.length) {
    const items = attachments
      .map((att) => {
        if (att.kind === "image" && att.previewUrl) {
          return `<span class="msg-att-chip"><img class="msg-att-thumb" src="${escapeHtml(att.previewUrl)}" alt="${escapeHtml(att.name || "image")}" /><span>${escapeHtml(att.name || "image")}</span></span>`;
        }
        const icon = att.kind === "image" ? "🖼" : "📄";
        const label = att.path || att.name || "attachment";
        return `<span class="msg-att-chip">${icon} ${escapeHtml(label)}</span>`;
      })
      .join("");
    attachmentsHtml = `<div class="msg-attachments">${items}</div>`;
  }

  card.innerHTML = `
    <div class="msg-header">
      <div class="msg-role">You</div>
      <div class="msg-actions">
        <button type="button" class="msg-action-btn" data-action="edit" title="Edit and resend from here">Edit</button>
        <button type="button" class="msg-action-btn" data-action="branch" title="Branch conversation from here">Branch</button>
      </div>
    </div>
    ${attachmentsHtml}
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
    <div class="orch-gate-slot hidden"></div>
    <div class="msg-telemetry hidden"></div>
  `;
  container.appendChild(card);
  container.scrollTop = container.scrollHeight;

  const thoughtsBox = card.querySelector(".thoughts-box");
  const thoughtsContent = card.querySelector(".thoughts-content");
  const toolCallsList = card.querySelector(".tool-calls-list");
  const bodyEl = card.querySelector(".msg-body");
  const orchGateSlot = card.querySelector(".orch-gate-slot");
  const telemetryEl = card.querySelector(".msg-telemetry");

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
    setTelemetry(data) {
      if (!data || !telemetryEl) return;
      const parts = [];
      if (data.tokens_per_sec !== undefined && data.tokens_per_sec !== null) {
        parts.push(`${data.tokens_per_sec} tok/s`);
      }
      if (data.ttft_ms !== undefined && data.ttft_ms !== null) {
        parts.push(`TTFT ${data.ttft_ms} ms`);
      }
      if (data.total_tokens !== undefined && data.total_tokens !== null) {
        parts.push(`${data.total_tokens} tok (${data.context_used_pct ?? 0}% ctx)`);
      }
      if (data.is_local) {
        const saved = data.cloud_equivalent_cost_usd
          ? ` (saved ~$${Number(data.cloud_equivalent_cost_usd).toFixed(4)})`
          : "";
        parts.push(`Local $0.00${saved}`);
      } else if (data.estimated_cost_usd !== undefined) {
        parts.push(`~$${Number(data.estimated_cost_usd).toFixed(4)}`);
      }
      if (parts.length) {
        telemetryEl.textContent = parts.join(" · ");
        telemetryEl.classList.remove("hidden");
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
    addOrchestrationNotice(text, variant = "info") {
      orchGateSlot.classList.remove("hidden");
      const notice = document.createElement("div");
      const safeVariant = ["info", "warn", "error", "ok"].includes(variant) ? variant : "info";
      notice.className = `orch-notice orch-notice-${safeVariant}`;
      notice.textContent = text;
      orchGateSlot.appendChild(notice);
      container.scrollTop = container.scrollHeight;
    },
    requestPlanApproval(data, onDecision) {
      orchGateSlot.classList.remove("hidden");
      const gate = document.createElement("div");
      gate.className = "plan-approval-card";
      gate.dataset.approvalId = data.approval_id || "";

      const header = document.createElement("div");
      header.className = "plan-approval-head";
      header.textContent = `Review Plan before handing off to ${data.next_role || "executor"}`;

      const textarea = document.createElement("textarea");
      textarea.className = "plan-edit-textarea";
      textarea.rows = 8;
      textarea.value = data.plan || "";

      const actions = document.createElement("div");
      actions.className = "plan-approval-actions";

      const rejectBtn = document.createElement("button");
      rejectBtn.type = "button";
      rejectBtn.className = "btn small-btn tool-deny-btn";
      rejectBtn.textContent = "Reject & Stop";

      const approveBtn = document.createElement("button");
      approveBtn.type = "button";
      approveBtn.className = "btn small-btn tool-approve-btn";
      approveBtn.textContent = "Approve & Execute";

      const submitDecision = async (approved) => {
        approveBtn.disabled = true;
        rejectBtn.disabled = true;
        textarea.disabled = true;
        const edited = textarea.value;
        const ok = await onDecision(approved, edited);
        if (ok === false) {
          approveBtn.disabled = false;
          rejectBtn.disabled = false;
          textarea.disabled = false;
        }
      };

      approveBtn.addEventListener("click", () => submitDecision(true));
      rejectBtn.addEventListener("click", () => submitDecision(false));

      actions.append(rejectBtn, approveBtn);
      gate.append(header, textarea, actions);
      orchGateSlot.appendChild(gate);
      container.scrollTop = container.scrollHeight;
    },
    resolvePlanApproval(data) {
      const gate = orchGateSlot.querySelector(
        `.plan-approval-card[data-approval-id="${CSS.escape(data.approval_id || "")}"]`
      );
      if (!gate) return;
      const badge = document.createElement("span");
      if (data.approved) {
        badge.className = "tool-status-pill completed";
        badge.textContent = data.edited ? "Plan Approved (Edited)" : "Plan Approved";
      } else {
        badge.className = "tool-status-pill denied";
        badge.textContent = "Plan Rejected";
      }
      gate.innerHTML = "";
      gate.appendChild(badge);
    },
    requestRoleRecovery(data, models = [], onDecision) {
      orchGateSlot.classList.remove("hidden");
      const rec = document.createElement("div");
      rec.className = "recovery-card";
      rec.dataset.recoveryId = data.recovery_id || "";

      const head = document.createElement("div");
      head.className = "recovery-head";
      head.textContent = `Role "${data.role || "role"}" failed: ${data.error || "Unknown error"}`;

      const controls = document.createElement("div");
      controls.className = "recovery-actions";

      const select = document.createElement("select");
      select.className = "recovery-model-select";
      const sameOpt = document.createElement("option");
      sameOpt.value = "";
      sameOpt.textContent = `Retry with current (${data.model || "model"})`;
      select.appendChild(sameOpt);

      for (const m of models) {
        const opt = document.createElement("option");
        opt.value = `${m.provider}::${m.id}`;
        opt.textContent = `[${m.provider}] ${m.display_name || m.id}`;
        select.appendChild(opt);
      }

      const retryBtn = document.createElement("button");
      retryBtn.type = "button";
      retryBtn.className = "btn primary small-btn";
      retryBtn.textContent = "Retry Role";

      const buttons = [retryBtn];
      let fallbackBtn = null;
      if (data.has_fallback) {
        fallbackBtn = document.createElement("button");
        fallbackBtn.type = "button";
        fallbackBtn.className = "btn small-btn";
        fallbackBtn.textContent = "Use Fallback";
        buttons.push(fallbackBtn);
      }

      const abortBtn = document.createElement("button");
      abortBtn.type = "button";
      abortBtn.className = "btn small-btn tool-deny-btn";
      abortBtn.textContent = "Abort";
      buttons.push(abortBtn);

      const submitRecovery = async (action) => {
        for (const b of buttons) b.disabled = true;
        select.disabled = true;
        let override = {};
        if (action === "retry" && select.value) {
          const picked = models.find((m) => `${m.provider}::${m.id}` === select.value);
          if (picked) {
            override = {
              model: picked.id,
              provider: picked.provider,
              base_url: picked.base_url || null,
            };
          }
        }
        const ok = await onDecision(action, override);
        if (ok === false) {
          for (const b of buttons) b.disabled = false;
          select.disabled = false;
        }
      };

      retryBtn.addEventListener("click", () => submitRecovery("retry"));
      if (fallbackBtn) {
        fallbackBtn.addEventListener("click", () => submitRecovery("fallback"));
      }
      abortBtn.addEventListener("click", () => submitRecovery("abort"));

      controls.append(select, retryBtn);
      if (fallbackBtn) controls.appendChild(fallbackBtn);
      controls.appendChild(abortBtn);
      rec.append(head, controls);
      orchGateSlot.appendChild(rec);
      container.scrollTop = container.scrollHeight;
    },
    resolveRoleRecovery(data) {
      const rec = orchGateSlot.querySelector(
        `.recovery-card[data-recovery-id="${CSS.escape(data.recovery_id || "")}"]`
      );
      if (!rec) return;
      const badge = document.createElement("span");
      const action = data.action || "abort";
      badge.className =
        action === "abort" ? "tool-status-pill denied" : "tool-status-pill completed";
      badge.textContent =
        action === "abort"
          ? "Aborted"
          : action === "fallback"
          ? "Switched to Fallback"
          : `Retrying (${data.model || "role"})`;
      rec.innerHTML = "";
      rec.appendChild(badge);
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
  if (msg.telemetry) {
    controller.setTelemetry(msg.telemetry);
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
