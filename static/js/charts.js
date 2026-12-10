// =============================================================================
// charts.js — Zero-dependency HiDPI Canvas charts & reports interactions
// =============================================================================
(function () {
  function initCharts() {
    const EXTENDED_COLORS = [
      "#00f2fe", "#4facfe", "#32ccbc", "#90f7ec", "#ffc83c",
      "#ffb129", "#f6d365", "#fda085", "#be6e5e", "#ff758c",
      "#ff7eb3", "#dd2476", "#a18cd1", "#fbc2eb", "#84fab0",
      "#8fd3f4", "#fccb90", "#d57eeb", "#e0c3fc", "#8ec5fc",
      "#40e0d0", "#ff8c00", "#ff0080", "#c2e59c",
    ];

    // Shared floating tooltip
    let tooltipEl = null;
    function getTooltip() {
      if (!tooltipEl) {
        tooltipEl = document.createElement("div");
        tooltipEl.style.cssText =
          "position:fixed;z-index:9999;pointer-events:none;display:none;" +
          "background:rgba(12,24,32,0.96);color:#fff;border:1px solid rgba(255,255,255,0.18);" +
          "border-radius:10px;padding:8px 12px;font-size:12.5px;line-height:1.4;" +
          "box-shadow:0 8px 24px rgba(0,0,0,0.45);max-width:260px;";
        document.body.appendChild(tooltipEl);
      }
      return tooltipEl;
    }

    function showTooltip(x, y, title, body) {
      const tip = getTooltip();
      tip.textContent = "";
      const tEl = document.createElement("div");
      tEl.style.cssText = "font-weight:700;color:#ffc83c;margin-bottom:2px;";
      tEl.textContent = title;
      const bEl = document.createElement("div");
      bEl.textContent = body;
      tip.appendChild(tEl);
      tip.appendChild(bEl);
      tip.style.display = "block";
      const left = Math.min(x + 14, window.innerWidth - tip.offsetWidth - 12);
      const top = Math.max(12, y - tip.offsetHeight - 10);
      tip.style.left = left + "px";
      tip.style.top = top + "px";
    }

    function hideTooltip() {
      if (tooltipEl) tooltipEl.style.display = "none";
    }

    function setupCanvas(canvas) {
      const rect = canvas.parentElement
        ? canvas.parentElement.getBoundingClientRect()
        : canvas.getBoundingClientRect();
      const w = Math.max(180, Math.floor(rect.width || canvas.clientWidth || 300));
      const h = Math.max(160, Math.floor(rect.height || canvas.clientHeight || 220));
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = w * dpr;
      canvas.height = h * dpr;
      canvas.style.width = w + "px";
      canvas.style.height = h + "px";
      const ctx = canvas.getContext("2d");
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      return { ctx, w, h };
    }

    // Generic doughnut / pie renderer with hover detection
    function createCircularChart(canvas, config) {
      const labels = config.labels || [];
      const data = config.data || [];
      const colors = config.colors || EXTENDED_COLORS;
      const cutoutRatio = config.cutoutRatio || 0;
      const bottomLegend = Boolean(config.bottomLegend);
      const hidden = new Set();
      let hoverIdx = -1;
      let geometry = [];

      function draw() {
        const { ctx, w, h } = setupCanvas(canvas);
        ctx.clearRect(0, 0, w, h);

        const legendReserve = bottomLegend ? 54 : 0;
        const chartH = Math.max(120, h - legendReserve);
        const cx = w / 2;
        const cy = chartH / 2;
        const outerR = Math.max(36, Math.min(w, chartH) * 0.43);
        const innerR = outerR * cutoutRatio;

        let total = 0;
        data.forEach(function (v, idx) {
          if (!hidden.has(idx)) total += Number(v) || 0;
        });

        geometry = [];
        if (total <= 0) {
          ctx.beginPath();
          ctx.arc(cx, cy, outerR, 0, Math.PI * 2);
          if (innerR > 0) ctx.arc(cx, cy, innerR, Math.PI * 2, 0, true);
          ctx.fillStyle = "rgba(255,255,255,0.12)";
          ctx.fill();
          ctx.fillStyle = "rgba(255,255,255,0.72)";
          ctx.font = "600 13px 'Segoe UI', sans-serif";
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillText("No data yet", cx, cy);
        } else {
          let angle = -Math.PI / 2;
          data.forEach(function (val, idx) {
            if (hidden.has(idx)) return;
            const num = Number(val) || 0;
            if (num <= 0) return;
            const sweep = (num / total) * Math.PI * 2;
            const start = angle;
            const end = angle + sweep;
            const isHover = idx === hoverIdx;
            const mid = start + sweep / 2;
            const offset = isHover ? 6 : 0;
            const scx = cx + Math.cos(mid) * offset;
            const scy = cy + Math.sin(mid) * offset;

            ctx.beginPath();
            ctx.arc(scx, scy, outerR, start, end);
            if (innerR > 0) {
              ctx.arc(scx, scy, innerR, end, start, true);
            } else {
              ctx.lineTo(scx, scy);
            }
            ctx.closePath();
            ctx.fillStyle = colors[idx % colors.length];
            ctx.fill();
            ctx.lineWidth = 2;
            ctx.strokeStyle = "rgba(15, 32, 39, 0.7)";
            ctx.stroke();

            geometry.push({
              idx: idx,
              start: start,
              end: end,
              cx: scx,
              cy: scy,
              outerR: outerR,
              innerR: innerR,
              value: num,
              pct: Math.round((num / total) * 100),
              label: String(labels[idx] || ""),
            });
            angle = end;
          });
        }

        if (bottomLegend && labels.length) {
          ctx.font = "12px 'Segoe UI', sans-serif";
          ctx.textBaseline = "middle";
          ctx.textAlign = "left";
          const cols = w > 340 ? 2 : 1;
          const colW = w / cols;
          const startY = chartH + 14;
          labels.forEach(function (lbl, idx) {
            const col = idx % cols;
            const row = Math.floor(idx / cols);
            const lx = col * colW + 12;
            const ly = startY + row * 20;
            if (ly > h - 6) return;
            ctx.fillStyle = colors[idx % colors.length];
            ctx.beginPath();
            ctx.arc(lx + 5, ly, 5, 0, Math.PI * 2);
            ctx.fill();
            ctx.fillStyle = "rgba(255,255,255,0.9)";
            ctx.fillText(String(lbl), lx + 16, ly);
          });
        }
      }

      canvas.addEventListener("mousemove", function (e) {
        const rect = canvas.getBoundingClientRect();
        const mx = e.clientX - rect.left;
        const my = e.clientY - rect.top;
        let hit = null;
        for (let i = 0; i < geometry.length; i++) {
          const g = geometry[i];
          const dx = mx - g.cx;
          const dy = my - g.cy;
          const dist = Math.hypot(dx, dy);
          if (dist < g.innerR || dist > g.outerR) continue;
          let ang = Math.atan2(dy, dx);
          if (ang < -Math.PI / 2) ang += Math.PI * 2;
          if (ang >= g.start && ang <= g.end) {
            hit = g;
            break;
          }
        }
        const nextHover = hit ? hit.idx : -1;
        if (nextHover !== hoverIdx) {
          hoverIdx = nextHover;
          draw();
        }
        if (hit) {
          showTooltip(e.clientX, e.clientY, hit.label, `${hit.value} tests (${hit.pct}%)`);
        } else {
          hideTooltip();
        }
      });

      canvas.addEventListener("mouseleave", function () {
        if (hoverIdx !== -1) {
          hoverIdx = -1;
          draw();
        }
        hideTooltip();
      });

      draw();
      return {
        toggle: function (idx) {
          if (hidden.has(idx)) hidden.delete(idx);
          else hidden.add(idx);
          draw();
          return !hidden.has(idx);
        },
        redraw: draw,
      };
    }

    // ── Global stats doughnut chart (about.html) ────────────────────────────
    const globalEl = document.getElementById("global-stats-data");
    const globalCanvas = document.getElementById("globalStatsChart");
    let globalInstance = null;

    if (globalEl && globalCanvas) {
      try {
        const stats = JSON.parse(globalEl.textContent || "{}");
        const rawLabels = stats.labels || [];
        const rawData = stats.data || [];
        const totalTests = rawData.reduce(function (sum, val) {
          return sum + (Number(val) || 0);
        }, 0);

        globalInstance = createCircularChart(globalCanvas, {
          labels: rawLabels,
          data: rawData,
          colors: EXTENDED_COLORS,
          cutoutRatio: 0.58,
          bottomLegend: false,
        });

        const legendContainer = document.getElementById("globalStatsLegend");
        if (legendContainer) {
          legendContainer.textContent = "";
          rawLabels.forEach(function (label, idx) {
            const count = Number(rawData[idx]) || 0;
            const pct = totalTests > 0 ? Math.round((count / totalTests) * 100) : 0;
            const color = EXTENDED_COLORS[idx % EXTENDED_COLORS.length];

            const item = document.createElement("button");
            item.type = "button";
            item.className = "legend-item";

            const left = document.createElement("span");
            left.className = "legend-left";

            const dot = document.createElement("span");
            dot.className = "legend-dot";
            dot.style.backgroundColor = color;

            const text = document.createElement("span");
            text.textContent = String(label || "");

            const val = document.createElement("span");
            val.className = "legend-count";
            val.textContent = `${count} (${pct}%)`;

            left.appendChild(dot);
            left.appendChild(text);
            item.appendChild(left);
            item.appendChild(val);

            item.addEventListener("click", function () {
              const visible = globalInstance.toggle(idx);
              item.classList.toggle("is-hidden", !visible);
            });

            legendContainer.appendChild(item);
          });
        }
      } catch (e) {
        // ignore chart parse error
      }
    }

    // ── Reports page charts (reports.html) ──────────────────────────────────
    const reportsEl = document.getElementById("reports-tests-data");
    const pieCanvas = document.getElementById("pieChart");
    const barCanvas = document.getElementById("barChart");
    let pieInstance = null;
    let drawBarChart = null;

    if (reportsEl && pieCanvas && barCanvas) {
      try {
        const tests = JSON.parse(reportsEl.textContent || "[]");
        const diagnosisCounts = { Normal: 0, "Red-Green": 0, "Blue-Yellow": 0, Other: 0 };

        tests.forEach(function (t) {
          const d = (t.diagnosis || "").toLowerCase();
          if (d.includes("normal")) diagnosisCounts.Normal++;
          else if (
            d.includes("red") ||
            d.includes("green") ||
            d.includes("protan") ||
            d.includes("deutan")
          ) {
            diagnosisCounts["Red-Green"]++;
          } else if (d.includes("blue") || d.includes("yellow") || d.includes("tritan")) {
            diagnosisCounts["Blue-Yellow"]++;
          } else {
            diagnosisCounts.Other++;
          }
        });

        pieInstance = createCircularChart(pieCanvas, {
          labels: ["Normal Vision", "Red-Green Deficiency", "Blue-Yellow Deficiency", "Other"],
          data: [
            diagnosisCounts.Normal,
            diagnosisCounts["Red-Green"],
            diagnosisCounts["Blue-Yellow"],
            diagnosisCounts.Other,
          ],
          colors: [
            "rgba(76, 175, 80, 0.85)",
            "rgba(255, 152, 0, 0.85)",
            "rgba(33, 150, 243, 0.85)",
            "rgba(158, 158, 158, 0.85)",
          ],
          cutoutRatio: 0,
          bottomLegend: true,
        });

        const dateCounts = {};
        tests.forEach(function (t) {
          const ts = t.timestamp || "";
          const date = ts.split(" ")[0] || ts;
          dateCounts[date] = (dateCounts[date] || 0) + 1;
        });
        const sortedDates = Object.keys(dateCounts).sort();
        const months = [
          "Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
        ];
        const barLabels = sortedDates.map(function (d) {
          const parts = d.split("-");
          if (parts.length === 3) {
            return parts[2] + " " + months[parseInt(parts[1], 10) - 1];
          }
          return d;
        });
        const barData = sortedDates.map(function (d) {
          return dateCounts[d];
        });

        const finalLabels = barLabels.length ? barLabels : ["No Data"];
        const finalData = barData.length ? barData : [0];
        let barRects = [];
        let hoverBar = -1;

        drawBarChart = function () {
          const { ctx, w, h } = setupCanvas(barCanvas);
          ctx.clearRect(0, 0, w, h);

          const padL = 36;
          const padR = 16;
          const padT = 14;
          const padB = 34;
          const plotW = Math.max(60, w - padL - padR);
          const plotH = Math.max(60, h - padT - padB);
          const maxVal = Math.max(1, Math.max.apply(null, finalData));

          ctx.font = "11.5px 'Segoe UI', sans-serif";
          ctx.textAlign = "right";
          ctx.textBaseline = "middle";

          const steps = Math.min(5, maxVal);
          for (let s = 0; s <= steps; s++) {
            const val = Math.round((maxVal * s) / steps);
            const y = padT + plotH - (val / maxVal) * plotH;
            ctx.strokeStyle = "rgba(255,255,255,0.1)";
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(padL, y);
            ctx.lineTo(padL + plotW, y);
            ctx.stroke();

            ctx.fillStyle = "rgba(255,255,255,0.8)";
            ctx.fillText(String(val), padL - 8, y);
          }

          barRects = [];
          const slotW = plotW / finalLabels.length;
          const barW = Math.min(44, Math.max(14, slotW * 0.56));
          finalLabels.forEach(function (lbl, idx) {
            const val = Number(finalData[idx]) || 0;
            const bh = (val / maxVal) * plotH;
            const bx = padL + idx * slotW + (slotW - barW) / 2;
            const by = padT + plotH - bh;
            const r = Math.min(8, barW / 2, bh);

            ctx.fillStyle = idx === hoverBar ? "#00f2fe" : "rgba(79, 172, 254, 0.78)";
            if (bh > 0) {
              ctx.beginPath();
              ctx.moveTo(bx, by + bh);
              ctx.lineTo(bx, by + r);
              ctx.quadraticCurveTo(bx, by, bx + r, by);
              ctx.lineTo(bx + barW - r, by);
              ctx.quadraticCurveTo(bx + barW, by, bx + barW, by + r);
              ctx.lineTo(bx + barW, by + bh);
              ctx.closePath();
              ctx.fill();
            }

            ctx.fillStyle = "rgba(255,255,255,0.85)";
            ctx.textAlign = "center";
            ctx.textBaseline = "top";
            ctx.fillText(String(lbl), padL + idx * slotW + slotW / 2, padT + plotH + 8);

            barRects.push({ idx: idx, x: bx, y: padT, w: barW, h: plotH, label: lbl, value: val });
          });
        };

        barCanvas.addEventListener("mousemove", function (e) {
          const rect = barCanvas.getBoundingClientRect();
          const mx = e.clientX - rect.left;
          const my = e.clientY - rect.top;
          let hit = null;
          for (let i = 0; i < barRects.length; i++) {
            const b = barRects[i];
            if (mx >= b.x && mx <= b.x + b.w && my >= b.y && my <= b.y + b.h) {
              hit = b;
              break;
            }
          }
          const next = hit ? hit.idx : -1;
          if (next !== hoverBar) {
            hoverBar = next;
            drawBarChart();
          }
          if (hit) {
            showTooltip(e.clientX, e.clientY, String(hit.label), `Tests Taken: ${hit.value}`);
          } else {
            hideTooltip();
          }
        });

        barCanvas.addEventListener("mouseleave", function () {
          if (hoverBar !== -1) {
            hoverBar = -1;
            drawBarChart();
          }
          hideTooltip();
        });

        drawBarChart();
      } catch (e) {
        // ignore chart error
      }
    }

    let resizeTimer = null;
    window.addEventListener("resize", function () {
      if (resizeTimer) clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () {
        if (globalInstance) globalInstance.redraw();
        if (pieInstance) pieInstance.redraw();
        if (drawBarChart) drawBarChart();
      }, 120);
    });

    // ── Reports delete-row inline confirm toggles ───────────────────────────
    document.querySelectorAll(".toggle-delete-report").forEach(function (btn) {
      btn.addEventListener("click", function (e) {
        e.stopPropagation();
        const id = btn.getAttribute("data-report-id");
        const box = document.getElementById("del-confirm-" + id);
        if (box) {
          box.style.display = box.style.display === "block" ? "none" : "block";
        }
      });
    });

    document.querySelectorAll(".cancel-delete-report").forEach(function (btn) {
      btn.addEventListener("click", function (e) {
        e.stopPropagation();
        const id = btn.getAttribute("data-report-id");
        const box = document.getElementById("del-confirm-" + id);
        if (box) {
          box.style.display = "none";
        }
      });
    });

    document.querySelectorAll(".inline-delete-box").forEach(function (box) {
      box.addEventListener("click", function (e) {
        e.stopPropagation();
      });
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initCharts);
  } else {
    initCharts();
  }
})();
