/* flow_viz.js —— 资金流动网络网页绘图 + 编辑器（由 flow_viz.py 复制到输出目录，与 flow_data.js 搭配）
   坐标由 Python 预先算好（层级为列、金额排行为行），这里不做力导向布局，所以图是稳定的。
   编辑器（编辑模式）：
     - 拖动节点改位置；新增节点 / 资金流；删除节点 / 资金流
     - 新增项可标为"假设"（虚线），右侧按"含假设 / 不含假设"两种口径实时推断节点角色
     - 编辑结果自动存在浏览器本地，可导出 JSON（再交给 flow_viz.py --edits 回灌到静态图） */
(function (root) {
  "use strict";

  const fmt = (v) => {
    v = +v || 0;
    return Math.abs(v) >= 1e8 ? (v / 1e8).toFixed(2) + " 亿" : Math.abs(v) >= 1e4 ? (v / 1e4).toFixed(1) + " 万" : v.toFixed(0);
  };
  const HYP_COLOR = "#d9822b";
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  /* ---------- 数据层：基础视图 + 编辑记录 → 当前图 ---------- */
  function emptyEdit() {
    return { pos: {}, nodes: {}, addedNodes: [], addedEdges: [], removedNodes: [], removedEdges: [] };
  }

  function materialize(data, base, edit) {
    edit = edit || emptyEdit();
    const nd = data.dates.length;
    const meta = edit.nodes || {}, pos = edit.pos || {};
    const rmN = new Set(edit.removedNodes || []), rmE = new Set(edit.removedEdges || []);
    const place = (m) => { if (pos[m.id]) { m.x = pos[m.id][0]; m.y = pos[m.id][1]; } return m; };
    const nodes = base.nodes.filter((n) => !rmN.has(n.id)).map((n) => place(Object.assign({}, n, { hyp: false }, meta[n.id] || {})));
    (edit.addedNodes || []).forEach((a) => {
      if (rmN.has(a.id)) return;
      nodes.push(place(Object.assign({ firstDay: 0, in: 0, out: 0, sizeAmt: 0, hyp: true, note: "" }, a, meta[a.id] || {})));
    });
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const edges = [];
    base.edges.forEach((e) => {
      const key = e.s + "|" + e.t;
      if (rmE.has(key) || !byId.has(e.s) || !byId.has(e.t)) return;
      edges.push(Object.assign({}, e, { key: key, hyp: false, note: "" }));
    });
    (edit.addedEdges || []).forEach((a) => {
      if (rmE.has(a.id) || !byId.has(a.s) || !byId.has(a.t)) return;
      const day = Math.max(0, Math.min(a.day || 0, nd - 1)), series = [];
      for (let d = 0; d < nd; d++) series.push(d >= day ? +a.amt || 0 : 0);
      edges.push(Object.assign({}, a, { key: a.id, series: series, u: byId.get(a.s).name, v: byId.get(a.t).name }));
    });
    (edit.addedNodes || []).forEach((a) => {             // 新增节点的金额 / 首日由它连的边决定
      const n = byId.get(a.id);
      if (!n) return;
      let i = 0, o = 0, fd = nd, size = 0;
      edges.forEach((e) => {
        const first = e.series.findIndex((x) => x > 0);
        if (e.t === a.id) { i += e.amt; size += e.amt; if (first >= 0) fd = Math.min(fd, first); }
        if (e.s === a.id) { o += e.amt; size += e.amt; if (first >= 0) fd = Math.min(fd, first); }
      });
      n.in = i; n.out = o; n.sizeAmt = size; n.firstDay = fd === nd ? 0 : fd;
    });
    return { nodes: nodes, edges: edges };
  }

  /* ---------- 分析层：按当前图推断角色（两种口径） ---------- */
  function infer(view, node, day, includeHyp) {
    const pick = (pred) => view.edges.filter((e) => (includeHyp || !e.hyp) && e.series[day] > 0 && pred(e));
    const byId = new Map(view.nodes.map((n) => [n.id, n]));
    const isSrc = (m) => m.level === 0 || !view.edges.some((x) => x.t === m.id && x.s !== node.id && x.series[day] > 0);
    const cnt = (list) => list.reduce((a, e) => a + ((byId.get(e.s) || {}).count || 1), 0);   // 合并源头节点算作多个对手
    const up = pick((e) => e.t === node.id), down = pick((e) => e.s === node.id);
    const sum = (l) => l.reduce((a, e) => a + e.series[day], 0);
    const inAmt = sum(up), outAmt = sum(down);
    const fromSrc = inAmt > 0 ? sum(up.filter((e) => isSrc(byId.get(e.s) || { id: e.s }))) / inAmt : 0;   // 直接来自源头（除本节点外无人向其转款）的占比
    const eff = down.filter((e) => outAmt > 0 && e.series[day] / outAmt >= 0.05).length;
    const topShare = down.length && outAmt > 0 ? Math.max(...down.map((e) => e.series[day])) / outAmt : 0;
    const ratio = inAmt > 0 ? outAmt / inAmt : (outAmt > 0 ? Infinity : 0);
    const recipOf = (e) => down.some((d) => d.t === e.s) ? ((byId.get(e.s) || {}).count || 1) : ((byId.get(e.s) || {}).recip || 0);
    const recip = up.reduce((a, e) => a + recipOf(e), 0);                     // 既是上游又是下游的对手数（合并节点的回流边在图上被省略）
    const nUp = cnt(up);
    let label = "孤立节点（截至当日无边）";
    if (!up.length && down.length) label = "源头/付款方";
    else if (up.length && !down.length) label = "末端（出口或归集，需看取现 / 对公去向）";
    else if (up.length && down.length) {           // 与 network_roles.py 的判定顺序一致（出口需取现数据，这里不判）
      if (nUp >= 2 && ratio < 0.5) label = "归集户";
      else if (ratio >= 0.8 && ratio <= 1.2 && eff <= 3 && fromSrc < 0.5) label = "过账层";
      else if (nUp >= 5 && eff <= 3 && fromSrc >= 0.5) label = recip >= 5 ? "中层 / 代理（向下返利）" : "收集端";
      else if (nUp >= 5 && down.length >= 5) label = "中层 / 代理（多进多出）";
      else label = "混合/待定";
    }
    return { up: up, down: down, nUp: nUp, inAmt: inAmt, outAmt: outAmt, eff: eff, topShare: topShare, ratio: ratio,
             fromSrc: fromSrc, recip: recip, label: label };
  }

  function describe(view, node, day) {
    const byId = new Map(view.nodes.map((n) => [n.id, n]));
    const r = infer(view, node, day, true), r0 = infer(view, node, day, false);
    const hypIn = r.inAmt - r0.inAmt, hypOut = r.outAmt - r0.outAmt;
    const hasHyp = hypIn !== 0 || hypOut !== 0;
    const table = (title, list, nameOf) => {
      if (!list.length) return `<h2>${title}</h2><div class="hint">截至当日无</div>`;
      const total = list.reduce((a, e) => a + e.series[day], 0);
      return `<h2>${title} · 合计 ${fmt(total)} 元</h2><table>` + list.sort((a, b) => b.series[day] - a.series[day]).map((e) =>
        `<tr><td>${esc(nameOf(e))}${e.hyp ? ' <span class="hyp">假设</span>' : ""}</td><td>${fmt(e.series[day])}</td>` +
        `<td>${(e.series[day] / total * 100).toFixed(1)}%</td></tr>`).join("") + "</table>";
    };
    const metric = (x) => `上游 ${x.nUp} 个、下游 ${x.down.length} 个（有效 ${x.eff} 个），直接来自源头 ${(x.fromSrc * 100).toFixed(0)}%，最大下游占比 ${(x.topShare * 100).toFixed(0)}%，收支比 ` +
      (x.inAmt > 0 ? x.outAmt / x.inAmt === Infinity ? "—" : (x.outAmt / x.inAmt).toFixed(2) : "—");
    return `<h2>${esc(node.name)}${node.hyp ? ' <span class="hyp">假设节点</span>' : ""}</h2>` +
      `<div>实测角色：${esc(node.role)} · ${esc(node.levelName || "")}<br>流水实测：流入 ${fmt(node.in)} 元，流出 ${fmt(node.out)} 元（只含自然人对手）</div><hr>` +
      `<h2>按当前图推断</h2><div><b>${esc(r.label)}</b><br>${esc(metric(r))}</div>` +
      (hasHyp ? `<div class="hyp">其中假设流入 ${fmt(hypIn)} 元、假设流出 ${fmt(hypOut)} 元</div>` +
        `<div class="hint">不含假设时：${esc(r0.label)}；${esc(metric(r0))}</div>` : "") +
      `<hr>` + table("资金流出到", r.down, (e) => byId.get(e.t).name) + table("资金流入自", r.up, (e) => byId.get(e.s).name) +
      (node.note ? `<div class="hint">备注：${esc(node.note)}</div>` : "");
  }

  /* ---------- 绘图层 ---------- */
  function buildOption(data, view, state) {
    const nodes = view.nodes;
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const shown = nodes.filter((n) => n.firstDay <= state.day);
    const shownIds = new Set(shown.map((n) => n.id));
    const live = view.edges.filter((e) => shownIds.has(e.s) && shownIds.has(e.t) && e.series[state.day] > 0);
    const real = live.filter((e) => !e.hyp && e.series[state.day] >= state.minAmt);
    const hyp = state.showHyp === false ? [] : live.filter((e) => e.hyp);
    const maxAmt = Math.max(1, ...real.concat(hyp).map((e) => e.series[state.day]));
    const maxSize = Math.max(1, ...nodes.map((n) => n.sizeAmt));
    const xs = nodes.map((n) => n.x), ys = nodes.map((n) => n.y);
    const roles = data.roles ? data.roles.filter((r) => nodes.some((n) => n.role === r)) : [...new Set(nodes.map((n) => n.role))];
    const sel = state.selected && state.selected.type === "node" ? state.selected.id : null;
    const width = (e) => 0.6 + 6 * Math.sqrt(e.series[state.day] / maxAmt);
    const selStyle = (n) => n.id === sel ? { borderColor: "#222", borderWidth: 2.5 } : {};
    const edgeData = (list) => list.map((e) => ({
      coords: [[byId.get(e.s).x, byId.get(e.s).y], [byId.get(e.t).x, byId.get(e.t).y]],
      value: [byId.get(e.s).name, byId.get(e.t).name, e.series[state.day], e.n || 1], key: e.key,
      lineStyle: { width: width(e) },
    }));
    const series = [{
      name: "资金流", type: "lines", coordinateSystem: "cartesian2d", zlevel: 1,
      effect: state.playing ? { show: true, period: 5, trailLength: 0.25, symbol: "arrow", symbolSize: 6, color: "#ffffff" } : { show: false },
      lineStyle: { color: "#4e79a7", opacity: 0.35, curveness: 0.12 }, data: edgeData(real),
    }, {
      name: "假设资金流", type: "lines", coordinateSystem: "cartesian2d", zlevel: 1,
      effect: state.playing ? { show: true, period: 5, trailLength: 0.25, symbol: "arrow", symbolSize: 6, color: "#ffffff" } : { show: false },
      lineStyle: { color: HYP_COLOR, opacity: 0.85, curveness: 0.12, type: "dashed" }, data: edgeData(hyp),
    }];
    const nodeSeries = (name, list, extra) => ({
      name: name, type: "scatter", coordinateSystem: "cartesian2d", zlevel: 2,
      itemStyle: Object.assign({ color: "#9aa5b1" }, extra || {}),
      data: list.map((n) => ({
        value: [n.x, n.y], n: n, symbolSize: 8 + 36 * Math.sqrt(n.sizeAmt / maxSize),
        itemStyle: Object.assign({ color: n.color || "#9aa5b1", borderColor: "#fff", borderWidth: 1 }, extra || {}, selStyle(n)),
        label: { show: n.role !== "源头/付款方" || n.hyp, position: "top", fontSize: 10,
                 formatter: n.name.length > 8 ? n.name.slice(0, 8) + "…" : n.name },
      })),
    });
    roles.forEach((r) => series.push(nodeSeries(r, shown.filter((n) => n.role === r && !n.hyp))));
    const hypNodes = shown.filter((n) => n.hyp);
    if (hypNodes.length) series.push(nodeSeries("假设节点", hypNodes, { borderColor: HYP_COLOR, borderType: "dashed", borderWidth: 2 }));
    series.push({
      name: "_cols", type: "scatter", coordinateSystem: "cartesian2d", silent: true, symbol: "none",
      data: data.cols.map((c) => ({ value: [c.x, 0.75], name: c.name })),
      label: { show: true, formatter: "{b}", color: "#555", fontSize: 12 }, tooltip: { show: false },
    });
    return {
      animation: false,
      tooltip: {
        trigger: "item", confine: true,
        formatter: (p) => {
          if (p.seriesType === "lines") {
            const [u, v, cum, n] = p.data.value;
            return `<b>${esc(u)}</b> → <b>${esc(v)}</b>${p.seriesName === "假设资金流" ? ' <span class="hyp">假设</span>' : ""}<br>截至当日累计 ${fmt(cum)} 元，${n} 笔`;
          }
          const n = p.data.n;
          return n ? `<b>${esc(n.name)}</b>${n.hyp ? ' <span class="hyp">假设节点</span>' : ""}（${esc(n.role)}，${esc(n.levelName || "")}）<br>流入 ${fmt(n.in)} 元，流出 ${fmt(n.out)} 元` : p.name;
        },
      },
      legend: { data: series.map((s) => s.name).filter((s) => s !== "_cols"), bottom: 6, itemWidth: 12, itemHeight: 12, textStyle: { fontSize: 11 } },
      grid: { left: 30, right: 30, top: 30, bottom: 40 },
      xAxis: { type: "value", show: false, min: Math.min(...xs) - 0.8, max: Math.max(...xs) + 0.8 },
      yAxis: { type: "value", show: false, min: Math.min(...ys) - 0.8, max: Math.max(...ys) + 0.6 },
      dataZoom: [{ type: "inside", xAxisIndex: 0, yAxisIndex: 0, moveOnMouseMove: false, zoomOnMouseWheel: true }],
      series: series,
    };
  }

  /* ---------- 交互层 ---------- */
  function start(data) {
    const doc = root.document;
    const chart = root.echarts.init(doc.getElementById("chart"), null, { renderer: "canvas" });
    const zr = chart.getZr();
    const $ = (id) => doc.getElementById(id);
    const storeKey = "flow_viz_edit:" + doc.title;
    const state = { day: data.dates.length - 1, minAmt: 10000, playing: false, merged: true, editMode: false, showHyp: true,
                    mode: null, pick: null, selected: null, dragging: null, justDragged: false };
    let edit = emptyEdit(), timer = null, current = null;
    try { const saved = root.localStorage.getItem(storeKey); if (saved) edit = Object.assign(emptyEdit(), JSON.parse(saved)); } catch (e) { /* 无本地存储 */ }
    $("day").max = data.dates.length - 1;
    const roles = data.roles || [];
    const levelNames = data.levelNames || ["源头", "一级", "二级", "三级", "四级", "五级", "其他"];
    const newId = (p) => p + Date.now().toString(36) + Math.random().toString(36).slice(2, 5);
    const save = () => { try { root.localStorage.setItem(storeKey, JSON.stringify(edit)); } catch (e) { /* 忽略 */ } };

    const view = () => materialize(data, state.merged ? data.merged : data.detail, edit);
    const render = () => {
      stopPlay(false);
      current = view();
      $("date").textContent = data.dates[state.day];
      $("day").value = state.day;
      chart.setOption(buildOption(data, current, state), { replaceMerge: ["series"] });
      showSide();
    };
    const stopPlay = (redraw) => {
      if (!state.playing) return;
      state.playing = false; clearInterval(timer); $("play").textContent = "▶ 播放";
      if (redraw) { current = view(); chart.setOption(buildOption(data, current, state), { replaceMerge: ["series"] }); }
    };
    const setMode = (m) => {
      state.mode = m; state.pick = null;
      $("modeHint").textContent = m === "addNode" ? "在空白处点击放置节点" : m === "addEdge" ? "先点付款方，再点收款方" : "";
    };
    const opt = (v, t) => `<option value="${esc(v)}">${esc(t)}</option>`;
    const find = (id) => current.nodes.find((n) => n.id === id);
    const findEdge = (key) => current.edges.find((e) => e.key === key);

    function showSide() {
      const side = $("side");
      if (!state.selected) { side.innerHTML = "<h2>节点详情</h2><div class='hint'>点击节点查看上下游" + (state.editMode ? "；拖动可移动，点击边可编辑" : "") + "</div>"; return; }
      if (state.selected.type === "node") {
        const n = find(state.selected.id);
        if (!n) { state.selected = null; return showSide(); }
        let html = describe(current, n, state.day);
        if (state.editMode) {
          html += `<hr><h2>编辑节点</h2>
            <div class="form"><label>名称 <input id="f_name" value="${esc(n.name)}"></label>
            <label>角色 <select id="f_role">${roles.map((r) => opt(r, r)).join("")}</select></label>
            <label>层级 <select id="f_level">${levelNames.map((l, i) => opt(i, l)).join("")}</select></label>
            <label><input type="checkbox" id="f_hyp"${n.hyp ? " checked" : ""}> 假设节点</label>
            <label>备注 <input id="f_note" value="${esc(n.note || "")}"></label>
            <button data-act="saveNode">保存</button> <button data-act="delNode">删除节点</button></div>`;
        }
        side.innerHTML = html;
        if (state.editMode) { $("f_role").value = n.role; $("f_level").value = String(n.level || 0); }
      } else {
        const e = findEdge(state.selected.key);
        if (!e) { state.selected = null; return showSide(); }
        const u = find(e.s), v = find(e.t);
        let html = `<h2>${esc(u.name)} → ${esc(v.name)}</h2><div>${e.hyp ? '<span class="hyp">假设资金流</span>' : "流水实测"}<br>累计 ${fmt(e.series[state.day])} 元，${e.n || 1} 笔${e.note ? "<br>备注：" + esc(e.note) : ""}</div>`;
        if (state.editMode) {
          if (e.hyp || (edit.addedEdges || []).some((a) => a.id === e.key)) {
            const dayOpts = data.dates.map((d, i) => opt(i, d)).join("");
            html += `<hr><h2>编辑资金流</h2><div class="form">
              <label>金额（元） <input id="e_amt" type="number" value="${e.amt}"></label>
              <label>笔数 <input id="e_n" type="number" value="${e.n || 1}"></label>
              <label>起始日期 <select id="e_day">${dayOpts}</select></label>
              <label><input type="checkbox" id="e_hyp"${e.hyp ? " checked" : ""}> 假设</label>
              <label>备注 <input id="e_note" value="${esc(e.note || "")}"></label>
              <button data-act="saveEdge">保存</button> <button data-act="delEdge">删除</button></div>`;
          } else {
            html += `<hr><button data-act="delEdge">隐藏这条边</button>`;
          }
        }
        side.innerHTML = html;
        if (state.editMode && $("e_day")) $("e_day").value = String(Math.max(0, e.series.findIndex((x) => x > 0)));
      }
    }

    $("side").onclick = (ev) => {
      const act = ev.target.getAttribute && ev.target.getAttribute("data-act");
      if (!act) return;
      if (act === "saveNode") {
        const id = state.selected.id, lv = +$("f_level").value;
        edit.nodes[id] = Object.assign({}, edit.nodes[id] || {}, {
          name: $("f_name").value.trim() || id, role: $("f_role").value, level: lv, levelName: levelNames[lv],
          hyp: $("f_hyp").checked, note: $("f_note").value.trim(),
        });
      } else if (act === "delNode") {
        edit.removedNodes.push(state.selected.id); state.selected = null;
      } else if (act === "saveEdge") {
        const a = (edit.addedEdges || []).find((x) => x.id === state.selected.key);
        if (a) Object.assign(a, { amt: +$("e_amt").value || 0, n: +$("e_n").value || 1, day: +$("e_day").value, hyp: $("e_hyp").checked, note: $("e_note").value.trim() });
      } else if (act === "delEdge") {
        edit.removedEdges.push(state.selected.key); state.selected = null;
      }
      save(); render();
    };

    // ---- 画布事件：命中检测、拖动、放置
    const toData = (x, y) => chart.convertFromPixel({ xAxisIndex: 0, yAxisIndex: 0 }, [x, y]);
    const hitNode = (x, y) => {
      let best = null, bd = Infinity;
      current.nodes.forEach((n) => {
        const p = chart.convertToPixel({ xAxisIndex: 0, yAxisIndex: 0 }, [n.x, n.y]);
        const d = Math.hypot(p[0] - x, p[1] - y), r = 8 + 36 * Math.sqrt(n.sizeAmt / Math.max(1, ...current.nodes.map((m) => m.sizeAmt)));
        if (d <= Math.max(r, 22) && d < bd) { best = n; bd = d; }
      });
      return best;
    };
    const addNodeAt = (x, y) => {
      const id = newId("N:"), xy = toData(x, y), k = edit.addedNodes.length + 1;
      edit.addedNodes.push({ id: id, name: "新节点" + k, x: +xy[0].toFixed(3), y: +xy[1].toFixed(3), role: "混合/待定", level: -1, levelName: "未定", hyp: true, note: "" });
      state.selected = { type: "node", id: id }; setMode(null); save(); render();
    };
    const addEdgeBetween = (a, b) => {
      const id = newId("E:");
      edit.addedEdges.push({ id: id, s: a.id, t: b.id, amt: 100000, n: 1, day: 0, hyp: true, note: "" });
      state.selected = { type: "edge", key: id }; setMode(null); save(); render();
    };
    chart.on("mousedown", (p) => {
      if (!state.editMode || p.seriesType !== "scatter" || !p.data || !p.data.n) return;
      state.dragging = { id: p.data.n.id, moved: false };
    });
    let pending = false;
    zr.on("mousemove", (e) => {
      if (!state.dragging || pending) return;
      pending = true;
      root.requestAnimationFrame(() => {
        pending = false;
        if (!state.dragging) return;
        const xy = toData(e.offsetX, e.offsetY);
        edit.pos[state.dragging.id] = [+xy[0].toFixed(3), +xy[1].toFixed(3)];
        state.dragging.moved = true; save();
        current = view();
        chart.setOption(buildOption(data, current, state), { replaceMerge: ["series"] });
      });
    });
    zr.on("mouseup", () => { if (state.dragging && state.dragging.moved) state.justDragged = true; state.dragging = null; });
    chart.on("click", (p) => {                                   // 边：只在编辑模式下响应
      if (state.editMode && p.seriesType === "lines" && p.data && p.data.key) { state.selected = { type: "edge", key: p.data.key }; showSide(); }
    });
    zr.on("click", (e) => {
      if (state.justDragged) { state.justDragged = false; return; }
      const n = hitNode(e.offsetX, e.offsetY);
      if (state.mode === "addNode") { if (n) { state.selected = { type: "node", id: n.id }; showSide(); } else addNodeAt(e.offsetX, e.offsetY); return; }
      if (state.mode === "addEdge") {
        if (!n) return;
        if (!state.pick) { state.pick = n; state.selected = { type: "node", id: n.id }; $("modeHint").textContent = "已选付款方 " + n.name + "，再点收款方"; showSide(); }
        else if (state.pick.id !== n.id) addEdgeBetween(state.pick, n);
        return;
      }
      if (n) { state.selected = { type: "node", id: n.id }; showSide(); }
      else if (!e.topTarget) { state.selected = null; showSide(); }
    });

    // ---- 控件
    $("day").oninput = (e) => { state.day = +e.target.value; render(); };
    $("play").onclick = () => {
      if (state.playing) return render();
      state.playing = true; $("play").textContent = "⏸ 暂停";
      if (state.day >= data.dates.length - 1) state.day = 0;
      timer = setInterval(() => { state.day += 1; current = view(); $("date").textContent = data.dates[state.day]; $("day").value = state.day;
        chart.setOption(buildOption(data, current, state), { replaceMerge: ["series"] });
        if (state.day >= data.dates.length - 1) { state.playing = false; clearInterval(timer); $("play").textContent = "▶ 播放"; } }, +$("speed").value);
    };
    $("speed").onchange = () => { if (state.playing) { render(); $("play").click(); } };
    $("merged").onchange = (e) => { state.merged = e.target.checked; render(); };
    $("minAmt").onchange = (e) => { state.minAmt = +e.target.value; render(); };
    $("showHyp").onchange = (e) => { state.showHyp = e.target.checked; render(); };
    $("edit").onchange = (e) => { state.editMode = e.target.checked; setMode(null); $("addNode").disabled = $("addEdge").disabled = !state.editMode; render(); };
    $("addNode").onclick = () => setMode(state.mode === "addNode" ? null : "addNode");
    $("addEdge").onclick = () => setMode(state.mode === "addEdge" ? null : "addEdge");
    $("reset").onclick = () => { if (!root.confirm("清除本页的全部编辑（位置、新增、删除）？")) return; edit = emptyEdit(); save(); setMode(null); state.selected = null; render(); };
    $("export").onclick = () => {
      const blob = new root.Blob([JSON.stringify(edit, null, 1)], { type: "application/json" }), a = doc.createElement("a");
      a.href = root.URL.createObjectURL(blob); a.download = "flow_edit.json"; a.click(); root.URL.revokeObjectURL(a.href);
    };
    $("import").onclick = () => $("file").click();
    $("file").onchange = () => {
      const f = $("file").files[0]; if (!f) return;
      const rd = new root.FileReader();
      rd.onload = () => { try { edit = Object.assign(emptyEdit(), JSON.parse(rd.result)); } catch (err) { root.alert("文件不是有效的编辑 JSON"); return; }
        save(); setMode(null); state.selected = null; render(); };
      rd.readAsText(f); $("file").value = "";
    };
    root.addEventListener("resize", () => chart.resize());
    $("addNode").disabled = $("addEdge").disabled = true;
    root.__flow = { chart: chart, state: state, edit: () => edit, view: () => current };   // 便于控制台调试 / 自动化测试
    render();
  }

  const api = { buildOption: buildOption, describe: describe, infer: infer, materialize: materialize, emptyEdit: emptyEdit };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (root.document && root.FLOW_DATA) root.addEventListener("load", () => start(root.FLOW_DATA));
})(typeof window !== "undefined" ? window : globalThis);
