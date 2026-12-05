// =============================================================================
// sim.js — Browser-side CVD image simulator (CSP-compliant)
// =============================================================================
(function () {
  document.addEventListener("DOMContentLoaded", function () {
    const upload = document.getElementById("imageUpload");
    const original = document.getElementById("originalImage");
    const simulated = document.getElementById("simulatedImage");
    const visionType = document.getElementById("visionType");
    const applyBtn = document.getElementById("simApplyBtn");
    const resetBtn = document.getElementById("simResetBtn");
    const simErr = document.getElementById("simUploadError");

    if (!upload || !original || !simulated) return;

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
      if (simErr) simErr.style.display = "none";
      const url = URL.createObjectURL(file);
      original.src = url;
      simulated.src = url;
    });

    if (applyBtn) {
      applyBtn.addEventListener("click", function () {
        const type = visionType.value;
        if (type === "normal") {
          simulated.style.filter = "none";
        } else if (type === "protanopia") {
          simulated.style.filter =
            "grayscale(30%) sepia(40%) hue-rotate(-20deg)";
        } else if (type === "deuteranopia") {
          simulated.style.filter =
            "grayscale(40%) sepia(20%) hue-rotate(20deg)";
        }
      });
    }

    if (resetBtn) {
      resetBtn.addEventListener("click", function () {
        simulated.style.filter = "none";
        visionType.value = "normal";
      });
    }
  });
})();
