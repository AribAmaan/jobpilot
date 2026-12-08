/* JobPilot HITL-Safe Content Script
 * Fills standard candidate profile fields & tailored cover note on career forms.
 * HARD SAFETY INVARIANT: Never clicks Submit, never toggles legal consent boxes, never interacts with CAPTCHAs.
 */
(() => {
  if (window.__JOBPILOT_LISTENER_ATTACHED__) return;
  window.__JOBPILOT_LISTENER_ATTACHED__ = true;

  function setNativeValue(el, value) {
    if (!value || el.disabled || el.readOnly) return false;
    if (el.value && el.value.trim().length > 0 && el.value.trim() === value.trim()) return false;
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, "value");
    if (desc && desc.set) {
      desc.set.call(el, value);
    } else {
      el.value = value;
    }
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new Event("blur", { bubbles: true }));
    el.style.outline = "2px solid #38bdf8";
    el.style.outlineOffset = "1px";
    return true;
  }

  function getFieldDescriptor(el) {
    const parts = [
      el.name || "",
      el.id || "",
      el.placeholder || "",
      el.getAttribute("aria-label") || "",
      el.getAttribute("autocomplete") || "",
      el.getAttribute("data-automation-id") || "",
    ];
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl) parts.push(lbl.textContent || "");
    }
    const parentLabel = el.closest("label");
    if (parentLabel) parts.push(parentLabel.textContent || "");
    const fieldWrap = el.closest("[class*='field'], [class*='question'], [class*='form-group'], tr");
    if (fieldWrap) {
      const heading = fieldWrap.querySelector("label, legend, h3, h4, span");
      if (heading && (heading.textContent || "").length < 140) parts.push(heading.textContent || "");
    }
    return parts.join(" ").toLowerCase().replace(/\s+/g, " ").trim();
  }

  function showToast(msg) {
    const old = document.getElementById("__jobpilot_toast__");
    if (old) old.remove();
    const div = document.createElement("div");
    div.id = "__jobpilot_toast__";
    div.textContent = msg;
    Object.assign(div.style, {
      position: "fixed",
      top: "14px",
      right: "14px",
      zIndex: "2147483647",
      background: "#0b1220",
      color: "#e2e8f0",
      border: "1.5px solid #38bdf8",
      borderRadius: "10px",
      padding: "11px 15px",
      fontSize: "13px",
      fontFamily: "Segoe UI, sans-serif",
      boxShadow: "0 10px 30px rgba(0,0,0,0.45)",
      maxWidth: "360px",
    });
    document.body.appendChild(div);
    setTimeout(() => div.remove(), 7500);
  }

  function fillForm(data) {
    const p = data.profile || {};
    const cover = data.cover_note || "";
    const why = data.why_company || "";
    const rules = [
      { re: /\bfirst[\s_-]*name\b|\bgiven[\s_-]*name\b|\bfname\b/, val: p.first_name },
      { re: /\blast[\s_-]*name\b|\bfamily[\s_-]*name\b|\bsurname\b|\blname\b/, val: p.last_name },
      { re: /\bfull[\s_-]*name\b|\blegal[\s_-]*name\b|\byour name\b|^name$/, val: p.full_name },
      { re: /\be-?mail\b/, val: p.email },
      { re: /\bphone\b|\bmobile\b|\btelephone\b|\bcontact number\b|\bwhatsapp\b/, val: p.phone },
      { re: /\blinkedin\b/, val: p.linkedin_url },
      { re: /\bgithub\b|\bgit repo\b/, val: p.github_url },
      { re: /\bportfolio\b|\bpersonal site\b|\bwebsite\b/, val: p.portfolio_url || p.github_url },
      { re: /\bcity\b|\bcurrent location\b|\blocation\b|\baddress line\b/, val: p.location },
      { re: /\bcountry\b/, val: p.country },
      { re: /\buniversity\b|\bschool\b|\bcollege\b|\binstitution\b/, val: p.university },
      { re: /\bdegree\b|\bqualification\b|\bmajor\b|\bfield of study\b/, val: p.degree },
      { re: /\bgrad(?:uation)?[\s_-]*year\b|\bpassing year\b/, val: p.graduation_year },
      { re: /\bcgpa\b|\bgpa\b|\bgrade\b/, val: p.cgpa },
      { re: /\bnotice[\s_-]*period\b|\bavailability\b|\bearliest start\b/, val: p.notice_period },
      { re: /\byears? of experience\b|\btotal experience\b/, val: p.years_experience },
    ];

    let filled = 0;
    const inputs = document.querySelectorAll("input, textarea");
    for (const el of inputs) {
      const type = (el.getAttribute("type") || "text").toLowerCase();
      if (["hidden", "submit", "button", "checkbox", "radio", "file", "password", "search"].includes(type)) {
        continue;
      }
      // Never touch CAPTCHA inputs
      const desc = getFieldDescriptor(el);
      if (!desc || desc.includes("captcha") || desc.includes("recaptcha") || desc.includes("turnstile") || desc.includes("otp")) {
        continue;
      }

      if (el.tagName === "TEXTAREA") {
        if (/cover[\s_-]*letter|additional info|tell us about|introduce yourself|note to hiring/.test(desc) && cover) {
          if (setNativeValue(el, cover)) filled++;
          continue;
        }
        if (/why .*(company|join|role|interested|work here)|motivation/.test(desc) && why) {
          if (setNativeValue(el, why)) filled++;
          continue;
        }
      }

      for (const r of rules) {
        if (r.val && r.re.test(desc)) {
          // Guard against filling "company name" or "school name" with full_name
          if (r.val === p.full_name && /company|employer|school|college|university|manager|reference/.test(desc)) {
            continue;
          }
          if (setNativeValue(el, r.val)) filled++;
          break;
        }
      }
    }

    // Highlight resume <input type="file"> boxes so user can attach PDF in 1 click
    const fileInputs = document.querySelectorAll('input[type="file"]');
    fileInputs.forEach((fi) => {
      const target = fi.offsetParent ? fi : fi.parentElement;
      if (target) {
        target.style.outline = "2.5px dashed #22c55e";
        target.style.outlineOffset = "3px";
      }
    });

    showToast(
      `🚀 JobPilot pre-filled ${filled} field(s).` +
        (fileInputs.length ? ` Upload resume PDF in the green-highlighted box.` : "") +
        ` Review answers & click Submit yourself.`
    );
    return { filled, fileInputs: fileInputs.length };
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg && msg.type === "JOBPILOT_FILL") {
      sendResponse(fillForm(msg.payload));
    }
  });
})();
