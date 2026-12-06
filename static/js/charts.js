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
        const wrappedLabels = rawLabels.map((lbl) => {
          const text = String(lbl || "");
          if (text.length <= 32) return text;
          const parenIdx = text.indexOf(" (");
          if (parenIdx > 6 && parenIdx < text.length - 4) {
            return [text.slice(0, parenIdx), text.slice(parenIdx + 1)];
          }
          const mid = Math.floor(text.length / 2);
          const splitAt = text.lastIndexOf(" ", mid + 6);
          return splitAt > 8 ? [text.slice(0, splitAt), text.slice(splitAt + 1)] : text;
        });

        new Chart(globalCanvas.getContext("2d"), {
          type: "doughnut",
          data: {
            labels: wrappedLabels,
            datasets: [
              {
                data: stats.data || [],
                backgroundColor: extendedColors,
                borderWidth: 2,
                borderColor: "rgba(255,255,255,0.1)",
                hoverOffset: 12,
              },
            ],
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            layout: { padding: { top: 8, right: 8, bottom: 4, left: 8 } },
            plugins: {
              legend: {
                position: "bottom",
                align: "start",
                display: true,
                labels: {
                  color: "white",
                  boxWidth: 12,
                  padding: 14,
                  usePointStyle: true,
                  font: { size: 12.5, family: "'Segoe UI', sans-serif" },
                },
              },
            },
            cutout: "54%",
          },
        });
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
