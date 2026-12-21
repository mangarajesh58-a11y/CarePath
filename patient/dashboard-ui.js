
/* ============================================================
   Q-Arovia Patient Dashboard
   Hospital listing, search, filters, recent hospitals
   ============================================================ */

(function () {
  "use strict";

  const API_BASE = "https://carepath-3q9q.onrender.com";
  const RECENT_KEY = "QAroviaRecentlyViewed";

  function attachRealImageWithRetry(imgEl, realUrl, maxRetries) {
    if (!imgEl || !realUrl) return;
    const limit = typeof maxRetries === "number" ? maxRetries : 2;
    let attempt = 0;
    imgEl.src = realUrl;
    imgEl.onerror = function () {
      if (attempt >= limit || /^data:/i.test(realUrl)) {
        imgEl.onerror = null;
        imgEl.style.display = "none";
        return;
      }
      attempt += 1;
      const sep = realUrl.indexOf("?") === -1 ? "?" : "&";
      setTimeout(function () {
        if (imgEl.isConnected) {
          imgEl.src = realUrl + sep + "_r=" + attempt;
        }
      }, 1500 * attempt);
    };
  }

  let hospitalRecords = [];
  let activeSponsoredAds = [];
  let activeFilter = "nearby";
  let activeQuery = "";
  let requestController = null;

  // Live Top Doctors Spotlight (no pre-seeded fake records)
  const QAROVIA_INSTANT_DOCTOR_PHOTOS = {};

  
  try {
    localStorage.setItem("cp_doc_img_11", "data:image/jpeg;base64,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");
  } catch(e) {}
  
  const QAroviaDoctorPhotos = {
    resolvePhotoSrc: function(doc) {
      if (!doc) return null;
      const docId = String(doc.id || "");
      const raw = String(doc.image_url || "").trim();

      // 1. Direct photo_base64 from backend doctor record (Universal 0ms)
      if (doc.photo_base64 && typeof doc.photo_base64 === "string" && doc.photo_base64.length > 50) {
        let b64 = doc.photo_base64;
        if (!b64.startsWith("data:")) {
          const mime = (raw && raw.toLowerCase().endsWith(".png")) ? "image/png" : "image/jpeg";
          b64 = "data:" + mime + ";base64," + b64;
        }
        try {
          if (docId) localStorage.setItem("cp_doc_img_" + docId, b64);
        } catch(e) {}
        return b64;
      }

      // 2. Pre-seeded Instant Data URIs
      if (docId && QAROVIA_INSTANT_DOCTOR_PHOTOS[docId]) return QAROVIA_INSTANT_DOCTOR_PHOTOS[docId];
      if (raw && QAROVIA_INSTANT_DOCTOR_PHOTOS[raw]) return QAROVIA_INSTANT_DOCTOR_PHOTOS[raw];

      // 3. LocalStorage
      try {
        if (docId) {
          const cached = localStorage.getItem("cp_doc_img_" + docId);
          if (cached && cached.startsWith("data:")) return cached;
        }
      } catch(e) {}

      if (!raw) return null;
      if (raw.startsWith("http://") || raw.startsWith("https://")) return raw;
      const cleanPath = raw.startsWith("/") ? raw : ("/" + raw);
      return (typeof API_BASE !== "undefined" ? API_BASE : "") + cleanPath;
    },
    cacheImageAsync: function(docId, src) {
      if (!docId || !src || src.startsWith("data:") || !window.fetch) return;
      try {
        const key = "cp_doc_img_" + docId;
        if (localStorage.getItem(key)) return;
        fetch(src, { mode: "cors", cache: "force-cache" })
          .then(function(res) { return res.ok ? res.blob() : null; })
          .then(function(blob) {
            if (!blob) return;
            const reader = new FileReader();
            reader.onloadend = function() {
              try {
                if (reader.result && reader.result.length < 65000) {
                  localStorage.setItem(key, reader.result);
                }
              } catch(e) {}
            };
            reader.readAsDataURL(blob);
          })
          .catch(function() {});
      } catch(e) {}
    },
    handleImageLoad: function(img) {},
    handleImageError: function(img) {
      if (img && img.parentElement) {
        img.parentElement.innerHTML = '<span>👨‍⚕️</span>';
      }
    }
  };

  // Export to window for global inline event handlers (onload, onerror)
  window.QAroviaDoctorPhotos = QAroviaDoctorPhotos;

  let dashboardDoctorsList = [];
  let dashboardDoctorsLoading = true;
  let dashboardDoctorsError = null;

  function renderDashboardDoctors() {
    const row = byId("dashboardDoctorsRow");
    const countEl = byId("nearbyDoctorsCount");
    if (!row) return;

    if (dashboardDoctorsLoading) {
      if (countEl) countEl.textContent = "Loading specialists...";
      row.innerHTML = '<div class="loading-card"><span class="spinner" aria-hidden="true"></span><span>Loading specialists from Q-Arovia...</span></div>';
      return;
    }

    if (dashboardDoctorsError) {
      if (countEl) countEl.textContent = "Could not load specialists";
      row.innerHTML =
        '<div class="empty-state" style="width:100%;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">' +
          '<span>Unable to load doctors: ' + escapeHtml(dashboardDoctorsError) + '</span>' +
          '<button type="button" class="retry-btn" onclick="window.retryDashboardDoctors && window.retryDashboardDoctors()">Retry</button>' +
        '</div>';
      return;
    }

    let docs = dashboardDoctorsList.slice();
    if (docs.length === 0) {
      if (countEl) countEl.textContent = "0 available specialists";
      row.innerHTML = '<div class="empty-state" style="width:100%;">No doctors are currently available.</div>';
      return;
    }
    if (window.QAroviaLocation) {
      const loc = window.QAroviaLocation.getSavedLocation();
      if (loc) {
        docs = window.QAroviaLocation.annotateAndSortByDistance(
          docs,
          loc.latitude,
          loc.longitude
        );
      }
    }

    if (countEl) {
      countEl.textContent = docs.length + " available specialists";
    }

    row.innerHTML = docs.map(function (doc) {
      const photo = QAroviaDoctorPhotos.resolvePhotoSrc(doc);

      const hospName = doc.hospital_name || "Q-Arovia Partner Hospital";
      const distBadge = doc.distance_text
        ? '<span class="doc-card-dist">📍 ' + escapeHtml(doc.distance_text) + '</span>'
        : '';

      const docIdAttr = escapeHtml(String(doc.id != null ? doc.id : ""));
      const hospIdAttr = escapeHtml(String(doc.hospital_id != null ? doc.hospital_id : ""));
      const tokenHref = "token.html?hospital_id=" + encodeURIComponent(doc.hospital_id || "") +
        (doc.branch_id ? "&branch_id=" + encodeURIComponent(doc.branch_id) : "") +
        "&doctor_id=" + encodeURIComponent(doc.id || "") +
        "&doctor=" + encodeURIComponent(doc.name || "") +
        "&department=" + encodeURIComponent(doc.department || "") +
        "&hospital=" + encodeURIComponent(hospName || "");

      return (
        '<div class="dashboard-doctor-card">' +
          '<div>' +
            '<div class="doc-card-top-row">' +
              '<div class="doc-card-avatar">' +
                (photo
                  ? '<img src="' + photo + '" alt="' + escapeHtml(doc.name) + '" fetchpriority="high" loading="eager" decoding="async" onload="QAroviaDoctorPhotos.cacheImageAsync(' + doc.id + ', this.src)" onerror="this.parentElement.innerHTML=\'👨‍⚕️\'">'
                  : '<span>👨‍⚕️</span>') +
              '</div>' +
              '<div class="doc-card-meta">' +
                '<h4 class="doc-card-name">' + escapeHtml(doc.name) + '</h4>' +
                '<div class="doc-card-dept">' + escapeHtml(doc.department || "General") + '</div>' +
              '</div>' +
            '</div>' +
            '<div class="doc-card-hosp-pill">' +
              '<span class="doc-card-hosp-name">🏥 ' + escapeHtml(hospName) + '</span>' +
              distBadge +
            '</div>' +
          '</div>' +
          '<a href="' + tokenHref + '" data-doc-id="' + docIdAttr + '" data-hosp-id="' + hospIdAttr + '" onclick="return window.bookDashboardDoctor(event, this)" class="doc-card-action-btn">' +
            'Book Token →' +
          '</a>' +
        '</div>'
      );
    }).join("");
  }

  function safeSetStorage(key, value) {
    try {
      localStorage.setItem(key, String(value));
      return true;
    } catch (e) {
      return false;
    }
  }

  window.bookDashboardDoctor = function(event, triggerEl) {
    try {
      if (event) event.preventDefault();
      const docId = triggerEl ? triggerEl.getAttribute("data-doc-id") : "";
      const hospId = triggerEl ? triggerEl.getAttribute("data-hosp-id") : "";
      const doc = (dashboardDoctorsList || []).find(function (d) {
        return String(d.id) === String(docId);
      });

      const targetHospId = (doc && doc.hospital_id) || hospId || "";
      const targetHospName = (doc && doc.hospital_name) || "Q-Arovia Partner Hospital";
      const docName = (doc && doc.name) || "";
      const docDept = (doc && doc.department) || "";
      const rawFee = (doc && doc.token_fee !== undefined && doc.token_fee !== null) ? Number(doc.token_fee) : 0;

      if (targetHospId) {
        safeSetStorage("hospital_id", String(targetHospId));
        safeSetStorage("hospitalId", String(targetHospId));
        safeSetStorage("selectedHospitalId", String(targetHospId));
      }
      safeSetStorage("selectedHospitalName", targetHospName);
      safeSetStorage("selectedHospitalTokenFee", String(rawFee));
      safeSetStorage("selectedDoctorTokenFee", String(rawFee));
      if (docId) safeSetStorage("selectedDoctorId", String(docId));
      if (docName) safeSetStorage("selectedDoctor", docName);
      if (docDept) safeSetStorage("selectedDepartment", docDept);
      if (doc && doc.branch_id) {
        safeSetStorage("selectedBranchId", String(doc.branch_id));
        if (doc.branch_name) safeSetStorage("selectedBranchName", doc.branch_name);
      } else {
        try { localStorage.removeItem("selectedBranchId"); } catch (_) {}
      }
      if (doc) {
        safeSetStorage("selectedDoctorPhoto", doc.image_url || "");
        safeSetStorage("selectedDoctorHours", doc.consultation_hours_12h || "");
        safeSetStorage("selectedDoctorRoomNumber", doc.room_number || "");
        safeSetStorage("selectedDoctorSpecialization", doc.specialization || "");
        safeSetStorage("selectedDoctorDays", doc.available_days || "Mon - Sat");
      }

      const params = new URLSearchParams();
      if (targetHospId) params.set("hospital_id", String(targetHospId));
      if (doc && doc.branch_id) params.set("branch_id", String(doc.branch_id));
      if (docId) params.set("doctor_id", String(docId));
      if (docName) params.set("doctor", docName);
      if (docDept) params.set("department", docDept);
      if (targetHospName) params.set("hospital", targetHospName);

      window.location.href = "token.html?" + params.toString();
      return false;
    } catch (err) {
      return true;
    }
  };

  async function fetchFreshDoctorsForDashboard(attempt = 0) {
    dashboardDoctorsLoading = true;
    dashboardDoctorsError = null;
    renderDashboardDoctors();

    const controller = new AbortController();
    const timeoutId = setTimeout(function () { controller.abort(); }, 28000);
    try {
      const res = await fetch(API_BASE + "/doctors", {
        headers: { Accept: "application/json" },
        cache: "no-store",
        signal: controller.signal
      });
      if (!res.ok) {
        let detail = "";
        try {
          const errBody = await res.json();
          if (errBody && errBody.detail) detail = " — " + String(errBody.detail);
        } catch (_) {}
        const err = new Error("HTTP " + res.status + detail);
        err.status = res.status;
        throw err;
      }
      const data = await res.json();
      dashboardDoctorsList = Array.isArray(data) ? data : [];
      dashboardDoctorsLoading = false;
      dashboardDoctorsError = null;
      renderDashboardDoctors();
    } catch (e) {
      clearTimeout(timeoutId);
      if (attempt < 1 && (!e || !e.status || e.status >= 500)) {
        setTimeout(function () { fetchFreshDoctorsForDashboard(attempt + 1); }, 800);
        return;
      }
      dashboardDoctorsLoading = false;
      dashboardDoctorsList = [];
      dashboardDoctorsError = (e && e.name === "AbortError")
        ? "Request timed out after 28s (server waking up or busy)."
        : ((e && e.message) ? e.message : "Network connection error.");
      renderDashboardDoctors();
    } finally {
      clearTimeout(timeoutId);
    }
  }
  window.retryDashboardDoctors = function () { return fetchFreshDoctorsForDashboard(0); };

  window.scrollToHospitals = function() {
    const el = byId("availableHospitalsSection") || byId("hospitalCards");
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  function escapeHtml(str) {
    if (!str) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }


  const QAroviaLocationManagerUI = {
    requestLocation: function () {
      const btn = byId("btnDetectLocationText") || byId("locActionText");
      const sub = byId("locationStatusSub");
      if (btn) btn.textContent = "Detecting...";
      if (sub) sub.textContent = "Accessing device GPS location...";

      if (!window.QAroviaLocation) {
        if (sub) sub.textContent = "Location engine loading...";
        return;
      }

      window.QAroviaLocation.requestLocation(
        function (loc) {
          updateLocationBarUI(loc);
          if (Array.isArray(hospitalRecords) && hospitalRecords.length > 0) {
            hospitalRecords = window.QAroviaLocation.annotateAndSortByDistance(
              hospitalRecords,
              loc.latitude,
              loc.longitude
            );
            renderHospitalCards();
          }
        },
        function (err) {
          if (btn) btn.textContent = "Update 🎯";
          if (sub) sub.textContent = "Location permission denied. Please allow location in browser/app.";
        }
      );
    }
  };
  window.QAroviaLocationManagerUI = QAroviaLocationManagerUI;

  function updateLocationBarUI(loc) {
    const badge = byId("locationActiveBadge");
    const title = byId("locationStatusTitle");
    const sub = byId("locationStatusSub");
    const btn = byId("btnDetectLocationText") || byId("locActionText");

    if (badge) badge.style.display = "inline-flex";
    if (title) title.textContent = "Near You (GPS Active)";
    if (sub) sub.textContent = "Sorted by proximity to your current location";
    if (btn) btn.textContent = "Active ✓";
  }


  const byId = (id) => document.getElementById(id);

  document.addEventListener("DOMContentLoaded", initializeDashboard);

  function initializeDashboard() {
    const search = byId("hospitalSearch");
    const clearButton = byId("clearSearch");
    const logoutButton = byId("logoutButton");
    const patientName = byId("patientName");

    if (patientName) {
      const savedName =
        localStorage.getItem("patientName") ||
        localStorage.getItem("patient_name") ||
        localStorage.getItem("full_name");

      if (savedName && savedName.trim() && savedName.trim().toLowerCase() !== "patient") {
        patientName.textContent = savedName.trim();
      }

      // Proactively refresh patient profile name from backend if session token exists
      try {
        const pToken = localStorage.getItem("patientToken");
        if (pToken) {
          fetch(API_BASE + "/patients/me", {
            headers: { "Authorization": "Bearer " + pToken, "Accept": "application/json" }
          })
          .then(function (res) { return res.ok ? res.json() : null; })
          .then(function (profile) {
            if (profile && (profile.full_name || profile.name)) {
              const freshName = (profile.full_name || profile.name).trim();
              if (freshName) {
                patientName.textContent = freshName;
                localStorage.setItem("patientName", freshName);
              }
            }
          })
          .catch(function () {});
        }
      } catch (e) {}
    }

    if (search) {
      search.addEventListener("input", function () {
        activeQuery = search.value.trim().toLowerCase();
        renderHospitalCards();
      });
    }

    if (clearButton) {
      clearButton.addEventListener("click", function () {
        if (search) {
          search.value = "";
          search.focus();
        }

        activeQuery = "";
        renderHospitalCards();
      });
    }

    document.querySelectorAll("[data-filter]").forEach(function (button) {
      button.addEventListener("click", function () {
        activeFilter = button.dataset.filter || "all";

        document.querySelectorAll("[data-filter]").forEach(function (item) {
          item.classList.toggle("active", item === button);
        });

        renderHospitalCards();
      });
    });

    document.querySelectorAll("[data-query]").forEach(function (button) {
      button.addEventListener("click", function () {
        const query = button.dataset.query || "";

        if (search) {
          search.value = query;
        }

        activeQuery = query.trim().toLowerCase();
        renderHospitalCards();

        const container = byId("hospitalCards");

        if (container) {
          container.scrollIntoView({
            behavior: "smooth",
            block: "start"
          });
        }
      });
    });

    if (logoutButton) {
      logoutButton.addEventListener("click", function () {
        [
          "patientName",
          "patient_name",
          "full_name",
          "patientId",
          "patient_id",
          "patientPhone",
          "patient_phone",
          "patientEmail",
          "patient_email",
          "patientToken",
          "patient_token",
          "token",
          "refreshToken",
          "refresh_token",
          "patient_logged_in",
          "patient",
          "qarovia_cached_tokens",
          "allTokens",
          "patientTokens",
          "qarovia_all_booked_tokens",
          "lastBookedTokenDetails"
        ].forEach(function (key) {
          localStorage.removeItem(key);
        });
        try {
          Object.keys(localStorage).forEach(function (k) {
            if (k && (k.indexOf("qarovia_chat_cache_") === 0 || k.indexOf("qarovia_cached_tokens") === 0)) {
              localStorage.removeItem(k);
            }
          });
        } catch (_) {}
        try { sessionStorage.clear(); } catch (_) {}

        window.location.replace("./index.html");
      });
    }

    // Check if patient navigated with direct hospital link (?id=... or ?hospital_id=...)
    const urlParams = new URLSearchParams(window.location.search);
    const targetHospId = urlParams.get("id") || urlParams.get("hospital_id") || urlParams.get("hospitalId");
    if (targetHospId) {
        localStorage.setItem("selectedHospitalId", String(targetHospId));
        localStorage.setItem("hospital_id", String(targetHospId));
        localStorage.setItem("hospitalId", String(targetHospId));
        window.location.replace("./hospital-details.html?id=" + encodeURIComponent(targetHospId));
        return;
    }

    // Render loading state and fetch current hospital/doctor records + active ads in parallel.
    renderDashboardDoctors();
    fetchFreshDoctorsForDashboard();
    loadHospitalsForCards();
    fetchActiveAds();

    // Auto-detect or restore nearby location
    if (window.QAroviaLocation) {
      const savedLoc = window.QAroviaLocation.getSavedLocation();
      if (savedLoc) {
        updateLocationBarUI(savedLoc);
      }
      // Always trigger fresh location detect in background so nearby order stays accurate
      window.QAroviaLocation.requestLocation(
        function (loc) {
          updateLocationBarUI(loc);
          if (Array.isArray(hospitalRecords) && hospitalRecords.length > 0) {
            hospitalRecords = window.QAroviaLocation.annotateAndSortByDistance(
              hospitalRecords,
              loc.latitude,
              loc.longitude
            );
            renderHospitalCards();
          }
        },
        function (err) {
          console.info("Q-Arovia Location auto-detect:", err ? err.message : "denied");
        }
      );
    }

    window.addEventListener("qarovia-location-updated", function (e) {
      const coords = e.detail;
      if (coords && window.QAroviaLocation && Array.isArray(hospitalRecords)) {
        hospitalRecords = window.QAroviaLocation.annotateAndSortByDistance(
          hospitalRecords,
          coords.latitude,
          coords.longitude
        );
        updateLocationBarUI(coords);
        renderHospitalCards();
        renderDashboardDoctors();
      }
    });

  }

  async function loadHospitalsForCards(retryAttempt) {
    const attempt = typeof retryAttempt === "number" ? retryAttempt : 0;
    const container = byId("hospitalCards");
    const empty = byId("emptyHospitals");
    const count = byId("hospitalCount");

    if (!container) {
      console.error('Q-Arovia: Missing element id="hospitalCards".');
      return;
    }

    // Always show clean loading state until live API responds (never pre-render cached/stale cards)
    hospitalRecords = [];
    const recentSectionEl = byId("recentSection");
    if (recentSectionEl) recentSectionEl.hidden = true;
    container.innerHTML =
      '<div class="loading-card">' +
      '<span class="spinner"></span>' +
      '<span>Loading hospitals from Q-Arovia...</span>' +
      "</div>";
    if (empty) empty.hidden = true;
    if (count) count.textContent = "Loading hospitals...";

    if (requestController) {
      requestController.abort();
    }

    const controller = new AbortController();
    requestController = controller;

    const timeoutId = setTimeout(function () {
      controller.abort();
    }, 28000);

    try {
      const response = await fetch(API_BASE + "/hospitals", {
        method: "GET",
        headers: { Accept: "application/json" },
        cache: "no-store",
        signal: controller.signal
      });

      if (!response.ok) {
        let detail = "";
        try {
          const errBody = await response.json();
          if (errBody && errBody.detail) detail = " — " + String(errBody.detail);
        } catch (_) {}
        const err = new Error("Hospital API returned HTTP " + response.status + detail);
        err.status = response.status;
        throw err;
      }

      const payload = await response.json();

      let rawHospitals = [];
      if (Array.isArray(payload)) {
        rawHospitals = payload;
      } else if (payload && Array.isArray(payload.hospitals)) {
        rawHospitals = payload.hospitals;
      } else if (payload && Array.isArray(payload.data)) {
        rawHospitals = payload.data;
      } else {
        throw new Error("Unexpected hospital API response format.");
      }

      hospitalRecords = expandHospitalBranchesForDiscovery(rawHospitals);
      const coordsFn = window.QAroviaLocation && (window.QAroviaLocation.getSavedCoords || window.QAroviaLocation.getSavedLocation);
      if (typeof coordsFn === "function") {
        const coords = coordsFn.call(window.QAroviaLocation);
        if (coords && coords.latitude != null && coords.longitude != null) {
          hospitalRecords = window.QAroviaLocation.annotateAndSortByDistance(
            hospitalRecords,
            coords.latitude,
            coords.longitude
          );
        }
      }

      try {
        localStorage.setItem("qarovia_cached_hospitals_cards", JSON.stringify(hospitalRecords));
      } catch (e) {}

      console.log(
        "Q-Arovia: Hospital records received:",
        hospitalRecords.length
      );

      renderHospitalCards();
      renderRecentHospitals();
    } catch (error) {
      clearTimeout(timeoutId);
      if (attempt < 1 && (!error || !error.status || error.status >= 500)) {
        setTimeout(function () { loadHospitalsForCards(attempt + 1); }, 800);
        return;
      }

      if (error && error.name === "AbortError") {
        console.error("Q-Arovia: Hospital request timed out or was cancelled.");
      } else {
        console.error("Q-Arovia hospital loading error:", error);
      }

      hospitalRecords = [];
      const recentSectionEl = byId("recentSection");
      if (recentSectionEl) recentSectionEl.hidden = true;

      container.replaceChildren();
      if (empty) empty.hidden = true;

      const reason = (error && error.name === "AbortError")
        ? "Request timed out after 28s (server did not respond)."
        : ((error && error.message) ? error.message : "Network connection failed.");

      const errCard = makeElement("div", "empty-state");
      errCard.style.display = "flex";
      errCard.style.alignItems = "center";
      errCard.style.justifyContent = "space-between";
      errCard.style.gap = "12px";
      errCard.style.flexWrap = "wrap";
      const errSpan = document.createElement("span");
      errSpan.textContent = "Unable to load hospitals: " + reason;
      const retryBtn = makeElement("button", "retry-btn", "Retry");
      retryBtn.type = "button";
      retryBtn.addEventListener("click", function () { loadHospitalsForCards(0); });
      errCard.appendChild(errSpan);
      errCard.appendChild(retryBtn);
      container.appendChild(errCard);

      if (count) count.textContent = "Failed to load hospitals";
    } finally {
      clearTimeout(timeoutId);

      if (requestController === controller) {
        requestController = null;
      }
    }
  }

  function expandHospitalBranchesForDiscovery(rawHospitals) {
    const expanded = [];
    (Array.isArray(rawHospitals) ? rawHospitals : []).forEach(function (h) {
      if (!h || typeof h !== "object") return;
      const branches = Array.isArray(h.branches)
        ? h.branches.filter(function (b) { return b && b.is_active !== false; })
        : [];
      if (branches.length === 0) {
        expanded.push(h);
        return;
      }
      branches.forEach(function (b) {
        const bName = b.branch_name || b.name || h.name;
        const branchOwnCover = b.cover_image_url || (Array.isArray(b.photos) && b.photos[0] ? (b.photos[0].photo_url || b.photos[0]) : "") || b.logo_url || "";
        const mergedCover = b.is_primary
          ? (branchOwnCover || h.cover_image_url || h.hospital_image_url || h.image_url || "")
          : branchOwnCover;
        expanded.push({
          ...h,
          selected_branch_id: b.id,
          branch_id: b.id,
          selected_branch_name: bName,
          branch_name: bName,
          is_primary_branch: Boolean(b.is_primary),
          branch_obj: b,
          city: b.city || h.city,
          address: b.address || h.address,
          phone: b.phone || h.phone,
          ambulance_phone: b.ambulance_phone || h.ambulance_phone,
          latitude: b.latitude != null ? b.latitude : (b.is_primary ? h.latitude : null),
          longitude: b.longitude != null ? b.longitude : (b.is_primary ? h.longitude : null),
          description: b.description || (b.is_primary ? h.description : `${bName} • ${b.city || h.city || ""}`),
          departments: (Array.isArray(b.departments) && b.departments.length) ? b.departments : h.departments,
          specialties: Array.isArray(b.specialties) ? b.specialties : [],
          facilities: (Array.isArray(b.facilities) && b.facilities.length) ? b.facilities : h.facilities,
          opening_time: b.opening_time || h.opening_time,
          closing_time: b.closing_time || h.closing_time,
          operating_hours_12h: b.operating_hours_12h || h.operating_hours_12h,
          token_fee: b.token_fee != null ? b.token_fee : h.token_fee,
          logo_url: b.logo_url || (b.is_primary ? h.logo_url : ""),
          cover_image_url: mergedCover,
          hospital_image_url: mergedCover,
          image_url: mergedCover,
          images: Array.isArray(b.photos) ? b.photos.map(function (p) { return p.photo_url || p; }).filter(Boolean) : (b.is_primary ? h.images : []),
          doctors_count: b.doctors_count != null ? b.doctors_count : h.doctors_count,
          branches_count: branches.length
        });
      });
    });
    return expanded;
  }

  function hospitalBranchId(hospital) {
    return hospital ? (hospital.selected_branch_id ?? hospital.branch_id ?? (hospital.branch_obj && hospital.branch_obj.id) ?? null) : null;
  }

  function hospitalName(hospital) {
    const orgName = String(
      hospital.name ||
      hospital.hospital_name ||
      hospital.hospital ||
      "Hospital"
    );
    const bName = hospital.selected_branch_name || hospital.branch_name || "";
    if (bName && bName.toLowerCase() !== orgName.toLowerCase() && (hospital.branches_count > 1 || !hospital.is_primary_branch)) {
      return `${orgName} — ${bName}`;
    }
    return bName || orgName;
  }

  function hospitalCity(hospital) {
    return String(
      hospital.city ||
      hospital.location ||
      hospital.address ||
      "Location not provided"
    );
  }

  function hospitalId(hospital) {
    return hospital.id ?? hospital.hospital_id ?? hospital.hospitalId;
  }

  function isVerified(hospital) {
    const status = String(
      hospital.verification_status ||
      hospital.approval_status ||
      hospital.status ||
      ""
    ).toLowerCase();

    return (
      hospital.is_verified === true ||
      hospital.verified === true ||
      status === "verified" ||
      status === "approved"
    );
  }

  function tokenFee(hospital) {
    const fee = Number(hospital.token_fee ?? hospital.tokenFee ?? 0);

    return Number.isFinite(fee) && fee >= 0 ? fee : 0;
  }

  function hospitalPhoto(hospital) {
    const images = Array.isArray(hospital.images)
      ? hospital.images
      : [];

    const candidate =
      hospital.cover_image_url ||
      hospital.hospital_image_url ||
      hospital.image_url ||
      hospital.photo_url ||
      hospital.hospital_photo ||
      hospital.photo ||
      hospital.image ||
      images[0] ||
      "";

    if (typeof candidate === "string" && candidate.trim()) {
      const value = candidate.trim();

      if (/^https?:\/\//i.test(value) || /^data:image\//i.test(value)) {
        return value;
      }

      if (value.startsWith("/")) {
        return API_BASE + value;
      }

      return API_BASE + "/" + value;
    }

    return "";
  }

  
  async function fetchActiveAds() {
    try {
      const response = await fetch(API_BASE + "/ads/active?_t=" + Date.now(), {
        headers: { Accept: "application/json" },
        cache: "no-store"
      });
      if (!response.ok) return;
      const data = await response.json();
      if (Array.isArray(data)) {
        activeSponsoredAds = data;
        console.log("Q-Arovia: Active rotating sponsored ads:", activeSponsoredAds.length);
        renderHospitalCards();
      }
    } catch (err) {
      console.warn("Q-Arovia: Sponsored ads fetch skipped:", err);
    }
  }

  function filteredHospitals() {
    let result = hospitalRecords.filter(function (hospital) {
      const departments = Array.isArray(hospital.departments)
        ? hospital.departments.join(" ")
        : hospital.departments || "";
      const specialties = Array.isArray(hospital.specialties)
        ? hospital.specialties.join(" ")
        : hospital.specialties || "";

      const haystack = [
        hospitalName(hospital),
        hospital.selected_branch_name || "",
        hospitalCity(hospital),
        hospital.address || "",
        hospital.description || "",
        departments,
        specialties
      ].join(" ").toLowerCase();

      if (activeQuery && !haystack.includes(activeQuery)) {
        return false;
      }

      if (activeFilter === "verified" && !isVerified(hospital)) {
        return false;
      }

      return true;
    });

    if (activeFilter === "nearby") {
      result = result.slice().sort(function (a, b) {
        const dA = a.distance_km != null ? a.distance_km : 999999;
        const dB = b.distance_km != null ? b.distance_km : 999999;
        return dA - dB;
      });
    } else if (activeFilter === "lowfee") {
      result = result.slice().sort(function (a, b) {
        return tokenFee(a) - tokenFee(b);
      });
    }

    return result;
  }

  function makeElement(tag, className, text) {
    const element = document.createElement(tag);

    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;

    return element;
  }

  function renderHospitalCards() {
    const container = byId("hospitalCards");
    const empty = byId("emptyHospitals");
    const count = byId("hospitalCount");

    if (!container) return;

    const items = filteredHospitals();
    container.replaceChildren();

    if (count) {
      count.textContent =
        items.length + " hospital" + (items.length === 1 ? "" : "s");
    }

    if (empty) {
      empty.hidden = items.length > 0;
      empty.textContent = hospitalRecords.length === 0
        ? "No hospitals are currently available."
        : "No hospitals match your search. Try another name or city.";
    }

    // Instagram-style randomized ad injection:
    // Ensures all active sponsored ads are presented cleanly in the feed
    const adInsertIndices = new Set();
    const shuffledAds = (activeSponsoredAds || []).slice();
    for (let si = shuffledAds.length - 1; si > 0; si--) {
      const sj = Math.floor(Math.random() * (si + 1));
      const st = shuffledAds[si];
      shuffledAds[si] = shuffledAds[sj];
      shuffledAds[sj] = st;
    }
    let adCounter = 0;

    if (shuffledAds.length > 0 && items.length > 0) {
      if (items.length === 1) {
        adInsertIndices.add(0);
      } else {
        let nextAdPos = 1;
        while (nextAdPos < items.length && adInsertIndices.size < shuffledAds.length) {
          adInsertIndices.add(nextAdPos);
          nextAdPos += 2;
        }
      }
      if (adInsertIndices.size === 0) {
        adInsertIndices.add(0);
      }
    }

    items.forEach(function (hospital, index) {
      const card = makeElement("article", "hospital-card");
      const cover = makeElement("div", "hospital-cover");
      const realPhotoUrl = hospitalPhoto(hospital);

      if (realPhotoUrl) {
        const photo = makeElement("img", "hospital-photo");
        photo.alt = hospitalName(hospital) + " hospital building";
        photo.loading = "eager";
        attachRealImageWithRetry(photo, realPhotoUrl, 2);
        cover.appendChild(photo);
      }
      cover.appendChild(makeElement("span", "hospital-photo-shade"));

      if (isVerified(hospital)) {
        cover.appendChild(
          makeElement("span", "hospital-badge", "✓ VERIFIED")
        );
      }

      card.appendChild(cover);

      const info = makeElement("div", "hospital-info");
      const details = makeElement("div", "hospital-details");

      details.appendChild(makeElement("h3", "", hospitalName(hospital)));

      const brCount = Number(hospital.branches_count || (Array.isArray(hospital.branches) ? hospital.branches.length : 1));
      const fullAddr = [hospital.address, hospital.city].filter(Boolean).join(", ");
      const locStr = "⌖ " + (fullAddr || hospitalCity(hospital)) + (hospitalBranchId(hospital) && brCount > 1 ? (hospital.is_primary_branch ? " • Main Branch" : " • Branch") : "");
      const locP = makeElement("p", "hospital-location", locStr);
      details.appendChild(locP);

      const specs = Array.isArray(hospital.specialties) && hospital.specialties.length
        ? hospital.specialties.slice(0, 3).join(", ")
        : (Array.isArray(hospital.departments) && hospital.departments.length ? hospital.departments.slice(0, 3).join(", ") : "");
      details.appendChild(
        makeElement(
          "p",
          "hospital-description",
          String(hospital.description || (specs ? `${specs} • ${hospital.operating_hours_12h || "OPD Open"}` : "View departments and available doctors"))
        )
      );

      info.appendChild(details);
      card.appendChild(info);

      const actionRow = makeElement("div", "card-action");
      const selectButton = makeElement(
        "button",
        "select-hospital-button",
        "View & Book →"
      );

      selectButton.type = "button";
      selectButton.addEventListener("click", function (e) {
        if (e && e.stopPropagation) e.stopPropagation();
        selectHospital(hospital);
      });
      actionRow.appendChild(selectButton);

      function normalizeWhatsAppNumber(raw) {
        if (!raw) return null;
        let str = String(raw).trim();
        let digits = str.replace(/[^0-9]/g, "");
        if (!digits || digits.length < 7) return null;
        if (digits.startsWith("00")) {
          digits = digits.substring(2);
        } else if (digits.startsWith("0") && digits.length > 10) {
          digits = digits.substring(1);
        }
        if (digits.length === 10) {
          return "91" + digits;
        }
        if (digits.length >= 11 && digits.length <= 15) {
          return digits;
        }
        return null;
      }

      const rawPhone = hospital.phone || "";
      const cleanPhone = String(rawPhone).replace(/[^0-9]/g, "");
      const waNum = normalizeWhatsAppNumber(rawPhone);
      const hName = hospitalName(hospital) || "Hospital";

      const waLink = document.createElement("a");
      waLink.className = "card-wa-btn";
      if (waNum) {
        waLink.href = "https://wa.me/" + waNum + "?text=" + encodeURIComponent("Hello " + hName + ", I have an inquiry about appointments on Q-Arovia.");
        waLink.target = "_blank";
        waLink.rel = "noopener noreferrer";
      } else {
        waLink.href = "javascript:void(0)";
        waLink.onclick = function(e) {
          e.stopPropagation();
          alert("WhatsApp contact number is currently not registered for " + hName + ". Please call the hospital desk or send a direct inquiry.");
        };
      }
      waLink.title = "Chat on WhatsApp";
      waLink.setAttribute("aria-label", "WhatsApp Chat with " + hName);
      waLink.innerHTML = '<svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12.04 2c-5.46 0-9.91 4.45-9.91 9.91 0 1.75.46 3.45 1.32 4.95L2.05 22l5.25-1.38c1.45.79 3.08 1.21 4.74 1.21 5.46 0 9.91-4.45 9.91-9.91 0-2.65-1.03-5.14-2.9-7.01A9.816 9.816 0 0012.04 2zm.01 1.67c4.54 0 8.24 3.7 8.24 8.24 0 2.2-.86 4.26-2.42 5.82-1.56 1.56-3.62 2.42-5.82 2.42-1.42 0-2.82-.37-4.06-1.08l-.29-.17-3.02.79.81-2.95-.19-.3a8.168 8.168 0 01-1.25-4.53c0-4.54 3.7-8.24 8.24-8.24zm4.52 11.66c-.25-.13-1.47-.72-1.7-.81-.23-.08-.39-.13-.56.13-.17.25-.64.81-.79.97-.14.17-.29.19-.54.06-.25-.13-1.06-.39-2.02-1.25-.75-.67-1.26-1.5-1.4-1.75-.15-.25-.02-.39.11-.51.11-.11.25-.29.37-.44.12-.14.17-.25.25-.42.08-.17.04-.31-.02-.44-.06-.13-.56-1.35-.77-1.85-.2-.49-.41-.42-.56-.43h-.48c-.17 0-.44.06-.67.31-.23.25-.88.86-.88 2.1 0 1.24.9 2.44 1.03 2.61.12.17 1.77 2.7 4.28 3.79.6.26 1.07.41 1.43.53.6.19 1.15.16 1.58.1.48-.07 1.47-.6 1.68-1.18.21-.58.21-1.07.14-1.18-.06-.11-.23-.17-.48-.29z"/></svg>';
      actionRow.appendChild(waLink);

      const callLink = document.createElement("a");
      callLink.className = "card-call-btn";
      if (cleanPhone) {
        callLink.href = "tel:" + cleanPhone;
      } else {
        callLink.href = "javascript:void(0)";
        callLink.onclick = function(e) {
          e.stopPropagation();
          alert("Phone number is not available for " + hName + ". Please send a direct inquiry.");
        };
      }
      callLink.title = "Call Hospital";
      callLink.setAttribute("aria-label", "Call " + hName);
      callLink.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M6.62 10.79c1.44 2.83 3.76 5.14 6.59 6.59l2.2-2.2c.27-.27.67-.36 1.02-.24 1.12.37 2.33.57 3.57.57.55 0 1 .45 1 1V20c0 .55-.45 1-1 1-9.39 0-17-7.61-17-17 0-.55.45-1 1-1h3.5c.55 0 1 .45 1 1 0 1.25.2 2.45.57 3.57.11.35.03.74-.25 1.02l-2.2 2.2z"/></svg>';
      actionRow.appendChild(callLink);

      card.style.cursor = "pointer";
      card.addEventListener("click", function (e) {
        if (e && e.target && (e.target.closest("button") || e.target.closest("a"))) return;
        selectHospital(hospital);
      });

      card.appendChild(actionRow);
      container.appendChild(card);

      // Inject Instagram-style randomized sponsored ad
      if (adInsertIndices.has(index) && adCounter < shuffledAds.length) {
        const adToRender = shuffledAds[adCounter++];
        const sponsoredCard = makeSponsoredAdCard(adToRender);
        if (sponsoredCard) {
          container.appendChild(sponsoredCard);
        }
      }
    });

    // Ensure all active ads get presented even with few hospital items
    while (adCounter < shuffledAds.length && adCounter < 4) {
      const remainingAd = shuffledAds[adCounter++];
      const card = makeSponsoredAdCard(remainingAd);
      if (card) container.appendChild(card);
    }

    // If search had 0 items but ads exist, showcase the ads
    if (items.length === 0 && shuffledAds.length > 0) {
      shuffledAds.slice(0, 3).forEach(function (ad) {
        const card = makeSponsoredAdCard(ad);
        if (card) container.appendChild(card);
      });
    }
  }


  // Shared IntersectionObserver for Sponsored Video AutoPlay/AutoPause
  let sponsoredVideoObserver = null;
  if (typeof IntersectionObserver !== "undefined") {
    sponsoredVideoObserver = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        const vid = entry.target;
        if (entry.isIntersecting && entry.intersectionRatio >= 0.4) {
          vid.play().catch(() => {});
        } else {
          vid.pause();
        }
      });
    }, { threshold: [0.1, 0.4, 0.8] });
  }

  function makeSponsoredAdCard(ad) {
    if (!ad) return null;
    const isVideo = (ad.ad_type === "video" || !!ad.video_url);
    const card = makeElement("article", "hospital-card sponsored-ad-card" + (isVideo ? " sponsored-video-ad-card" : ""));

    let cover;
    if (isVideo) {
      cover = makeElement("div", "hospital-cover sponsored-cover sponsored-video-cover");
      const video = document.createElement("video");
      video.className = "sponsored-video-player";
      video.setAttribute("playsinline", "");
      video.setAttribute("webkit-playsinline", "");
      video.setAttribute("loop", "");
      video.setAttribute("preload", "auto");
      video.setAttribute("muted", "muted");
      video.muted = true;
      video.defaultMuted = true;
      video.autoplay = true;

      let rawVideoUrl = ad.video_url || "";
      if (rawVideoUrl && !rawVideoUrl.startsWith("http") && !rawVideoUrl.startsWith("data:")) {
        rawVideoUrl = API_BASE + (rawVideoUrl.startsWith("/") ? "" : "/") + rawVideoUrl;
      }
      video.src = rawVideoUrl;

      const rawPoster = ad.image_url || ad.hospital_image || "";
      let finalPoster = rawPoster;
      if (rawPoster && !rawPoster.startsWith("http") && !rawPoster.startsWith("data:")) {
        finalPoster = API_BASE + (finalPoster.startsWith("/") ? "" : "/") + rawPoster;
      }
      if (finalPoster) {
        video.poster = finalPoster;
      }

      video.onerror = function () {
        console.warn("Q-Arovia video ad playback error on:", rawVideoUrl);
        cover.classList.remove("sponsored-video-cover");
        cover.innerHTML = "";
        if (finalPoster) {
          const fallbackImg = makeElement("img", "hospital-photo sponsored-photo");
          fallbackImg.alt = (ad.title || ad.hospital_name || "Q-Arovia") + " sponsored";
          fallbackImg.loading = "lazy";
          attachRealImageWithRetry(fallbackImg, finalPoster, 2);
          cover.appendChild(fallbackImg);
        }
        cover.appendChild(makeElement("span", "hospital-photo-shade"));
        cover.appendChild(makeElement("span", "sponsored-badge", "📢 SPONSORED"));
      };

      video.addEventListener("click", function (ev) {
        ev.stopPropagation();
        if (video.paused) {
          video.play().catch(() => {});
        } else {
          video.pause();
        }
      });

      const audioPill = makeElement("button", "sponsored-audio-pill", "🔇 Tap to Unmute");
      audioPill.type = "button";
      audioPill.addEventListener("click", function (ev) {
        ev.stopPropagation();
        video.muted = !video.muted;
        audioPill.textContent = video.muted ? "🔇 Tap to Unmute" : "🔊 Sound On";
      });

      const progressContainer = makeElement("div", "sponsored-video-progress");
      const progressBar = makeElement("div", "sponsored-video-progress-bar");
      progressContainer.appendChild(progressBar);

      video.addEventListener("timeupdate", function () {
        if (video.duration) {
          const pct = (video.currentTime / video.duration) * 100;
          progressBar.style.width = pct + "%";
        }
      });

      cover.appendChild(video);
      cover.appendChild(audioPill);
      cover.appendChild(progressContainer);

      if (sponsoredVideoObserver) {
        sponsoredVideoObserver.observe(video);
      }

      cover.appendChild(makeElement("span", "sponsored-badge video-badge", "🎬 SPONSORED VIDEO"));
    } else {
      cover = makeElement("div", "hospital-cover sponsored-cover");

      const rawUrl = ad.image_url || ad.hospital_image || "";
      let finalSrc = rawUrl;
      if (rawUrl && !rawUrl.startsWith("http") && !rawUrl.startsWith("data:")) {
        finalSrc = API_BASE + (rawUrl.startsWith("/") ? "" : "/") + rawUrl;
      }
      if (finalSrc) {
        const photo = makeElement("img", "hospital-photo sponsored-photo");
        photo.alt = (ad.title || ad.hospital_name || "Q-Arovia") + " sponsored banner";
        photo.loading = "lazy";
        attachRealImageWithRetry(photo, finalSrc, 2);
        cover.appendChild(photo);
      }
      cover.appendChild(makeElement("span", "hospital-photo-shade"));

      // Sponsored badge
      cover.appendChild(makeElement("span", "sponsored-badge", "📢 SPONSORED"));
    }

    // Hospital attribution chip
    if (ad.hospital_name) {
      cover.appendChild(makeElement("span", "hospital-fee", ad.hospital_name));
    }

    card.appendChild(cover);

    const info = makeElement("div", "hospital-info");
    const details = makeElement("div", "hospital-details");

    details.appendChild(makeElement("h3", "sponsored-title", ad.title || "Featured Healthcare Offer"));

    const locText = (ad.hospital_name || "") + (ad.hospital_city ? (" • " + ad.hospital_city) : "");
    if (locText.trim()) {
      details.appendChild(makeElement("p", "hospital-location", "📍 " + locText));
    }

    if (ad.description) {
      details.appendChild(makeElement("p", "hospital-description sponsored-desc", ad.description));
    }

    info.appendChild(details);
    card.appendChild(info);

    const actionRow = makeElement("div", "card-action sponsored-action-row");

    const bookBtn = makeElement("button", "select-hospital-button sponsored-btn", "Book Appointment →");
    bookBtn.type = "button";
    bookBtn.addEventListener("click", function () {
      const match = (hospitalRecords || []).find(function (h) {
        return String(hospitalId(h)) === String(ad.hospital_id);
      });
      selectHospital(match || { id: ad.hospital_id, name: ad.hospital_name, city: ad.hospital_city });
    });
    actionRow.appendChild(bookBtn);

    if (ad.target_link && String(ad.target_link).trim()) {
      const linkBtn = makeElement("a", "sponsored-call-btn", "🌐 Visit");
      let tLink = String(ad.target_link).trim();
      if (!tLink.startsWith("http://") && !tLink.startsWith("https://")) {
        tLink = "https://" + tLink;
      }
      linkBtn.href = tLink;
      linkBtn.target = "_blank";
      linkBtn.rel = "noopener noreferrer";
      actionRow.appendChild(linkBtn);
    }

    if (ad.target_phone) {
      const callBtn = makeElement("a", "sponsored-call-btn", "📞 Call");
      callBtn.href = "tel:" + ad.target_phone;
      actionRow.appendChild(callBtn);
    }

    card.appendChild(actionRow);
    return card;
  }

  window.openInAppAdDetails = function (ad) {
    if (!ad) return;
    const modal = document.getElementById("qaroviaAdDetailsModal");
    const content = document.getElementById("qaroviaAdDetailsContent");
    if (!modal || !content) return;

    // Visual media: Image or Video
    const isVideo = (ad.ad_type === "video" || !!ad.video_url);
    let visualHtml = "";
    if (isVideo && ad.video_url) {
      let rawVideoUrl = ad.video_url;
      if (!rawVideoUrl.startsWith("http") && !rawVideoUrl.startsWith("data:")) {
        rawVideoUrl = API_BASE + (rawVideoUrl.startsWith("/") ? "" : "/") + rawVideoUrl;
      }
      let rawPoster = ad.image_url || ad.hospital_image || "";
      if (rawPoster && !rawPoster.startsWith("http") && !rawPoster.startsWith("data:")) {
        rawPoster = API_BASE + (rawPoster.startsWith("/") ? "" : "/") + rawPoster;
      }
      visualHtml = `
        <div style="background: black; border-top-left-radius: 20px; border-top-right-radius: 20px; overflow: hidden; max-height: 280px;">
          <video controls autoplay playsinline muted src="${escapeHtml(rawVideoUrl)}" poster="${escapeHtml(rawPoster)}" style="width: 100%; max-height: 280px; object-fit: contain; display: block;"></video>
        </div>
      `;
    } else {
      let rawUrl = ad.image_url || ad.hospital_image || "";
      if (rawUrl && !rawUrl.startsWith("http") && !rawUrl.startsWith("data:")) {
        rawUrl = API_BASE + (rawUrl.startsWith("/") ? "" : "/") + rawUrl;
      }
      if (rawUrl) {
        visualHtml = `
          <div style="background: #f1f5f9; border-top-left-radius: 20px; border-top-right-radius: 20px; overflow: hidden; max-height: 280px;">
            <img src="${escapeHtml(rawUrl)}" alt="${escapeHtml(ad.title || 'Sponsored')}" style="width: 100%; max-height: 280px; object-fit: cover; display: block;" />
          </div>
        `;
      }
    }

    const validityText = ad.expires_at ? `Valid until ${ad.expires_at}` : (ad.days_remaining ? `Active for next ${ad.days_remaining} days` : "Active Promotion");

    content.innerHTML = `
      ${visualHtml}
      <div style="padding: 22px 20px; box-sizing: border-box;">
        <div style="display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 8px;">
          <span style="background: linear-gradient(135deg, #f59e0b, #d97706); color: white; font-size: 11px; font-weight: 800; padding: 4px 10px; border-radius: 12px; letter-spacing: 0.5px; text-transform: uppercase;">📢 SPONSORED PROMOTION</span>
          <span style="font-size: 12px; color: #16a34a; font-weight: 700; background: #dcfce7; padding: 3px 8px; border-radius: 10px;">⏱️ ${escapeHtml(validityText)}</span>
        </div>

        <h2 style="font-size: 20px; font-weight: 800; color: #0f172a; margin: 8px 0 6px; line-height: 1.35;">${escapeHtml(ad.title || "Featured Healthcare Offer")}</h2>
        
        <div style="display: flex; align-items: center; gap: 8px; color: #0284c7; font-weight: 700; font-size: 13.5px; margin-bottom: 14px;">
          <span>🏥 ${escapeHtml(ad.hospital_name || "Q-Arovia Hospital")}</span>
          ${ad.hospital_city ? `<span style="color: #64748b; font-weight: 500;">• 📍 ${escapeHtml(ad.hospital_city)}</span>` : ""}
        </div>

        <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 14px; padding: 14px 16px; margin-bottom: 16px; line-height: 1.6; color: #334155; font-size: 14px;">
          <strong style="color: #0f172a; display: block; margin-bottom: 4px; font-size: 13px; text-transform: uppercase; letter-spacing: 0.4px;">Offer & Service Details:</strong>
          ${escapeHtml(ad.description || "Take advantage of verified healthcare services, modern diagnostics, and experienced OPD specialists.")}
        </div>

        ${ad.target_link ? `
          <div style="background: #f0f9ff; border: 1px solid #bae6fd; border-radius: 12px; padding: 12px 14px; margin-bottom: 16px; font-size: 12.5px; color: #0369a1; line-height: 1.45;">
            <div style="font-weight: 700; margin-bottom: 2px;">🌐 Advertiser Reference / Information URL:</div>
            <div style="word-break: break-all; color: #0284c7; font-family: monospace; font-size: 12px;">${escapeHtml(ad.target_link)}</div>
            <div style="font-size: 11px; color: #64748b; margin-top: 4px;">For your privacy and security, Q-Arovia keeps you safely inside the application.</div>
          </div>
        ` : ""}

        <div style="display: flex; flex-direction: column; gap: 10px; margin-top: 10px;">
          <button type="button" id="inAppAdBookBtn" style="background: linear-gradient(135deg, #0284c7, #0369a1); color: white; border: none; padding: 13px 18px; border-radius: 12px; font-weight: 800; font-size: 14px; cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 8px; box-shadow: 0 4px 12px rgba(2,132,199,0.3);">
            <span>🏥</span> Book Appointment at ${escapeHtml(ad.hospital_name || "Hospital")}
          </button>
          
          <div style="display: flex; gap: 10px;">
            ${ad.target_phone ? `
              <a href="tel:${escapeHtml(ad.target_phone)}" style="flex: 1; text-decoration: none; background: #f0fdf4; color: #166534; border: 1.5px solid #86efac; padding: 11px; border-radius: 12px; font-weight: 700; font-size: 13px; text-align: center; display: flex; align-items: center; justify-content: center; gap: 6px;">
                <span>📞</span> Call Hospital
              </a>
            ` : ""}
            <button type="button" onclick="closeInAppAdDetails()" style="flex: 1; background: #f1f5f9; color: #475569; border: 1px solid #cbd5e1; padding: 11px; border-radius: 12px; font-weight: 700; font-size: 13px; cursor: pointer;">
              ← Back to Dashboard
            </button>
          </div>
        </div>
      </div>
    `;

    const bookBtn = content.querySelector("#inAppAdBookBtn");
    if (bookBtn) {
      bookBtn.addEventListener("click", function () {
        closeInAppAdDetails();
        const match = (hospitalRecords || []).find(function (h) {
          return String(hospitalId(h)) === String(ad.hospital_id);
        });
        selectHospital(match || { id: ad.hospital_id, name: ad.hospital_name, city: ad.hospital_city });
      });
    }

    modal.style.display = "flex";
  };

  window.closeInAppAdDetails = function () {
    const modal = document.getElementById("qaroviaAdDetailsModal");
    if (modal) {
      modal.style.display = "none";
      // Pause any video inside modal if playing
      const v = modal.querySelector("video");
      if (v) v.pause();
    }
  };

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      window.closeInAppAdDetails();
    }
  });

  function readRecentHospitals() {
    try {
      const saved = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
      return Array.isArray(saved) ? saved : [];
    } catch (error) {
      console.warn("Could not read recent hospitals:", error);
      return [];
    }
  }

    function renderRecentHospitals() {
    const section = byId("recentSection");
    const container = byId("recentHospitals");

    if (!section || !container) {
      console.warn(
        'Q-Arovia: Check that your HTML contains "recentSection" and "recentHospitals".'
      );
      return;
    }

    const rawRecent = readRecentHospitals();
    const activeList = hospitalRecords || [];
    let validRecent = [];

    // Do not render stale recent hospitals until live hospital records have loaded
    if (activeList.length === 0) {
      section.hidden = true;
      container.replaceChildren();
      return;
    }

    // Filter to ONLY hospitals that currently exist and are published in the app
    validRecent = rawRecent.map(function (item) {
      if (!item || typeof item !== "object") return null;
      const id = hospitalId(item);
      const bid = hospitalBranchId(item);
      if (!id) return null;
      // Match with latest hospital + branch record in the app
      const found = activeList.find(function (h) {
        return String(hospitalId(h)) === String(id) && (!bid || String(hospitalBranchId(h) || "") === String(bid));
      }) || activeList.find(function (h) {
        return String(hospitalId(h)) === String(id);
      });
      return found || null;
    }).filter(Boolean);

    // Keep localStorage in sync with currently active hospitals only (max 5)
    localStorage.setItem(RECENT_KEY, JSON.stringify(validRecent.slice(0, 5)));

    const displayRecent = validRecent.slice(0, 5);
    container.replaceChildren();

    // Hide the entire section when there are no valid recent hospitals
    section.hidden = displayRecent.length === 0;

    displayRecent.forEach(function (hospital) {
      const card = makeElement("button", "recent-hospital-card");
      card.type = "button";
      card.setAttribute("aria-label", "View " + hospitalName(hospital));

      const realRecentPhoto = hospitalPhoto(hospital);
      if (realRecentPhoto) {
        const image = makeElement("img", "recent-hospital-image");
        image.alt = "";
        image.loading = "eager";
        attachRealImageWithRetry(image, realRecentPhoto, 2);
        card.appendChild(image);
      }

      const content = makeElement("div", "recent-hospital-content");
      content.appendChild(
        makeElement("strong", "recent-hospital-name", hospitalName(hospital))
      );
      content.appendChild(
        makeElement("span", "recent-hospital-city", "⌖ " + hospitalCity(hospital))
      );
      content.appendChild(
        makeElement("span", "recent-hospital-action", "View hospital →")
      );

      card.appendChild(content);

      card.addEventListener("click", function () {
        selectHospital(hospital);
      });

      container.appendChild(card);
    });
  }

  function selectHospital(hospital) {
    if (!hospital || typeof hospital !== "object") {
      return;
    }

    const id = hospitalId(hospital);
    if (!id) {
      return;
    }
    const bid = hospitalBranchId(hospital);

    const activeList = hospitalRecords || [];
    // Only accept hospitals that currently exist in the app
    const fresh = activeList.find(function (h) {
      return String(hospitalId(h)) === String(id) && (!bid || String(hospitalBranchId(h) || "") === String(bid));
    }) || activeList.find(function (h) {
      return String(hospitalId(h)) === String(id);
    }) || hospital;

    const chosenBid = hospitalBranchId(fresh) || bid;
    safeSetStorage("selectedHospitalId", String(id));
    safeSetStorage("hospital_id", String(id));
    safeSetStorage("hospitalId", String(id));
    if (chosenBid) {
      safeSetStorage("selectedBranchId", String(chosenBid));
      safeSetStorage("selectedBranchName", fresh.selected_branch_name || fresh.branch_name || "");
      safeSetStorage("selectedBranchAddress", fresh.address || "");
      safeSetStorage("selectedBranchPhone", fresh.phone || "");
    } else {
      try { localStorage.removeItem("selectedBranchId"); } catch (_) {}
      try { localStorage.removeItem("selectedBranchName"); } catch (_) {}
    }
    if (fresh.name || fresh.hospital_name) {
      safeSetStorage("selectedHospitalName", fresh.name || fresh.hospital_name);
    }
    safeSetStorage("selectedHospital", JSON.stringify(fresh));

    // Save the selected hospital+branch at the top without duplicates, filtering out nonexistent hospitals
    const existing = readRecentHospitals().filter(function (item) {
      const itemId = hospitalId(item);
      const itemBid = hospitalBranchId(item);
      const isCurrent = String(itemId) === String(id) && String(itemBid || "") === String(chosenBid || "");
      const existsInApp = activeList.length === 0 || activeList.some(function (h) {
        return String(hospitalId(h)) === String(itemId);
      });
      return !isCurrent && existsInApp;
    });

    existing.unshift(fresh);

    // Save at most 5 items in recent list
    safeSetStorage(
      RECENT_KEY,
      JSON.stringify(existing.slice(0, 5))
    );

    window.location.href = "./hospital-details.html?id=" + encodeURIComponent(id) + (chosenBid ? ("&branch_id=" + encodeURIComponent(chosenBid)) : "");
  }
})();