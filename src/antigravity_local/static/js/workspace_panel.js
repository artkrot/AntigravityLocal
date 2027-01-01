/** Workspace browser, capabilities/bundles, ComfyUI status, attachments, @files, and git diff. */

import {
  browseWorkspace,
  deleteCapabilityBundle,
  fetchCapabilityBundles,
  fetchComfyUiStatus,
  fetchGitDiff,
  fetchGitStatus,
  fetchRecentWorkspaces,
  fetchCheckpoints,
  fetchWorkspaceCapabilities,
  fetchWorkspaceFiles,
  fetchWorkspaceMemory,
  indexWorkspaceRag,
  restoreCheckpoint,
  revertGitFile,
  startComfyUi,
  validateWorkspace,
} from './api.js';
import { compareAlpha, els, setStatus, state } from './state.js';

export function isComfyUiMcpEnabled() {
  for (const name of state.enabledMcpServers) {
    if (String(name).toLowerCase() === "comfyui") return true;
  }
  return false;
}

export async function syncComfyUiStatus() {
  const enabled = isComfyUiMcpEnabled();
  if (!enabled) {
    els.comfyuiStatusRow?.classList.add("hidden");
    els.comfyuiBanner?.classList.add("hidden");
    return;
  }
  els.comfyuiStatusRow?.classList.remove("hidden");
  if (els.comfyuiStatusBadge) {
    els.comfyuiStatusBadge.textContent = "ComfyUI: checking…";
    els.comfyuiStatusBadge.className = "comfyui-status-pill";
  }
  try {
    const status = await fetchComfyUiStatus();
    if (status.online) {
      if (els.comfyuiStatusBadge) {
        els.comfyuiStatusBadge.textContent = "ComfyUI: online";
        els.comfyuiStatusBadge.className = "comfyui-status-pill online";
      }
      els.sidebarStartComfyuiBtn?.classList.add("hidden");
      els.comfyuiBanner?.classList.add("hidden");
      return;
    }
    if (els.comfyuiStatusBadge) {
      els.comfyuiStatusBadge.textContent = "ComfyUI: offline";
      els.comfyuiStatusBadge.className = "comfyui-status-pill offline";
    }
    els.sidebarStartComfyuiBtn?.classList.toggle("hidden", !status.can_autostart);
    if (!state.comfyuiBannerDismissed && els.comfyuiBanner) {
      els.comfyuiBannerText.textContent = status.can_autostart
        ? `ComfyUI is offline at ${status.url}. Start ComfyUI now?`
        : `ComfyUI is offline at ${status.url}. Start ComfyUI manually or configure its folder in Settings.`;
      els.startComfyuiBtn?.classList.toggle("hidden", !status.can_autostart);
      els.comfyuiBanner.classList.remove("hidden");
    }
  } catch {
    if (els.comfyuiStatusBadge) {
      els.comfyuiStatusBadge.textContent = "ComfyUI: unknown";
      els.comfyuiStatusBadge.className = "comfyui-status-pill";
    }
  }
}

export async function handleStartComfyUi() {
  if (els.startComfyuiBtn) els.startComfyuiBtn.disabled = true;
  if (els.sidebarStartComfyuiBtn) els.sidebarStartComfyuiBtn.disabled = true;
  if (els.comfyuiBannerText) {
    els.comfyuiBannerText.textContent = "Starting ComfyUI…";
  }
  try {
    const res = await startComfyUi();
    setStatus(res.message || "ComfyUI start requested.");
    if (els.comfyuiBannerText) {
      els.comfyuiBannerText.textContent = res.message || "ComfyUI start requested.";
    }
    await syncComfyUiStatus();
  } catch (err) {
    setStatus(err.message);
    if (els.comfyuiBannerText) els.comfyuiBannerText.textContent = err.message;
  } finally {
    if (els.startComfyuiBtn) els.startComfyuiBtn.disabled = false;
    if (els.sidebarStartComfyuiBtn) els.sidebarStartComfyuiBtn.disabled = false;
  }
}

export function applyCapabilityBundle(bundle) {
  if (!bundle) return;
  state.enabledSkills.clear();
  state.enabledMcpServers.clear();

  const skillTargets = new Set(
    (bundle.skills || []).map((s) => String(s).trim().toLowerCase()).filter(Boolean)
  );
  for (const s of state.skills) {
    if (
      skillTargets.has(String(s.name).toLowerCase()) ||
      skillTargets.has(String(s.path).toLowerCase())
    ) {
      state.enabledSkills.add(s.path);
    }
  }

  const mcpTargets = new Set(
    (bundle.mcp_servers || []).map((m) => String(m).trim().toLowerCase()).filter(Boolean)
  );
  for (const m of state.mcpServers) {
    if (mcpTargets.has(String(m.name).toLowerCase())) {
      state.enabledMcpServers.add(m.name);
    }
  }

  renderCapabilities();
  syncComfyUiStatus();
  setStatus(`Applied bundle: ${bundle.name}`);
}

export function renderCapabilityBundles() {
  if (!els.capBundlesBar) return;
  els.capBundlesBar.innerHTML = "";
  const sortedBundles = [...state.capabilityBundles].sort((a, b) =>
    compareAlpha(a.name, b.name)
  );
  for (const b of sortedBundles) {
    const wrap = document.createElement("span");
    wrap.className = "cap-bundle-pill-wrap";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "cap-bundle-pill";
    btn.textContent = b.name;
    btn.title = b.description || `${(b.skills || []).length} skills, ${(b.mcp_servers || []).length} MCP`;
    btn.addEventListener("click", () => applyCapabilityBundle(b));
    wrap.appendChild(btn);

    if (!b.builtin) {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "cap-bundle-del";
      delBtn.textContent = "×";
      delBtn.title = `Delete bundle "${b.name}"`;
      delBtn.addEventListener("click", async (e) => {
        e.stopPropagation();
        try {
          await deleteCapabilityBundle(b.id);
          await refreshCapabilityBundles();
        } catch (err) {
          setStatus(err.message);
        }
      });
      wrap.appendChild(delBtn);
    }

    els.capBundlesBar.appendChild(wrap);
  }
}

export async function refreshCapabilityBundles() {
  try {
    const data = await fetchCapabilityBundles();
    state.capabilityBundles = data.bundles || [];
    renderCapabilityBundles();
  } catch {
    // Non-fatal
  }
}

export function filterAndSortCapabilities(
  items,
  { query, getName, getFallbackText, isChecked }
) {
  const tokens = String(query || "")
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean);

  let matched = items;
  if (tokens.length > 0) {
    const byName = items.filter((item) => {
      const name = String(getName(item) || "").toLowerCase();
      const normalized = name.replace(/[-_]+/g, " ");
      return tokens.every(
        (tok) => name.includes(tok) || normalized.includes(tok)
      );
    });
    if (byName.length > 0) {
      matched = byName;
    } else {
      matched = items.filter((item) => {
        const haystack = `${getName(item) || ""} ${getFallbackText(item) || ""}`.toLowerCase();
        return tokens.every((tok) => haystack.includes(tok));
      });
    }
  }

  return [...matched].sort((a, b) => {
    const checkedDiff = Number(Boolean(isChecked(b))) - Number(Boolean(isChecked(a)));
    if (checkedDiff !== 0) return checkedDiff;
    return compareAlpha(getName(a), getName(b));
  });
}

export function renderCapabilities() {
  const liveQuery = els.capSearch ? els.capSearch.value : state.capabilitySearch;
  state.capabilitySearch = liveQuery;

  els.skillsList.innerHTML = "";
  const filteredSkills = filterAndSortCapabilities(state.skills, {
    query: liveQuery,
    getName: (s) => s.name,
    getFallbackText: (s) => `${s.description || ""} ${s.path || ""}`,
    isChecked: (s) => state.enabledSkills.has(s.path),
  });
  if (!state.skills.length) {
    els.skillsList.innerHTML = `<span class="muted small">No skills found</span>`;
  } else if (!filteredSkills.length) {
    els.skillsList.innerHTML = `<span class="muted small">No matching skills</span>`;
  } else {
    for (const s of filteredSkills) {
      const checked = state.enabledSkills.has(s.path);
      const label = document.createElement("label");
      label.className = checked ? "cap-item cap-item-checked" : "cap-item";
      label.title = s.description || s.path;
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = checked;
      cb.addEventListener("change", () => {
        if (cb.checked) state.enabledSkills.add(s.path);
        else state.enabledSkills.delete(s.path);
        renderCapabilities();
      });
      const span = document.createElement("span");
      span.textContent = s.name;
      label.append(cb, span);
      els.skillsList.appendChild(label);
    }
  }

  els.mcpList.innerHTML = "";
  const filteredMcp = filterAndSortCapabilities(state.mcpServers, {
    query: liveQuery,
    getName: (m) => m.name,
    getFallbackText: (m) => m.detail || "",
    isChecked: (m) => state.enabledMcpServers.has(m.name),
  });
  if (!state.mcpServers.length) {
    els.mcpList.innerHTML = `<span class="muted small">No MCP servers configured</span>`;
  } else if (!filteredMcp.length) {
    els.mcpList.innerHTML = `<span class="muted small">No matching MCP servers</span>`;
  } else {
    for (const m of filteredMcp) {
      const checked = state.enabledMcpServers.has(m.name);
      const label = document.createElement("label");
      label.className = checked ? "cap-item cap-item-checked" : "cap-item";
      label.title = `${m.transport}: ${m.detail}`;
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = checked;
      cb.addEventListener("change", () => {
        if (cb.checked) state.enabledMcpServers.add(m.name);
        else state.enabledMcpServers.delete(m.name);
        renderCapabilities();
        syncComfyUiStatus();
      });
      const span = document.createElement("span");
      span.textContent = `${m.name} (${m.transport})`;
      label.append(cb, span);
      els.mcpList.appendChild(label);
    }
  }
}

export function renderRecentWorkspaces() {
  if (!els.recentWorkspacesSelect) return;
  const current = els.workspaceInput.value.trim();
  els.recentWorkspacesSelect.innerHTML = "";
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = state.recentWorkspaces.length
    ? "Recent workspaces…"
    : "No recent workspaces";
  els.recentWorkspacesSelect.appendChild(placeholder);

  for (const item of state.recentWorkspaces) {
    const opt = document.createElement("option");
    opt.value = item.path;
    opt.textContent = item.exists ? `${item.name} — ${item.path}` : `${item.name} (missing)`;
    if (current && item.path.toLowerCase() === current.toLowerCase()) {
      opt.selected = true;
    }
    els.recentWorkspacesSelect.appendChild(opt);
  }
}

export async function refreshRecentWorkspaces() {
  try {
    const data = await fetchRecentWorkspaces();
    state.recentWorkspaces = data.recent || [];
    renderRecentWorkspaces();
  } catch {
    // Non-fatal
  }
}

export async function setWorkspacePath(newPath) {
  const cleaned = (newPath || "").trim();
  els.workspaceInput.value = cleaned;
  localStorage.setItem("agl_workspace", cleaned);
  await refreshCapabilities();
}

export async function loadFolderBrowser(path = "") {
  els.fbError.textContent = "";
  try {
    const data = await browseWorkspace(path);
    state.fbCurrentPath = data.current_path || "";
    state.fbParentPath = data.parent_path;
    els.fbCurrentPath.value = state.fbCurrentPath || "This PC / Roots";
    els.fbUpBtn.disabled = data.parent_path === null || data.parent_path === undefined;
    els.fbSelectBtn.disabled = !state.fbCurrentPath;

    els.fbRoots.innerHTML = "";
    for (const r of data.roots || []) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn small-btn";
      btn.textContent = r.name;
      btn.addEventListener("click", () => loadFolderBrowser(r.path));
      els.fbRoots.appendChild(btn);
    }

    els.fbEntries.innerHTML = "";
    if (!data.entries || !data.entries.length) {
      const empty = document.createElement("div");
      empty.className = "muted small fb-empty";
      empty.textContent = "No subdirectories";
      els.fbEntries.appendChild(empty);
      return;
    }

    for (const entry of data.entries) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "fb-entry";
      const label = document.createElement("span");
      label.textContent = `📁 ${entry.name}`;
      row.appendChild(label);
      if (entry.is_git) {
        const tag = document.createElement("span");
        tag.className = "git-tag";
        tag.textContent = "git";
        row.appendChild(tag);
      }
      row.addEventListener("click", () => loadFolderBrowser(entry.path));
      els.fbEntries.appendChild(row);
    }
  } catch (err) {
    els.fbError.textContent = err.message;
  }
}

export function renderAttachmentBar() {
  if (!els.attachmentBar) return;
  els.attachmentBar.innerHTML = "";
  if (!state.pendingAttachments.length) {
    els.attachmentBar.classList.add("hidden");
    return;
  }
  els.attachmentBar.classList.remove("hidden");

  state.pendingAttachments.forEach((att, idx) => {
    const chip = document.createElement("div");
    chip.className = "attachment-chip";

    if (att.kind === "image" && att.previewUrl) {
      const img = document.createElement("img");
      img.className = "attachment-thumb";
      img.src = att.previewUrl;
      img.alt = att.name;
      chip.appendChild(img);
    } else {
      const icon = document.createElement("span");
      icon.textContent = att.kind === "image" ? "🖼" : "📄";
      chip.appendChild(icon);
    }

    const nameEl = document.createElement("span");
    nameEl.className = "attachment-name";
    nameEl.textContent = att.path || att.name;
    nameEl.title = att.path || att.name;

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "attachment-remove";
    removeBtn.textContent = "×";
    removeBtn.title = "Remove attachment";
    removeBtn.addEventListener("click", () => {
      state.pendingAttachments.splice(idx, 1);
      renderAttachmentBar();
    });

    chip.append(nameEl, removeBtn);
    els.attachmentBar.appendChild(chip);
  });
}

export function addFileAttachment(file) {
  if (!file) return;
  const reader = new FileReader();
  if (file.type && file.type.startsWith("image/")) {
    reader.onload = () => {
      const dataUrl = String(reader.result || "");
      const commaIdx = dataUrl.indexOf(",");
      const b64 = commaIdx >= 0 ? dataUrl.slice(commaIdx + 1) : dataUrl;
      state.pendingAttachments.push({
        kind: "image",
        name: file.name || "pasted-image.png",
        mime_type: file.type || "image/png",
        data_base64: b64,
        previewUrl: dataUrl,
      });
      renderAttachmentBar();
    };
    reader.readAsDataURL(file);
  } else {
    reader.onload = () => {
      state.pendingAttachments.push({
        kind: "file",
        name: file.name || "file.txt",
        mime_type: file.type || "text/plain",
        content: String(reader.result || ""),
      });
      renderAttachmentBar();
    };
    reader.readAsText(file);
  }
}

export function addWorkspaceFileAttachment(relPath, name) {
  const already = state.pendingAttachments.some(
    (a) => a.kind === "file" && a.path === relPath
  );
  if (!already) {
    state.pendingAttachments.push({
      kind: "file",
      name: name || relPath,
      mime_type: "text/plain",
      path: relPath,
    });
    renderAttachmentBar();
  }
}

export function closeAtMenu() {
  state.atMenuFiles = [];
  state.atMenuIndex = 0;
  state.atTokenRange = null;
  if (els.atFileMenu) {
    els.atFileMenu.classList.add("hidden");
    els.atFileMenu.innerHTML = "";
  }
}

export function renderAtMenu() {
  if (!els.atFileMenu) return;
  if (!state.atMenuFiles.length) {
    closeAtMenu();
    return;
  }
  els.atFileMenu.innerHTML = "";
  state.atMenuFiles.forEach((f, idx) => {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "at-file-item" + (idx === state.atMenuIndex ? " active" : "");
    item.setAttribute("role", "option");

    const pathSpan = document.createElement("span");
    pathSpan.className = "at-file-path";
    pathSpan.textContent = `@${f.path}`;

    const sizeSpan = document.createElement("span");
    sizeSpan.className = "muted small";
    sizeSpan.textContent = f.size >= 1024 ? `${(f.size / 1024).toFixed(1)} KB` : `${f.size} B`;

    item.append(pathSpan, sizeSpan);
    item.addEventListener("mousedown", (e) => {
      e.preventDefault();
      selectAtMenuFile(f);
    });
    els.atFileMenu.appendChild(item);
  });
  els.atFileMenu.classList.remove("hidden");
}

export function selectAtMenuFile(fileEntry) {
  if (!fileEntry || !state.atTokenRange) return;
  const { start, end } = state.atTokenRange;
  const val = els.promptInput.value;
  const replacement = `@${fileEntry.path} `;
  els.promptInput.value = val.slice(0, start) + replacement + val.slice(end);
  const nextCaret = start + replacement.length;
  els.promptInput.setSelectionRange(nextCaret, nextCaret);
  addWorkspaceFileAttachment(fileEntry.path, fileEntry.name);
  closeAtMenu();
  els.promptInput.focus();
}

let atSearchTimer = null;
export function handleAtFileInput() {
  const ws = els.workspaceInput.value.trim();
  if (!ws) {
    closeAtMenu();
    return;
  }
  const caret = els.promptInput.selectionStart ?? els.promptInput.value.length;
  const before = els.promptInput.value.slice(0, caret);
  const match = before.match(/(?:^|\s)@([^\s]*)$/);
  if (!match) {
    closeAtMenu();
    return;
  }
  const query = match[1];
  const atStart = before.lastIndexOf("@");
  state.atTokenRange = { start: atStart, end: caret };

  clearTimeout(atSearchTimer);
  atSearchTimer = setTimeout(async () => {
    const data = await fetchWorkspaceFiles(ws, query, 12);
    state.atMenuFiles = data.files || [];
    state.atMenuIndex = 0;
    renderAtMenu();
  }, 80);
}

export function renderGitChanges() {
  if (!els.gitChangesList || !els.gitBranchBadge) return;
  const { is_git_repo, branch, files } = state.gitStatus;

  if (!is_git_repo) {
    els.gitBranchBadge.classList.add("hidden");
    els.gitChangesList.innerHTML = `<span class="muted small">Not a Git repository</span>`;
    return;
  }

  els.gitBranchBadge.textContent = branch || "HEAD";
  els.gitBranchBadge.classList.remove("hidden");

  els.gitChangesList.innerHTML = "";
  if (!files || !files.length) {
    els.gitChangesList.innerHTML = `<span class="muted small">Working tree clean</span>`;
    return;
  }

  for (const f of files) {
    const row = document.createElement("div");
    row.className = "git-file-row";

    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "git-file-btn";
    openBtn.title = `View diff for ${f.path}`;

    const badge = document.createElement("span");
    badge.className = `git-status-badge status-${f.status === "??" ? "U" : f.status}`;
    badge.textContent = f.status;

    const pathSpan = document.createElement("span");
    pathSpan.className = "git-file-path";
    pathSpan.textContent = f.path;

    openBtn.append(badge, pathSpan);
    if (f.additions || f.deletions) {
      const stats = document.createElement("span");
      stats.className = "git-stats";
      stats.textContent = `+${f.additions}/-${f.deletions}`;
      openBtn.appendChild(stats);
    }
    openBtn.addEventListener("click", () => openGitDiffModal(f.path));

    const revertBtn = document.createElement("button");
    revertBtn.type = "button";
    revertBtn.className = "git-revert-btn";
    revertBtn.title = `Revert ${f.path}`;
    revertBtn.textContent = "↩";
    revertBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      handleRevertFile(f.path);
    });

    row.append(openBtn, revertBtn);
    els.gitChangesList.appendChild(row);
  }
}

export async function refreshGitChanges() {
  const ws = els.workspaceInput.value.trim();
  if (!ws) {
    state.gitStatus = { is_git_repo: false, branch: null, files: [] };
    renderGitChanges();
    return;
  }
  try {
    state.gitStatus = await fetchGitStatus(ws);
    renderGitChanges();
  } catch {
    state.gitStatus = { is_git_repo: false, branch: null, files: [] };
    renderGitChanges();
  }
}

export async function openGitDiffModal(relPath) {
  const ws = els.workspaceInput.value.trim();
  if (!ws) return;
  try {
    const data = await fetchGitDiff(ws, relPath);
    state.activeDiffPath = data.path;
    els.diffFilePath.textContent = data.path;
    els.diffStatusPill.textContent = data.status;
    els.diffStatusPill.className = `git-status-badge status-${data.status === "??" ? "U" : data.status}`;
    els.diffContent.innerHTML = "";

    if (data.is_binary) {
      els.diffContent.innerHTML = `<div class="muted small diff-empty">Binary file — diff preview unavailable.</div>`;
    } else if (!data.diff) {
      els.diffContent.innerHTML = `<div class="muted small diff-empty">No textual diff available.</div>`;
    } else {
      const frag = document.createDocumentFragment();
      for (const line of data.diff.split("\n")) {
        const div = document.createElement("div");
        div.className = "diff-line";
        if (line.startsWith("+") && !line.startsWith("+++")) div.classList.add("diff-add");
        else if (line.startsWith("-") && !line.startsWith("---")) div.classList.add("diff-del");
        else if (line.startsWith("@@")) div.classList.add("diff-hunk");
        else if (
          line.startsWith("diff ") ||
          line.startsWith("index ") ||
          line.startsWith("---") ||
          line.startsWith("+++")
        ) {
          div.classList.add("diff-meta");
        }
        div.textContent = line || " ";
        frag.appendChild(div);
      }
      els.diffContent.appendChild(frag);
    }

    els.diffModal.classList.remove("hidden");
  } catch (err) {
    setStatus(err.message);
  }
}

export function renderCheckpoints() {
  if (!els.checkpointsList) return;
  els.checkpointsList.innerHTML = "";
  const items = state.checkpoints || [];
  if (!items.length) {
    els.checkpointsList.innerHTML = `<p class="muted small">No edit checkpoints in this session.</p>`;
    return;
  }
  for (const cp of items.slice(0, 12)) {
    const row = document.createElement("div");
    row.className = "checkpoint-row";
    const info = document.createElement("span");
    info.className = "checkpoint-path";
    info.title = `${cp.path} (${cp.tool_name})`;
    info.textContent = `${cp.path}${cp.restored ? " [Restored]" : ""}`;

    const undoBtn = document.createElement("button");
    undoBtn.type = "button";
    undoBtn.className = "btn small-btn";
    undoBtn.textContent = "Undo";
    undoBtn.disabled = Boolean(cp.restored);
    undoBtn.addEventListener("click", async () => {
      undoBtn.disabled = true;
      try {
        await restoreCheckpoint(state.sessionId, cp.id);
        setStatus(`Restored ${cp.path}`);
        await Promise.all([refreshCheckpoints(), refreshGitChanges()]);
      } catch (err) {
        setStatus(err.message);
        undoBtn.disabled = false;
      }
    });
    row.append(info, undoBtn);
    els.checkpointsList.appendChild(row);
  }
}

export async function refreshCheckpoints() {
  if (!state.sessionId) return;
  try {
    const data = await fetchCheckpoints(state.sessionId);
    state.checkpoints = data.checkpoints || [];
    renderCheckpoints();
  } catch {
    // Non-fatal
  }
}

export async function handleRevertFile(relPath) {
  const ws = els.workspaceInput.value.trim();
  if (!ws || !relPath) return;
  if (!window.confirm(`Revert changes to "${relPath}"? This cannot be undone.`)) return;
  try {
    await revertGitFile(ws, relPath);
    if (state.activeDiffPath === relPath) {
      els.diffModal.classList.add("hidden");
      state.activeDiffPath = null;
    }
    await Promise.all([refreshGitChanges(), refreshWorkspaceMemory()]);
    setStatus(`Reverted ${relPath}`);
  } catch (err) {
    setStatus(err.message);
  }
}

export function renderCheckpoints() {
  if (!els.checkpointsList) return;
  els.checkpointsList.innerHTML = "";
  const items = state.checkpoints || [];
  if (!items.length) {
    els.checkpointsList.innerHTML = `<p class="muted small">No edit checkpoints in this session.</p>`;
    return;
  }
  for (const cp of items.slice(0, 12)) {
    const row = document.createElement("div");
    row.className = "checkpoint-row";
    const info = document.createElement("span");
    info.className = "checkpoint-path";
    info.title = `${cp.path} (${cp.tool_name})`;
    info.textContent = `${cp.path}${cp.restored ? " [Restored]" : ""}`;

    const undoBtn = document.createElement("button");
    undoBtn.type = "button";
    undoBtn.className = "btn small-btn";
    undoBtn.textContent = "Undo";
    undoBtn.disabled = Boolean(cp.restored);
    undoBtn.addEventListener("click", async () => {
      undoBtn.disabled = true;
      try {
        await restoreCheckpoint(state.sessionId, cp.id);
        setStatus(`Restored ${cp.path}`);
        await Promise.all([refreshCheckpoints(), refreshGitChanges()]);
      } catch (err) {
        setStatus(err.message);
        undoBtn.disabled = false;
      }
    });
    row.append(info, undoBtn);
    els.checkpointsList.appendChild(row);
  }
}

export async function refreshCheckpoints() {
  if (!state.sessionId) return;
  try {
    const data = await fetchCheckpoints(state.sessionId);
    state.checkpoints = data.checkpoints || [];
    renderCheckpoints();
  } catch {
    // Non-fatal
  }
}

export async function refreshWorkspaceMemory() {
  const ws = els.workspaceInput.value.trim();
  if (!els.workspaceMemoryStatus) return;
  if (!ws) {
    els.workspaceMemoryStatus.textContent = "";
    return;
  }
  try {
    const mem = await fetchWorkspaceMemory(ws);
    const sources = mem.sources || [];
    els.workspaceMemoryStatus.textContent = sources.length
      ? `Memory: ${sources.map((s) => s.path).join(", ")}`
      : "Memory: no AGENTS.md or rules found";
  } catch {
    els.workspaceMemoryStatus.textContent = "";
  }
}

export async function handleIndexWorkspaceRag() {
  const ws = els.workspaceInput.value.trim();
  if (!ws) {
    setStatus("Set a workspace folder before indexing RAG.");
    return;
  }
  if (els.indexRagBtn) els.indexRagBtn.disabled = true;
  setStatus("Indexing workspace for local RAG…");
  try {
    const res = await indexWorkspaceRag(ws);
    setStatus(`Indexed ${res.total_chunks} chunks (${res.backend})`);
  } catch (err) {
    setStatus(err.message);
  } finally {
    if (els.indexRagBtn) els.indexRagBtn.disabled = false;
  }
}

export async function refreshCapabilities() {
  const ws = els.workspaceInput.value.trim();
  if (ws) {
    const check = await validateWorkspace(ws);
    els.workspaceStatus.textContent = check.valid ? "Valid directory" : (check.error || "Invalid path");
    if (Array.isArray(check.recent)) {
      state.recentWorkspaces = check.recent;
      renderRecentWorkspaces();
    }
  } else {
    els.workspaceStatus.textContent = "";
  }
  try {
    const caps = await fetchWorkspaceCapabilities(ws);
    state.skills = caps.skills || [];
    state.mcpServers = caps.mcp_servers || [];
    renderCapabilities();
  } catch (err) {
    setStatus(err.message);
  }
  await Promise.all([refreshGitChanges(), refreshWorkspaceMemory()]);
}
