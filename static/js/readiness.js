// =============================================================================
// readiness.js — Browser-side Display Readiness check (CSP-compliant)
// =============================================================================
(function () {
  const STORAGE_KEY = "cvdd_display_readiness";

  function detectGamut() {
    if (window.matchMedia && window.matchMedia("(color-gamut: p3)").matches) {
      return "p3";
    }
    if (window.matchMedia && window.matchMedia("(color-gamut: srgb)").matches) {
      return "srgb";
    }
    return "unknown";
  }

  function loadState() {
    try {
      const raw = sessionStorage.getItem(STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") {
          return {
            checked: Boolean(parsed.checked),
            contrast_ok: Boolean(parsed.contrast_ok),
            filters_off: Boolean(parsed.filters_off),
            lighting_ok: Boolean(parsed.lighting_ok),
          };
        }
      }
    } catch (e) {
      // Ignore storage errors
    }
    return {
      checked: false,
      contrast_ok: false,
      filters_off: false,
      lighting_ok: false,
    };
  }

  function saveState(st) {
    try {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(st));
    } catch (e) {
      // Ignore storage errors
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    const banner = document.getElementById("drBanner");
    if (!banner) return;

    const toggleBtn = document.getElementById("drToggleBtn");
    const bodyEl = document.getElementById("drBody");
    const statusText = document.getElementById("drStatusText");
    const cContrast = document.getElementById("drContrastOk");
    const cFilters = document.getElementById("drFiltersOff");
    const cLighting = document.getElementById("drLightingOk");

    const state = loadState();
    if (cContrast) cContrast.checked = state.contrast_ok;
    if (cFilters) cFilters.checked = state.filters_off;
    if (cLighting) cLighting.checked = state.lighting_ok;

    function syncUIAndFields() {
      const bwMode = document.body.classList.contains("bw-mode");
      const anyInteracted =
        state.checked ||
        state.contrast_ok ||
        state.filters_off ||
        state.lighting_ok;

      let tone = "muted";
      let label = "Not Verified";
      if (anyInteracted) {
        state.checked = true;
        if (state.contrast_ok && state.filters_off && state.lighting_ok && !bwMode) {
          tone = "good";
          label = "Optimal (User-Verified)";
        } else {
          tone = "warn";
          label = bwMode
            ? "Suboptimal (B/W UI Mode Active)"
            : "Suboptimal (Conditions Flagged)";
        }
      }

      banner.setAttribute("data-tone", tone);
      if (statusText) statusText.textContent = label;

      const payload = JSON.stringify({
        checked: state.checked,
        contrast_ok: state.contrast_ok,
        filters_off: state.filters_off,
        lighting_ok: state.lighting_ok,
        bw_mode: bwMode,
        gamut: detectGamut(),
      });

      document
        .querySelectorAll('input[name="displayReadinessJson"]')
        .forEach(function (field) {
          field.value = payload;
        });

      saveState(state);
    }

    if (toggleBtn && bodyEl) {
      toggleBtn.addEventListener("click", function () {
        const isHidden = bodyEl.hasAttribute("hidden");
        if (isHidden) {
          bodyEl.removeAttribute("hidden");
          toggleBtn.setAttribute("aria-expanded", "true");
          toggleBtn.textContent = "Hide";
          if (!state.checked) {
            state.checked = true;
            syncUIAndFields();
          }
        } else {
          bodyEl.setAttribute("hidden", "");
          toggleBtn.setAttribute("aria-expanded", "false");
          toggleBtn.textContent = "Check Screen";
        }
      });
    }

    [
      [cContrast, "contrast_ok"],
      [cFilters, "filters_off"],
      [cLighting, "lighting_ok"],
    ].forEach(function (pair) {
      const el = pair[0];
      const key = pair[1];
      if (!el) return;
      el.addEventListener("change", function () {
        state.checked = true;
        state[key] = Boolean(el.checked);
        syncUIAndFields();
      });
    });

    document.querySelectorAll(".mode-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        setTimeout(syncUIAndFields, 0);
      });
    });

    syncUIAndFields();
  });
})();
