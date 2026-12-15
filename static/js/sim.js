// =============================================================================
// sim.js — Browser-side CVD image simulator using Machado (2009) linear-sRGB
//          LMS dichromacy matrices with precomputed LUTs (CSP-compliant)
// =============================================================================
(function () {
  // Precompute 8-bit sRGB -> linear [0..1] LUT
  const SRGB_TO_LIN = new Float32Array(256);
  for (let i = 0; i < 256; i++) {
    const c = i / 255;
    SRGB_TO_LIN[i] = c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  }

  // Precompute linear [0..1] -> 8-bit sRGB LUT (4096 steps for smooth accuracy)
  const LIN_STEPS = 4096;
  const LIN_TO_SRGB = new Uint8Array(LIN_STEPS + 1);
  for (let i = 0; i <= LIN_STEPS; i++) {
    const c = i / LIN_STEPS;
    const s = c <= 0.0031308 ? c * 12.92 : 1.055 * Math.pow(c, 1 / 2.4) - 0.055;
    LIN_TO_SRGB[i] = Math.max(0, Math.min(255, Math.round(s * 255)));
  }

  // Machado et al. (2009) severity=1.0 linear-sRGB confusion matrices
  const CVD_MATRICES = {
    protanopia: [
      0.152286, 1.052583, -0.204868,
      0.114503, 0.786281,  0.099216,
     -0.003882, -0.048116, 1.051998,
    ],
    deuteranopia: [
      0.367322, 0.860646, -0.227968,
      0.280085, 0.672501,  0.047413,
     -0.011820, 0.042940,  0.968881,
    ],
    tritanopia: [
      1.255528, -0.076749, -0.178779,
     -0.078411,  0.930809,  0.147602,
      0.004733,  0.691367,  0.303900,
    ],
  };

  document.addEventListener("DOMContentLoaded", function () {
    const upload = document.getElementById("imageUpload");
    const original = document.getElementById("originalImage");
    const simulated = document.getElementById("simulatedImage");
    const visionType = document.getElementById("visionType");
    const simErr = document.getElementById("simUploadError");
    const sevBar = document.getElementById("simSeverityBar");
    const sevRange = document.getElementById("simSeverityRange");
    const sevLabel = document.getElementById("simSeverityLabel");
    const applyProfileBtn = document.getElementById("applyMyProfileBtn");
    const presetEl = document.getElementById("sim-preset-data");

    let simPreset = null;
    if (presetEl) {
      try {
        simPreset = JSON.parse(presetEl.textContent || "null");
      } catch (e) {
        simPreset = null;
      }
    }

    if (!upload || !original || !simulated) return;

    function getSeverityAlpha() {
      if (!sevRange) return 1.0;
      const pct = Math.max(0, Math.min(100, parseInt(sevRange.value || "100", 10)));
      return pct / 100;
    }

    function syncSeverityUI() {
      const type = visionType ? visionType.value : "normal";
      if (sevBar) {
        sevBar.classList.toggle("is-visible", type !== "normal");
      }
      if (sevRange && sevLabel) {
        const pct = Math.max(0, Math.min(100, parseInt(sevRange.value || "100", 10)));
        let tier = "Dichromacy";
        if (pct === 0) tier = "Normal";
        else if (pct < 50) tier = "Mild Anomalous";
        else if (pct < 90) tier = "Moderate Anomalous";
        else if (pct < 100) tier = "Severe Anomalous";
        sevLabel.textContent = "Severity: " + pct + "% (" + tier + ")";
      }
    }

    let currentOrigUrl = null;
    let currentSimUrl = null;
    let sourceCanvas = null;
    let cachedSrcData = null;
    let outCanvas = null;
    let outCtx = null;
    let outImageData = null;
    let rafPending = false;
    let simRenderGen = 0;

    function revokeSimUrl() {
      if (currentSimUrl) {
        URL.revokeObjectURL(currentSimUrl);
        currentSimUrl = null;
      }
    }

    function prepareSourceCanvas(imgEl) {
      const natW = imgEl.naturalWidth || imgEl.width;
      const natH = imgEl.naturalHeight || imgEl.height;
      if (!natW || !natH) return null;
      const maxDim = 1400;
      const scale = Math.min(1, maxDim / Math.max(natW, natH));
      const w = Math.max(1, Math.round(natW * scale));
      const h = Math.max(1, Math.round(natH * scale));
      const c = document.createElement("canvas");
      c.width = w;
      c.height = h;
      const ctx = c.getContext("2d", { willReadFrequently: true });
      ctx.drawImage(imgEl, 0, 0, w, h);
      cachedSrcData = ctx.getImageData(0, 0, w, h).data;
      if (!outCanvas) outCanvas = document.createElement("canvas");
      outCanvas.width = w;
      outCanvas.height = h;
      outCtx = outCanvas.getContext("2d");
      outImageData = outCtx.createImageData(w, h);
      return c;
    }

    function scheduleSimulation() {
      syncSeverityUI();
      if (rafPending) return;
      rafPending = true;
      window.requestAnimationFrame(function () {
        rafPending = false;
        applySimulation();
      });
    }

    function applySimulation() {
      syncSeverityUI();
      if (!currentOrigUrl) return;
      const type = visionType ? visionType.value : "normal";
      const alpha = getSeverityAlpha();
      simulated.style.filter = "none";

      if (type === "normal" || !CVD_MATRICES[type] || alpha <= 0) {
        revokeSimUrl();
        simulated.src = currentOrigUrl;
        return;
      }

      if (!sourceCanvas || !cachedSrcData) {
        sourceCanvas = prepareSourceCanvas(original);
      }
      if (!sourceCanvas || !cachedSrcData || !outCanvas || !outCtx || !outImageData) return;

      const src = cachedSrcData;
      const dst = outImageData.data;

      // Interpolate linearly between Identity and Machado (2009) dichromacy matrix
      const base = CVD_MATRICES[type];
      const oneMinus = 1 - alpha;
      const m0 = oneMinus + alpha * base[0], m1 = alpha * base[1],            m2 = alpha * base[2];
      const m3 = alpha * base[3],            m4 = oneMinus + alpha * base[4], m5 = alpha * base[5];
      const m6 = alpha * base[6],            m7 = alpha * base[7],            m8 = oneMinus + alpha * base[8];

      for (let i = 0, len = src.length; i < len; i += 4) {
        const lr = SRGB_TO_LIN[src[i]];
        const lg = SRGB_TO_LIN[src[i + 1]];
        const lb = SRGB_TO_LIN[src[i + 2]];

        let nr = m0 * lr + m1 * lg + m2 * lb;
        let ng = m3 * lr + m4 * lg + m5 * lb;
        let nb = m6 * lr + m7 * lg + m8 * lb;

        if (nr < 0) nr = 0; else if (nr > 1) nr = 1;
        if (ng < 0) ng = 0; else if (ng > 1) ng = 1;
        if (nb < 0) nb = 0; else if (nb > 1) nb = 1;

        dst[i]     = LIN_TO_SRGB[(nr * LIN_STEPS + 0.5) | 0];
        dst[i + 1] = LIN_TO_SRGB[(ng * LIN_STEPS + 0.5) | 0];
        dst[i + 2] = LIN_TO_SRGB[(nb * LIN_STEPS + 0.5) | 0];
        dst[i + 3] = src[i + 3];
      }

      const myGen = ++simRenderGen;
      outCtx.putImageData(outImageData, 0, 0);
      outCanvas.toBlob(function (blob) {
        if (myGen !== simRenderGen || !blob) return;
        revokeSimUrl();
        currentSimUrl = URL.createObjectURL(blob);
        simulated.src = currentSimUrl;
      }, "image/png");
    }

    upload.addEventListener("change", function () {
      const file = this.files[0];
      if (!file) return;
      if (!file.type || !file.type.startsWith("image/")) {
        if (simErr) {
          simErr.textContent = "Please select a valid image file.";
          simErr.style.display = "block";
        }
        return;
      }
      if (simErr) {
        simErr.style.display = "none";
        simErr.style.color = "#ff8a80";
      }

      if (currentOrigUrl) URL.revokeObjectURL(currentOrigUrl);
      revokeSimUrl();
      sourceCanvas = null;
      cachedSrcData = null;

      currentOrigUrl = URL.createObjectURL(file);
      original.onload = function () {
        sourceCanvas = prepareSourceCanvas(original);
        applySimulation();
      };
      original.src = currentOrigUrl;
      simulated.src = currentOrigUrl;
    });

    const simSelectWrap = document.getElementById("simSelectWrap");
    const simSelectBtn = document.getElementById("simSelectBtn");
    const simSelectLabel = document.getElementById("simSelectLabel");
    const simSelectMenu = document.getElementById("simSelectMenu");

    function setVisionSelection(val) {
      if (visionType) visionType.value = val;
      if (simSelectMenu && simSelectLabel) {
        simSelectMenu.querySelectorAll(".sim-select-option").forEach(function (opt) {
          const active = opt.dataset.value === val;
          opt.classList.toggle("is-selected", active);
          opt.setAttribute("aria-selected", active ? "true" : "false");
          if (active) simSelectLabel.textContent = opt.textContent;
        });
      }
    }

    if (simSelectWrap && simSelectBtn && simSelectMenu) {
      const opts = Array.from(simSelectMenu.querySelectorAll(".sim-select-option"));
      opts.forEach(function (opt) { opt.setAttribute("tabindex", "-1"); });

      function closeMenu(refocus) {
        simSelectWrap.classList.remove("is-open");
        simSelectBtn.setAttribute("aria-expanded", "false");
        if (refocus) simSelectBtn.focus();
      }

      function openMenu(focusIdx) {
        simSelectWrap.classList.add("is-open");
        simSelectBtn.setAttribute("aria-expanded", "true");
        const idx = typeof focusIdx === "number" ? focusIdx : Math.max(0, opts.findIndex(function (o) { return o.classList.contains("is-selected"); }));
        if (opts[idx]) opts[idx].focus();
      }

      simSelectBtn.addEventListener("click", function (e) {
        e.stopPropagation();
        if (simSelectWrap.classList.contains("is-open")) closeMenu(false);
        else openMenu();
      });

      simSelectBtn.addEventListener("keydown", function (e) {
        if (e.key === "ArrowDown" || e.key === "ArrowUp" || e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          openMenu();
        }
      });

      opts.forEach(function (opt, idx) {
        opt.addEventListener("click", function () {
          setVisionSelection(opt.dataset.value || "normal");
          closeMenu(true);
          applySimulation();
        });
        opt.addEventListener("keydown", function (e) {
          if (e.key === "ArrowDown") {
            e.preventDefault();
            opts[(idx + 1) % opts.length].focus();
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            opts[(idx - 1 + opts.length) % opts.length].focus();
          } else if (e.key === "Home") {
            e.preventDefault();
            opts[0].focus();
          } else if (e.key === "End") {
            e.preventDefault();
            opts[opts.length - 1].focus();
          } else if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            setVisionSelection(opt.dataset.value || "normal");
            closeMenu(true);
            applySimulation();
          } else if (e.key === "Escape") {
            e.preventDefault();
            closeMenu(true);
          }
        });
      });

      document.addEventListener("click", function (e) {
        if (!simSelectWrap.contains(e.target)) closeMenu(false);
      });

      document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && simSelectWrap.classList.contains("is-open")) closeMenu(true);
      });
    }

    if (visionType) {
      visionType.addEventListener("change", applySimulation);
    }

    if (sevRange) {
      sevRange.addEventListener("input", scheduleSimulation);
    }

    if (applyProfileBtn && simPreset) {
      applyProfileBtn.addEventListener("click", function () {
        if (simPreset.axis) setVisionSelection(simPreset.axis);
        if (sevRange && typeof simPreset.severity === "number") {
          sevRange.value = String(simPreset.severity);
        }
        applySimulation();
        if (!currentOrigUrl && simErr) {
          simErr.style.color = "#ffc83c";
          simErr.textContent = "Illustrative axis preset loaded! Please select an image above to preview it.";
          simErr.style.display = "block";
        }
      });
    }

    syncSeverityUI();
  });
})();
