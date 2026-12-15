// =============================================================================
// auth.js — Signup & Forgot-Password multi-step OTP flows (CSP-compliant)
// =============================================================================
(function () {
  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  }

  function showErr(el, msg) {
    if (!el) return;
    el.textContent = msg;
    el.style.display = "block";
  }

  function showOk(el, msg) {
    if (!el) return;
    el.textContent = msg;
    el.style.display = "block";
  }

  function setStep(n) {
    for (let i = 1; i <= 3; i++) {
      const stepEl = document.getElementById("step" + i);
      if (stepEl) stepEl.classList.toggle("active", i === n);
      const dot = document.getElementById("dot" + i);
      if (dot) {
        dot.classList.remove("active", "done");
        if (i < n) dot.classList.add("done");
        else if (i === n) dot.classList.add("active");
      }
      const lbl = document.getElementById("lbl" + i);
      if (lbl) lbl.classList.toggle("active", i === n);
    }
    for (let j = 1; j <= 2; j++) {
      const line = document.getElementById("line" + j);
      if (line) line.classList.toggle("done", j < n);
    }
  }

  let countdown = null;
  function startCountdown(secs) {
    const timerEl = document.getElementById("otpTimer");
    const resendWrap = document.getElementById("resendWrap");
    const btn = document.getElementById("sendOtpBtn");
    if (!timerEl || !btn) return;
    if (resendWrap) resendWrap.style.display = "none";
    timerEl.style.display = "block";
    btn.disabled = true;
    if (countdown) clearInterval(countdown);
    let remaining = secs;
    timerEl.textContent = "Resend code in " + remaining + "s";
    countdown = setInterval(function () {
      remaining--;
      if (remaining <= 0) {
        clearInterval(countdown);
        timerEl.style.display = "none";
        if (resendWrap) resendWrap.style.display = "block";
        btn.disabled = false;
        btn.textContent = "Resend Code";
      } else {
        timerEl.textContent = "Resend code in " + remaining + "s";
      }
    }, 1000);
  }

  function checkStrength(pw) {
    const fill = document.getElementById("strengthFill");
    const txt = document.getElementById("strengthText");
    if (!fill || !txt) return;
    let score = 0;
    if (pw.length >= 10) score++;
    if (/[A-Z]/.test(pw)) score++;
    if (/[0-9]/.test(pw)) score++;
    if (/[^A-Za-z0-9]/.test(pw)) score++;

    const widths = ["0%", "25%", "50%", "75%", "100%"];
    const colors = ["", "#ff512f", "#ffc83c", "#4facfe", "#4dd6a6"];
    const labels = ["", "Weak", "Fair", "Good", "Strong"];

    fill.style.width = widths[score];
    fill.style.background = colors[score];
    txt.textContent = score > 0 ? labels[score] : "";
    txt.style.color = colors[score];
    checkMatch();
  }

  function checkMatch() {
    const pwEl = document.getElementById("s3_pw");
    const pw2El = document.getElementById("s3_pw2");
    const hint = document.getElementById("matchHint");
    if (!pwEl || !pw2El || !hint) return;
    const pw = pwEl.value;
    const pw2 = pw2El.value;
    if (!pw2) {
      hint.textContent = "";
      return;
    }
    if (pw === pw2) {
      hint.textContent = "✓ Passwords match";
      hint.className = "match-hint ok";
    } else {
      hint.textContent = "✗ Passwords do not match";
      hint.className = "match-hint bad";
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    const authRoot = document.getElementById("authFlow");
    if (!authRoot) return;
    const mode = authRoot.dataset.mode; // "signup" or "reset"

    const pwEl = document.getElementById("s3_pw");
    const pw2El = document.getElementById("s3_pw2");
    if (pwEl) {
      pwEl.addEventListener("input", function () {
        checkStrength(pwEl.value);
      });
    }
    if (pw2El) {
      pw2El.addEventListener("input", checkMatch);
    }

    function sendOtpRequest(onSuccess, onFailure) {
      const email = (document.getElementById("s1_email").value || "").trim();
      const err2 = document.getElementById("step2Err");
      const ok2 = document.getElementById("step2Ok");
      const sendBtn = document.getElementById("sendOtpBtn");
      if (err2) err2.style.display = "none";
      if (ok2) ok2.style.display = "none";
      if (sendBtn) {
        sendBtn.disabled = true;
        sendBtn.textContent = "Sending…";
      }

      const endpoint = mode === "signup" ? "/send-otp" : "/send-reset-otp";
      const payload = { email: email };
      if (mode === "signup") {
        const unameEl = document.getElementById("s1_username");
        if (unameEl && unameEl.value.trim()) {
          payload.username = unameEl.value.trim();
        }
      }
      fetch(endpoint, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": getCsrfToken(),
        },
        body: JSON.stringify(payload),
      })
        .then(function (r) {
          const ct = r.headers.get("content-type") || "";
          if (!ct.includes("application/json")) {
            throw new Error("HTTP " + r.status);
          }
          return r.json();
        })
        .then(function (data) {
          if (data.ok) {
            if (onSuccess) onSuccess(data);
            if (ok2) {
              showOk(
                ok2,
                data.message ||
                  "Verification code sent. Please check your inbox."
              );
            }
            startCountdown(60);
          } else {
            const msg = data.error || "Failed to send code. Try again.";
            if (onFailure) onFailure(msg);
            else if (err2) showErr(err2, msg);
            if (sendBtn) {
              sendBtn.disabled = false;
              sendBtn.textContent = "Resend Code";
            }
          }
        })
        .catch(function (e) {
          const msg =
            e && e.message && e.message.startsWith("HTTP ")
              ? "Server error (" + e.message + "). Please try again."
              : "Network error. Please try again.";
          if (onFailure) onFailure(msg);
          else if (err2) showErr(err2, msg);
          if (sendBtn) {
            sendBtn.disabled = false;
            sendBtn.textContent = "Resend Code";
          }
        });
    }

    const toStep2Btn = document.getElementById("toStep2Btn");
    if (toStep2Btn) {
      toStep2Btn.addEventListener("click", function () {
        const email = (document.getElementById("s1_email").value || "").trim();
        const err = document.getElementById("step1Err");
        if (mode === "signup") {
          const name = (document.getElementById("s1_name").value || "").trim();
          const username = (
            document.getElementById("s1_username").value || ""
          ).trim();
          const rawAge = (document.getElementById("s1_age").value || "").trim();
          if (!name || name.length > 100) {
            showErr(err, "Please enter a valid full name (1-100 characters).");
            return;
          }
          if (!/^[a-zA-Z0-9_.-]{3,30}$/.test(username)) {
            showErr(
              err,
              "Username must be 3-30 characters (letters, numbers, _, ., -)."
            );
            return;
          }
          if (rawAge) {
            const ageNum = Number(rawAge);
            if (!Number.isInteger(ageNum) || ageNum < 1 || ageNum > 120) {
              showErr(err, "Age must be a whole number between 1 and 120.");
              return;
            }
          }
        }
        if (
          !email ||
          email.length > 254 ||
          !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)
        ) {
          showErr(err, "Please enter a valid email address.");
          return;
        }
        err.style.display = "none";
        document.getElementById("emailDisplay").textContent = email;

        const origText = toStep2Btn.textContent;
        toStep2Btn.disabled = true;
        toStep2Btn.textContent = "Sending Code…";
        sendOtpRequest(
          function () {
            toStep2Btn.disabled = false;
            toStep2Btn.textContent = origText;
            setStep(2);
            const otpInput = document.getElementById("s2_otp");
            if (otpInput) otpInput.focus();
          },
          function (errMsg) {
            toStep2Btn.disabled = false;
            toStep2Btn.textContent = origText;
            showErr(err, errMsg);
          }
        );
      });
    }

    const backToStep1 = document.getElementById("backToStep1");
    if (backToStep1) {
      backToStep1.addEventListener("click", function (e) {
        e.preventDefault();
        setStep(1);
      });
    }

    const backToStep2 = document.getElementById("backToStep2");
    if (backToStep2) {
      backToStep2.addEventListener("click", function (e) {
        e.preventDefault();
        setStep(2);
      });
    }

    const sendBtn = document.getElementById("sendOtpBtn");
    if (sendBtn) {
      sendBtn.addEventListener("click", function () {
        sendOtpRequest(null, null);
      });
    }

    const verifyBtn = document.getElementById("verifyOtpBtn");
    if (verifyBtn) {
      verifyBtn.addEventListener("click", function () {
        const email = (document.getElementById("s1_email").value || "").trim();
        const code = (document.getElementById("s2_otp").value || "").trim();
        const err = document.getElementById("step2Err");
        const ok = document.getElementById("step2Ok");

        if (!/^\d{6}$/.test(code)) {
          showErr(err, "Please enter the 6-digit numeric code.");
          return;
        }
        err.style.display = "none";
        if (ok) ok.style.display = "none";

        const endpoint = mode === "signup" ? "/verify-otp" : "/verify-reset-otp";
        fetch(endpoint, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": getCsrfToken(),
          },
          body: JSON.stringify({ email: email, otp: code }),
        })
          .then(function (r) {
            const ct = r.headers.get("content-type") || "";
            if (!ct.includes("application/json")) {
              throw new Error("HTTP " + r.status);
            }
            return r.json();
          })
          .then(function (data) {
            if (data.ok) {
              if (countdown) clearInterval(countdown);
              if (mode === "signup") {
                document.getElementById("h_name").value =
                  document.getElementById("s1_name").value.trim();
                document.getElementById("h_username").value =
                  document.getElementById("s1_username").value.trim();
                document.getElementById("h_age").value =
                  document.getElementById("s1_age").value.trim();
                document.getElementById("h_gender").value =
                  document.getElementById("s1_gender").value;
              }
              document.getElementById("h_email").value = email;
              document.getElementById("h_token").value = data.token;
              setStep(3);
            } else {
              showErr(err, data.error || "Incorrect code. Please try again.");
            }
          })
          .catch(function () {
            showErr(err, "Network error. Please try again.");
          });
      });
    }

    const submitBtn = document.getElementById("finalSubmitBtn");
    if (submitBtn) {
      submitBtn.addEventListener("click", function () {
        const pw = pwEl ? pwEl.value : "";
        const pw2 = pw2El ? pw2El.value : "";
        const err = document.getElementById("step3Err");
        if (pw.length < 10) {
          showErr(err, "Password must be at least 10 characters.");
          return;
        }
        if (pw.length > 128) {
          showErr(err, "Password must be 128 characters or fewer.");
          return;
        }
        if (pw !== pw2) {
          showErr(err, "Passwords do not match.");
          return;
        }
        err.style.display = "none";
        const formId = mode === "signup" ? "signupForm" : "resetForm";
        document.getElementById(formId).submit();
      });
    }

    if (authRoot.dataset.preserveStep3 === "1") {
      setStep(3);
    } else if (authRoot.dataset.hasError === "1") {
      setStep(1);
    }
  });
})();
