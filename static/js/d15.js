// =============================================================================
// d15.js — Farnsworth D-15 arrangement interaction (CSP-compliant)
// =============================================================================
(function () {
  const CAPS = [
    { id: 0, hex: "#9351d6" },
    { id: 1, hex: "#c44dd4" },
    { id: 2, hex: "#d64daa" },
    { id: 3, hex: "#d64d72" },
    { id: 4, hex: "#d64d4d" },
    { id: 5, hex: "#d6804d" },
    { id: 6, hex: "#d6b94d" },
    { id: 7, hex: "#b8d64d" },
    { id: 8, hex: "#7ad64d" },
    { id: 9, hex: "#4dd66b" },
    { id: 10, hex: "#4dd6a6" },
    { id: 11, hex: "#4dd6d6" },
    { id: 12, hex: "#4da6d6" },
    { id: 13, hex: "#4d72d6" },
    { id: 14, hex: "#6b4dd6" },
    { id: 15, hex: "#5e4dd6" },
  ];

  const MOVABLE = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14];
  let order = [];
  let dragSrc = null;
  let touchSel = null;

  function shuffle(a) {
    for (let i = a.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      const t = a[i];
      a[i] = a[j];
      a[j] = t;
    }
    return a;
  }

  function resetTray() {
    touchSel = null;
    order = shuffle(MOVABLE.slice());
    render();
  }

  function render() {
    const row = document.getElementById("seqRow");
    if (!row) return;
    row.innerHTML = "";

    function anchor(cap, lbl) {
      const slot = document.createElement("div");
      slot.className = "seq-slot";
      const disc = document.createElement("div");
      disc.className = "anchor-disc";
      disc.style.background = cap.hex;
      const label = document.createElement("div");
      label.className = "anchor-label";
      label.textContent = lbl;
      slot.appendChild(disc);
      slot.appendChild(label);
      return slot;
    }

    row.appendChild(anchor(CAPS[0], "START"));

    order.forEach(function (capId, idx) {
      const cap = CAPS[capId];
      const slot = document.createElement("div");
      slot.className = "seq-slot";

      const disc = document.createElement("div");
      disc.className = "disc";
      disc.style.background = cap.hex;
      disc.draggable = true;
      disc.dataset.idx = idx;

      disc.addEventListener("dragstart", function (e) {
        dragSrc = idx;
        setTimeout(function () {
          disc.classList.add("dragging");
        }, 0);
        e.dataTransfer.effectAllowed = "move";
      });
      disc.addEventListener("dragend", function () {
        disc.classList.remove("dragging");
        dragSrc = null;
      });
      disc.addEventListener("dragover", function (e) {
        e.preventDefault();
        disc.classList.add("drag-over");
      });
      disc.addEventListener("dragleave", function () {
        disc.classList.remove("drag-over");
      });
      disc.addEventListener("drop", function (e) {
        e.preventDefault();
        disc.classList.remove("drag-over");
        if (dragSrc === null || dragSrc === idx) return;
        const moved = order.splice(dragSrc, 1)[0];
        order.splice(idx, 0, moved);
        dragSrc = null;
        render();
      });

      disc.addEventListener(
        "touchstart",
        function (e) {
          e.preventDefault();
          if (touchSel === null) {
            touchSel = idx;
            disc.style.border = "3px solid #ffc83c";
            disc.style.transform = "translateY(-6px) scale(1.15)";
          } else if (touchSel === idx) {
            touchSel = null;
            render();
          } else {
            const moved = order.splice(touchSel, 1)[0];
            const dest = idx > touchSel ? idx - 1 : idx;
            order.splice(dest, 0, moved);
            touchSel = null;
            render();
          }
        },
        { passive: false }
      );

      const pos = document.createElement("div");
      pos.className = "disc-pos";
      pos.textContent = idx + 1;

      slot.appendChild(disc);
      slot.appendChild(pos);
      row.appendChild(slot);
    });

    row.appendChild(anchor(CAPS[15], "END"));

    const hint = document.getElementById("hint");
    if (hint) {
      const correct = order.every(function (id, i) {
        return id === i + 1;
      });
      hint.textContent = correct
        ? "✓ Looks great! Click Submit when ready."
        : "Drag any disc left or right to reorder · On mobile: tap a disc, then tap where to move it";
    }
  }

  function submitD15() {
    const fullOrder = [0].concat(order).concat([15]);
    document.getElementById("orderField").value = JSON.stringify(fullOrder);
    document.getElementById("d15Form").submit();
  }

  document.addEventListener("DOMContentLoaded", function () {
    if (!document.getElementById("seqRow")) return;
    resetTray();
    const submitBtn = document.getElementById("d15SubmitBtn");
    if (submitBtn) submitBtn.addEventListener("click", submitD15);
    const resetBtn = document.getElementById("d15ResetBtn");
    if (resetBtn) resetBtn.addEventListener("click", resetTray);
  });
})();
