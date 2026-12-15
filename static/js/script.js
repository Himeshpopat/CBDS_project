// =============================================================================
// script.js — Color Vision Detector (CSP-compliant, no inline handlers)
// =============================================================================

let currentQuestion = 0;
let userAnswers = [];
let PLATE_DATA = [];

let MOSAIC_DATA = [];
let mosaicIndex = 0;
let mosaicAnswers = [];
let mosaicActiveGrp = null;
let mosaicTileState = [];

document.addEventListener("DOMContentLoaded", function () {
  // ── Shared B/W mode restore & toggle buttons ──────────────────────────────
  if (localStorage.getItem("mode") === "bw") {
    document.body.classList.add("bw-mode");
  }
  const initialBw = document.body.classList.contains("bw-mode");
  document.querySelectorAll(".mode-btn").forEach(function (btn) {
    btn.setAttribute("aria-pressed", initialBw ? "true" : "false");
    btn.addEventListener("click", toggleBW);
  });

  // ── Mobile navbar hamburger toggle ────────────────────────────────────────
  function closeAllMobileNavs() {
    document.querySelectorAll(".nav-links.is-open").forEach(function (links) {
      links.classList.remove("is-open");
      const nav = links.closest(".main-nav");
      const btn = nav ? nav.querySelector(".nav-toggle") : null;
      if (btn) {
        btn.setAttribute("aria-expanded", "false");
        btn.textContent = "☰";
      }
    });
  }

  document.querySelectorAll(".nav-toggle").forEach(function (toggleBtn) {
    toggleBtn.addEventListener("click", function (e) {
      e.stopPropagation();
      const nav = toggleBtn.closest(".main-nav");
      const links = nav ? nav.querySelector(".nav-links") : null;
      if (!links) return;
      const isOpen = links.classList.toggle("is-open");
      toggleBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
      toggleBtn.textContent = isOpen ? "✕" : "☰";
    });
  });

  document.querySelectorAll(".nav-drawer-close").forEach(function (closeBtn) {
    closeBtn.addEventListener("click", closeAllMobileNavs);
  });

  document.addEventListener("click", function (e) {
    if (!e.target.closest(".main-nav")) {
      closeAllMobileNavs();
    }
  });

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      closeAllMobileNavs();
    }
  });

  // ── Generic navigation buttons/cards with data-href ───────────────────────
  document.querySelectorAll("[data-href]").forEach(function (el) {
    el.addEventListener("click", function () {
      const target = el.getAttribute("data-href");
      if (target) {
        window.location.href = target;
      }
    });
  });

  // ── Ishihara (test.html) ──────────────────────────────────────────────────
  const plateJsonEl = document.getElementById("plate-data");
  if (plateJsonEl) {
    try {
      PLATE_DATA = JSON.parse(plateJsonEl.textContent || "[]");
    } catch (e) {
      PLATE_DATA = [];
    }
    if (Array.isArray(PLATE_DATA) && PLATE_DATA.length > 0) {
      window.scrollTo(0, 0);
      loadPlate(0);
      const input = document.getElementById("answerInput");
      if (input) {
        input.blur();
        input.addEventListener("input", function () {
          const errEl = document.getElementById("ishiharaError");
          if (errEl) errEl.style.display = "none";
        });
        input.addEventListener("keydown", function (e) {
          if (e.key === "Enter") nextQuestion();
        });
      }
      const nextBtn = document.getElementById("nextPlateBtn");
      if (nextBtn) {
        nextBtn.addEventListener("click", nextQuestion);
      }
    }
  }

  // ── Mosaic test (mosaic.html) ─────────────────────────────────────────────
  const mosaicJsonEl = document.getElementById("mosaic-data");
  if (mosaicJsonEl) {
    try {
      MOSAIC_DATA = JSON.parse(mosaicJsonEl.textContent || "[]");
    } catch (e) {
      MOSAIC_DATA = [];
    }
    if (Array.isArray(MOSAIC_DATA) && MOSAIC_DATA.length > 0) {
      mosaicLoadPlate(0);
      const resetBtn = document.getElementById("mosaicResetBtn");
      if (resetBtn) resetBtn.addEventListener("click", mosaicReset);
      const nextBtn = document.getElementById("mosaicNextBtn");
      if (nextBtn) nextBtn.addEventListener("click", mosaicSubmitRound);
    }
  }

  // ── D-15 polar diagram on result.html ─────────────────────────────────────
  const d15OrderEl = document.getElementById("d15-order-data");
  if (d15OrderEl && document.getElementById("d15ResultCanvas")) {
    try {
      const order = JSON.parse(d15OrderEl.textContent || "[]");
      drawD15Diagram("d15ResultCanvas", order);
    } catch (e) {
      // ignore invalid canvas data
    }
  }
});

// =============================================================================
// SECTION 1 — ISHIHARA TEST
// =============================================================================
function loadPlate(index) {
  const plate = PLATE_DATA[index];
  const plateImage = document.getElementById("plateImage");
  if (plateImage) {
    plateImage.src = "/static/images/" + plate.image;
    plateImage.alt =
      "Ishihara color vision screening plate " +
      (index + 1) +
      " of " +
      PLATE_DATA.length;
  }
  const ishStatus = document.getElementById("ishiharaStatus");
  if (ishStatus) {
    ishStatus.textContent =
      "Loaded Ishihara plate " + (index + 1) + " of " + PLATE_DATA.length + ".";
  }

  // Preload next plate image for instant transitions
  if (index + 1 < PLATE_DATA.length && PLATE_DATA[index + 1]) {
    const preloader = new Image();
    preloader.src = "/static/images/" + PLATE_DATA[index + 1].image;
  }

  const errEl = document.getElementById("ishiharaError");
  if (errEl) {
    errEl.style.display = "none";
    errEl.textContent = "";
  }

  const questionCount = document.getElementById("questionCount");
  if (questionCount) {
    questionCount.innerText =
      "Question " + (index + 1) + " of " + PLATE_DATA.length;
  }

  const progressBar = document.getElementById("progressBar");
  if (progressBar) {
    progressBar.style.width = ((index / PLATE_DATA.length) * 100) + "%";
  }

  const answerInput = document.getElementById("answerInput");
  if (answerInput) {
    answerInput.value = "";
    if (index > 0) {
      answerInput.focus();
    }
  }

  // Preload next plate image so transitions feel instant
  if (index + 1 < PLATE_DATA.length && PLATE_DATA[index + 1].image) {
    const nextPreload = new Image();
    nextPreload.src = "/static/images/" + PLATE_DATA[index + 1].image;
  }
}

function nextQuestion() {
  const answerInput = document.getElementById("answerInput");
  if (!answerInput) return;

  const userAnswer = answerInput.value.trim();
  if (userAnswer === "") {
    const errEl = document.getElementById("ishiharaError");
    if (errEl) {
      errEl.textContent =
        "Please enter a number before proceeding (type 0 if you cannot see one).";
      errEl.style.display = "block";
    }
    answerInput.focus();
    return;
  }
  if (!/^\d+$/.test(userAnswer)) {
    const errEl = document.getElementById("ishiharaError");
    if (errEl) {
      errEl.textContent =
        "Please enter digits only (type 0 if you cannot see any number).";
      errEl.style.display = "block";
    }
    answerInput.focus();
    return;
  }

  const plate = PLATE_DATA[currentQuestion];
  userAnswers.push({
    plateId: plate.id,
    userAnswer: userAnswer,
  });

  currentQuestion++;
  if (currentQuestion < PLATE_DATA.length) {
    loadPlate(currentQuestion);
  } else {
    finishTest();
  }
}

function finishTest() {
  const form = document.getElementById("ishiharaForm");
  const answersField = document.getElementById("answersJsonField");
  if (form && answersField) {
    answersField.value = JSON.stringify(userAnswers);
    form.submit();
    return;
  }
  window.location.href = "/result";
}

// =============================================================================
// SECTION 2 — FARNSWORTH D-15 POLAR DIAGRAM (result.html)
// =============================================================================
const D15_RESULT_CAPS = [
  { id: 0, hex: "#3776a1" },
  { id: 1, hex: "#38829b" },
  { id: 2, hex: "#398a90" },
  { id: 3, hex: "#3a9080" },
  { id: 4, hex: "#47926f" },
  { id: 5, hex: "#5e915c" },
  { id: 6, hex: "#7a8d4b" },
  { id: 7, hex: "#948647" },
  { id: 8, hex: "#aa7c4e" },
  { id: 9, hex: "#b8725b" },
  { id: 10, hex: "#be6c6c" },
  { id: 11, hex: "#bb6a7f" },
  { id: 12, hex: "#b16b92" },
  { id: 13, hex: "#9e6fa3" },
  { id: 14, hex: "#8774ad" },
  { id: 15, hex: "#6e78b0" },
];

function drawD15Diagram(canvasId, userOrder) {
  const canvas = document.getElementById(canvasId);
  if (!canvas || !userOrder || !userOrder.length) return;

  const CAP_HEX = D15_RESULT_CAPS.map(function (c) {
    return c.hex;
  });

  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const cx = canvas.width / 2;
  const cy = canvas.height / 2;
  const R = canvas.width / 2 - 38;
  const discR = 16;

  function capAngle(capId) {
    return -Math.PI / 2 + (capId / 16) * 2 * Math.PI;
  }

  function capXY(capId) {
    const a = capAngle(capId);
    return { x: cx + R * Math.cos(a), y: cy + R * Math.sin(a) };
  }

  ctx.beginPath();
  ctx.arc(cx, cy, R, 0, 2 * Math.PI);
  ctx.strokeStyle = "rgba(255,255,255,0.08)";
  ctx.lineWidth = 1;
  ctx.stroke();

  for (let i = 0; i < 15; i++) {
    const a = capXY(i);
    const b = capXY(i + 1);
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    ctx.strokeStyle = "rgba(180,180,180,0.22)";
    ctx.lineWidth = 1.5;
    ctx.stroke();
  }

  for (let i = 0; i < userOrder.length - 1; i++) {
    const a = capXY(userOrder[i]);
    const b = capXY(userOrder[i + 1]);
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    ctx.strokeStyle = CAP_HEX[userOrder[i]];
    ctx.lineWidth = 2.5;
    ctx.stroke();
  }

  for (let id = 0; id <= 15; id++) {
    const pos = capXY(id);
    ctx.beginPath();
    ctx.arc(pos.x, pos.y, discR, 0, 2 * Math.PI);
    ctx.fillStyle = CAP_HEX[id];
    ctx.fill();
    ctx.strokeStyle = "rgba(255,255,255,0.5)";
    ctx.lineWidth = 2;
    ctx.stroke();

    ctx.fillStyle = "white";
    ctx.font = "bold 10px Segoe UI";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(id === 0 ? "R" : String(id), pos.x, pos.y);
  }
}

// =============================================================================
// SECTION 3 — MOSAIC TEST (mosaic.html)
// =============================================================================
function _announceMosaic(msg) {
  const statusEl = document.getElementById("mosaicStatus");
  if (statusEl) statusEl.textContent = msg;
}

function _mosaicTileLabel(idx, grpIdx) {
  const row = Math.floor(idx / 6) + 1;
  const col = (idx % 6) + 1;
  const plate = MOSAIC_DATA[mosaicIndex];
  const grpName =
    grpIdx !== -1 && plate && plate.group_labels && plate.group_labels[grpIdx]
      ? "assigned to " + plate.group_labels[grpIdx]
      : "unassigned";
  return "Row " + row + ", Column " + col + ", " + grpName;
}

function mosaicLoadPlate(idx) {
  if (!MOSAIC_DATA || idx >= MOSAIC_DATA.length) return;
  const plate = MOSAIC_DATA[idx];

  mosaicActiveGrp = null;
  mosaicTileState = new Array(plate.tiles.length).fill(-1);

  const qc = document.getElementById("questionCount");
  if (qc) qc.innerText = "Round " + (idx + 1) + " of " + MOSAIC_DATA.length;
  const pb = document.getElementById("progressBar");
  if (pb) pb.style.width = ((idx / MOSAIC_DATA.length) * 100) + "%";

  const board = document.getElementById("mosaicBoard");
  board.innerHTML = "";
  plate.tiles.forEach(function (tile, i) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "m-tile";
    btn.style.background = tile.color;
    btn.dataset.idx = i;
    btn.setAttribute("aria-pressed", "false");
    btn.setAttribute("aria-label", _mosaicTileLabel(i, -1));
    btn.addEventListener("click", function () {
      mosaicTileTap(i);
    });
    btn.addEventListener("keydown", function (e) {
      let nextIdx = null;
      if (e.key === "ArrowRight") nextIdx = (i + 1) % plate.tiles.length;
      else if (e.key === "ArrowLeft") nextIdx = (i - 1 + plate.tiles.length) % plate.tiles.length;
      else if (e.key === "ArrowDown" && i + 6 < plate.tiles.length) nextIdx = i + 6;
      else if (e.key === "ArrowUp" && i - 6 >= 0) nextIdx = i - 6;
      if (nextIdx !== null) {
        e.preventDefault();
        const target = board.querySelector('.m-tile[data-idx="' + nextIdx + '"]');
        if (target) target.focus();
      }
    });
    board.appendChild(btn);
  });

  const row = document.getElementById("groupRow");
  row.innerHTML = "";
  plate.group_labels.forEach(function (label, gi) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "group-btn";
    btn.dataset.gi = gi;
    btn.setAttribute("aria-pressed", "false");

    const swatch = document.createElement("span");
    swatch.className = "swatch";
    swatch.setAttribute("aria-hidden", "true");
    swatch.style.background = plate.group_swatches[gi];

    const labelNode = document.createTextNode(" " + label + " ");

    const badge = document.createElement("span");
    badge.className = "g-count";
    badge.id = "gc-" + gi;
    badge.textContent = "0";

    btn.appendChild(swatch);
    btn.appendChild(labelNode);
    btn.appendChild(badge);
    btn.addEventListener("click", function () {
      mosaicSelectGroup(gi);
    });
    row.appendChild(btn);
  });
  _announceMosaic("Loaded Mosaic round " + (idx + 1) + " of " + MOSAIC_DATA.length + ".");
}

function mosaicSelectGroup(gi) {
  mosaicActiveGrp = mosaicActiveGrp === gi ? null : gi;
  document.querySelectorAll(".group-btn").forEach(function (btn) {
    const active = parseInt(btn.dataset.gi, 10) === mosaicActiveGrp;
    btn.classList.toggle("active-group", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  });
  const plate = MOSAIC_DATA[mosaicIndex];
  if (mosaicActiveGrp !== null && plate && plate.group_labels[mosaicActiveGrp]) {
    _announceMosaic("Selected group " + plate.group_labels[mosaicActiveGrp] + ".");
  } else {
    _announceMosaic("Cleared active group selection.");
  }
}

function mosaicTileTap(idx) {
  if (mosaicActiveGrp === null) {
    if (mosaicTileState[idx] !== -1) {
      const oldGrp = mosaicTileState[idx];
      mosaicTileState[idx] = -1;
      mosaicRefreshTile(idx);
      mosaicUpdateCount(oldGrp);
      _announceMosaic("Cleared tile assignment.");
    } else {
      _announceMosaic("Select a color group first before assigning tiles.");
    }
    return;
  }

  const prev = mosaicTileState[idx];
  mosaicTileState[idx] = mosaicActiveGrp;
  mosaicRefreshTile(idx);

  if (prev !== -1 && prev !== mosaicActiveGrp) {
    mosaicUpdateCount(prev);
  }
  mosaicUpdateCount(mosaicActiveGrp);
  _announceMosaic(_mosaicTileLabel(idx, mosaicActiveGrp));
}

function mosaicRefreshTile(idx) {
  const tiles = document.querySelectorAll(".m-tile");
  const tile = tiles[idx];
  if (!tile) return;
  for (let g = 0; g < 4; g++) tile.classList.remove("grouped-" + g);
  tile.classList.remove("selected");
  const grp = mosaicTileState[idx];
  if (grp !== -1) {
    tile.classList.add("grouped-" + grp);
  }
  if (mosaicActiveGrp !== null && mosaicTileState[idx] === mosaicActiveGrp) {
    tile.classList.add("selected");
  }
  tile.setAttribute("aria-pressed", grp !== -1 ? "true" : "false");
  tile.setAttribute("aria-label", _mosaicTileLabel(idx, grp));
}

function mosaicUpdateCount(gi) {
  const badge = document.getElementById("gc-" + gi);
  if (!badge) return;
  badge.textContent = mosaicTileState.filter(function (g) {
    return g === gi;
  }).length;
}

function mosaicReset() {
  mosaicActiveGrp = null;
  const count = mosaicTileState.length || 36;
  mosaicTileState = new Array(count).fill(-1);
  document.querySelectorAll(".m-tile").forEach(function (tile, idx) {
    tile.className = "m-tile";
    tile.setAttribute("aria-pressed", "false");
    tile.setAttribute("aria-label", _mosaicTileLabel(idx, -1));
  });
  document.querySelectorAll(".group-btn").forEach(function (btn) {
    btn.classList.remove("active-group");
    btn.setAttribute("aria-pressed", "false");
  });
  for (let g = 0; g < 4; g++) {
    const badge = document.getElementById("gc-" + g);
    if (badge) badge.textContent = "0";
  }
  _announceMosaic("Mosaic round reset. All tiles unassigned.");
}

function mosaicSubmitRound() {
  const plate = MOSAIC_DATA[mosaicIndex];
  const anyAssigned = mosaicTileState.some(function (g) {
    return g !== -1;
  });
  if (!anyAssigned) {
    if (
      !window.confirm(
        "No tiles are assigned in this round. Submit an unassigned round anyway?"
      )
    ) {
      _announceMosaic("Submission cancelled. Select a color group and assign tiles.");
      return;
    }
  }
  const tileRecords = plate.tiles.map(function (tile, i) {
    return {
      tile_idx: i,
      color: tile.color,
      assigned_group: mosaicTileState[i],
    };
  });

  mosaicAnswers.push({
    id: plate.id,
    tiles: tileRecords,
  });

  mosaicIndex++;
  if (mosaicIndex >= MOSAIC_DATA.length) {
    const pb = document.getElementById("progressBar");
    if (pb) pb.style.width = "100%";
    document.getElementById("mosaicAnswersField").value =
      JSON.stringify(mosaicAnswers);
    document.getElementById("mosaicForm").submit();
    return;
  }

  mosaicLoadPlate(mosaicIndex);
}

// =============================================================================
// SHARED UTILITY — B/W Mode toggle
// =============================================================================
function toggleBW() {
  document.body.classList.toggle("bw-mode");
  const isBw = document.body.classList.contains("bw-mode");
  document.querySelectorAll(".mode-btn").forEach(function (btn) {
    btn.setAttribute("aria-pressed", isBw ? "true" : "false");
  });
  localStorage.setItem("mode", isBw ? "bw" : "color");
}
