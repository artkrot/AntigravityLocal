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

const CODE_KEYWORDS = new Set([
  "async", "await", "break", "case", "catch", "class", "const", "continue",
  "def", "default", "delete", "do", "elif", "else", "enum", "export", "extends",
  "false", "finally", "fn", "for", "from", "function", "if", "impl", "import",
  "in", "interface", "is", "lambda", "let", "match", "new", "nil", "none",
  "not", "null", "or", "pass", "pub", "raise", "return", "self", "struct",
  "super", "switch", "this", "throw", "true", "try", "type", "typeof", "undefined",
  "using", "var", "void", "while", "with", "yield", "select", "where", "insert",
  "update", "create", "table", "join", "group", "order", "by", "limit",
]);

function highlightCode(escapedCode, lang) {
  const normLang = (lang || "").trim().toLowerCase();
  if (!normLang) return escapedCode;
  const tokenRe =
    /(\/\/[^\n]*|#[^\n]*|\/\*[\s\S]*?\*\/|&quot;(?:\\.|[^&]|&(?!quot;))*?&quot;|'(?:\\.|[^'])*?'|`[^`]*?`|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g;

  return escapedCode.replace(tokenRe, (tok, _g, offset, full) => {
    if (tok.startsWith("//") || tok.startsWith("/*") || (tok.startsWith("#") && !normLang.startsWith("html"))) {
      return `<span class="tok-comment">${tok}</span>`;
    }
    if (tok.startsWith("&quot;") || tok.startsWith("'") || tok.startsWith("`")) {
      const after = full.slice(offset + tok.length);
      if (normLang === "json" && /^\s*:/.test(after)) {
        return `<span class="tok-key">${tok}</span>`;
      }
      return `<span class="tok-string">${tok}</span>`;
    }
    if (/^\d/.test(tok)) {
      return `<span class="tok-num">${tok}</span>`;
    }
    if (CODE_KEYWORDS.has(tok.toLowerCase())) {
      return `<span class="tok-kw">${tok}</span>`;
    }
    return tok;
  });
}

function isSafeLinkUrl(url) {
  const trimmed = (url || "").trim();
  return /^(https?:\/\/|mailto:)/i.test(trimmed);
}

const IMAGE_MEDIA_EXTS = new Set([".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"]);
const VIDEO_MEDIA_EXTS = new Set([".mp4", ".webm", ".mov", ".mkv"]);
const AUDIO_MEDIA_EXTS = new Set([".mp3", ".wav", ".ogg", ".flac", ".m4a", ".opus", ".aac"]);

export function detectMediaKind(pathStr) {
  const clean = String(pathStr || "").trim().split(/[?#]/)[0].toLowerCase();
  const dot = clean.lastIndexOf(".");
  if (dot < 0) return null;
  const ext = clean.slice(dot);
  if (IMAGE_MEDIA_EXTS.has(ext)) return "image";
  if (VIDEO_MEDIA_EXTS.has(ext)) return "video";
  if (AUDIO_MEDIA_EXTS.has(ext)) return "audio";
  return null;
}

export function buildLocalMediaUrl(pathStr, workspace = "") {
  const qs = new URLSearchParams({ path: String(pathStr || "").trim() });
  if (workspace && String(workspace).trim()) {
    qs.set("workspace", String(workspace).trim());
  }
  return `/api/workspace/media?${qs.toString()}`;
}

export function extractLocalMediaPaths(text) {
  if (!text) return [];
  const source = String(text);
  const found = [];
  const seen = new Set();

  const mediaRe =
    /(?:file:\/\/\/?[^\s"'`<>()]+|[A-Za-z]:[\\/][^\s"'`<>()\r\n]+?\.(?:png|jpe?g|webp|gif|bmp|mp4|webm|mov|mkv|mp3|wav|ogg|flac|m4a|opus|aac)|(?:^|[\s"'`(])((?:\/|\.{0,2}\/)?(?:[^\s"'`<>()\r\n\\/]+[\\/])*[^\s"'`<>()\r\n\\/]+\.(?:png|jpe?g|webp|gif|bmp|mp4|webm|mov|mkv|mp3|wav|ogg|flac|m4a|opus|aac)))/gi;

  let match;
  while ((match = mediaRe.exec(source)) !== null) {
    const raw = (match[1] || match[0] || "").trim().replace(/^["'`(]+|["'`),.;:]+$/g, "");
    if (!raw || /^https?:\/\//i.test(raw)) continue;
    const kind = detectMediaKind(raw);
    if (!kind) continue;
    const key = raw.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    found.push({ path: raw, kind });
  }
  return found;
}

function renderInline(escapedText) {
  const inlineCodes = [];
  let text = escapedText.replace(/`([^`]+)`/g, (_, code) => {
    const idx = inlineCodes.length;
    inlineCodes.push(`<code>${code}</code>`);
    return `\u0000INLINECODE_${idx}\u0000`;
  });

  // Safe links [label](url)
  text = text.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, url) => {
    const rawUrl = url.replace(/&amp;/g, "&").replace(/&quot;/g, '"');
    if (!isSafeLinkUrl(rawUrl)) {
      return `${label} (${url})`;
    }
    return `<a href="${escapeHtml(rawUrl)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
  });

  text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/\*([^*]+)\*/g, "<em>$1</em>");
  text = text.replace(/~~([^~]+)~~/g, "<del>$1</del>");

  return text.replace(/\u0000INLINECODE_(\d+)\u0000/g, (_, idx) => inlineCodes[Number(idx)] || "");
}

function splitTableRow(line) {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
  if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
  return trimmed.split("|").map((c) => c.trim());
}

function isTableDelimiter(line) {
  const cells = splitTableRow(line);
  return cells.length > 0 && cells.every((c) => /^:?-{3,}:?$/.test(c));
}

function parseTableAlignments(line) {
  return splitTableRow(line).map((c) => {
    if (c.startsWith(":") && c.endsWith(":")) return "center";
    if (c.endsWith(":")) return "right";
    if (c.startsWith(":")) return "left";
    return "";
  });
}

/**
 * XSS-safe Markdown renderer supporting fenced code blocks with syntax highlighting,
 * tables, ordered/unordered/task lists, blockquotes, links, headings, and inline formatting.
 */
export function renderMarkdown(raw) {
  const codeBlocks = [];
  const withPlaceholders = raw.replace(/```([\w-]*)\r?\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = codeBlocks.length;
    const cleanCode = code.replace(/\r?\n$/, "");
    const escapedCode = escapeHtml(cleanCode);
    const highlighted = highlightCode(escapedCode, lang);
    const langLabel = lang ? `<span class="code-lang">${escapeHtml(lang)}</span>` : "";
    const langAttr = lang ? ` class="language-${escapeHtml(lang)}"` : "";
    codeBlocks.push(
      `<pre><div class="code-header">${langLabel}<button type="button" class="copy-code-btn">Copy</button></div><code${langAttr}>${highlighted}</code></pre>`
    );
    return `\n\u0000CODEBLOCK_${idx}\u0000\n`;
  });

  const lines = escapeHtml(withPlaceholders).split(/\r?\n/);
  const out = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    if (/^\u0000CODEBLOCK_\d+\u0000$/.test(trimmed)) {
      out.push(trimmed);
      i += 1;
      continue;
    }

    // Horizontal rule
    if (/^(?:-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      out.push("<hr />");
      i += 1;
      continue;
    }

    // Headings
    const hMatch = /^(#{1,4})\s+(.+)$/.exec(trimmed);
    if (hMatch) {
      const level = hMatch[1].length;
      out.push(`<h${level}>${renderInline(hMatch[2])}</h${level}>`);
      i += 1;
      continue;
    }

    // Blockquote
    if (/^&gt;\s?/.test(trimmed)) {
      const quoteLines = [];
      while (i < lines.length && /^&gt;\s?/.test(lines[i].trim())) {
        quoteLines.push(renderInline(lines[i].trim().replace(/^&gt;\s?/, "")));
        i += 1;
      }
      out.push(`<blockquote>${quoteLines.join("<br />")}</blockquote>`);
      continue;
    }

    // GFM Table
    if (
      trimmed.includes("|") &&
      i + 1 < lines.length &&
      isTableDelimiter(lines[i + 1])
    ) {
      const headers = splitTableRow(lines[i]);
      const aligns = parseTableAlignments(lines[i + 1]);
      i += 2;
      const bodyRows = [];
      while (i < lines.length && lines[i].trim().includes("|") && lines[i].trim() !== "") {
        bodyRows.push(splitTableRow(lines[i]));
        i += 1;
      }
      const thHtml = headers
        .map((cell, idx) => {
          const align = aligns[idx] ? ` style="text-align:${aligns[idx]}"` : "";
          return `<th${align}>${renderInline(cell)}</th>`;
        })
        .join("");
      const rowsHtml = bodyRows
        .map((row) => {
          const tds = headers
            .map((_, idx) => {
              const align = aligns[idx] ? ` style="text-align:${aligns[idx]}"` : "";
              return `<td${align}>${renderInline(row[idx] ?? "")}</td>`;
            })
            .join("");
          return `<tr>${tds}</tr>`;
        })
        .join("");
      out.push(
        `<div class="md-table-wrap"><table><thead><tr>${thHtml}</tr></thead><tbody>${rowsHtml}</tbody></table></div>`
      );
      continue;
    }

    // Unordered list
    if (/^[-*+]\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^[-*+]\s+/.test(lines[i].trim())) {
        let itemText = lines[i].trim().replace(/^[-*+]\s+/, "");
        if (/^\[[xX ]\]\s+/.test(itemText)) {
          const checked = /^\[[xX]\]/.test(itemText);
          itemText = itemText.replace(/^\[[xX ]\]\s+/, "");
          items.push(
            `<li class="task-item"><input type="checkbox" disabled ${checked ? "checked" : ""} /> ${renderInline(itemText)}</li>`
          );
        } else {
          items.push(`<li>${renderInline(itemText)}</li>`);
        }
        i += 1;
      }
      out.push(`<ul>${items.join("")}</ul>`);
      continue;
    }

    // Ordered list
    if (/^\d+\.\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        const itemText = lines[i].trim().replace(/^\d+\.\s+/, "");
        items.push(`<li>${renderInline(itemText)}</li>`);
        i += 1;
      }
      out.push(`<ol>${items.join("")}</ol>`);
      continue;
    }

    // Paragraph
    const paraLines = [];
    while (i < lines.length) {
      const cur = lines[i].trim();
      if (
        !cur ||
        /^\u0000CODEBLOCK_\d+\u0000$/.test(cur) ||
        /^(?:-{3,}|\*{3,}|_{3,})$/.test(cur) ||
        /^#{1,4}\s+/.test(cur) ||
        /^&gt;\s?/.test(cur) ||
        /^[-*+]\s+/.test(cur) ||
        /^\d+\.\s+/.test(cur) ||
        (cur.includes("|") && i + 1 < lines.length && isTableDelimiter(lines[i + 1]))
      ) {
        break;
      }
      paraLines.push(renderInline(cur));
      i += 1;
    }
    if (paraLines.length) {
      out.push(`<p>${paraLines.join("<br />")}</p>`);
    }
  }

  let html = out.join("\n");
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
    <div class="msg-media-gallery hidden"></div>
    <div class="orch-gate-slot hidden"></div>
    <div class="msg-telemetry hidden"></div>
  `;
  container.appendChild(card);
  container.scrollTop = container.scrollHeight;

  const thoughtsBox = card.querySelector(".thoughts-box");
  const thoughtsContent = card.querySelector(".thoughts-content");
  const toolCallsList = card.querySelector(".tool-calls-list");
  const bodyEl = card.querySelector(".msg-body");
  const mediaGallery = card.querySelector(".msg-media-gallery");
  const orchGateSlot = card.querySelector(".orch-gate-slot");
  const telemetryEl = card.querySelector(".msg-telemetry");

  let thoughtText = "";
  let answerText = "";
  let dirtyThought = false;
  let dirtyAnswer = false;
  let renderTimer = null;
  let renderRaf = null;
  let lastRenderTime = 0;
  const RENDER_INTERVAL_MS = 50;

  const toolCardMap = new Map();
  const toolRecords = [];
  const toolTimers = new Map();
  const renderedMediaKeys = new Set();
  const workspace = meta.workspace || "";

  function scrollToBottomIfNear() {
    const distanceFromBottom =
      container.scrollHeight - container.scrollTop - container.clientHeight;
    if (distanceFromBottom <= 160 || !answerText) {
      container.scrollTop = container.scrollHeight;
    }
  }

  function flushRender() {
    if (renderTimer !== null) {
      clearTimeout(renderTimer);
      renderTimer = null;
    }
    if (renderRaf !== null && typeof cancelAnimationFrame === "function") {
      cancelAnimationFrame(renderRaf);
      renderRaf = null;
    }
    if (dirtyThought) {
      thoughtsContent.textContent = thoughtText;
      dirtyThought = false;
    }
    if (dirtyAnswer) {
      bodyEl.innerHTML = renderMarkdown(answerText);
      dirtyAnswer = false;
    }
    lastRenderTime =
      typeof performance !== "undefined" ? performance.now() : Date.now();
    scrollToBottomIfNear();
  }

  function scheduleRender() {
    if (renderTimer !== null || renderRaf !== null) return;
    const now = typeof performance !== "undefined" ? performance.now() : Date.now();
    const elapsed = now - lastRenderTime;
    const runFrame = () => {
      renderTimer = null;
      if (typeof requestAnimationFrame === "function") {
        renderRaf = requestAnimationFrame(() => {
          renderRaf = null;
          flushRender();
        });
      } else {
        flushRender();
      }
    };
    if (elapsed >= RENDER_INTERVAL_MS) {
      runFrame();
    } else {
      renderTimer = setTimeout(runFrame, RENDER_INTERVAL_MS - elapsed);
    }
  }

  function formatElapsedSeconds(ms) {
    const sec = Math.max(0, Math.floor(ms / 1000));
    if (sec < 60) return `${sec}s`;
    const mins = Math.floor(sec / 60);
    const rem = sec % 60;
    return `${mins}m ${String(rem).padStart(2, "0")}s`;
  }

  function startToolTimer(callId, durEl) {
    if (toolTimers.has(callId) || !durEl) return;
    const startedAt = Date.now();
    durEl.textContent = "0s";
    const id = setInterval(() => {
      durEl.textContent = formatElapsedSeconds(Date.now() - startedAt);
    }, 1000);
    toolTimers.set(callId, id);
  }

  function stopToolTimer(callId) {
    const id = toolTimers.get(callId);
    if (id !== undefined) {
      clearInterval(id);
      toolTimers.delete(callId);
    }
  }

  function stopAllToolTimers() {
    for (const id of toolTimers.values()) {
      clearInterval(id);
    }
    toolTimers.clear();
  }

  function renderMediaFromText(text) {
    if (!mediaGallery || !text) return;
    const items = extractLocalMediaPaths(text);
    for (const item of items) {
      const key = item.path.toLowerCase();
      if (renderedMediaKeys.has(key)) continue;
      renderedMediaKeys.add(key);

      const url = buildLocalMediaUrl(item.path, workspace);
      const fig = document.createElement("figure");
      fig.className = "media-preview-card";

      let mediaEl;
      if (item.kind === "image") {
        mediaEl = document.createElement("img");
        mediaEl.className = "media-preview-img";
        mediaEl.src = url;
        mediaEl.alt = item.path;
        mediaEl.loading = "lazy";
      } else if (item.kind === "video") {
        mediaEl = document.createElement("video");
        mediaEl.className = "media-preview-video";
        mediaEl.src = url;
        mediaEl.controls = true;
        mediaEl.preload = "metadata";
      } else {
        mediaEl = document.createElement("audio");
        mediaEl.className = "media-preview-audio";
        mediaEl.src = url;
        mediaEl.controls = true;
        mediaEl.preload = "metadata";
      }

      mediaEl.addEventListener("error", () => {
        fig.remove();
        if (!mediaGallery.children.length) {
          mediaGallery.classList.add("hidden");
        }
      });

      const caption = document.createElement("figcaption");
      caption.className = "media-preview-caption";
      const link = document.createElement("a");
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = item.path.split(/[\\/]/).pop() || item.path;
      link.title = item.path;
      caption.appendChild(link);

      fig.append(mediaEl, caption);
      mediaGallery.appendChild(fig);
      mediaGallery.classList.remove("hidden");
    }
  }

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
      dirtyThought = true;
      scheduleRender();
    },
    addToolStart(data) {
      const entry = ensureToolEntry({
        ...data,
        status: data.approval_required ? "approval" : "running",
      });
      if (!data.approval_required && (data.duration_ms === null || data.duration_ms === undefined)) {
        startToolTimer(entry.record.call_id, entry.el.querySelector(".tool-duration"));
      }
    },
    requestToolApproval(data, onDecision) {
      flushRender();
      const entry = ensureToolEntry({ ...data, approval_required: true, status: "approval" });
      entry.el.open = true;
      const pill = entry.el.querySelector(".tool-status-pill");
      updateStatusPill(pill, "approval");

      const bar = entry.el.querySelector(".tool-approval-bar");
      bar.classList.remove("hidden");
      const hunks = data.diff_review?.hunks || [];
      if (hunks.length > 0) {
        bar.innerHTML = "";
        const promptSpan = document.createElement("span");
        promptSpan.className = "tool-approval-prompt";
        promptSpan.textContent = `Review diff for ${data.diff_review.path} (${hunks.length} hunk${hunks.length === 1 ? "" : "s"}):`;

        const reviewBox = document.createElement("div");
        reviewBox.className = "hunk-review";
        const checkboxes = [];
        for (const h of hunks) {
          const item = document.createElement("div");
          item.className = "hunk-item";
          const hdr = document.createElement("label");
          hdr.className = "hunk-header";
          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.checked = true;
          cb.dataset.hunkId = String(h.id);
          checkboxes.push(cb);
          const hdrText = document.createElement("span");
          hdrText.textContent = h.header;
          hdr.append(cb, hdrText);

          const pre = document.createElement("pre");
          pre.className = "hunk-lines";
          for (const line of h.lines || []) {
            const div = document.createElement("div");
            if (line.startsWith("+")) div.className = "hunk-line-add";
            else if (line.startsWith("-")) div.className = "hunk-line-del";
            div.textContent = line;
            pre.appendChild(div);
          }
          item.append(hdr, pre);
          reviewBox.appendChild(item);
        }

        const actions = document.createElement("div");
        actions.className = "tool-approval-actions";
        const applyBtn = document.createElement("button");
        applyBtn.type = "button";
        applyBtn.className = "btn small-btn primary tool-approve-btn";
        applyBtn.textContent = "Apply Selected";
        const allBtn = document.createElement("button");
        allBtn.type = "button";
        allBtn.className = "btn small-btn tool-approve-all-btn";
        allBtn.textContent = "Approve All";
        const denyBtn = document.createElement("button");
        denyBtn.type = "button";
        denyBtn.className = "btn small-btn tool-deny-btn";
        denyBtn.textContent = "Deny";

        const setDisabled = (val) => {
          applyBtn.disabled = val;
          allBtn.disabled = val;
          denyBtn.disabled = val;
        };
        const submitChoice = async (approved, acceptedIds) => {
          setDisabled(true);
          const ok = await onDecision(approved, acceptedIds);
          if (ok === false) setDisabled(false);
        };
        applyBtn.addEventListener("click", () => {
          const selected = checkboxes
            .filter((cb) => cb.checked)
            .map((cb) => Number(cb.dataset.hunkId));
          submitChoice(true, selected);
        });
        allBtn.addEventListener("click", () => submitChoice(true, null));
        denyBtn.addEventListener("click", () => submitChoice(false, null));

        actions.append(applyBtn, allBtn, denyBtn);
        bar.append(promptSpan, reviewBox, actions);
      } else {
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
          const ok = await onDecision(approved, null);
          if (ok === false) {
            approveBtn.disabled = false;
            denyBtn.disabled = false;
          }
        };
        approveBtn.addEventListener("click", () => handleChoice(true));
        denyBtn.addEventListener("click", () => handleChoice(false));
      }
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
      stopToolTimer(entry.record.call_id);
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
        renderMediaFromText(String(data.output));
      }
      container.scrollTop = container.scrollHeight;
    },
    appendToken(chunk) {
      answerText += chunk;
      dirtyAnswer = true;
      scheduleRender();
    },
    setError(message) {
      flushRender();
      stopAllToolTimers();
      bodyEl.innerHTML = `<p class="error-text">${escapeHtml(message)}</p>`;
    },
    finalize(fallbackNote) {
      flushRender();
      stopAllToolTimers();
      if (!answerText && fallbackNote) {
        bodyEl.innerHTML = `<p class="muted">${escapeHtml(fallbackNote)}</p>`;
      }
      if (answerText) {
        renderMediaFromText(answerText);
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
      flushRender();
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
      flushRender();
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

export function renderSavedAssistantMessage(container, msg, index, models = [], workspace = "") {
  const controller = createAssistantMessage(container, {
    id: msg.id,
    index,
    model: msg.model,
    provider: msg.provider,
    models,
    workspace,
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
    controller.finalize();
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
