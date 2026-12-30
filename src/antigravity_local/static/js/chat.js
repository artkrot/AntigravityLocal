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

export function appendUserMessage(container, text) {
  const empty = container.querySelector(".empty-state");
  if (empty) empty.remove();

  const card = document.createElement("div");
  card.className = "msg msg-user";
  card.innerHTML = `<div class="msg-role">You</div><div class="msg-body"></div>`;
  card.querySelector(".msg-body").innerHTML = renderMarkdown(text);
  container.appendChild(card);
  container.scrollTop = container.scrollHeight;
  return card;
}

export function createAssistantMessage(container) {
  const empty = container.querySelector(".empty-state");
  if (empty) empty.remove();

  const card = document.createElement("div");
  card.className = "msg msg-assistant";
  card.innerHTML = `
    <div class="msg-role">Assistant</div>
    <details class="thoughts-box hidden">
      <summary>Thinking / Reasoning</summary>
      <div class="thoughts-content"></div>
    </details>
    <div class="msg-body"><span class="muted">Waiting for response…</span></div>
  `;
  container.appendChild(card);
  container.scrollTop = container.scrollHeight;

  const thoughtsBox = card.querySelector(".thoughts-box");
  const thoughtsContent = card.querySelector(".thoughts-content");
  const bodyEl = card.querySelector(".msg-body");

  let thoughtText = "";
  let answerText = "";

  return {
    appendThought(chunk) {
      thoughtText += chunk;
      thoughtsBox.classList.remove("hidden");
      thoughtsContent.textContent = thoughtText;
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
  };
}
