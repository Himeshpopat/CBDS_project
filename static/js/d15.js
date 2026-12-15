// =============================================================================
// d15.js — Farnsworth D-15 arrangement interaction (CSP-compliant)
// =============================================================================
(function () {
  const CAPS = [
    { id: 0, hex: "#3776a1", label: "Start blue reference" },
    { id: 1, hex: "#38829b", label: "Blue-cyan" },
    { id: 2, hex: "#398a90", label: "Cyan-teal" },
    { id: 3, hex: "#3a9080", label: "Teal-green" },
    { id: 4, hex: "#47926f", label: "Sea green" },
    { id: 5, hex: "#5e915c", label: "Leaf green" },
    { id: 6, hex: "#7a8d4b", label: "Olive green" },
    { id: 7, hex: "#948647", label: "Ochre" },
    { id: 8, hex: "#aa7c4e", label: "Warm amber" },
    { id: 9, hex: "#b8725b", label: "Terracotta" },
    { id: 10, hex: "#be6c6c", label: "Coral rose" },
    { id: 11, hex: "#bb6a7f", label: "Dusty rose" },
    { id: 12, hex: "#b16b92", label: "Mauve pink" },
    { id: 13, hex: "#9e6fa3", label: "Orchid purple" },
    { id: 14, hex: "#8774ad", label: "Lavender violet" },
    { id: 15, hex: "#6e78b0", label: "End violet-blue reference" },
  ];

  const MOVABLE = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14];
  let order = [];
  let touchSel = null;
  let activeDrag = null;
  let lastOverDisc = null;

  function announce(msg) {
    const status = document.getElementById("d15Status");
    if (status) status.textContent = msg;
  }

  function shuffle(a) {
    for (let i = a.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      const t = a[i];
      a[i] = a[j];
      a[j] = t;
    }
    return a;
  }

  function cleanupDrag() {
    if (!activeDrag) return;
    if (activeDrag.ghost && activeDrag.ghost.parentNode) {
      activeDrag.ghost.parentNode.removeChild(activeDrag.ghost);
    }
    if (activeDrag.srcDisc) {
      activeDrag.srcDisc.classList.remove("dragging");
    }
    if (lastOverDisc) {
      lastOverDisc.classList.remove("drag-over");
      lastOverDisc = null;
    }
    activeDrag = null;
  }

  function resetTray() {
    cleanupDrag();
    touchSel = null;
    order = shuffle(MOVABLE.slice());
    render();
    announce("Tray reshuffled. 14 movable hue discs ready.");
  }

  function moveDisc(fromIdx, toIdx, focusIdx) {
    if (fromIdx === null || toIdx === null || fromIdx === toIdx) return;
    const moved = order.splice(fromIdx, 1)[0];
    order.splice(toIdx, 0, moved);
    render(focusIdx);
  }

  function findDropIndex(clientX, clientY) {
    const el = document.elementFromPoint(clientX, clientY);
    if (el) {
      const slot = el.closest(".seq-slot[data-idx]");
      if (slot) return parseInt(slot.dataset.idx, 10);
    }
    // Fallback: find nearest movable disc horizontally/vertically within 60px
    let bestIdx = null;
    let bestDist = 64;
    document.querySelectorAll(".seq-slot[data-idx]").forEach(function (slot) {
      const r = slot.getBoundingClientRect();
      const cx = r.left + r.width / 2;
      const cy = r.top + r.height / 2;
      const d = Math.hypot(clientX - cx, clientY - cy);
      if (d < bestDist) {
        bestDist = d;
        bestIdx = parseInt(slot.dataset.idx, 10);
      }
    });
    return bestIdx;
  }

  function render(focusIdx) {
    const row = document.getElementById("seqRow");
    if (!row) return;
    row.innerHTML = "";

    function anchor(cap, lbl) {
      const slot = document.createElement("div");
      slot.className = "seq-slot";
      slot.setAttribute("role", "listitem");
      const disc = document.createElement("div");
      disc.className = "anchor-disc";
      disc.style.background = cap.hex;
      disc.setAttribute("role", "img");
      disc.setAttribute("aria-label", lbl + " anchor cap: " + cap.label);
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
      slot.setAttribute("role", "listitem");
      slot.dataset.idx = idx;

      const disc = document.createElement("button");
      disc.type = "button";
      const isSelected = touchSel === idx;
      disc.className = "disc" + (isSelected ? " is-selected" : "");
      disc.style.background = cap.hex;
      disc.dataset.idx = idx;
      disc.setAttribute("aria-pressed", isSelected ? "true" : "false");
      disc.setAttribute(
        "aria-label",
        "Position " + (idx + 1) + " of " + order.length + ": " + cap.label + " disc" +
          (isSelected ? ", selected for moving" : "")
      );

      disc.addEventListener("keydown", function (e) {
        if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
          e.preventDefault();
          if (touchSel === idx && idx > 0) {
            touchSel = idx - 1;
            moveDisc(idx, idx - 1, idx - 1);
            announce("Moved " + cap.label + " disc to position " + idx + " of " + order.length + ".");
          } else if (idx > 0) {
            const prevBtn = row.querySelector('.disc[data-idx="' + (idx - 1) + '"]');
            if (prevBtn) prevBtn.focus();
          }
        } else if (e.key === "ArrowRight" || e.key === "ArrowDown") {
          e.preventDefault();
          if (touchSel === idx && idx < order.length - 1) {
            touchSel = idx + 1;
            moveDisc(idx, idx + 1, idx + 1);
            announce("Moved " + cap.label + " disc to position " + (idx + 2) + " of " + order.length + ".");
          } else if (idx < order.length - 1) {
            const nextBtn = row.querySelector('.disc[data-idx="' + (idx + 1) + '"]');
            if (nextBtn) nextBtn.focus();
          }
        } else if (e.key === "Home") {
          e.preventDefault();
          if (touchSel === idx && idx > 0) {
            touchSel = 0;
            moveDisc(idx, 0, 0);
            announce("Moved " + cap.label + " disc to position 1 of " + order.length + ".");
          } else {
            const firstBtn = row.querySelector('.disc[data-idx="0"]');
            if (firstBtn) firstBtn.focus();
          }
        } else if (e.key === "End") {
          e.preventDefault();
          const last = order.length - 1;
          if (touchSel === idx && idx < last) {
            touchSel = last;
            moveDisc(idx, last, last);
            announce("Moved " + cap.label + " disc to position " + order.length + " of " + order.length + ".");
          } else {
            const lastBtn = row.querySelector('.disc[data-idx="' + last + '"]');
            if (lastBtn) lastBtn.focus();
          }
        } else if (e.key === "Escape") {
          if (touchSel !== null) {
            e.preventDefault();
            touchSel = null;
            render(idx);
            announce("Selection cancelled.");
          }
        } else if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          if (touchSel === null) {
            touchSel = idx;
            render(idx);
            announce("Selected " + cap.label + " disc at position " + (idx + 1) + ". Use Arrow keys to move or Escape to cancel.");
          } else if (touchSel === idx) {
            touchSel = null;
            render(idx);
            announce("Deselected disc at position " + (idx + 1) + ".");
          } else {
            const sel = touchSel;
            touchSel = null;
            moveDisc(sel, idx, idx);
            announce("Moved disc to position " + (idx + 1) + " of " + order.length + ".");
          }
        }
      });

      disc.addEventListener("pointerdown", function (e) {
        if (e.button !== undefined && e.button !== 0 && e.pointerType === "mouse") return;
        e.preventDefault();
        cleanupDrag();
        activeDrag = {
          srcIdx: idx,
          srcDisc: disc,
          pointerId: e.pointerId,
          startX: e.clientX,
          startY: e.clientY,
          hasMoved: false,
          ghost: null,
          color: cap.hex,
        };
        try {
          disc.setPointerCapture(e.pointerId);
        } catch (err) {
          // Ignore capture errors on synthetic events
        }
      });

      disc.addEventListener("pointermove", function (e) {
        if (!activeDrag || activeDrag.pointerId !== e.pointerId) return;
        const dist = Math.hypot(e.clientX - activeDrag.startX, e.clientY - activeDrag.startY);
        if (!activeDrag.hasMoved && dist > 6) {
          activeDrag.hasMoved = true;
          touchSel = null;
          disc.classList.remove("is-selected");
          disc.classList.add("dragging");
          const ghost = document.createElement("div");
          ghost.className = "disc-drag-ghost";
          ghost.style.background = activeDrag.color;
          document.body.appendChild(ghost);
          activeDrag.ghost = ghost;
        }
        if (activeDrag.hasMoved && activeDrag.ghost) {
          activeDrag.ghost.style.left = e.clientX + "px";
          activeDrag.ghost.style.top = e.clientY + "px";
          const overIdx = findDropIndex(e.clientX, e.clientY);
          const nextTarget =
            overIdx !== null && overIdx !== activeDrag.srcIdx
              ? row.querySelector('.disc[data-idx="' + overIdx + '"]')
              : null;
          if (lastOverDisc && lastOverDisc !== nextTarget) {
            lastOverDisc.classList.remove("drag-over");
          }
          if (nextTarget && nextTarget !== lastOverDisc) {
            nextTarget.classList.add("drag-over");
          }
          lastOverDisc = nextTarget;
        }
      });

      disc.addEventListener("pointerup", function (e) {
        if (!activeDrag || activeDrag.pointerId !== e.pointerId) return;
        const wasMoved = activeDrag.hasMoved;
        const srcIdx = activeDrag.srcIdx;
        cleanupDrag();

        if (wasMoved) {
          const dropIdx = findDropIndex(e.clientX, e.clientY);
          if (dropIdx !== null && dropIdx !== srcIdx) {
            moveDisc(srcIdx, dropIdx);
          }
        } else {
          // Tap-to-select / tap-to-swap fallback
          if (touchSel === null) {
            touchSel = idx;
            render();
            announce("Selected " + cap.label + " disc at position " + (idx + 1) + ". Tap another disc to move or press Escape to cancel.");
          } else if (touchSel === idx) {
            touchSel = null;
            render();
            announce("Deselected disc at position " + (idx + 1) + ".");
          } else {
            const sel = touchSel;
            touchSel = null;
            moveDisc(sel, idx);
            announce("Moved disc to position " + (idx + 1) + " of " + order.length + ".");
          }
        }
      });

      disc.addEventListener("pointercancel", function () {
        cleanupDrag();
      });

      const pos = document.createElement("div");
      pos.className = "disc-pos";
      pos.textContent = idx + 1;

      slot.appendChild(disc);
      slot.appendChild(pos);
      row.appendChild(slot);
    });

    row.appendChild(anchor(CAPS[15], "END"));

    if (typeof focusIdx === "number") {
      const targetBtn = row.querySelector('.disc[data-idx="' + focusIdx + '"]');
      if (targetBtn) targetBtn.focus();
    }

    const hint = document.getElementById("hint");
    if (hint) {
      const correct = order.every(function (id, i) {
        return id === i + 1;
      });
      hint.textContent = correct
        ? "✓ Looks great! Click Submit when ready."
        : "Drag any disc left or right to reorder (or tap/use Tab, Enter, and Arrow keys).";
    }
  }

  function submitD15() {
    const fullOrder = [0].concat(order).concat([15]);
    document.getElementById("orderField").value = JSON.stringify(fullOrder);
    document.getElementById("d15Form").submit();
  }

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && touchSel !== null) {
      e.preventDefault();
      touchSel = null;
      render();
      announce("Selection cancelled.");
    }
  });

  document.addEventListener("DOMContentLoaded", function () {
    if (!document.getElementById("seqRow")) return;
    resetTray();
    const submitBtn = document.getElementById("d15SubmitBtn");
    if (submitBtn) submitBtn.addEventListener("click", submitD15);
    const resetBtn = document.getElementById("d15ResetBtn");
    if (resetBtn) {
      resetBtn.addEventListener("click", function (e) {
        e.preventDefault();
        resetTray();
      });
    }
  });
})();
