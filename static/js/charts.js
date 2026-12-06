// =============================================================================
// charts.js — Dashboard & Reports charts + safe auto-download + delete toggles
// =============================================================================
(function () {
  document.addEventListener("DOMContentLoaded", function () {
    // ── Dashboard auto-download (from validated server endpoint) ────────────
    const dlMeta = document.querySelector('meta[name="auto-download-url"]');
    if (dlMeta) {
      const url = dlMeta.getAttribute("content");
      if (url && url.startsWith("/")) {
        window.location.href = url;
      }
    }

    // ── Dashboard global stats doughnut chart ───────────────────────────────
    const globalEl = document.getElementById("global-stats-data");
    const globalCanvas = document.getElementById("globalStatsChart");
    if (globalEl && globalCanvas && typeof Chart !== "undefined") {
      try {
        const stats = JSON.parse(globalEl.textContent || "{}");
        const extendedColors = [
          "#00f2fe", "#4facfe", "#32ccbc", "#90f7ec", "#ffc83c",
          "#ffb129", "#f6d365", "#fda085", "#be6e5e", "#ff758c",
          "#ff7eb3", "#dd2476", "#a18cd1", "#fbc2eb", "#84fab0",
          "#8fd3f4", "#fccb90", "#d57eeb", "#e0c3fc", "#8ec5fc",
          "#40e0d0", "#ff8c00", "#ff0080", "#c2e59c",
        ];
        const rawLabels = stats.labels || [];
        const rawData = stats.data || [];
        const totalTests = rawData.reduce((sum, val) => sum + (Number(val) || 0), 0);

        const globalChart = new Chart(globalCanvas.getContext("2d"), {
          type: "doughnut",
          data: {
            labels: rawLabels,
            datasets: [
              {
                data: rawData,
                backgroundColor: extendedColors,
                borderWidth: 2,
                borderColor: "rgba(255,255,255,0.12)",
                hoverOffset: 10,
              },
            ],
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            layout: { padding: 8 },
            plugins: {
              legend: { display: false },
              tooltip: {
                backgroundColor: "rgba(12, 24, 32, 0.95)",
                titleColor: "#ffc83c",
                bodyColor: "#ffffff",
                borderColor: "rgba(255, 255, 255, 0.18)",
                borderWidth: 1,
                padding: 10,
                cornerRadius: 10,
              },
            },
            cutout: "58%",
          },
        });

        const legendContainer = document.getElementById("globalStatsLegend");
        if (legendContainer) {
          legendContainer.textContent = "";
          rawLabels.forEach((label, idx) => {
            const count = Number(rawData[idx]) || 0;
            const pct = totalTests > 0 ? Math.round((count / totalTests) * 100) : 0;
            const color = extendedColors[idx % extendedColors.length];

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

            item.addEventListener("click", () => {
              globalChart.toggleDataVisibility(idx);
              globalChart.update();
              item.classList.toggle("is-hidden", !globalChart.getDataVisibility(idx));
            });

            legendContainer.appendChild(item);
          });
        }
      } catch (e) {
        // ignore chart parse error
      }
    }

    // ── Reports page charts ─────────────────────────────────────────────────
    const reportsEl = document.getElementById("reports-tests-data");
    const pieCanvas = document.getElementById("pieChart");
    const barCanvas = document.getElementById("barChart");
    if (reportsEl && pieCanvas && barCanvas && typeof Chart !== "undefined") {
      try {
        const tests = JSON.parse(reportsEl.textContent || "[]");
        const diagnosisCounts = {
          Normal: 0,
          "Red-Green": 0,
          "Blue-Yellow": 0,
          Other: 0,
        };

        tests.forEach(function (t) {
          const d = (t.diagnosis || "").toLowerCase();
          if (
            d.includes("normal") ||
            d.includes("no color") ||
            d.includes("no deficiency")
          ) {
            diagnosisCounts.Normal++;
          } else if (
            d.includes("red-green") ||
            d.includes("protan") ||
            d.includes("deutan") ||
            d.includes("green")
          ) {
            diagnosisCounts["Red-Green"]++;
          } else if (
            d.includes("blue-yellow") ||
            d.includes("yellow") ||
            d.includes("tritan")
          ) {
            diagnosisCounts["Blue-Yellow"]++;
          } else {
            diagnosisCounts.Other++;
          }
        });

        new Chart(pieCanvas.getContext("2d"), {
          type: "pie",
          data: {
            labels: [
              "Normal Vision",
              "Red-Green Deficiency",
              "Blue-Yellow Deficiency",
              "Other",
            ],
            datasets: [
              {
                data: [
                  diagnosisCounts.Normal,
                  diagnosisCounts["Red-Green"],
                  diagnosisCounts["Blue-Yellow"],
                  diagnosisCounts.Other,
                ],
                backgroundColor: [
                  "rgba(76, 175, 80, 0.8)",
                  "rgba(255, 152, 0, 0.8)",
                  "rgba(33, 150, 243, 0.8)",
                  "rgba(158, 158, 158, 0.8)",
                ],
                borderWidth: 0,
              },
            ],
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
              legend: {
                position: "bottom",
                labels: { color: "white" },
              },
            },
          },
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

        new Chart(barCanvas.getContext("2d"), {
          type: "bar",
          data: {
            labels: barLabels.length ? barLabels : ["No Data"],
            datasets: [
              {
                label: "Tests Taken",
                data: barData.length ? barData : [0],
                backgroundColor: "rgba(79, 172, 254, 0.7)",
                borderRadius: 8,
                borderWidth: 0,
              },
            ],
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: { legend: { display: false } },
            scales: {
              x: {
                ticks: { color: "white" },
                grid: { color: "rgba(255,255,255,0.1)" },
              },
              y: {
                beginAtZero: true,
                ticks: { color: "white", stepSize: 1 },
                grid: { color: "rgba(255,255,255,0.1)" },
              },
            },
          },
        });
      } catch (e) {
        // ignore chart error
      }
    }

    // ── Reports delete-row inline confirm toggles ───────────────────────────
    document.querySelectorAll(".toggle-delete-report").forEach(function (btn) {
      btn.addEventListener("click", function (e) {
        e.stopPropagation();
        const id = btn.getAttribute("data-report-id");
        const box = document.getElementById("del-form-" + id);
        if (box) {
          box.style.display = box.style.display === "none" ? "flex" : "none";
        }
      });
    });

    document.querySelectorAll(".inline-confirm-form").forEach(function (frm) {
      frm.addEventListener("click", function (e) {
        e.stopPropagation();
      });
    });
  });
})();
