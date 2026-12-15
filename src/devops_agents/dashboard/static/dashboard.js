/* Results dashboard for azure-devops-ai-agents.
 *
 * Reads window.DASHBOARD_DATA (data/reports.js) and draws plain SVG charts.
 * No libraries and no network calls. Report content (resource names, issues)
 * is always inserted as text, never as HTML.
 */
(function () {
  "use strict";

  var DATA = window.DASHBOARD_DATA;
  var SVG_NS = "http://www.w3.org/2000/svg";
  var renderers = [];

  // ---------- small helpers ----------
  function h(tag, attrs, children) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "text") node.textContent = attrs[k];
      else if (k === "className") node.className = attrs[k];
      else if (k === "bg") node.style.background = attrs[k]; // CSSOM: allowed by the CSP
      else node.setAttribute(k, attrs[k]);
    });
    (children || []).forEach(function (c) {
      node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    });
    return node;
  }

  function s(tag, attrs) {
    var node = document.createElementNS(SVG_NS, tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "text") node.textContent = attrs[k];
      else node.setAttribute(k, attrs[k]);
    });
    return node;
  }

  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function byId(id) { return document.getElementById(id); }

  var CURRENCY = { USD: "$", EUR: "€", GBP: "£", INR: "₹" };
  function money(v, cur, digits) {
    if (v === null || v === undefined) return "n/a";
    var sym = CURRENCY[cur || "USD"];
    var d = digits === undefined ? 0 : digits;
    var text = Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
    return (v < 0 ? "-" : "") + (sym ? sym + text : text + " " + cur);
  }
  function signedMoney(v, cur) { return (v >= 0 ? "+" : "") + money(v, cur); }
  function int(v) { return Number(v || 0).toLocaleString("en-US"); }
  function pct(v) { return v === null || v === undefined ? "n/a" : (v >= 0 ? "+" : "") + v.toFixed(1) + "%"; }
  function shortDate(iso) {
    var d = new Date(iso);
    return d.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
  }
  function compact(v) {
    var a = Math.abs(v);
    if (a >= 1e6) return (v / 1e6).toFixed(1).replace(/\.0$/, "") + "M";
    if (a >= 1e4) return (v / 1e3).toFixed(0) + "K";
    return v.toLocaleString("en-US", { maximumFractionDigits: 0 });
  }

  function niceTicks(max, count) {
    if (!(max > 0)) return [0, 1];
    var raw = max / (count || 4);
    var mag = Math.pow(10, Math.floor(Math.log10(raw)));
    var step = [1, 2, 2.5, 5, 10].map(function (m) { return m * mag; })
      .find(function (st) { return st >= raw; });
    var ticks = [];
    for (var t = 0; t <= max + step * 0.0001; t += step) ticks.push(t);
    if (ticks[ticks.length - 1] < max) ticks.push(ticks[ticks.length - 1] + step);
    return ticks;
  }

  // ---------- tooltip ----------
  var tip = byId("tooltip");
  function showTip(evt, head, rows) {
    tip.textContent = "";
    tip.appendChild(h("div", { className: "t-head", text: head }));
    rows.forEach(function (r) {
      var left = h("span", {}, []);
      if (r.color) left.appendChild(h("i", { className: "swatch", bg: r.color }));
      left.appendChild(document.createTextNode(r.label));
      tip.appendChild(h("div", { className: "t-row" }, [left, h("span", { text: r.value })]));
    });
    tip.hidden = false;
    moveTip(evt);
  }
  function moveTip(evt) {
    var pad = 14;
    var x = evt.clientX + pad;
    var y = evt.clientY + pad;
    var w = tip.offsetWidth;
    var hgt = tip.offsetHeight;
    if (x + w > window.innerWidth - 8) x = evt.clientX - w - pad;
    if (y + hgt > window.innerHeight - 8) y = evt.clientY - hgt - pad;
    tip.style.left = x + "px";
    tip.style.top = y + "px";
  }
  function hideTip() { tip.hidden = true; }

  // ---------- shared chart pieces ----------
  function legend(items) {
    return h("ul", { className: "legend" }, items.map(function (it) {
      return h("li", {}, [h("i", { className: "swatch", bg: it.color }), it.label]);
    }));
  }

  function dataTable(headers, rows, numericFrom) {
    var table = h("table", {}, [
      h("thead", {}, [h("tr", {}, headers.map(function (x, i) {
        return h("th", { className: i >= numericFrom ? "num" : "", text: x });
      }))]),
      h("tbody", {}, rows.map(function (r) {
        return h("tr", {}, r.map(function (cell, i) {
          return h("td", { className: i >= numericFrom ? "num" : "", text: String(cell) });
        }));
      })),
    ]);
    return h("details", { className: "data-table" }, [h("summary", { text: "Show as table" }), table]);
  }

  // A rect with 4px rounded corners on the data end only (top for columns).
  function topRoundedPath(x, y, w, hgt, r) {
    r = Math.min(r, w / 2, hgt);
    if (hgt <= 0) return "";
    return "M" + x + "," + (y + hgt) + "V" + (y + r) + "Q" + x + "," + y + " " + (x + r) + "," + y +
      "H" + (x + w - r) + "Q" + (x + w) + "," + y + " " + (x + w) + "," + (y + r) + "V" + (y + hgt) + "Z";
  }
  function rightRoundedPath(x, y, w, hgt, r) {
    r = Math.min(r, hgt / 2, w);
    if (w <= 0) return "";
    return "M" + x + "," + y + "H" + (x + w - r) + "Q" + (x + w) + "," + y + " " + (x + w) + "," + (y + r) +
      "V" + (y + hgt - r) + "Q" + (x + w) + "," + (y + hgt) + " " + (x + w - r) + "," + (y + hgt) + "H" + x + "Z";
  }

  function yAxis(g, ticks, y, left, right, fmt) {
    ticks.forEach(function (t) {
      g.appendChild(s("line", { class: "gridline", x1: left, x2: right, y1: y(t), y2: y(t) }));
      g.appendChild(s("text", { x: left - 6, y: y(t) + 3.5, "text-anchor": "end", text: fmt(t) }));
    });
  }

  function xLabels(g, labels, xCenter, yPos, width) {
    var every = Math.max(1, Math.ceil(labels.length / Math.max(1, Math.floor(width / 56))));
    labels.forEach(function (lab, i) {
      if (i % every !== 0 && i !== labels.length - 1) return;
      if (i !== labels.length - 1 && labels.length - 1 - i < every) return;
      g.appendChild(s("text", { x: xCenter(i), y: yPos, "text-anchor": "middle", text: lab }));
    });
  }

  // ---------- column chart (single or stacked) ----------
  // opts: categories [str], tipHeads [str], series [{name, colorVar, values}],
  //       fmt(v), labelLast (bool), height
  function columnChart(container, opts) {
    function draw() {
      container.textContent = "";
      var stacked = opts.series.length > 1;
      if (stacked) {
        container.appendChild(legend(opts.series.map(function (se) {
          return { label: se.name, color: cssVar(se.colorVar) };
        })));
      }
      var width = Math.max(280, container.clientWidth);
      var height = opts.height || 220;
      var m = { l: 40, r: 12, t: 18, b: 26 };
      var n = opts.categories.length;
      var totals = opts.categories.map(function (_, i) {
        return opts.series.reduce(function (acc, se) { return acc + (se.values[i] || 0); }, 0);
      });
      var ticks = niceTicks(Math.max.apply(null, totals.concat([0])), 4);
      var top = ticks[ticks.length - 1];
      var plotW = width - m.l - m.r;
      var plotH = height - m.t - m.b;
      var band = plotW / n;
      var barW = Math.min(24, band * 0.62);
      var y = function (v) { return m.t + plotH - (v / top) * plotH; };
      var xc = function (i) { return m.l + band * i + band / 2; };

      var root = s("svg", { viewBox: "0 0 " + width + " " + height, role: "img", "aria-label": opts.aria });
      var grid = s("g");
      yAxis(grid, ticks, y, m.l, width - m.r, opts.axisFmt || compact);
      root.appendChild(grid);
      var marks = s("g");
      var groups = [];
      opts.categories.forEach(function (_, i) {
        var g = s("g");
        var base = 0;
        var visible = opts.series.map(function (se) { return se.values[i] || 0; });
        var lastIdx = -1;
        visible.forEach(function (v, k) { if (v > 0) lastIdx = k; });
        opts.series.forEach(function (se, k) {
          var v = se.values[i] || 0;
          if (v <= 0) return;
          var y0 = y(base);
          var y1 = y(base + v);
          var gap = k > 0 && base > 0 ? 2 : 0;
          var hgt = Math.max(0, y0 - y1 - gap);
          var d = k === lastIdx
            ? topRoundedPath(xc(i) - barW / 2, y1, barW, hgt, 4)
            : "M" + (xc(i) - barW / 2) + "," + y1 + "h" + barW + "v" + hgt + "h" + -barW + "Z";
          if (d) g.appendChild(s("path", { d: d, fill: cssVar(se.colorVar) }));
          base += v;
        });
        marks.appendChild(g);
        groups.push(g);
      });
      root.appendChild(marks);
      root.appendChild(s("line", { class: "axis", x1: m.l, x2: width - m.r, y1: y(0), y2: y(0) }));
      xLabels(root, opts.categories, xc, height - 8, plotW);

      if (opts.labelLast && n) {
        var i = n - 1;
        root.appendChild(s("text", {
          class: "strong", x: xc(i), y: y(totals[i]) - 6, "text-anchor": "middle", text: opts.fmt(totals[i]),
        }));
      }

      // Hit targets: a full-height band per category, wider than the bar.
      opts.categories.forEach(function (_, i) {
        var hit = s("rect", { class: "hit", x: m.l + band * i, y: m.t, width: band, height: plotH });
        hit.addEventListener("mouseenter", function (evt) {
          groups.forEach(function (g, j) { g.classList.toggle("dim", j !== i); });
          var rows = opts.series.map(function (se) {
            return { label: se.name, value: opts.fmt(se.values[i] || 0), color: cssVar(se.colorVar) };
          });
          if (stacked) rows.push({ label: "Total", value: opts.fmt(totals[i]) });
          if (opts.extraRows) rows = rows.concat(opts.extraRows(i));
          showTip(evt, opts.tipHeads[i], rows);
        });
        hit.addEventListener("mousemove", moveTip);
        hit.addEventListener("mouseleave", function () {
          groups.forEach(function (g) { g.classList.remove("dim"); });
          hideTip();
        });
        root.appendChild(hit);
      });
      container.appendChild(root);
      container.appendChild(dataTable(
        [opts.categoryName].concat(opts.series.map(function (se) { return se.name; }), stacked ? ["Total"] : []),
        opts.categories.map(function (_, i) {
          return [opts.tipHeads[i]].concat(
            opts.series.map(function (se) { return opts.fmt(se.values[i] || 0); }),
            stacked ? [opts.fmt(totals[i])] : []);
        }),
        1));
    }
    renderers.push(draw);
    draw();
  }

  // ---------- line chart (one series) ----------
  function lineChart(container, opts) {
    function draw() {
      container.textContent = "";
      var width = Math.max(280, container.clientWidth);
      var height = opts.height || 220;
      var m = { l: 44, r: 56, t: 16, b: 26 };
      var vals = opts.values;
      var n = vals.length;
      var maxV = Math.max.apply(null, vals);
      var minV = Math.min.apply(null, vals);
      // Start the axis at zero unless the range is tiny next to the values.
      var ticks = niceTicks(maxV, 4);
      var top = ticks[ticks.length - 1];
      var plotW = width - m.l - m.r;
      var plotH = height - m.t - m.b;
      var x = function (i) { return m.l + (n === 1 ? plotW / 2 : (plotW * i) / (n - 1)); };
      var y = function (v) { return m.t + plotH - (v / top) * plotH; };
      var color = cssVar(opts.colorVar);
      var root = s("svg", { viewBox: "0 0 " + width + " " + height, role: "img", "aria-label": opts.aria });
      yAxis(root, ticks, y, m.l, width - m.r, opts.axisFmt || compact);
      root.appendChild(s("line", { class: "axis", x1: m.l, x2: width - m.r, y1: y(0), y2: y(0) }));
      var pts = vals.map(function (v, i) { return x(i) + "," + y(v); });
      root.appendChild(s("path", {
        d: "M" + x(0) + "," + y(0) + "L" + pts.join("L") + "L" + x(n - 1) + "," + y(0) + "Z",
        fill: color, "fill-opacity": 0.1,
      }));
      root.appendChild(s("path", {
        d: "M" + pts.join("L"), fill: "none", stroke: color, "stroke-width": 2,
        "stroke-linejoin": "round", "stroke-linecap": "round",
      }));
      var end = s("circle", { cx: x(n - 1), cy: y(vals[n - 1]), r: 4, fill: color, stroke: cssVar("--surface-1"), "stroke-width": 2 });
      root.appendChild(end);
      root.appendChild(s("text", { class: "strong", x: x(n - 1) + 8, y: y(vals[n - 1]) + 4, text: opts.fmt(vals[n - 1]) }));
      xLabels(root, opts.labels, x, height - 8, plotW);
      if (minV === maxV && n > 1) { /* flat line: nothing extra */ }

      var cross = s("line", { class: "crosshair", y1: m.t, y2: y(0), visibility: "hidden" });
      var dot = s("circle", { r: 4, fill: color, stroke: cssVar("--surface-1"), "stroke-width": 2, visibility: "hidden" });
      root.appendChild(cross);
      root.appendChild(dot);
      var hit = s("rect", { class: "hit", x: m.l - 10, y: m.t, width: plotW + 20, height: plotH });
      hit.addEventListener("mousemove", function (evt) {
        var box = root.getBoundingClientRect();
        var px = ((evt.clientX - box.left) / box.width) * width;
        var i = n === 1 ? 0 : Math.round(((px - m.l) / plotW) * (n - 1));
        i = Math.max(0, Math.min(n - 1, i));
        cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i));
        cross.setAttribute("visibility", "visible");
        dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(vals[i]));
        dot.setAttribute("visibility", "visible");
        showTip(evt, opts.tipHeads[i], opts.tipRows(i));
      });
      hit.addEventListener("mouseleave", function () {
        cross.setAttribute("visibility", "hidden");
        dot.setAttribute("visibility", "hidden");
        hideTip();
      });
      root.appendChild(hit);
      container.appendChild(root);
      container.appendChild(dataTable(
        [opts.categoryName, opts.valueName],
        vals.map(function (v, i) { return [opts.tipHeads[i], opts.fmt(v)]; }), 1));
    }
    renderers.push(draw);
    draw();
  }

  // ---------- horizontal bars (one series) ----------
  function barList(container, opts) {
    function draw() {
      container.textContent = "";
      var rows = opts.rows;
      var width = Math.max(280, container.clientWidth);
      var labelW = Math.min(230, width * 0.48);
      var maxChars = Math.max(6, Math.floor((labelW - 10) / 6.3));
      var fit = function (t) { return t.length > maxChars ? t.slice(0, maxChars - 1) + "…" : t; };
      var rowH = 28;
      var height = rows.length * rowH + 4;
      var maxV = Math.max.apply(null, rows.map(function (r) { return r.value; }).concat([1]));
      var plotW = width - labelW - 36;
      var color = cssVar(opts.colorVar);
      var root = s("svg", { viewBox: "0 0 " + width + " " + height, role: "img", "aria-label": opts.aria });
      rows.forEach(function (r, i) {
        var yTop = i * rowH + 6;
        var w = (r.value / maxV) * plotW;
        var g = s("g");
        g.appendChild(s("text", { x: 0, y: yTop + 12, text: fit(r.label) }));
        g.appendChild(s("path", { d: rightRoundedPath(labelW, yTop + 2, w, 14, 4), fill: color }));
        g.appendChild(s("text", { class: "strong", x: labelW + w + 6, y: yTop + 13, text: int(r.value) }));
        var hit = s("rect", { class: "hit", x: 0, y: i * rowH, width: width, height: rowH });
        hit.addEventListener("mouseenter", function (evt) { showTip(evt, r.label, r.tip); });
        hit.addEventListener("mousemove", moveTip);
        hit.addEventListener("mouseleave", hideTip);
        g.appendChild(hit);
        root.appendChild(g);
      });
      container.appendChild(root);
      container.appendChild(dataTable(["Check", "Findings"], rows.map(function (r) { return [r.label, int(r.value)]; }), 1));
    }
    renderers.push(draw);
    draw();
  }

  function table(containerId, headers, rows, numericFrom) {
    var container = byId(containerId);
    container.textContent = "";
    if (!rows.length) {
      container.appendChild(h("p", { className: "empty", text: "Nothing to show." }));
      return;
    }
    container.appendChild(h("table", {}, [
      h("thead", {}, [h("tr", {}, headers.map(function (x, i) {
        return h("th", { className: numericFrom !== undefined && i >= numericFrom ? "num" : "", text: x });
      }))]),
      h("tbody", {}, rows.map(function (r) {
        return h("tr", {}, r.map(function (cell, i) {
          var td = h("td", { className: numericFrom !== undefined && i >= numericFrom ? "num" : "" });
          if (cell && cell.code) td.appendChild(h("code", { text: cell.code }));
          else td.textContent = String(cell);
          return td;
        }));
      })),
    ]));
  }

  function tile(label, value, note, noteClass) {
    var noteEl = h("div", { className: "note" });
    if (Array.isArray(note)) {
      note.forEach(function (part) {
        noteEl.appendChild(part.cls ? h("span", { className: part.cls, text: part.text }) : document.createTextNode(part.text));
      });
    } else if (note) {
      noteEl.textContent = note;
      if (noteClass) noteEl.className = "note " + noteClass;
    }
    return h("div", { className: "tile" }, [
      h("div", { className: "label", text: label }),
      h("div", { className: "value", text: value }),
      noteEl,
    ]);
  }

  function empty(id, text) {
    var c = byId(id);
    c.textContent = "";
    c.appendChild(h("p", { className: "empty", text: text }));
  }

  // ---------- sections ----------
  var VERDICT = { block: "🛑 Block", needs_changes: "⚠️ Needs changes", looks_safe: "✅ Looks safe" };
  var SEVERITIES = [
    { key: "high", name: "High", colorVar: "--sev-high" },
    { key: "medium", name: "Medium", colorVar: "--sev-medium" },
    { key: "low", name: "Low", colorVar: "--sev-low" },
  ];

  function prName(r, i) {
    var c = r.context || {};
    if (c.pull_request) return "#" + c.pull_request;
    return r.label ? r.label + " " + (i + 1) : "Run " + (i + 1);
  }

  function terraformSection(reports, tiles) {
    if (!reports.length) {
      byId("terraform-lede").textContent = "No Terraform reviews yet. Run terraform-review with --json-output.";
      ["chart-findings", "chart-rules", "table-reviews"].forEach(function (id) { empty(id, "No data."); });
      return;
    }
    var recent = reports.slice(-15);
    var blocked = reports.filter(function (r) { return r.summary.verdict === "block"; }).length;
    var needs = reports.filter(function (r) { return r.summary.verdict === "needs_changes"; }).length;
    var highs = reports.reduce(function (a, r) { return a + r.summary.findings_by_severity.high; }, 0);
    var total = reports.reduce(function (a, r) { return a + r.summary.findings; }, 0);
    byId("terraform-lede").textContent = reports.length + " plan reviews with " + int(total) +
      " findings; " + blocked + " were blocked before apply.";
    tiles.appendChild(tile("Plans reviewed", int(reports.length), blocked + " blocked, " + needs + " need changes"));
    tiles.appendChild(tile("High-severity findings caught", int(highs), "across all reviews, before apply"));

    var names = recent.map(prName);
    columnChart(byId("chart-findings"), {
      aria: "Stacked columns of findings per pull request by severity",
      categories: names,
      tipHeads: recent.map(function (r, i) {
        return "Pull request " + names[i] + " · " + shortDate(r.generated_at) + " · " + VERDICT[r.summary.verdict];
      }),
      categoryName: "Pull request",
      series: SEVERITIES.map(function (sv) {
        return { name: sv.name, colorVar: sv.colorVar, values: recent.map(function (r) { return r.summary.findings_by_severity[sv.key]; }) };
      }),
      fmt: int,
      extraRows: function (i) {
        return [{ label: "Cost change", value: signedMoney(recent[i].summary.cost_delta_monthly_usd, "USD") + "/mo" }];
      },
    });

    var counts = {};
    var titles = {};
    reports.forEach(function (r) {
      (r.details.findings || []).forEach(function (f) {
        counts[f.rule] = (counts[f.rule] || 0) + 1;
        titles[f.rule] = f.title;
      });
    });
    var rules = Object.keys(counts).sort(function (a, b) { return counts[b] - counts[a] || (a < b ? -1 : 1); }).slice(0, 7);
    if (rules.length) {
      barList(byId("chart-rules"), {
        aria: "Horizontal bars of the most frequent checks",
        colorVar: "--series-1",
        rows: rules.map(function (rule) {
          return {
            label: rule + " " + titles[rule],
            value: counts[rule],
            tip: [{ label: "Findings", value: int(counts[rule]) }],
          };
        }),
      });
    } else {
      empty("chart-rules", "No findings yet.");
    }

    table("table-reviews",
      ["Pull request", "Date", "Verdict", "High", "Medium", "Low", "Cost change/month"],
      reports.slice(-8).reverse().map(function (r) {
        var i = reports.indexOf(r);
        var sv = r.summary.findings_by_severity;
        return [prName(r, i), shortDate(r.generated_at), VERDICT[r.summary.verdict], sv.high, sv.medium, sv.low,
          signedMoney(r.summary.cost_delta_monthly_usd, "USD")];
      }), 3);
  }

  function costSection(reports, tiles) {
    reports = reports.filter(function (r) { return r.summary.currency; });
    if (!reports.length) {
      byId("cost-lede").textContent = "No cost reports yet. Run cost-report with --json-output.";
      ["chart-weekly", "chart-idle", "chart-daily", "table-idle"].forEach(function (id) { empty(id, "No data."); });
      return;
    }
    var latest = reports[reports.length - 1];
    var sm = latest.summary;
    var cur = sm.currency;
    byId("cost-lede").textContent = "Latest report covers " + sm.period_start + " to " + sm.period_end +
      ". Monthly run-rate " + money(sm.monthly_run_rate, cur) + ".";
    var change = sm.week_change_pct;
    tiles.appendChild(tile("Spend, last 7 days", money(sm.this_week, cur), change === null
      ? "no earlier week to compare"
      : [
        { text: (change >= 0 ? "▲ " : "▼ ") + pct(change), cls: change > 0 ? "delta-bad" : "delta-good" },
        { text: " vs the week before" },
      ]));
    tiles.appendChild(tile("Idle resources", money(sm.idle_savings_monthly, cur) + "/mo",
      sm.idle_resources + " found in the latest report"));
    tiles.appendChild(tile("Reservation savings", money(sm.reservation_savings_monthly, cur) + "/mo",
      sm.reservation_candidates + " steady workloads"));

    var heads = reports.map(function (r) { return "Week to " + shortDate(r.summary.period_end + "T00:00:00Z"); });
    var labels = reports.map(function (r) { return shortDate(r.summary.period_end + "T00:00:00Z"); });
    lineChart(byId("chart-weekly"), {
      aria: "Line of weekly spend per cost report",
      values: reports.map(function (r) { return r.summary.this_week; }),
      labels: labels,
      tipHeads: heads,
      colorVar: "--series-1",
      categoryName: "Week",
      valueName: "Spend",
      fmt: function (v) { return money(v, cur); },
      axisFmt: function (v) { return money(v, cur); },
      tipRows: function (i) {
        var r = reports[i].summary;
        return [
          { label: "Spend", value: money(r.this_week, cur) },
          { label: "Change vs week before", value: pct(r.week_change_pct) },
          { label: "Monthly run-rate", value: money(r.monthly_run_rate, cur) },
        ];
      },
    });

    columnChart(byId("chart-idle"), {
      aria: "Columns of estimated monthly saving from idle resources per report",
      categories: labels,
      tipHeads: heads,
      categoryName: "Week",
      series: [{ name: "Idle saving/month", colorVar: "--series-2", values: reports.map(function (r) { return r.summary.idle_savings_monthly; }) }],
      fmt: function (v) { return money(v, cur); },
      axisFmt: function (v) { return money(v, cur); },
      labelLast: true,
      extraRows: function (i) { return [{ label: "Idle resources", value: int(reports[i].summary.idle_resources) }]; },
    });

    var daily = latest.details.daily || [];
    var services = Object.keys(latest.details.by_service || {});
    var shown = services.slice(0, 5);
    var rest = services.slice(5);
    var series = shown.map(function (name, k) {
      return { name: name, colorVar: "--series-" + (k + 1), values: daily.map(function (d) { return d.by_service[name] || 0; }) };
    });
    if (rest.length) {
      series.push({
        name: "Other (" + rest.length + ")", colorVar: "--other",
        values: daily.map(function (d) { return rest.reduce(function (a, nme) { return a + (d.by_service[nme] || 0); }, 0); }),
      });
    }
    byId("daily-caption").textContent = "Daily spend by service, " + sm.period_start + " to " + sm.period_end;
    columnChart(byId("chart-daily"), {
      aria: "Stacked columns of daily spend by service",
      categories: daily.map(function (d) { return shortDate(d.date + "T00:00:00Z"); }),
      tipHeads: daily.map(function (d) { return shortDate(d.date + "T00:00:00Z"); }),
      categoryName: "Day",
      series: series,
      fmt: function (v) { return money(v, cur, 2); },
      axisFmt: function (v) { return money(v, cur); },
      height: 240,
    });

    table("table-idle", ["Resource", "Issue", "Suggested action", "Risk", "Saving/month"],
      (latest.details.idle_resources || []).map(function (i) {
        return [{ code: i.resource }, i.issue, i.suggested_action, i.risk, money(i.monthly_saving_estimate, cur, 2)];
      }), 4);
  }

  function aksSection(reports, tiles) {
    if (!reports.length) {
      byId("aks-lede").textContent = "No AKS checks yet. Run aks-troubleshoot with --json-output.";
      ["chart-aks", "table-aks"].forEach(function (id) { empty(id, "No data."); });
      return;
    }
    var latest = reports[reports.length - 1];
    var sm = latest.summary;
    byId("aks-lede").textContent = "Namespace " + sm.namespace + ": " + sm.unhealthy_pods + " of " + sm.pods +
      " pods unhealthy at the latest check, on " + sm.nodes + " nodes.";
    tiles.appendChild(tile("Failing AKS workloads", int(sm.failing_workloads),
      sm.unhealthy_pods + " unhealthy pods in " + sm.namespace));

    columnChart(byId("chart-aks"), {
      aria: "Columns of failing workloads per AKS check",
      categories: reports.map(function (r) { return shortDate(r.generated_at); }),
      tipHeads: reports.map(function (r) { return "Check on " + shortDate(r.generated_at) + " · " + r.summary.namespace; }),
      categoryName: "Check",
      series: [{ name: "Failing workloads", colorVar: "--series-1", values: reports.map(function (r) { return r.summary.failing_workloads; }) }],
      fmt: int,
      labelLast: true,
      height: 180,
      extraRows: function (i) {
        var r = reports[i];
        var names = (r.details.workloads || []).map(function (w) { return w.workload; });
        return [{ label: "Unhealthy pods", value: int(r.summary.unhealthy_pods) }]
          .concat(names.length ? [{ label: names.join(", "), value: "" }] : []);
      },
    });

    var rows = [];
    (latest.details.workloads || []).forEach(function (w) {
      (w.findings.length ? w.findings : [{ issue: w.status, likely_cause: "", suggested_fix: "" }]).forEach(function (f) {
        rows.push([{ code: w.workload }, f.issue, f.likely_cause, f.suggested_fix, w.restarts]);
      });
    });
    table("table-aks", ["Workload", "Issue", "Likely cause", "Suggested fix", "Restarts"], rows, 4);
  }

  // ---------- page ----------
  function main() {
    if (!DATA) {
      byId("tiles").appendChild(h("p", { className: "empty", text: "No data found (data/reports.js)." }));
      return;
    }
    document.title = DATA.title + ": results dashboard";
    byId("title").textContent = DATA.title;
    byId("demo-banner").hidden = !DATA.demo;
    var counts = ["terraform-review", "azure-cost", "aks-troubleshoot"].map(function (a) {
      return (DATA.reports[a] || []).length;
    });
    byId("meta").textContent = "Built " + DATA.built_at.replace("T", " ").replace("Z", " UTC") +
      " · " + (counts[0] + counts[1] + counts[2]) + " reports · v" + DATA.tool_version;
    var tiles = byId("tiles");
    terraformSection(DATA.reports["terraform-review"] || [], tiles);
    costSection(DATA.reports["azure-cost"] || [], tiles);
    aksSection(DATA.reports["aks-troubleshoot"] || [], tiles);

    var timer = null;
    var lastWidth = window.innerWidth;
    window.addEventListener("resize", function () {
      if (window.innerWidth === lastWidth) return;
      lastWidth = window.innerWidth;
      clearTimeout(timer);
      timer = setTimeout(function () { renderers.forEach(function (r) { r(); }); }, 120);
    });
    if (window.matchMedia) {
      window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", function () {
        renderers.forEach(function (r) { r(); });
      });
    }
  }

  main();
})();
