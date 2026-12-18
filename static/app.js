(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const state = {
    sid: null,
    doc: null,
    palette: [],
    selection: new Set(),
    background: null,
    repetitions: [],
    cornerData: null,
    mode: 'compare',
    anyMode: 'compare',
    bgEdit: false,
    view: { zoom: 1, panX: 0, panY: 0 },
    split: 50,
    busy: false,
    drag: null,
    bgStroke: null,
    lastFile: null,
    tuneProfiles: {},
    tuneCustomized: false,
  };

  const els = {
    viewport: $('#viewport'),
    stage: $('#stage'),
    sourceImg: $('#source-img'),
    svgLayer: $('#svg-layer'),
    cutoutImg: $('#cutout-img'),
    bgCanvas: $('#bg-canvas'),
    divider: $('#compare-divider'),
    welcome: $('#welcome'),
    progress: $('#progress-panel'),
    progressStage: $('#progress-stage'),
    progressCount: $('#progress-count'),
    progressFill: $('#progress-fill'),
    streamPreview: $('#stream-preview'),
    modeBadge: $('#mode-badge'),
    zoomReadout: $('#zoom-readout'),
    status: $('#status-message'),
    selectionReadout: $('#selection-readout'),
    paletteList: $('#palette-list'),
    paletteCount: $('#palette-count'),
    leftLayersList: $('#left-layers-list'),
    regionList: $('#region-list'),
    regionCount: $('#region-count'),
    regionInfo: $('#region-info'),
    cornerList: $('#corner-list'),
    cornerSummary: $('#corner-summary'),
    bgInfo: $('#bg-info'),
    repetitionList: $('#repetition-list'),
    toast: $('#toast'),
    fileInput: $('#file-input'),
    undoBtn: $('#undo-btn'),
    redoBtn: $('#redo-btn'),
    exportBtn: $('#export-btn'),
    eraseBgBtn: $('#erase-bg-btn'),
  };

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  let toastTimer = null;
  function showToast(msg, isError = false) {
    els.toast.textContent = msg;
    els.toast.classList.toggle('error', isError);
    els.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { els.toast.hidden = true; }, isError ? 6000 : 3200);
  }
  function setStatus(msg, isError = false) {
    els.status.textContent = msg;
    if (isError) showToast(msg, true);
  }

  function fmtSize(n) {
    if (n == null) return '';
    return Math.abs(n - Math.round(n)) < 0.01 ? String(Math.round(n)) : n.toFixed(1);
  }

  async function apiGet(path) {
    const res = await fetch(`/api/sessions/${state.sid}${path}`);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
    return data;
  }

  async function apiPost(path, body = {}) {
    if (!state.sid) throw new Error('No active editing session.');
    const res = await fetch(`/api/sessions/${state.sid}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
    return data;
  }

  async function mutate(path, body = {}, successMsg = '') {
    try {
      const data = await apiPost(path, body);
      if (data.state) onState(data.state);
      if (data.result !== undefined && !data.state) {
        if (data.background) updateBackground(data.background);
      }
      if (successMsg) setStatus(successMsg);
      return data;
    } catch (err) {
      setStatus(err.message || String(err), true);
      return null;
    }
  }

  function onState(snap) {
    const prevVersion = state.doc ? state.doc.version : -1;
    state.doc = {
      width: snap.width,
      height: snap.height,
      version: snap.version,
      can_undo: snap.can_undo,
      can_redo: snap.can_redo,
      regions: snap.regions || [],
      defs: snap.defs || '',
    };
    state.palette = snap.palette || state.palette || [];
    state.selection = new Set(snap.selection || []);
    state.repetitions = snap.repetitions || [];
    if (snap.background) state.background = snap.background;
    if (snap.version !== prevVersion) state.cornerData = null;
    if (state.sid && snap.source_url) {
      if (!els.sourceImg.src || !els.sourceImg.src.includes(`/api/sessions/${state.sid}/source`)) {
        els.sourceImg.src = snap.source_url;
      }
    }
    if (snap.session_id) state.sid = snap.session_id;
    renderAll();
  }

  function updateBackground(bg) {
    state.background = bg;
    updateCutout();
    renderBackgroundInfo();
    updateCanvasSize();
  }

  function renderAll() {
    if (!state.doc) return;
    els.stage.hidden = false;
    els.stage.style.width = `${state.doc.width}px`;
    els.stage.style.height = `${state.doc.height}px`;
    renderSvg();
    renderPalette();
    renderRegions();
    renderCornerPanel();
    renderBackgroundInfo();
    renderRepetitions();
    renderInspector();
    updateToolbar();
    updateViewportMode();
  }

  // --- SVG rendering -------------------------------------------------------
  function renderSvg() {
    if (!state.doc) { els.svgLayer.innerHTML = ''; return; }
    const { width, height, regions, defs } = state.doc;
    const outlines = state.mode === 'outlines';
    const parts = [];
    parts.push(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}">`);
    if (defs) parts.push(defs);
    if (!outlines) {
      // apply paint order exactly as document order: bottom first
      for (const r of regions) {
        if (!r.visible) continue;
        const selected = state.selection.has(r.id);
        const attrs = [];
        attrs.push(`d="${esc(r.d)}"`);
        attrs.push(`data-rid="${esc(r.id)}"`);
        attrs.push(`fill="${esc(r.fill || '#000000')}"`);
        attrs.push(`fill-opacity="${esc(r.fill_opacity)}"`);
        attrs.push(`fill-rule="${esc(r.fill_rule || 'evenodd')}"`);
        if (r.stroke && r.stroke_width > 0) {
          attrs.push(`stroke="${esc(r.stroke)}" stroke-width="${esc(r.stroke_width)}" stroke-opacity="${esc(r.stroke_opacity)}"`);
        }
        attrs.push(`class="${selected ? 'selected' : ''}"`);
        parts.push(`<path ${attrs.join(' ')}></path>`);
      }
    } else {
      for (const r of regions) {
        if (!r.visible) continue;
        const selected = state.selection.has(r.id);
        parts.push(`<path d="${esc(r.d)}" data-rid="${esc(r.id)}" fill="none" class="${selected ? 'selected' : ''}"></path>`);
      }
    }
    parts.push('</svg>');
    els.svgLayer.innerHTML = parts.join('');
  }

  // --- Palette -------------------------------------------------------------
  function renderPalette() {
    const entries = state.palette || [];
    els.paletteCount.textContent = String(entries.filter(e => !e.is_gradient).length);
    if (!entries.length) {
      els.paletteList.innerHTML = '<p class="empty-note">No solid colors detected.</p>';
      return;
    }
    const selectedColors = new Set();
    for (const r of state.doc.regions) {
      if (state.selection.has(r.id)) selectedColors.add((r.fill || '').toLowerCase());
    }
    els.paletteList.innerHTML = entries.map(e => {
      const active = selectedColors.has(String(e.color).toLowerCase()) ? 'active' : '';
      if (e.is_gradient) {
        return `<div class="palette-row" data-color="gradient">
          <span class="swatch" style="background:linear-gradient(135deg,#6d4bd8,#f8df88)"></span>
          <div class="palette-meta"><div class="palette-sub">${e.count} region${e.count === 1 ? '' : 's'}</div></div>
        </div>`;
      }
      return `<div class="palette-row ${active}" data-color="${esc(e.color)}">
        <label class="swatch-picker" title="Click or hover to change color">
          <span class="swatch" style="background:${esc(e.color)}"></span>
          <input type="color" value="${esc(e.color)}" aria-label="Change color" />
        </label>
        <div class="palette-meta">
          <div class="palette-sub">${e.count} region${e.count === 1 ? '' : 's'} · ${Math.round(e.area || 0)} px²</div>
        </div>
      </div>`;
    }).join('');
    $$('.palette-row', els.paletteList).forEach(row => {
      const color = row.dataset.color;
      if (color === 'gradient') return;
      row.addEventListener('click', async (ev) => {
        if (ev.target.closest('.swatch-picker')) return;
        const data = await mutate('/palette/select', { color });
        if (data) setStatus(`Selected ${data.result.region_ids.length} region(s).`);
      });
      const input = $('input[type=color]', row);
      const swatch = $('.swatch', row);
      if (input) {
        input.addEventListener('click', ev => ev.stopPropagation());
        input.addEventListener('input', () => {
          if (swatch) swatch.style.background = input.value;
        });
        input.addEventListener('change', async () => {
          const newColor = input.value;
          if (newColor.toLowerCase() !== color.toLowerCase()) {
            await mutate('/palette/recolor', { color, new_color: newColor }, 'Updated palette color.');
          }
        });
      }
    });
  }

  // --- Layers (Regions) ----------------------------------------------------
  function bindLayerRowEvents(container) {
    $$('.region-row', container).forEach(row => {
      const rid = row.dataset.rid;
      row.addEventListener('click', ev => selectRegions([rid], ev.shiftKey ? 'toggle' : 'replace'));
      row.addEventListener('mouseenter', () => {
        const pathEl = $(`#svg-layer [data-rid="${CSS.escape(rid)}"]`);
        if (pathEl) pathEl.classList.add('selected');
      });
      row.addEventListener('mouseleave', () => {
        const pathEl = $(`#svg-layer [data-rid="${CSS.escape(rid)}"]`);
        if (pathEl && !state.selection.has(rid)) pathEl.classList.remove('selected');
      });
    });
  }

  function renderRegions() {
    if (!state.doc) return;
    const regions = state.doc.regions;
    els.regionCount.textContent = String(regions.length);
    if (!regions.length) {
      const emptyHtml = '<p class="empty-note">No layers in this document.</p>';
      els.regionList.innerHTML = emptyHtml;
      if (els.leftLayersList) els.leftLayersList.innerHTML = emptyHtml;
    } else {
      const total = regions.length;
      const ordered = regions.slice().reverse();
      const docW = state.doc.width || 100;
      const docH = state.doc.height || 100;
      const html = ordered.map((r, i) => {
        const isGrad = String(r.fill || '').toLowerCase().startsWith('url(');
        const bb = Array.isArray(r.bbox) && r.bbox.length === 4 ? r.bbox : [0, 0, docW, docH];
        const pad = Math.max(2, Math.max(bb[2] - bb[0], bb[3] - bb[1]) * 0.12);
        const vx = (bb[0] - pad).toFixed(1);
        const vy = (bb[1] - pad).toFixed(1);
        const vw = Math.max(4, bb[2] - bb[0] + pad * 2).toFixed(1);
        const vh = Math.max(4, bb[3] - bb[1] + pad * 2).toFixed(1);
        const thumbFill = isGrad ? '#6d4bd8' : esc(r.fill || '#000');
        const fillRule = r.fill_rule ? ` fill-rule="${esc(r.fill_rule)}"` : '';
        return `
        <div class="region-row ${state.selection.has(r.id) ? 'selected' : ''}" data-rid="${esc(r.id)}">
          <div class="layer-thumb">
            <svg xmlns="http://www.w3.org/2000/svg" viewBox="${vx} ${vy} ${vw} ${vh}">
              <path d="${esc(r.d || '')}" fill="${thumbFill}"${fillRule}/>
            </svg>
          </div>
          <div class="layer-meta">
            <span class="rid">Layer ${total - i}</span>
            <span class="rmeta">${fmtSize(r.area)} px²${r.holes ? ` · ${r.holes}h` : ''}${r.primitive ? ' · prim' : ''}${isGrad ? ' · grad' : ''}</span>
          </div>
        </div>`;
      }).join('');
      els.regionList.innerHTML = html;
      bindLayerRowEvents(els.regionList);
      if (els.leftLayersList) {
        els.leftLayersList.innerHTML = html;
        bindLayerRowEvents(els.leftLayersList);
      }
    }
    renderRegionInfo();
    updateToolbar();
  }

  function renderRegionInfo() {
    if (!state.doc || state.selection.size === 0) {
      els.regionInfo.innerHTML = '<p class="empty-note">Click a region on the canvas or in the Regions list.</p>';
      return;
    }
    const selected = state.doc.regions.filter(r => state.selection.has(r.id));
    if (selected.length === 1) {
      const r = selected[0];
      els.regionInfo.innerHTML = `<strong>${esc(r.id)}</strong><br>Area ${fmtSize(r.area)} px² · ${r.subpath_count || 0} subpath(s) · ${r.holes || 0} hole(s)<br>BBox [${(r.bbox || []).map(fmtSize).join(', ')}]<br>Fill ${esc(r.fill)}${r.primitive ? `<br>Primitive: ${esc(r.primitive.type)}` : ''}`;
      if (document.activeElement !== $('#region-fill')) $('#region-fill').value = r.fill && r.fill.startsWith('#') ? r.fill : '#000000';
      if (document.activeElement !== $('#region-opacity')) $('#region-opacity').value = String(r.fill_opacity ?? 1);
      if (document.activeElement !== $('#region-stroke-width')) $('#region-stroke-width').value = String(r.stroke_width ?? 0);
      if (r.stroke && r.stroke.startsWith('#') && document.activeElement !== $('#region-stroke-color')) $('#region-stroke-color').value = r.stroke;
    } else {
      const total = selected.reduce((s, r) => s + (r.area || 0), 0);
      els.regionInfo.innerHTML = `<strong>${selected.length} regions selected</strong><br>Combined area ${fmtSize(total)} px²`;
    }
  }

  async function selectRegions(ids, mode = 'replace') {
    if (!state.sid) return;
    try {
      const data = await apiPost('/selection', { region_ids: ids, mode });
      if (data.state) onState(data.state);
    } catch (err) {
      setStatus(err.message || String(err), true);
    }
  }

  // --- Viewport / view -----------------------------------------------------
  function applyView() {
    if (!state.doc) return;
    const { zoom, panX, panY } = state.view;
    els.stage.style.transform = `translate(${panX}px, ${panY}px) scale(${zoom})`;
    els.zoomReadout.textContent = `${Math.round(zoom * 100)}%`;
  }

  function fitView() {
    if (!state.doc) return;
    const rect = els.viewport.getBoundingClientRect();
    const pad = 46;
    const z = Math.max(0.02, Math.min((rect.width - pad * 2) / state.doc.width, (rect.height - pad * 2) / state.doc.height));
    state.view.zoom = z;
    state.view.panX = (rect.width - state.doc.width * z) / 2;
    state.view.panY = (rect.height - state.doc.height * z) / 2;
    applyView();
  }

  function updateViewportMode() {
    els.viewport.dataset.mode = state.mode;
    els.viewport.dataset.bgEdit = state.bgEdit ? 'true' : 'false';
    els.modeBadge.textContent = state.bgEdit ? 'Background mask' : (state.mode === 'compare' ? 'Compare' : state.mode === 'vector' ? 'Vector' : 'Outlines');
    $$('#mode-switch button').forEach(b => b.classList.toggle('active', b.dataset.mode === state.mode && !state.bgEdit));
    els.divider.hidden = !(state.mode === 'compare' && !state.bgEdit && state.doc);
    els.svgLayer.style.visibility = state.bgEdit ? 'hidden' : 'visible';
    els.cutoutImg.hidden = !state.bgEdit;
    els.bgCanvas.hidden = !state.bgEdit;
    els.viewport.style.setProperty('--split', `${state.split}%`);
    if (state.bgEdit) updateCanvasSize();
  }

  function updateToolbar() {
    if (!state.doc) {
      els.undoBtn.disabled = true;
      els.redoBtn.disabled = true;
      els.exportBtn.disabled = true;
      if (els.eraseBgBtn) els.eraseBgBtn.disabled = true;
      return;
    }
    els.undoBtn.disabled = !state.doc.can_undo;
    els.redoBtn.disabled = !state.doc.can_redo;
    els.exportBtn.disabled = !state.sid;
    if (els.eraseBgBtn) els.eraseBgBtn.disabled = !state.sid;
  }

  function renderInspector() {
    if (!state.doc) {
      els.selectionReadout.textContent = 'No selection';
      return;
    }
    els.selectionReadout.textContent = state.selection.size
      ? `${state.selection.size} selected · ${state.doc.regions.length} regions`
      : `${state.doc.regions.length} regions · ${fmtSize(state.doc.width)}×${fmtSize(state.doc.height)}`;
  }

  // --- Background ----------------------------------------------------------
  function updateCutout() {
    if (!state.background || !state.background.cutout_url) return;
    const sep = state.background.cutout_url.includes('?') ? '&' : '?';
    els.cutoutImg.src = `${state.background.cutout_url}${sep}t=${Date.now()}`;
  }

  function renderBackgroundInfo() {
    const bg = state.background;
    if (!bg || !bg.available) {
      els.bgInfo.innerHTML = '<p class="empty-note">Background analysis is unavailable for this image.</p>';
      return;
    }
    els.bgInfo.innerHTML = `
      <strong>${bg.analyzed ? (bg.alpha_mode ? 'Alpha-driven mask' : 'Color background mask') : 'Not analyzed'}</strong><br>
      Source ${bg.width}×${bg.height} · Subject ${(bg.foreground_ratio * 100).toFixed(1)}%<br>
      ${bg.analyzed ? `Tolerance ${bg.tolerance} · ${bg.component_count} color component(s)` : 'Run Analyze to detect border-connected background colors.'}
      ${bg.applied ? `<br><span style="color:#175cd3;font-weight:700">Mask applied to vectors.</span>` : ''}
    `;
    if (document.activeElement !== $('#bg-tolerance') && bg.tolerance) $('#bg-tolerance').value = String(bg.tolerance);
  }

  function updateCanvasSize() {
    const bg = state.background;
    if (!bg || !bg.width) return;
    if (els.bgCanvas.width !== bg.width) els.bgCanvas.width = bg.width;
    if (els.bgCanvas.height !== bg.height) els.bgCanvas.height = bg.height;
  }

  function setBgEdit(on) {
    state.bgEdit = !!on;
    $('#bg-edit-toggle').checked = state.bgEdit;
    updateViewportMode();
    if (state.bgEdit) {
      updateCanvasSize();
      updateCutout();
      clearBgCanvas();
    }
  }

  function clearBgCanvas() {
    const ctx = els.bgCanvas.getContext('2d');
    ctx.clearRect(0, 0, els.bgCanvas.width, els.bgCanvas.height);
  }

  function canvasPoint(ev) {
    const rect = els.bgCanvas.getBoundingClientRect();
    const nx = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
    const ny = Math.max(0, Math.min(1, (ev.clientY - rect.top) / rect.height));
    return { x: nx, y: ny };
  }

  // --- Corners -------------------------------------------------------------
  function flattenCornersFromData() {
    if (!state.cornerData) return [];
    return state.cornerData.corners || [];
  }

  function renderCornerPanel() {
    if (!state.cornerData) {
      els.cornerSummary.textContent = 'Not analyzed';
      els.cornerList.innerHTML = '<p class="empty-note">Run analysis to list sharp, rounded, and uncertain corners.</p>';
      return;
    }
    const s = state.cornerData.summary || {};
    els.cornerSummary.textContent = `${s.total || 0} corners · ${s.sharp || 0}S / ${s.rounded || 0}R / ${s.uncertain || 0}?`;
    const corners = flattenCornersFromData();
    if (!corners.length) {
      els.cornerList.innerHTML = '<p class="empty-note">No corners detected (smooth curves or circles).</p>';
      return;
    }
    els.cornerList.innerHTML = corners.map(c => `
      <div class="corner-row" data-corner="${esc(c.id)}" data-region="${esc(c.region_id)}">
        <input type="checkbox" class="corner-check" value="${esc(c.id)}" />
        <span class="ctype ${esc(c.type)}">${esc(c.type)}</span>
        <span class="cmeta">${esc(c.region_id)} · ${fmtSize(c.turn_deg)}° · r${fmtSize(c.radius)} · (${fmtSize(c.x)}, ${fmtSize(c.y)})</span>
        <button type="button" data-corner-action="round" title="Round this corner">R</button>
        <button type="button" data-corner-action="sharp" title="Sharpen this corner">S</button>
      </div>`).join('');
  }

  async function analyzeCorners() {
    try {
      const data = await apiGet('/corners');
      state.cornerData = { corners: data.corners || [], summary: data.summary || {} };
      renderCornerPanel();
      setStatus(`Analyzed corners: ${data.summary.total} detected.`);
    } catch (err) {
      setStatus(err.message || String(err), true);
    }
  }

  // --- Repetitions ---------------------------------------------------------
  function renderRepetitions() {
    const groups = state.repetitions || [];
    if (!groups.length) {
      els.repetitionList.innerHTML = '<p class="empty-note">No repeated-shape groups yet. Detect duplicates or edit as usual.</p>';
      return;
    }
    els.repetitionList.innerHTML = groups.map(g => `
      <div class="repetition-group" data-gid="${esc(g.id)}">
        <div class="group-head"><span>Group ${esc(g.id)}</span><span>${g.members.length} shapes</span></div>
        <div class="repetition-members">
          ${g.members.map(mid => `<button type="button" class="member-chip ${state.selection.has(mid) ? 'selected' : ''}" data-mid="${esc(mid)}">${esc(mid)}</button>`).join('')}
        </div>
      </div>`).join('');
    $$('.member-chip', els.repetitionList).forEach(btn => {
      btn.addEventListener('click', ev => selectRegions([btn.dataset.mid], ev.shiftKey ? 'toggle' : 'replace'));
    });
  }

  // --- Conversion ----------------------------------------------------------
  function updateProgress(stage, count, fraction) {
    if (stage) els.progressStage.textContent = stage;
    if (count != null) els.progressCount.textContent = count;
    if (fraction != null) els.progressFill.style.width = `${Math.max(4, Math.min(100, fraction * 100))}%`;
  }

  function reconcilePreviewSvg(svgText) {
    const svg = $('#live-preview-svg');
    if (!svg || !svgText) return;
    const doc = new DOMParser().parseFromString(svgText, 'image/svg+xml');
    const root = doc.documentElement;
    if (!root || root.tagName.toLowerCase() !== 'svg') return;
    const vb = root.getAttribute('viewBox');
    if (vb) svg.setAttribute('viewBox', vb);
    const frag = document.createDocumentFragment();
    for (const node of Array.from(root.children)) {
      frag.appendChild(document.importNode(node, true));
    }
    svg.replaceChildren(frag);
  }

  function appendStreamPaths(items) {
    const svg = $('#live-preview-svg');
    if (!svg || !Array.isArray(items) || !items.length) return;
    const chunkDoc = new DOMParser().parseFromString(
      `<svg xmlns="http://www.w3.org/2000/svg">${items.join('')}</svg>`,
      'image/svg+xml'
    );
    const root = chunkDoc.documentElement;
    if (root && root.tagName.toLowerCase() === 'svg') {
      const frag = document.createDocumentFragment();
      for (const node of Array.from(root.children)) {
        frag.appendChild(document.importNode(node, true));
      }
      svg.appendChild(frag);
    }
  }

  let streamPathQueue = [];
  let streamRafId = 0;

  function flushStreamQueue(allAtOnce = false) {
    if (!streamPathQueue.length) return;
    const batch = allAtOnce ? streamPathQueue.splice(0, streamPathQueue.length) : streamPathQueue.splice(0, 3);
    const merged = [];
    let lastCount = 0;
    for (const b of batch) {
      merged.push(...b.items);
      lastCount = b.count || lastCount;
    }
    appendStreamPaths(merged);
    if (lastCount) {
      updateProgress(null, `${lastCount} paths`, Math.min(0.92, 0.16 + lastCount * 0.002));
    }
    if (streamPathQueue.length && !allAtOnce) {
      streamRafId = requestAnimationFrame(() => flushStreamQueue(false));
    } else {
      streamRafId = 0;
    }
  }

  function handleStreamEvent(ev) {
    if (ev.type === 'status') {
      updateProgress(ev.message || ev.stage || 'Working…', null, null);
    } else if (ev.type === 'init') {
      streamPathQueue = [];
      if (streamRafId) { cancelAnimationFrame(streamRafId); streamRafId = 0; }
      updateProgress('Tracing vector paths live…', '0 paths', 0.08);
      els.streamPreview.innerHTML = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${ev.width} ${ev.height}" width="${ev.width}" height="${ev.height}" id="live-preview-svg"></svg>`;
    } else if (ev.type === 'progress') {
      const f = 0.1 + (ev.fraction || 0) * 0.7;
      updateProgress('Tracing vector paths live…', null, f);
    } else if (ev.type === 'paths') {
      if (Array.isArray(ev.items) && ev.items.length) {
        streamPathQueue.push({ items: ev.items, count: ev.count || 0 });
        if (!streamRafId) {
          streamRafId = requestAnimationFrame(() => flushStreamQueue(false));
        }
      }
    } else if (ev.type === 'reconcile') {
      if (streamRafId) { cancelAnimationFrame(streamRafId); streamRafId = 0; }
      streamPathQueue = [];
      reconcilePreviewSvg(ev.svg);
      updateProgress('Refined vector geometry & gradients…', `${ev.path_count || 0} paths`, 0.95);
    } else if (ev.type === 'done') {
      if (streamRafId) { cancelAnimationFrame(streamRafId); streamRafId = 0; }
      streamPathQueue = [];
      if (ev.svg) reconcilePreviewSvg(ev.svg);
      updateProgress('Preparing editable document…', `${ev.path_count || 0} paths`, 0.98);
    } else if (ev.type === 'error') {
      if (streamRafId) { cancelAnimationFrame(streamRafId); streamRafId = 0; }
      streamPathQueue = [];
      throw new Error(ev.detail || 'Conversion failed.');
    }
  }

  async function convertFile(file) {
    if (!file) return;
    if (state.busy) return;
    state.lastFile = file;
    state.busy = true;
    els.welcome.hidden = true;
    els.progress.hidden = false;
    els.streamPreview.innerHTML = '';
    els.progressFill.style.width = '4%';
    updateProgress('Reading image…', '', 0.04);
    const fd = new FormData();
    fd.append('file', file, file.name || 'upload.png');
    const tuneProf = $('#tune-profile') ? $('#tune-profile').value : 'auto';
    if (tuneProf && tuneProf !== 'auto') {
      fd.append('profile', tuneProf);
    }
    if (state.tuneCustomized) {
      fd.append('overrides', JSON.stringify(readTuneOverrides()));
    }
    try {
      const res = await fetch('/api/convert/stream', { method: 'POST', body: fd });
      if (!res.ok) {
        const e = await res.json().catch(() => ({}));
        throw new Error(e.detail || `Conversion failed (${res.status})`);
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let doneEvent = null;
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';
        for (const line of lines) {
          if (!line.trim()) continue;
          const ev = JSON.parse(line);
          handleStreamEvent(ev);
          if (ev.type === 'done') doneEvent = ev;
        }
        await new Promise(r => requestAnimationFrame(r));
      }
      if (buffer.trim()) {
        const ev = JSON.parse(buffer);
        handleStreamEvent(ev);
        if (ev.type === 'done') doneEvent = ev;
      }
      if (!doneEvent) throw new Error('Conversion ended without a result.');
      if (doneEvent.session_error) throw new Error(doneEvent.session_error);
      if (!doneEvent.session_id) throw new Error('Editing session was not created.');
      if (doneEvent.device && $('#tune-active-profile')) {
        $('#tune-active-profile').textContent = doneEvent.device;
      }
      await loadSession(doneEvent.session_id);
      updateProgress('Ready', '', 1);
      els.progress.hidden = true;
      setStatus(`Loaded ${doneEvent.path_count || 0} paths in ${doneEvent.elapsed_seconds || 0}s.`);
    } catch (err) {
      els.progress.hidden = true;
      els.welcome.hidden = !!state.doc;
      setStatus(err.message || String(err), true);
    } finally {
      state.busy = false;
      els.fileInput.value = '';
    }
  }

  async function loadSession(sid) {
    const res = await fetch(`/api/sessions/${sid}`);
    if (!res.ok) {
      const e = await res.json().catch(() => ({}));
      throw new Error(e.detail || 'Could not load editing session.');
    }
    const snap = await res.json();
    state.sid = sid;
    state.cornerData = null;
    state.bgEdit = false;
    $('#bg-edit-toggle').checked = false;
    onState(snap);
    els.welcome.hidden = true;
    els.progress.hidden = true;
    els.sourceImg.src = `${snap.source_url}?t=${Date.now()}`;
    els.cutoutImg.src = snap.background && snap.background.cutout_url ? `${snap.background.cutout_url}&t=${Date.now()}` : '';
    const url = new URL(window.location.href);
    url.searchParams.set('session', sid);
    window.history.replaceState({}, '', url);
    requestAnimationFrame(fitView);
  }

  // --- Toolbar / tab bindings ---------------------------------------------
  function setMode(mode) {
    state.mode = mode;
    if (state.bgEdit) setBgEdit(false);
    updateViewportMode();
    renderSvg();
  }

  $$('#mode-switch button').forEach(btn => {
    btn.addEventListener('click', () => setMode(btn.dataset.mode));
  });

  els.fileInput.addEventListener('change', ev => {
    const f = ev.target.files && ev.target.files[0];
    if (f) convertFile(f);
  });

  els.undoBtn.addEventListener('click', async () => {
    const data = await mutate('/undo');
    if (data) setStatus(data.result.undone ? 'Undo.' : 'Nothing to undo.');
  });
  els.redoBtn.addEventListener('click', async () => {
    const data = await mutate('/redo');
    if (data) setStatus(data.result.redone ? 'Redo.' : 'Nothing to redo.');
  });
  els.exportBtn.addEventListener('click', () => {
    if (!state.sid) return;
    const a = document.createElement('a');
    a.href = `/api/sessions/${state.sid}/svg`;
    a.download = 'avdesh-vector.svg';
    document.body.appendChild(a);
    a.click();
    a.remove();
  });

  // Tabs
  $$('#panel-tabs button').forEach(btn => {
    btn.addEventListener('click', () => {
      $$('#panel-tabs button').forEach(b => b.classList.toggle('active', b === btn));
      $$('.tab-panel').forEach(p => p.classList.toggle('active', p.dataset.panel === btn.dataset.tab));
      if (btn.dataset.tab === 'background') updateCanvasSize();
    });
  });

  // Palette controls
  $('#apply-selected-color').addEventListener('click', () => {
    const ids = Array.from(state.selection);
    if (!ids.length) { showToast('Select one or more regions first.', true); return; }
    mutate('/regions/recolor', { region_ids: ids, color: $('#selected-color').value }, 'Recolored selected regions.');
  });
  $('#merge-similar-btn').addEventListener('click', async () => {
    const threshold = Number($('#similar-threshold').value) || 8;
    const data = await mutate('/palette/similar', { threshold });
    if (data) setStatus(`Merged similar colors: ${Object.keys(data.result.mapping || {}).length} mapping(s).`);
  });
  $('#reduce-colors-btn').addEventListener('click', async () => {
    const max_colors = Math.max(1, Number($('#reduce-colors').value) || 8);
    const data = await mutate('/palette/reduce', { max_colors, threshold: 100 });
    if (data) setStatus(`Reduced palette to ${data.result.palette_size} colors.`);
  });

  // Region controls
  $('#select-all-btn').addEventListener('click', () => selectRegions(state.doc ? state.doc.regions.map(r => r.id) : [], 'replace'));
  $('#clear-selection-btn').addEventListener('click', () => selectRegions([], 'clear'));
  $('#merge-regions-btn').addEventListener('click', async () => {
    const ids = Array.from(state.selection);
    if (ids.length < 2) { showToast('Select at least two regions to merge.', true); return; }
    const data = await mutate('/regions/merge', { region_ids: ids });
    if (data) setStatus(`Merged ${ids.length} regions into ${data.result.merged_id}.`);
  });
  $('#delete-regions-btn').addEventListener('click', async () => {
    const ids = Array.from(state.selection);
    if (!ids.length) { showToast('Select regions to delete.', true); return; }
    const data = await mutate('/regions/delete', { region_ids: ids });
    if (data) setStatus(`Deleted ${data.result.removed_ids.length} region(s).`);
  });
  $('#apply-region-style').addEventListener('click', async () => {
    const ids = Array.from(state.selection);
    if (!ids.length) { showToast('Select one or more regions first.', true); return; }
    const payload = {
      region_ids: ids,
      fill: $('#region-fill').value,
      fill_opacity: Number($('#region-opacity').value),
      stroke_width: Math.max(0, Number($('#region-stroke-width').value)),
    };
    if (payload.stroke_width > 0) payload.stroke = $('#region-stroke-color').value;
    else payload.stroke = 'none';
    const data = await mutate('/regions/style', payload, 'Applied region style.');
  });
  $$('[data-nudge]').forEach(btn => {
    btn.addEventListener('click', () => {
      const ids = Array.from(state.selection);
      if (!ids.length) { showToast('Select regions to move.', true); return; }
      const [dx, dy] = btn.dataset.nudge.split(',').map(Number);
      mutate('/regions/transform', { region_ids: ids, translate: [dx, dy] }, 'Moved selected regions.');
    });
  });
  $('#mirror-h-btn').addEventListener('click', () => {
    const ids = Array.from(state.selection);
    if (!ids.length) { showToast('Select regions to mirror.', true); return; }
    mutate('/regions/transform', { region_ids: ids, mirror_axis: 'vertical' }, 'Mirrored selected regions horizontally.');
  });
  $('#mirror-v-btn').addEventListener('click', () => {
    const ids = Array.from(state.selection);
    if (!ids.length) { showToast('Select regions to mirror.', true); return; }
    mutate('/regions/transform', { region_ids: ids, mirror_axis: 'horizontal' }, 'Mirrored selected regions vertically.');
  });

  // Corner controls
  $('#analyze-corners-btn').addEventListener('click', analyzeCorners);
  async function applyCornerStyle(action) {
    if (!state.cornerData) await analyzeCorners();
    const checked = $$('.corner-check:checked', els.cornerList).map(c => c.value);
    const radius = Math.max(0.5, Number($('#corner-radius').value) || 12);
    const regionIds = state.selection.size ? Array.from(state.selection) : null;
    if (!checked.length && !regionIds) {
      const ok = window.confirm('No regions selected. Apply to all detected corners in the document?');
      if (!ok) return;
    }
    const payload = { action, radius, corner_ids: checked.length ? checked : null, region_ids: checked.length ? null : regionIds };
    const data = await mutate('/corners/style', payload);
    if (data) {
      setStatus(`${action === 'round' ? 'Rounded' : 'Sharpened'} ${data.result.changed_corners || 0} corner(s) in ${data.result.changed_regions || 0} region(s).`);
      await analyzeCorners();
    }
  }
  $('#round-corners-btn').addEventListener('click', () => applyCornerStyle('round'));
  $('#sharp-corners-btn').addEventListener('click', () => applyCornerStyle('sharp'));
  els.cornerList.addEventListener('click', async ev => {
    const row = ev.target.closest('.corner-row');
    if (!row) return;
    if (ev.target.matches('input[type=checkbox]')) return;
    const actionBtn = ev.target.closest('[data-corner-action]');
    const radius = Math.max(0.5, Number($('#corner-radius').value) || 12);
    if (actionBtn) {
      ev.stopPropagation();
      const data = await mutate('/corners/single', { corner_id: row.dataset.corner, type: actionBtn.dataset.cornerAction, radius });
      if (data) {
        setStatus(`Corner ${row.dataset.corner} updated.`);
        await analyzeCorners();
      }
      return;
    }
    selectRegions([row.dataset.region], ev.shiftKey ? 'toggle' : 'replace');
  });

  // Background controls
  $('#bg-analyze-btn').addEventListener('click', async () => {
    const tolerance = Math.max(1, Number($('#bg-tolerance').value) || 28);
    const data = await mutate('/background/analyze', { tolerance });
    if (data) {
      updateBackground(data.background || data.result);
      setStatus(data.background && data.background.alpha_mode
        ? 'Alpha channel detected: transparency drives the initial mask.'
        : `Background analyzed: ${(data.background.foreground_ratio * 100).toFixed(1)}% subject retained.`);
    }
  });
  $('#bg-edit-toggle').addEventListener('change', ev => setBgEdit(ev.target.checked));
  $('#bg-reset-btn').addEventListener('click', async () => {
    const data = await mutate('/background/reset');
    if (data) { updateBackground(data.background || data.result); setStatus('Background mask reset.'); }
  });
  $('#bg-apply-btn').addEventListener('click', async () => {
    const data = await mutate('/background/apply', { simplify_tol: 0.8 });
    if (data) {
      updateBackground(data.background);
      setBgEdit(false);
      setStatus(`Background applied: ${data.result.changed} changed, ${data.result.removed} removed.`);
    }
  });

  function beginBgPointer(ev) {
    if (!state.bgEdit || !state.background || !state.background.available) return;
    ev.preventDefault();
    ev.stopPropagation();
    const mode = $('#bg-brush-mode').value;
    const p = canvasPoint(ev);
    if (mode === 'toggle') {
      els.bgCanvas.setPointerCapture(ev.pointerId);
      state.bgStroke = { toggle: true, start: p };
      return;
    }
    const radius = Math.max(1, Number($('#bg-brush-radius').value) || 18);
    const value = mode === 'restore';
    state.bgStroke = { toggle: false, value, radius, points: [p] };
    els.bgCanvas.setPointerCapture(ev.pointerId);
    drawBgDot(p, radius);
  }
  function drawBgDot(p, radius) {
    const ctx = els.bgCanvas.getContext('2d');
    const x = p.x * els.bgCanvas.width;
    const y = p.y * els.bgCanvas.height;
    ctx.beginPath();
    ctx.arc(x, y, radius, 0, Math.PI * 2);
    ctx.fillStyle = 'rgba(109, 75, 216, 0.32)';
    ctx.fill();
    ctx.strokeStyle = 'rgba(16, 24, 40, 0.55)';
    ctx.lineWidth = Math.max(1, radius * 0.08);
    ctx.stroke();
  }
  function moveBgPointer(ev) {
    const st = state.bgStroke;
    if (!st || st.toggle) return;
    ev.preventDefault();
    const p = canvasPoint(ev);
    const last = st.points[st.points.length - 1];
    if (!last || Math.hypot(p.x - last.x, p.y - last.y) > 0.002) {
      st.points.push(p);
      drawBgDot(p, st.radius);
    }
  }
  async function endBgPointer(ev) {
    const st = state.bgStroke;
    state.bgStroke = null;
    if (!st) return;
    if (st.toggle) {
      const p = canvasPoint(ev);
      const data = await mutate('/background/toggle-at', { x: p.x, y: p.y });
      if (data) {
        updateBackground(data.background);
        setStatus('Toggled background component.');
      }
      return;
    }
    if (st.points.length) {
      const data = await mutate('/background/brush', { strokes: [{ value: st.value, radius: st.radius, points: st.points }] });
      if (data) {
        updateBackground(data.background);
        setStatus('Mask updated.');
      }
    }
    clearBgCanvas();
  }
  els.bgCanvas.addEventListener('pointerdown', beginBgPointer);
  els.bgCanvas.addEventListener('pointermove', moveBgPointer);
  els.bgCanvas.addEventListener('pointerup', endBgPointer);
  els.bgCanvas.addEventListener('pointercancel', endBgPointer);

  // Tools controls
  $('#simplify-btn').addEventListener('click', async () => {
    const tolerance = Number($('#simplify-tol').value) || 0.8;
    const region_ids = state.selection.size ? Array.from(state.selection) : null;
    const data = await mutate('/regions/simplify', { tolerance, region_ids });
    if (data) setStatus(`Simplified ${data.result.changed} region(s).`);
  });
  $('#fit-primitives-btn').addEventListener('click', async () => {
    const tolerance = Number($('#primitive-tol').value) || 0.025;
    const region_ids = state.selection.size ? Array.from(state.selection) : null;
    const data = await mutate('/regions/primitives', { tolerance, region_ids });
    if (data) setStatus(`Fitted primitives to ${data.result.changed} region(s).`);
  });
  $('#clear-primitives-btn').addEventListener('click', async () => {
    const region_ids = state.selection.size ? Array.from(state.selection) : null;
    const data = await mutate('/regions/primitives/clear', { region_ids });
    if (data) setStatus(`Cleared primitive metadata on ${data.result.changed} region(s).`);
  });
  $('#symmetrize-btn').addEventListener('click', async () => {
    const axis = $('#sym-axis').value;
    const mode = $('#sym-mode').value;
    const coordinate = $('#sym-coord').value === '' ? null : Number($('#sym-coord').value);
    const region_ids = state.selection.size ? Array.from(state.selection) : null;
    const data = await mutate('/regions/symmetrize', { axis, mode, coordinate, region_ids });
    if (data) setStatus(`Symmetry applied to ${data.result.changed} region(s).`);
  });
  $('#detect-repetitions-btn').addEventListener('click', async () => {
    try {
      const data = await apiGet('/repetitions');
      if (data.state) onState(data.state);
      state.repetitions = data.result.groups || [];
      renderRepetitions();
      setStatus(`Detected ${state.repetitions.length} repeated-shape group(s).`);
    } catch (err) {
      setStatus(err.message || String(err), true);
    }
  });
  $('#sync-repetitions-btn').addEventListener('click', async () => {
    const groups = state.repetitions || [];
    let source = null;
    let group = null;
    for (const g of groups) {
      const found = g.members.find(m => state.selection.has(m));
      if (found) { source = found; group = g; break; }
    }
    if (!group) {
      showToast('Select one member of a detected repeated-shape group first.', true);
      return;
    }
    const targets = group.members.filter(m => m !== source);
    const data = await mutate('/repetitions/sync', { source_id: source, target_ids: targets });
    if (data) {
      setStatus(`Synced ${source} to ${data.result.changed} sibling shape(s).`);
      renderRepetitions();
    }
  });

  // --- Viewport interactions ----------------------------------------------
  els.viewport.addEventListener('pointerdown', ev => {
    if (state.bgEdit || state.busy || !state.doc) return;
    if (ev.target.closest('.compare-divider') || ev.target.closest('#bg-canvas')) return;
    if (ev.button !== 0 && ev.button !== 1) return;
    ev.preventDefault();
    els.viewport.setPointerCapture(ev.pointerId);
    state.drag = {
      startX: ev.clientX,
      startY: ev.clientY,
      panX: state.view.panX,
      panY: state.view.panY,
      moved: false,
      targetPath: ev.target.closest ? ev.target.closest('path[data-rid]') : null,
      shift: ev.shiftKey,
    };
    els.viewport.classList.add('dragging');
  });
  els.viewport.addEventListener('pointermove', ev => {
    const d = state.drag;
    if (!d) return;
    const dx = ev.clientX - d.startX;
    const dy = ev.clientY - d.startY;
    if (!d.moved && Math.hypot(dx, dy) > 4) d.moved = true;
    if (d.moved) {
      state.view.panX = d.panX + dx;
      state.view.panY = d.panY + dy;
      applyView();
    }
  });
  els.viewport.addEventListener('pointerup', ev => {
    const d = state.drag;
    state.drag = null;
    els.viewport.classList.remove('dragging');
    if (!d) return;
    if (!d.moved) {
      if (d.targetPath) {
        const rid = d.targetPath.dataset.rid;
        selectRegions([rid], d.shift ? 'toggle' : 'replace');
      } else if (!d.shift) {
        selectRegions([], 'replace');
      }
    }
  });
  els.viewport.addEventListener('pointercancel', () => {
    state.drag = null;
    els.viewport.classList.remove('dragging');
  });
  els.viewport.addEventListener('wheel', ev => {
    if (!state.doc || state.bgEdit) return;
    ev.preventDefault();
    const rect = els.viewport.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    const my = ev.clientY - rect.top;
    const { zoom, panX, panY } = state.view;
    const factor = Math.exp(-ev.deltaY * 0.0012);
    const nz = Math.max(0.03, Math.min(50, zoom * factor));
    const wx = (mx - panX) / zoom;
    const wy = (my - panY) / zoom;
    state.view.zoom = nz;
    state.view.panX = mx - wx * nz;
    state.view.panY = my - wy * nz;
    applyView();
  }, { passive: false });

  // Compare divider
  let dividerDrag = false;
  els.divider.addEventListener('pointerdown', ev => {
    ev.preventDefault();
    ev.stopPropagation();
    dividerDrag = true;
    els.divider.setPointerCapture(ev.pointerId);
  });
  els.divider.addEventListener('pointermove', ev => {
    if (!dividerDrag) return;
    const rect = els.viewport.getBoundingClientRect();
    const pct = Math.max(5, Math.min(95, ((ev.clientX - rect.left) / rect.width) * 100));
    state.split = pct;
    els.viewport.style.setProperty('--split', `${pct}%`);
  });
  els.divider.addEventListener('pointerup', ev => {
    dividerDrag = false;
    els.divider.releasePointerCapture(ev.pointerId);
  });
  els.divider.addEventListener('pointercancel', () => { dividerDrag = false; });

  window.addEventListener('keydown', ev => {
    if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === 'z') {
      if (!state.doc) return;
      ev.preventDefault();
      if (ev.shiftKey) els.redoBtn.click(); else els.undoBtn.click();
    }
  });

  window.addEventListener('resize', () => {
    if (state.doc && !state.busy) fitView();
  });

  // Drag & drop upload
  document.addEventListener('dragover', ev => { if (ev.dataTransfer && ev.dataTransfer.types.includes('Files')) ev.preventDefault(); });
  document.addEventListener('drop', ev => {
    if (!ev.dataTransfer || !ev.dataTransfer.files || !ev.dataTransfer.files.length) return;
    ev.preventDefault();
    convertFile(ev.dataTransfer.files[0]);
  });

  // Left panel Palette / Layers switch
  $$('#left-switch button').forEach(btn => {
    btn.addEventListener('click', () => {
      $$('#left-switch button').forEach(b => b.classList.toggle('active', b === btn));
      const isLayers = btn.dataset.left === 'layers';
      els.paletteList.hidden = isLayers;
      if (els.leftLayersList) els.leftLayersList.hidden = !isLayers;
      if (state.doc) {
        els.paletteCount.textContent = isLayers
          ? String(state.doc.regions.length)
          : String((state.palette || []).filter(e => !e.is_gradient).length);
      }
    });
  });

  // Analyzer Tuning controls
  const TUNE_SLIDERS = [
    ['tune-smooth-sigma', 'val-smooth-sigma', 'smooth_sigma', v => Number(v).toFixed(1)],
    ['tune-curve-tol', 'val-curve-tol', 'curve_tol', v => Number(v).toFixed(2)],
    ['tune-color-precision', 'val-color-precision', 'color_precision', v => String(Math.round(Number(v)))],
    ['tune-layer-diff', 'val-layer-diff', 'layer_difference', v => String(Math.round(Number(v)))],
    ['tune-delta-e', 'val-delta-e', 'delta_e_threshold', v => Number(v).toFixed(1)],
    ['tune-filter-speckle', 'val-filter-speckle', 'filter_speckle', v => String(Math.round(Number(v)))],
    ['tune-bilateral-passes', 'val-bilateral-passes', 'bilateral_passes', v => String(Math.round(Number(v)))],
    ['tune-sigma-color', 'val-sigma-color', 'sigma_color', v => Number(v).toFixed(3)],
    ['tune-upscale', 'val-upscale', 'upscale_factor', v => Number(v) === 0 ? 'Auto' : `${Math.round(Number(v))}x`],
  ];

  function readTuneOverrides() {
    const ov = {
      smooth_sigma: Number($('#tune-smooth-sigma').value),
      curve_tol: Number($('#tune-curve-tol').value),
      color_precision: Math.round(Number($('#tune-color-precision').value)),
      layer_difference: Math.round(Number($('#tune-layer-diff').value)),
      delta_e_threshold: Number($('#tune-delta-e').value),
      filter_speckle: Math.round(Number($('#tune-filter-speckle').value)),
      bilateral_passes: Math.round(Number($('#tune-bilateral-passes').value)),
      sigma_color: Number($('#tune-sigma-color').value),
      fit_primitives: Boolean($('#tune-fit-primitives').checked),
      fit_gradients: Boolean($('#tune-fit-gradients') ? $('#tune-fit-gradients').checked : true),
    };
    const up = Math.round(Number($('#tune-upscale').value));
    if (up > 0) ov.upscale_factor = up;
    return ov;
  }

  function applyTunePreset(preset) {
    if (!preset) return;
    const setVal = (id, v) => { const el = $(`#${id}`); if (el && v != null) el.value = String(v); };
    setVal('tune-smooth-sigma', preset.smooth_sigma);
    setVal('tune-curve-tol', preset.curve_tol);
    setVal('tune-color-precision', preset.color_precision);
    setVal('tune-layer-diff', preset.layer_difference);
    setVal('tune-delta-e', preset.delta_e_threshold);
    setVal('tune-filter-speckle', preset.filter_speckle);
    setVal('tune-bilateral-passes', preset.bilateral_passes);
    setVal('tune-sigma-color', preset.sigma_color);
    setVal('tune-upscale', 0);
    if ($('#tune-fit-primitives') && preset.fit_primitives != null) {
      $('#tune-fit-primitives').checked = Boolean(preset.fit_primitives);
    }
    if ($('#tune-fit-gradients') && preset.fit_gradients != null) {
      $('#tune-fit-gradients').checked = Boolean(preset.fit_gradients);
    }
    TUNE_SLIDERS.forEach(([id, valId, , fmt]) => {
      const el = $(`#${id}`);
      const vel = $(`#${valId}`);
      if (el && vel) vel.textContent = fmt(el.value);
    });
  }

  async function revectorizeCurrent() {
    if (state.busy) return;
    let file = state.lastFile;
    if (!file && state.sid) {
      const resp = await fetch(`/api/sessions/${state.sid}/source`);
      if (resp.ok) {
        const blob = await resp.blob();
        file = new File([blob], 'source.png', { type: blob.type || 'image/png' });
        state.lastFile = file;
      }
    }
    if (!file) {
      showToast('Upload an image first to test tuning values.', true);
      return;
    }
    await convertFile(file);
  }

  let tuneTimer = null;
  function scheduleRevectorize() {
    if (!$('#tune-auto-apply')?.checked) return;
    if (!state.lastFile && !state.sid) return;
    clearTimeout(tuneTimer);
    tuneTimer = setTimeout(() => { revectorizeCurrent(); }, 320);
  }

  TUNE_SLIDERS.forEach(([id, valId, , fmt]) => {
    const el = $(`#${id}`);
    const vel = $(`#${valId}`);
    if (!el) return;
    el.addEventListener('input', () => {
      state.tuneCustomized = true;
      if (vel) vel.textContent = fmt(el.value);
    });
    el.addEventListener('change', () => {
      state.tuneCustomized = true;
      scheduleRevectorize();
    });
  });

  $('#tune-fit-primitives')?.addEventListener('change', () => {
    state.tuneCustomized = true;
    scheduleRevectorize();
  });

  $('#tune-fit-gradients')?.addEventListener('change', () => {
    state.tuneCustomized = true;
    scheduleRevectorize();
  });

  els.eraseBgBtn?.addEventListener('click', async () => {
    if (!state.sid || state.busy) return;
    els.eraseBgBtn.disabled = true;
    try {
      const tol = Number($('#bg-tolerance')?.value || 28);
      const an = await mutate('/background/analyze', { tolerance: tol });
      if (!an) return;
      updateBackground(an.background || an.result);
      const ap = await mutate('/background/apply', { simplify_tol: 0.8 });
      if (ap) {
        updateBackground(ap.background);
        setBgEdit(false);
        if (state.mode === 'compare') setMode('vector');
        setStatus(`Background erased (${ap.result ? ap.result.removed : 0} removed).`);
      }
    } finally {
      updateToolbar();
    }
  });

  $('#tune-profile')?.addEventListener('change', () => {
    const p = $('#tune-profile').value;
    const preset = state.tuneProfiles[p === 'auto' ? 'illustration' : p];
    if (preset) applyTunePreset(preset);
    state.tuneCustomized = false;
    scheduleRevectorize();
  });

  $('#tune-apply-btn')?.addEventListener('click', () => {
    state.tuneCustomized = true;
    revectorizeCurrent();
  });

  $('#tune-reset-btn')?.addEventListener('click', () => {
    if ($('#tune-profile')) $('#tune-profile').value = 'auto';
    applyTunePreset(state.tuneProfiles.illustration);
    state.tuneCustomized = false;
    scheduleRevectorize();
  });

  $('#tune-copy-btn')?.addEventListener('click', async () => {
    const payload = JSON.stringify({
      profile: $('#tune-profile')?.value || 'auto',
      overrides: readTuneOverrides(),
    }, null, 2);
    try {
      await navigator.clipboard.writeText(payload);
      showToast('Copied tuning JSON to clipboard!');
    } catch {
      showToast(payload);
    }
  });

  fetch('/api/profiles')
    .then(r => r.ok ? r.json() : null)
    .then(data => {
      if (data && data.profiles) {
        state.tuneProfiles = data.profiles;
        applyTunePreset(data.profiles.illustration);
      }
    })
    .catch(() => {});

  // Boot
  const params = new URLSearchParams(window.location.search);
  const initialSid = params.get('session');
  if (initialSid) {
    loadSession(initialSid).catch(() => {
      els.welcome.hidden = false;
    });
  }
})();
