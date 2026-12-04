// Team Cloud Care - Tele-Consultation MVP shared frontend logic.
// Uses ONLY window.CONFIG from config.js for API_URL and WS_URL.
// fetch() does NOT throw on 4xx/5xx - always check res.ok.
// WebSocket: live queue push. If it disconnects, auto-reconnect in 3s,
// and GET /queue polling every 10s runs continuously as fallback.
const API = window.CONFIG.API_URL;
const WS = window.CONFIG.WS_URL;
const AVG_MIN = 10;
const PREFS_KEY = "tc_care_prefs_v1";
const AUTH_KEY = "tc_auth_session";

const HOSPITALS = [
  { id: "H1", name: "Chigateri District Hospital, Davanagere", city: "Davanagere" },
  { id: "H2", name: "Bapuji Hospital, Davanagere", city: "Davanagere" },
  { id: "H3", name: "SSIMS, Davanagere", city: "Davanagere" },
  { id: "H4", name: "Arogya Central Hospital, Bengaluru", city: "Bengaluru" },
  { id: "H5", name: "Mysuru Heritage Health Hospital, Mysuru", city: "Mysuru" },
];

const DOCTORS = [
  { id: "dr-ananya", name: "Dr. Ananya", dept: "General Medicine", avgMin: 10 },
  { id: "dr-ravi", name: "Dr. Ravi", dept: "Paediatrics", avgMin: 10 },
];

let ws = null;
let wsTimer = null;
let wsReconnectTimer = null;
let queueEmptyTimer = null;

function ensureAmbientBg() {
  if (document.querySelector(".fluid-bg")) return;
  const bg = document.createElement("div");
  bg.className = "fluid-bg";
  bg.innerHTML = `
    <div class="fluid-orb fluid-orb-1"></div>
    <div class="fluid-orb fluid-orb-2"></div>
    <div class="fluid-orb fluid-orb-3"></div>
  `;
  document.body.prepend(bg);
}

function showToast(message, tone = "info") {
  let container = document.getElementById("toastContainer");
  if (!container) {
    container = document.createElement("div");
    container.id = "toastContainer";
    container.className = "toast-container";
    document.body.appendChild(container);
  }
  const colorMap = {
    success: "border-l-4 border-l-[#16A34A] text-[#0F2A5C]",
    error: "border-l-4 border-l-[#DC2626] text-[#DC2626]",
    info: "border-l-4 border-l-[#4F46E5] text-[#0F2A5C]",
  };
  const toast = document.createElement("div");
  toast.className = `toast-item rounded-xl px-4 py-3 text-xs font-semibold flex items-center justify-between gap-2 ${colorMap[tone] || colorMap.info}`;
  toast.innerHTML = `<span>${message}</span><button type="button" class="text-slate-400 hover:text-slate-700 font-bold">&times;</button>`;
  toast.querySelector("button").addEventListener("click", () => toast.remove());
  container.appendChild(toast);
  requestAnimationFrame(() => toast.classList.add("is-shown"));
  setTimeout(() => {
    toast.classList.remove("is-shown");
    setTimeout(() => toast.remove(), 260);
  }, 3600);
}

function getPrefs() {
  try {
    return JSON.parse(localStorage.getItem(PREFS_KEY) || "{}");
  } catch (e) {
    return {};
  }
}

function savePrefs(patch) {
  const next = { ...getPrefs(), ...patch };
  localStorage.setItem(PREFS_KEY, JSON.stringify(next));
  return next;
}

function getSession() {
  try {
    return JSON.parse(localStorage.getItem(AUTH_KEY) || "null");
  } catch (e) {
    return null;
  }
}

function setSession(data) {
  localStorage.setItem(AUTH_KEY, JSON.stringify(data));
}

function clearSession() {
  localStorage.removeItem(AUTH_KEY);
}

async function api(path, options = {}) {
  const session = getSession();
  const authHeader = session && session.token ? { Authorization: `Bearer ${session.token}` } : {};
  const res = await fetch(API + path, {
    headers: { "Content-Type": "application/json", ...authHeader, ...(options.headers || {}) },
    ...options,
  });
  const text = await res.text();
  let data = {};
  try { data = JSON.parse(text); } catch (e) { data = { raw: text }; }
  if (!res.ok) {
    throw new Error(data.error || `Request failed: ${res.status}`);
  }
  return data;
}

function waitingTime(patientsAhead) {
  return patientsAhead * AVG_MIN;
}

function today() {
  return new Date().toISOString().slice(0, 10);
}

function hospitalName(id) {
  const h = HOSPITALS.find((x) => x.id === id);
  return h ? h.name : id;
}

function fillSelect(el, items) {
  el.innerHTML = items.map((x) => `<option value="${x.id}">${x.label || x.name}</option>`).join("");
}

function cleanDoctorName(name) {
  return String(name || "").replace(/\s*\(Demo\)/gi, "").trim();
}

async function loadDoctorsForHospital(hospitalId, selectEl) {
  let list = DOCTORS.map((d) => ({ ...d, label: `${d.name} (${d.dept})` }));
  try {
    const data = await api(`/admin/doctors?hospitalId=${encodeURIComponent(hospitalId)}`);
    if (Array.isArray(data.doctors) && data.doctors.length) {
      list = data.doctors.map((d) => {
        const cleanName = cleanDoctorName(d.name);
        return {
          id: d.doctorId,
          name: cleanName,
          dept: d.dept || "General Medicine",
          avgMin: d.avgMin || 10,
          label: `${cleanName} (${d.dept || "General Medicine"})`,
        };
      });
    }
  } catch (e) {
    // Keep default fallback
  }
  const prev = selectEl.value;
  fillSelect(selectEl, list);
  if (list.some((d) => d.id === prev)) selectEl.value = prev;
  return list;
}

function initCardAnimations() {
  ensureAmbientBg();
  const cards = document.querySelectorAll(".card-animate");
  if (!cards.length) return;
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      cards.forEach((c) => c.classList.add("is-visible"));
    });
  });
}

function buildNavbar(active) {
  const navEl = document.getElementById("appNavbar");
  if (!navEl) return;
  const linkCls = (key) =>
    active === key
      ? "px-3.5 py-2 rounded-xl text-sm font-semibold bg-[#4F46E5] text-white shadow-sm"
      : "px-3.5 py-2 rounded-xl text-sm font-medium text-slate-700 hover:bg-slate-100/80";

  const session = getSession();
  const isSignedIn = Boolean(session && session.token && session.user);
  const authDesktopHtml = isSignedIn
    ? `<span class="ml-2 px-3 py-2 rounded-xl text-xs font-semibold border border-emerald-300 text-[#0F2A5C] bg-emerald-50/80 flex items-center gap-1.5">
         <span class="live-dot"></span>
         <span>${session.user.name} (${session.user.role})</span>
       </span>
       <button id="navLogoutBtn" type="button" class="px-3 py-2 rounded-xl text-xs font-semibold border border-slate-300 text-[#DC2626] bg-white/80">Sign Out</button>`
    : `<a id="navSignInLink" href="signin.html" class="ml-2 px-3 py-2 rounded-xl text-xs font-semibold border border-slate-300 text-[#0F2A5C] bg-white/80 ${active === 'signin' ? 'ring-2 ring-[#4F46E5]' : ''}">Sign In</a>
       <a id="navLoginLink" href="login.html" class="px-3 py-2 rounded-xl text-xs font-semibold border border-slate-300 text-[#0F2A5C] bg-white/80 ${active === 'login' ? 'ring-2 ring-[#4F46E5]' : ''}">Login</a>
       <a id="navRegisterLink" href="register.html" class="px-3.5 py-2 rounded-xl text-xs font-semibold bg-[#0E9A9A] text-white shadow-sm ${active === 'register' ? 'ring-2 ring-[#0F2A5C]' : ''}">Register</a>`;

  const authMobileHtml = isSignedIn
    ? `<div class="pt-2 border-t border-slate-200 flex gap-2">
         <span class="flex-1 text-left px-3.5 py-2 rounded-xl text-xs font-semibold border border-emerald-300 text-[#0F2A5C] bg-emerald-50">${session.user.name} (${session.user.userId})</span>
         <button id="navLogoutBtnMobile" type="button" class="px-3.5 py-2 rounded-xl text-xs font-semibold bg-[#DC2626] text-white">Sign Out</button>
       </div>`
    : `<div class="pt-2 border-t border-slate-200 grid grid-cols-3 gap-2 text-center">
         <a href="signin.html" class="px-2 py-2 rounded-xl text-xs font-semibold border border-slate-300 text-[#0F2A5C] bg-white">Sign In</a>
         <a href="login.html" class="px-2 py-2 rounded-xl text-xs font-semibold border border-slate-300 text-[#0F2A5C] bg-white">Login</a>
         <a href="register.html" class="px-2 py-2 rounded-xl text-xs font-semibold bg-[#0E9A9A] text-white">Register</a>
       </div>`;

  navEl.innerHTML = `
    <div class="max-w-6xl mx-auto px-4 py-3 flex items-center justify-between gap-3">
      <a href="index.html" class="flex items-center gap-2.5 font-extrabold text-lg tracking-tight text-[#0F2A5C]">
        <span class="w-9 h-9 rounded-xl bg-gradient-to-br from-[#4F46E5] to-[#0E9A9A] text-white flex items-center justify-center shadow-sm">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round">
            <path d="M12 5v14M5 12h14"/>
          </svg>
        </span>
        <div>
          <div class="leading-none">Team Cloud Care</div>
          <div class="text-[10px] font-semibold text-[#0E9A9A] tracking-wide uppercase mt-0.5">Smart Tele-Consultation</div>
        </div>
      </a>
      <button id="mobileMenuBtn" type="button" aria-label="Menu" class="md:hidden border border-slate-300 bg-white/80 rounded-xl px-3.5 py-2 text-sm font-semibold text-[#0F2A5C]">Menu</button>
      <div class="hidden md:flex items-center gap-1.5">
        <a href="index.html#top" class="${linkCls('home')}">Home</a>
        <a href="index.html#book" class="${linkCls('book')}">Book Appointment</a>
        <a href="index.html#live-queue" class="${linkCls('queue')}">Live Queue</a>
        <a href="doctor.html" class="${linkCls('doctor')}">Doctor</a>
        <a href="admin.html" class="${linkCls('admin')}">Admin</a>
        ${authDesktopHtml}
      </div>
    </div>
    <div id="mobileMenuPanel" class="hidden md:hidden border-t border-slate-200/80 px-4 py-3 space-y-2 bg-white/95 backdrop-blur">
      <a href="index.html#top" class="block ${linkCls('home')}">Home</a>
      <a href="index.html#book" class="block ${linkCls('book')}">Book Appointment</a>
      <a href="index.html#live-queue" class="block ${linkCls('queue')}">Live Queue</a>
      <a href="doctor.html" class="block ${linkCls('doctor')}">Doctor</a>
      <a href="admin.html" class="block ${linkCls('admin')}">Admin</a>
      ${authMobileHtml}
    </div>
  `;

  document.getElementById("mobileMenuBtn").addEventListener("click", () => {
    document.getElementById("mobileMenuPanel").classList.toggle("hidden");
  });
  const bindClick = (id, fn) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("click", fn);
  };
  bindClick("openAuthModalBtn", () => openAuthModal("login"));
  bindClick("openAuthModalBtnMobile", () => openAuthModal("login"));
  bindClick("openRegisterModalBtn", () => openAuthModal("register"));
  bindClick("openRegisterModalBtnMobile", () => openAuthModal("register"));
  const doSignOut = () => {
    clearSession();
    savePrefs({ patientId: "", patientName: "", mobileVerified: false });
    window.location.href = "index.html";
  };
  bindClick("navLogoutBtn", doSignOut);
  bindClick("navLogoutBtnMobile", doSignOut);

  if (isSignedIn) {
    api("/auth/me").catch(() => {
      clearSession();
    });
  }
}

function buildFooter() {
  const f = document.getElementById("appFooter");
  if (!f) return;
  f.innerHTML = `
    <div class="max-w-6xl mx-auto px-4 py-6 flex flex-col sm:flex-row items-center justify-between gap-2 text-xs text-slate-500">
      <div class="font-bold text-[#0F2A5C]">Team Cloud &middot; CLOUDNEX &middot; IGNITRON 2K26</div>
      <div>Region: ap-south-1 (Mumbai) &middot; Team Cloud Care Tele-Consultation Platform</div>
    </div>
  `;
}

function openAuthModal(initialMode = "login", initialRole = "patient") {
  let modal = document.getElementById("authModal");
  if (!modal) {
    modal = document.createElement("div");
    modal.id = "authModal";
    modal.className = "fixed inset-0 z-50 bg-slate-900/45 backdrop-blur-sm flex items-center justify-center p-4 hidden";
    modal.innerHTML = `
      <div class="glass-card rounded-2xl max-w-md w-full p-6 max-h-[92vh] overflow-y-auto">
        <div class="flex items-center justify-between">
          <div>
            <h3 class="text-lg font-extrabold text-[#0F2A5C]">Account Sign In &amp; Registration</h3>
            <p class="text-xs text-slate-500">Mobile-verified Registration ID · AWS Lambda + DynamoDB</p>
          </div>
          <button id="closeAuthModalBtn" type="button" class="text-slate-500 font-bold text-xl px-2">&times;</button>
        </div>

        <div class="grid grid-cols-4 gap-1.5 mt-4 text-xs">
          <button type="button" data-mrole="patient" class="mrole-btn border rounded-lg py-2 font-semibold bg-[#4F46E5] text-white">Patient</button>
          <button type="button" data-mrole="doctor" class="mrole-btn border rounded-lg py-2 font-medium bg-white">Doctor</button>
          <button type="button" data-mrole="hospital" class="mrole-btn border rounded-lg py-2 font-medium bg-white">Hospital</button>
          <button type="button" data-mrole="admin" class="mrole-btn border rounded-lg py-2 font-medium bg-white">Admin</button>
        </div>

        <div id="modalPatientSwitch" class="flex gap-4 mt-3 text-xs border-b border-slate-200 pb-2">
          <button type="button" id="modalSignInTab" class="font-bold text-[#4F46E5] underline">Sign In (Login)</button>
          <button type="button" id="modalRegisterTab" class="text-slate-600">Register (Mobile OTP)</button>
        </div>

        <!-- Sign In Form -->
        <form id="modalLoginForm" class="mt-4 space-y-3">
          <div>
            <label for="modalUserId" id="modalIdLabel" class="block text-xs font-semibold text-slate-600 mb-1">Registration ID or Mobile Number</label>
            <input id="modalUserId" type="text" required class="glass-input w-full border border-slate-300 rounded-xl p-2.5 text-sm" placeholder="TCC-2612-... or 10-digit mobile">
          </div>
          <div>
            <label for="modalPassword" class="block text-xs font-semibold text-slate-600 mb-1">Password</label>
            <div class="flex gap-2">
              <input id="modalPassword" type="password" required class="glass-input flex-1 border border-slate-300 rounded-xl p-2.5 text-sm" placeholder="Enter password">
              <button id="toggleLoginPwdBtn" type="button" class="border border-slate-300 rounded-xl px-3 text-xs font-semibold text-slate-600 bg-white">Show</button>
            </div>
          </div>
          <button id="modalLoginBtn" type="submit" class="w-full bg-[#4F46E5] text-white rounded-xl py-2.5 text-sm font-semibold">Sign In</button>
          <p id="modalLoginMsg" class="text-xs font-medium min-h-[16px]"></p>
        </form>

        <!-- Mobile-Verified Registration Flow (Patient, Doctor, Hospital) -->
        <div id="modalRegisterBox" class="hidden mt-4 space-y-3">
          <div class="glass-subcard rounded-xl p-3 space-y-2.5">
            <div class="flex items-center justify-between">
              <span class="text-xs font-bold uppercase text-[#0F2A5C]">Step 1 · Verify Mobile Number</span>
              <span id="mobileVerifiedBadge" class="hidden px-2 py-0.5 rounded-full text-[11px] font-bold bg-emerald-100 text-[#16A34A]">&#10003; Verified</span>
            </div>
            <div class="flex gap-2">
              <input id="regMobile" type="tel" class="glass-input flex-1 border border-slate-300 rounded-xl p-2 text-sm" placeholder="10-digit mobile (e.g. 9876543210)">
              <button id="sendOtpBtn" type="button" class="bg-[#0E9A9A] text-white rounded-xl px-3.5 py-2 text-xs font-semibold shrink-0">Send OTP</button>
            </div>
            <div id="otpDeliveredHint" class="hidden p-2 rounded-lg bg-indigo-50 border border-indigo-200 text-xs text-[#0F2A5C]"></div>
            <div id="otpVerifyRow" class="hidden flex gap-2">
              <input id="regOtp" type="text" maxlength="6" class="glass-input flex-1 border border-slate-300 rounded-xl p-2 text-sm tracking-widest" placeholder="Enter 6-digit OTP">
              <button id="verifyOtpBtn" type="button" class="bg-[#16A34A] text-white rounded-xl px-3.5 py-2 text-xs font-semibold shrink-0">Verify OTP</button>
            </div>
            <p id="otpStatusMsg" class="text-xs font-medium"></p>
          </div>

          <form id="modalRegisterForm" class="space-y-2.5 opacity-60 pointer-events-none">
            <div class="text-xs font-bold uppercase text-[#0F2A5C]">Step 2 · Profile &amp; Generate Registration ID</div>
            <input id="modalRegName" type="text" required class="glass-input w-full border border-slate-300 rounded-xl p-2 text-sm" placeholder="Full Name">
            <div id="regExtraRoleFields" class="hidden space-y-2">
              <select id="regHospitalId" class="glass-input w-full border border-slate-300 rounded-xl p-2 text-sm"></select>
              <input id="regDoctorDept" type="text" class="hidden glass-input w-full border border-slate-300 rounded-xl p-2 text-sm" placeholder="Department (e.g. General Medicine)">
            </div>
            <div class="flex gap-2">
              <input id="modalRegPassword" type="password" required minlength="4" class="glass-input flex-1 border border-slate-300 rounded-xl p-2 text-sm" placeholder="Create Password (min 4 chars)">
              <button id="toggleRegPwdBtn" type="button" class="border border-slate-300 rounded-xl px-3 text-xs font-semibold text-slate-600 bg-white">Show</button>
            </div>
            <button id="modalRegSubmitBtn" type="submit" class="w-full bg-[#4F46E5] text-white rounded-xl py-2.5 text-sm font-semibold">Generate Registration ID</button>
            <p id="modalRegMsg" class="text-xs font-medium min-h-[16px]"></p>
          </form>

          <!-- Generated Registration ID Card -->
          <div id="regSuccessCard" class="hidden p-4 rounded-2xl bg-emerald-50 border border-emerald-300 text-center space-y-2">
            <div class="text-xs font-bold uppercase text-[#16A34A]">Mobile Verified &middot; Registration Complete</div>
            <div class="text-xs text-slate-600">Your Official Registration ID</div>
            <div id="generatedRegId" class="text-2xl font-extrabold text-[#0F2A5C] tracking-wide select-all">TCC-0000-000000</div>
            <div class="flex gap-2">
              <button id="regDoneBtn" type="button" class="flex-1 bg-[#16A34A] text-white rounded-xl py-2 text-xs font-semibold">Continue to Workspace</button>
              <button id="regAnotherBtn" type="button" class="border border-emerald-400 text-[#0F2A5C] bg-white rounded-xl px-3 py-2 text-xs font-semibold">New</button>
            </div>
          </div>
        </div>

        <div id="modalSignedInBox" class="hidden mt-3 pt-3 border-t border-slate-200 flex items-center justify-between text-xs">
          <span id="modalSignedUser" class="font-semibold text-[#0F2A5C]"></span>
          <button id="modalLogoutBtn" type="button" class="text-[#DC2626] font-semibold underline">Sign Out</button>
        </div>
      </div>
    `;
    document.body.appendChild(modal);
    fillSelect(document.getElementById("regHospitalId"), HOSPITALS);

    let mRole = "patient";
    let mRegister = false;
    let verificationToken = "";

    const resetRegistrationState = () => {
      verificationToken = "";
      document.getElementById("regMobile").value = "";
      document.getElementById("regOtp").value = "";
      document.getElementById("modalRegName").value = "";
      document.getElementById("modalRegPassword").value = "";
      document.getElementById("regDoctorDept").value = "";
      document.getElementById("regMobile").disabled = false;
      document.getElementById("regOtp").disabled = false;
      document.getElementById("sendOtpBtn").disabled = false;
      document.getElementById("verifyOtpBtn").disabled = false;
      document.getElementById("mobileVerifiedBadge").classList.add("hidden");
      document.getElementById("otpDeliveredHint").classList.add("hidden");
      document.getElementById("otpVerifyRow").classList.add("hidden");
      document.getElementById("otpStatusMsg").textContent = "";
      document.getElementById("modalRegMsg").textContent = "";
      document.getElementById("regSuccessCard").classList.add("hidden");
      document.getElementById("modalRegisterForm").classList.remove("hidden");
      document.getElementById("modalRegisterForm").classList.add("opacity-60", "pointer-events-none");
    };

    const syncModalMode = () => {
      const canReg = mRole !== "admin";
      if (!canReg) mRegister = false;
      const showReg = canReg && mRegister;
      document.getElementById("modalPatientSwitch").classList.toggle("hidden", !canReg);
      document.getElementById("modalLoginForm").classList.toggle("hidden", showReg);
      document.getElementById("modalRegisterBox").classList.toggle("hidden", !showReg);
      document.getElementById("modalSignInTab").className = !showReg ? "font-bold text-[#4F46E5] underline" : "text-slate-600";
      document.getElementById("modalRegisterTab").className = showReg ? "font-bold text-[#4F46E5] underline" : "text-slate-600";
      document.getElementById("modalLoginMsg").textContent = "";

      const idLabels = {
        patient: ["Registration ID or Mobile Number", "TCC-2612-... or 10-digit mobile"],
        doctor: ["Doctor ID or Mobile Number", "DOC-..., dr-ananya, or mobile"],
        hospital: ["Hospital ID or Mobile Number", "HOSP-..., hosp-h1, or mobile"],
        admin: ["Platform Admin ID", "Enter admin ID"],
      };
      document.getElementById("modalIdLabel").textContent = idLabels[mRole][0];
      document.getElementById("modalUserId").placeholder = idLabels[mRole][1];

      document.getElementById("regExtraRoleFields").classList.toggle("hidden", mRole === "patient");
      document.getElementById("regDoctorDept").classList.toggle("hidden", mRole !== "doctor");
      document.getElementById("modalRegName").placeholder =
        mRole === "doctor" ? "Doctor Full Name (e.g. Dr. Kavya)" : mRole === "hospital" ? "Hospital Name" : "Patient Full Name";
    };

    modal._setMode = (mode, role) => {
      mRole = role || "patient";
      mRegister = mode === "register";
      if (mRegister) resetRegistrationState();
      modal.querySelectorAll(".mrole-btn").forEach((x) => {
        x.className = x.dataset.mrole === mRole
          ? "mrole-btn border rounded-lg py-2 font-semibold bg-[#4F46E5] text-white"
          : "mrole-btn border rounded-lg py-2 font-medium bg-white";
      });
      syncModalMode();
    };

    modal.querySelectorAll(".mrole-btn").forEach((b) => {
      b.addEventListener("click", () => {
        mRole = b.dataset.mrole;
        modal.querySelectorAll(".mrole-btn").forEach((x) => {
          x.className = "mrole-btn border rounded-lg py-2 font-medium bg-white";
        });
        b.className = "mrole-btn border rounded-lg py-2 font-semibold bg-[#4F46E5] text-white";
        syncModalMode();
      });
    });
    document.getElementById("modalSignInTab").addEventListener("click", () => { mRegister = false; syncModalMode(); });
    document.getElementById("modalRegisterTab").addEventListener("click", () => { mRegister = true; resetRegistrationState(); syncModalMode(); });
    document.getElementById("regAnotherBtn").addEventListener("click", () => { resetRegistrationState(); syncModalMode(); });
    document.getElementById("closeAuthModalBtn").addEventListener("click", () => modal.classList.add("hidden"));
    document.getElementById("modalLogoutBtn").addEventListener("click", () => {
      clearSession();
      savePrefs({ patientId: "", patientName: "", mobileVerified: false });
      window.location.href = "index.html";
    });

    const wireTogglePwd = (btnId, inputId) => {
      document.getElementById(btnId).addEventListener("click", (ev) => {
        const inp = document.getElementById(inputId);
        const show = inp.type === "password";
        inp.type = show ? "text" : "password";
        ev.target.textContent = show ? "Hide" : "Show";
      });
    };
    wireTogglePwd("toggleLoginPwdBtn", "modalPassword");
    wireTogglePwd("toggleRegPwdBtn", "modalRegPassword");

    // Step 1A: Send OTP
    document.getElementById("sendOtpBtn").addEventListener("click", async () => {
      const mobile = document.getElementById("regMobile").value.trim();
      const msg = document.getElementById("otpStatusMsg");
      const hint = document.getElementById("otpDeliveredHint");
      const btn = document.getElementById("sendOtpBtn");
      btn.disabled = true;
      msg.textContent = "Sending OTP...";
      msg.className = "text-xs font-medium text-slate-600";
      try {
        const res = await api("/auth/send-otp", {
          method: "POST",
          body: JSON.stringify({ mobile }),
        });
        document.getElementById("otpVerifyRow").classList.remove("hidden");
        hint.innerHTML = `OTP for <strong>${res.mobile}</strong>: <strong class="tracking-widest text-[#4F46E5] select-all">${res.verificationCode}</strong>`;
        hint.classList.remove("hidden");
        msg.textContent = "Enter the 6-digit OTP above to verify your mobile.";
        msg.className = "text-xs font-medium text-[#0E9A9A]";
        showToast(`OTP sent: ${res.verificationCode}`, "info");
      } catch (err) {
        msg.textContent = err.message;
        msg.className = "text-xs font-medium text-[#DC2626]";
      } finally {
        btn.disabled = false;
      }
    });

    // Step 1B: Verify OTP
    document.getElementById("verifyOtpBtn").addEventListener("click", async () => {
      const mobile = document.getElementById("regMobile").value.trim();
      const otp = document.getElementById("regOtp").value.trim();
      const msg = document.getElementById("otpStatusMsg");
      msg.textContent = "Verifying OTP...";
      try {
        const res = await api("/auth/verify-otp", {
          method: "POST",
          body: JSON.stringify({ mobile, otp }),
        });
        verificationToken = res.verificationToken;
        document.getElementById("mobileVerifiedBadge").classList.remove("hidden");
        document.getElementById("regMobile").disabled = true;
        document.getElementById("regOtp").disabled = true;
        document.getElementById("sendOtpBtn").disabled = true;
        document.getElementById("verifyOtpBtn").disabled = true;
        document.getElementById("modalRegisterForm").classList.remove("opacity-60", "pointer-events-none");
        msg.textContent = `Mobile ${res.mobile} verified! Complete Step 2 to generate your ID.`;
        msg.className = "text-xs font-semibold text-[#16A34A]";
        showToast("Mobile verified! Complete Step 2.", "success");
      } catch (err) {
        msg.textContent = err.message;
        msg.className = "text-xs font-medium text-[#DC2626]";
      }
    });

    // Step 2: Generate Registration ID after Mobile Verification
    let registeredRole = "patient";
    document.getElementById("modalRegisterForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const msg = document.getElementById("modalRegMsg");
      if (!verificationToken) {
        msg.textContent = "Verify your mobile number first.";
        msg.className = "text-xs font-medium text-[#DC2626]";
        return;
      }
      msg.textContent = "Generating Registration ID...";
      try {
        const payload = {
          role: mRole,
          verificationToken,
          name: document.getElementById("modalRegName").value.trim(),
          password: document.getElementById("modalRegPassword").value,
        };
        if (mRole === "doctor" || mRole === "hospital") {
          payload.hospitalId = document.getElementById("regHospitalId").value;
        }
        if (mRole === "doctor") {
          payload.dept = document.getElementById("regDoctorDept").value.trim() || "General Medicine";
        }
        const res = await api("/auth/register", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        setSession(res);
        registeredRole = res.user.role;
        if (res.user.role === "patient") {
          savePrefs({ patientId: res.registrationId, patientName: res.user.name, mobileVerified: true });
        } else if (res.user.role === "doctor") {
          savePrefs({ docHospitalId: res.user.hospitalId, docDoctorId: res.user.doctorId });
        } else if (res.user.role === "hospital") {
          savePrefs({ adminHospitalId: res.user.hospitalId });
        }
        document.getElementById("generatedRegId").textContent = res.registrationId;
        document.getElementById("regSuccessCard").classList.remove("hidden");
        document.getElementById("modalRegisterForm").classList.add("hidden");
        msg.textContent = "";
        showToast(`Registration ID issued: ${res.registrationId}`, "success");
        window.dispatchEvent(new CustomEvent("tc:user-registered", { detail: res }));
      } catch (err) {
        msg.textContent = err.message;
        msg.className = "text-xs font-medium text-[#DC2626]";
      }
    });

    document.getElementById("regDoneBtn").addEventListener("click", () => {
      modal.classList.add("hidden");
      if (registeredRole === "doctor") window.location.href = "doctor.html";
      else if (registeredRole === "hospital") window.location.href = "admin.html";
      else window.location.href = "index.html";
    });

    // Sign In submit
    document.getElementById("modalLoginForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const msg = document.getElementById("modalLoginMsg");
      const btn = document.getElementById("modalLoginBtn");
      btn.disabled = true;
      msg.textContent = "Verifying credentials...";
      msg.className = "text-xs font-medium text-slate-600";
      try {
        const res = await api("/auth/login", {
          method: "POST",
          body: JSON.stringify({
            role: mRole,
            userId: document.getElementById("modalUserId").value.trim(),
            password: document.getElementById("modalPassword").value,
          }),
        });
        setSession(res);
        if (res.user.role === "patient") {
          savePrefs({ patientId: res.user.userId, patientName: res.user.name, mobileVerified: Boolean(res.user.mobileVerified) });
          window.dispatchEvent(new CustomEvent("tc:user-registered", { detail: res }));
        } else if (res.user.role === "doctor") {
          savePrefs({ docHospitalId: res.user.hospitalId || "H1", docDoctorId: res.user.doctorId || res.user.userId });
        } else if (res.user.role === "hospital") {
          savePrefs({ adminHospitalId: res.user.hospitalId || "H1" });
        }
        msg.textContent = `Welcome, ${res.user.name}!`;
        msg.className = "text-xs font-medium text-[#16A34A]";
        showToast(`Signed in as ${res.user.name}`, "success");
        setTimeout(() => {
          if (res.user.role === "doctor") window.location.href = "doctor.html";
          else if (res.user.role === "hospital" || res.user.role === "admin") window.location.href = "admin.html";
          else if (window.location.pathname.endsWith("index.html") || window.location.pathname.endsWith("/")) window.location.reload();
          else window.location.href = "index.html";
        }, 150);
      } catch (err) {
        msg.textContent = err.message;
        msg.className = "text-xs font-medium text-[#DC2626]";
      } finally {
        btn.disabled = false;
      }
    });
  }
  if (modal._setMode) modal._setMode(initialMode, initialRole);
  const s = getSession();
  const box = document.getElementById("modalSignedInBox");
  if (s && s.user) {
    box.classList.remove("hidden");
    document.getElementById("modalSignedUser").textContent = `Active: ${s.user.name} (${s.user.userId})`;
  } else {
    box.classList.add("hidden");
  }
  modal.classList.remove("hidden");
}

function generateQrSvg(text) {
  let hash = 2166136261;
  for (let i = 0; i < text.length; i++) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  const cells = [];
  const size = 7;
  for (let r = 0; r < size; r++) {
    for (let c = 0; c < size; c++) {
      const isCorner = (r < 2 && c < 2) || (r < 2 && c >= size - 2) || (r >= size - 2 && c < 2);
      const bit = ((hash >>> ((r * size + c) % 24)) & 1) === 1;
      if (isCorner || bit) {
        cells.push(`<rect x="${4 + c * 8}" y="${4 + r * 8}" width="7" height="7" rx="1.2" fill="#0F2A5C"/>`);
      }
    }
  }
  return `<svg width="72" height="72" viewBox="0 0 64 64" class="border border-slate-200 rounded-xl bg-white p-1.5 shadow-sm shrink-0" aria-label="Token QR Placeholder">${cells.join("")}</svg>`;
}

function animateWaitMinutes(el, fromVal, toVal, durationMs = 450) {
  el.dataset.wait = String(toVal);
  el.classList.add("wait-tick");
  setTimeout(() => el.classList.remove("wait-tick"), 350);
  if (fromVal === toVal || Number.isNaN(fromVal)) {
    el.textContent = `Wait ${toVal} min`;
    return;
  }
  const start = performance.now();
  function step(now) {
    const t = Math.min(1, (now - start) / durationMs);
    const val = Math.round(fromVal + (toVal - fromVal) * t);
    el.textContent = `Wait ${val} min`;
    if (t < 1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}

function updatePositionBadge(posEl, nextPos) {
  const prevPos = posEl.dataset.pos;
  if (prevPos === String(nextPos)) return;
  posEl.dataset.pos = String(nextPos);
  posEl.classList.add("pos-out");
  setTimeout(() => {
    posEl.classList.remove("pos-out");
    posEl.classList.add("pos-in");
    posEl.textContent = String(nextPos);
    requestAnimationFrame(() => {
      requestAnimationFrame(() => posEl.classList.remove("pos-in"));
    });
  }, 180);
}

function renderQueue(queue, el, highlightToken = "") {
  el.classList.add("queue-list", "space-y-2");
  if (queueEmptyTimer) {
    clearTimeout(queueEmptyTimer);
    queueEmptyTimer = null;
  }
  const list = Array.isArray(queue) ? queue : [];
  const existingRows = Array.from(el.querySelectorAll(".queue-row:not(.queue-exit)"));
  const oldTops = new Map();
  existingRows.forEach((row) => oldTops.set(row.dataset.token, row.getBoundingClientRect().top));

  if (list.length === 0) {
    if (existingRows.length === 0) {
      el.innerHTML = `<div class="py-8 text-center text-sm text-slate-500 glass-subcard rounded-xl">No patients waiting in queue right now.</div>`;
      return;
    }
    existingRows.forEach((row) => {
      row.classList.add("queue-exit");
      setTimeout(() => row.remove(), 500);
    });
    queueEmptyTimer = setTimeout(() => {
      if (!el.querySelector(".queue-row")) {
        el.innerHTML = `<div class="py-8 text-center text-sm text-slate-500 glass-subcard rounded-xl">No patients waiting in queue right now.</div>`;
      }
    }, 500);
    return;
  }

  const placeholder = el.querySelector("div:not(.queue-row)");
  if (placeholder) placeholder.remove();

  const nextTokens = new Set(list.map((q) => String(q.token)));
  existingRows.forEach((row) => {
    if (!nextTokens.has(row.dataset.token)) {
      row.classList.add("queue-exit");
      setTimeout(() => row.remove(), 500);
    }
  });

  const rowByToken = new Map(existingRows.map((row) => [row.dataset.token, row]));
  const reusedRows = [];
  const newRows = [];

  list.forEach((q) => {
    const tokenKey = String(q.token);
    const isMine = highlightToken && tokenKey === String(highlightToken);
    const isFirst = Number(q.position) === 1;
    let row = rowByToken.get(tokenKey);
    const rowCls = `queue-row flex flex-wrap justify-between items-center gap-2 py-3 px-4 rounded-xl ${isMine ? "bg-blue-50/90 border-blue-500 ring-1 ring-blue-300" : isFirst ? "border-[#0E9A9A]/50 bg-teal-50/50" : ""}`;
    if (row) {
      row.className = rowCls;
      const posEl = row.querySelector(".pos-slide");
      const waitEl = row.querySelector(".wait-badge");
      if (posEl) updatePositionBadge(posEl, q.position);
      if (waitEl) {
        const prevWait = Number(waitEl.dataset.wait);
        const nextWait = Number(q.waitingTimeMinutes);
        if (prevWait !== nextWait) animateWaitMinutes(waitEl, prevWait, nextWait);
      }
      el.appendChild(row);
      reusedRows.push(row);
    } else {
      row = document.createElement("div");
      row.className = `${rowCls} queue-enter`;
      row.dataset.token = tokenKey;
      row.innerHTML = `
        <div class="flex items-center gap-2.5">
          ${isFirst ? `<span class="live-dot" title="Next up"></span>` : ""}
          <span class="px-2.5 py-1 rounded-lg text-xs font-bold ${isMine ? "bg-blue-600 text-white" : "bg-[#0E9A9A]/15 text-[#0E9A9A]"}">Token ${q.token}</span>
          <span class="font-semibold text-slate-800">${q.patientName || "Patient"}${isMine ? " (You)" : ""}</span>
        </div>
        <div class="flex items-center gap-2 text-xs sm:text-sm">
          <span class="px-2.5 py-1 rounded-lg bg-slate-100 text-slate-700 font-medium">Position <span class="pos-slide font-bold text-[#0F2A5C]" data-pos="${q.position}">${q.position}</span></span>
          <span class="wait-badge px-2.5 py-1 rounded-lg font-bold ${q.waitingTimeMinutes === 0 ? "bg-emerald-100 text-[#16A34A]" : "bg-amber-100 text-[#D97706]"}" data-wait="${q.waitingTimeMinutes}">Wait ${q.waitingTimeMinutes} min</span>
        </div>`;
      el.appendChild(row);
      newRows.push(row);
    }
  });

  reusedRows.forEach((row) => {
    const oldTop = oldTops.get(row.dataset.token);
    if (oldTop === undefined) return;
    const newTop = row.getBoundingClientRect().top;
    const deltaY = oldTop - newTop;
    if (Math.abs(deltaY) > 1) {
      row.style.transition = "none";
      row.style.transform = `translateY(${deltaY}px)`;
      row.offsetHeight;
      requestAnimationFrame(() => {
        row.style.transition = "";
        row.style.transform = "";
      });
    }
  });

  if (newRows.length) {
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        newRows.forEach((row) => row.classList.remove("queue-enter"));
      });
    });
  }
}

function renderSlotGrid(slots, el, selectedTime, onSelect) {
  if (!slots || slots.length === 0) {
    el.innerHTML = `<div class="p-6 rounded-xl glass-subcard text-sm text-slate-500 text-center">No slots found for this hospital, doctor &amp; date. Ask Admin to generate slots.</div>`;
    return;
  }

  const morning = slots.filter((s) => s.SK < "15:00");
  const evening = slots.filter((s) => s.SK >= "15:00");
  const freeCount = slots.filter((s) => s.status === "free").length;
  const bookedCount = slots.filter((s) => s.status === "booked").length;

  const renderGroup = (title, list) => {
    if (!list.length) return "";
    const buttons = list.map((s) => {
      if (s.status === "free") {
        const isSel = selectedTime === s.SK;
        return `<button type="button" data-time="${s.SK}" class="slot-btn slot-free border rounded-xl px-3 py-2.5 text-sm font-semibold ${isSel ? "slot-selected" : ""}">${isSel ? "\u2713 " + s.SK : s.SK}</button>`;
      }
      const label = s.status === "blocked" ? `${s.SK} (Blocked)` : s.SK;
      return `<button type="button" disabled class="slot-btn slot-booked border rounded-xl px-3 py-2.5 text-sm font-medium">${label}</button>`;
    }).join("");
    return `
      <div class="mt-4">
        <div class="text-xs font-bold uppercase tracking-wider text-slate-500 mb-2">${title}</div>
        <div class="grid grid-cols-3 sm:grid-cols-6 gap-2.5">${buttons}</div>
      </div>`;
  };

  el.innerHTML = `
    <div class="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500 pb-2 border-b border-slate-100">
      <span><strong class="text-[#16A34A]">${freeCount}</strong> Free &middot; <strong class="text-slate-600">${bookedCount}</strong> Booked</span>
      <span>Click any green slot to select</span>
    </div>
    ${renderGroup("Morning (11:00 - 12:45)", morning)}
    ${renderGroup("Evening (17:30 - 18:45)", evening)}
  `;
  el.querySelectorAll(".slot-free").forEach((btn) => {
    btn.addEventListener("click", () => {
      el.querySelectorAll(".slot-free").forEach((other) => {
        other.classList.remove("slot-selected");
        other.textContent = other.dataset.time;
      });
      btn.classList.add("slot-selected");
      btn.textContent = `\u2713 ${btn.dataset.time}`;
      onSelect(btn.dataset.time);
    });
  });
}

function showTurnAlert(message) {
  let banner = document.getElementById("turnAlert");
  if (!banner) {
    banner = document.createElement("div");
    banner.id = "turnAlert";
    banner.className = "turn-alert bg-[#16A34A]/95 text-white rounded-2xl shadow-xl px-5 py-3.5 flex items-center justify-between gap-3 border border-white/30";
    banner.innerHTML = `<span id="turnAlertText" class="font-semibold text-sm"></span><button type="button" aria-label="Dismiss" class="text-white font-bold px-2">&times;</button>`;
    banner.querySelector("button").addEventListener("click", () => banner.classList.remove("is-shown"));
    document.body.appendChild(banner);
  }
  document.getElementById("turnAlertText").textContent = message;
  requestAnimationFrame(() => {
    requestAnimationFrame(() => banner.classList.add("is-shown"));
  });
}

function updateLiveBadge(mode) {
  const pill = document.getElementById("liveStatusBadge");
  if (!pill) return;
  if (mode === "ws") {
    pill.innerHTML = `<span class="live-dot mr-1.5"></span>Live WebSocket`;
    pill.className = "inline-flex items-center px-3 py-1 rounded-full text-xs font-semibold bg-emerald-100 text-[#16A34A]";
  } else {
    pill.textContent = "Auto-Refresh (10s Fallback)";
    pill.className = "inline-flex items-center px-3 py-1 rounded-full text-xs font-semibold bg-amber-100 text-[#D97706]";
  }
}

function connectWS(hospitalId, doctorId, date, onQueue) {
  if (!WS || WS.includes("REPLACE-WITH")) {
    updateLiveBadge("poll");
    return;
  }
  if (wsReconnectTimer) {
    clearTimeout(wsReconnectTimer);
    wsReconnectTimer = null;
  }
  if (ws) {
    ws.onclose = null;
    ws.close();
  }
  try {
    const url = `${WS}?hospitalId=${hospitalId}&doctorId=${doctorId}&date=${date}`;
    ws = new WebSocket(url);
    ws.onopen = () => updateLiveBadge("ws");
    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.type === "queue_update" && onQueue) onQueue(data.queue);
      } catch (e) { console.log("WS parse error", e); }
    };
    ws.onclose = () => {
      updateLiveBadge("poll");
      wsReconnectTimer = setTimeout(() => connectWS(hospitalId, doctorId, date, onQueue), 3000);
    };
    ws.onerror = () => updateLiveBadge("poll");
  } catch (e) {
    updateLiveBadge("poll");
  }
}

function startQueuePolling(hospitalId, doctorId, date, onQueue, onError) {
  if (wsTimer) clearInterval(wsTimer);
  const load = async () => {
    try {
      const data = await api(`/queue?hospitalId=${hospitalId}&doctorId=${doctorId}&date=${date}`);
      if (onQueue) onQueue(data.queue || []);
    } catch (e) {
      if (onError) onError(e);
    }
  };
  load();
  wsTimer = setInterval(load, 10000);
}
