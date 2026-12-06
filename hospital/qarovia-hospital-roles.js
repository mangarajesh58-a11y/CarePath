/**
 * Q-Arovia Hospital Owner vs Hospital Staff Role Helper
 * Enforces UI gating and direct-URL protection cleanly alongside backend JWT RBAC.
 */
(function () {
    "use strict";

    var OWNER_ONLY_PAGE_RE = /(^|\/)(doctors|ads|offers|profile)\.html(?:[?#]|$)/i;

    function getApiBase() {
        try {
            var p = new URLSearchParams(window.location.search);
            if (p.get("api") === "local" || localStorage.getItem("qarovia_api_mode") === "local") {
                return "http://127.0.0.1:8000";
            }
        } catch (_) {}
        return "https://carepath-3q9q.onrender.com";
    }

    function parseHospitalJwtClaims(token) {
        if (!token || typeof token !== "string") return null;
        var parts = token.split(".");
        if (parts.length !== 3) return null;
        try {
            var b64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
            while (b64.length % 4) b64 += "=";
            return JSON.parse(atob(b64));
        } catch (_) {
            return null;
        }
    }

    function getHospitalAccountRole() {
        var token = localStorage.getItem("hospitalToken") || "";
        var claims = parseHospitalJwtClaims(token);
        if (claims) {
            if (claims.account_role === "hospital_staff" || (claims.staff_id !== undefined && claims.staff_id !== null)) {
                return "hospital_staff";
            }
            if (claims.account_role === "hospital_owner") {
                return "hospital_owner";
            }
        }
        try {
            var rawStaff = localStorage.getItem("hospitalStaffInfo");
            if (rawStaff) {
                var parsed = JSON.parse(rawStaff);
                if (parsed && (parsed.id || parsed.role)) {
                    return "hospital_staff";
                }
            }
        } catch (_) {}
        var storedRole = localStorage.getItem("hospitalAccountRole");
        if (storedRole === "hospital_staff") return "hospital_staff";
        return "hospital_owner";
    }

    function isHospitalStaff() {
        return getHospitalAccountRole() === "hospital_staff";
    }

    function clearHospitalSessionStorage() {
        [
            "hospitalToken",
            "hospitalRefreshToken",
            "hospitalAccountRole",
            "hospitalStaffInfo",
            "hospital",
            "hospital_id",
            "hospitalId",
            "hospital_name",
            "hospital_email",
            "hospital_token_fee",
            "hospital_approval_status",
            "hospital_is_published",
            "hospital_latitude",
            "hospital_longitude",
            "hospital_logged_in",
            "hospitalLoggedIn"
        ].forEach(function (k) {
            try { localStorage.removeItem(k); } catch (_) {}
        });
    }

    function guardOwnerOnlyPage(redirectUrl) {
        var target = redirectUrl || "dashboard.html";
        var tok = localStorage.getItem("hospitalToken");
        if (!tok || tok === "null" || tok === "undefined") {
            window.location.replace("index.html");
            return false;
        }
        if (isHospitalStaff()) {
            window.location.replace(target);
            return false;
        }
        return true;
    }

    function applyHospitalRoleRestrictions() {
        var staffMode = isHospitalStaff();
        var role = staffMode ? "hospital_staff" : "hospital_owner";
        if (document.body) {
            document.body.dataset.hospitalRole = role;
        }

        document.querySelectorAll("[data-owner-only]").forEach(function (el) {
            if (staffMode) {
                el.style.display = "none";
                el.setAttribute("hidden", "true");
                el.setAttribute("aria-hidden", "true");
            } else {
                if (el.getAttribute("data-owner-only-default-display")) {
                    el.style.display = el.getAttribute("data-owner-only-default-display");
                } else {
                    el.style.removeProperty("display");
                }
                el.removeAttribute("hidden");
                el.removeAttribute("aria-hidden");
            }
        });

        // Hide navigation links pointing to owner-only pages in Staff Mode (never hide shared bottom nav)
        document.querySelectorAll("a[href]").forEach(function (link) {
            if (link.closest && link.closest("#qarovia-hospital-bottom-nav")) return;
            var href = link.getAttribute("href") || "";
            if (OWNER_ONLY_PAGE_RE.test(href)) {
                if (staffMode) {
                    link.style.display = "none";
                    link.setAttribute("hidden", "true");
                    link.setAttribute("aria-hidden", "true");
                } else {
                    link.style.removeProperty("display");
                    link.removeAttribute("hidden");
                    link.removeAttribute("aria-hidden");
                }
            }
        });

        var badge = document.getElementById("hospitalModeBadge");
        if (badge) {
            if (staffMode) {
                var staffInfo = null;
                try { staffInfo = JSON.parse(localStorage.getItem("hospitalStaffInfo") || "null"); } catch (_) {}
                var staffLabel = (staffInfo && staffInfo.full_name) ? ("Staff: " + staffInfo.full_name) : "Staff Mode";
                badge.textContent = staffLabel;
                badge.style.background = "#eff6ff";
                badge.style.color = "#1d4ed8";
                badge.style.borderColor = "#bfdbfe";
            } else {
                badge.textContent = "Hospital Owner";
                badge.style.background = "#ecfdf5";
                badge.style.color = "#047857";
                badge.style.borderColor = "#a7f3d0";
            }
        }
    }

    async function verifyHospitalSessionRole(options) {
        var opts = options || {};
        var token = localStorage.getItem("hospitalToken");
        if (!token || token === "null" || token === "undefined") {
            window.location.replace("index.html");
            return null;
        }
        try {
            var res = await fetch(getApiBase() + "/hospitals/me", {
                headers: { "Authorization": "Bearer " + token }
            });
            if (res.status === 401 || res.status === 403) {
                clearHospitalSessionStorage();
                window.location.replace("index.html");
                return null;
            }
            if (!res.ok) return null;
            var me = await res.json();
            var resolvedRole = me.account_role || (me.is_staff ? "hospital_staff" : "hospital_owner");
            localStorage.setItem("hospitalAccountRole", resolvedRole);
            if (!me.is_staff) {
                localStorage.removeItem("hospitalStaffInfo");
            }
            if (opts.ownerOnly && resolvedRole === "hospital_staff") {
                window.location.replace(opts.redirectUrl || "dashboard.html");
                return me;
            }
            applyHospitalRoleRestrictions();
            if (typeof opts.onVerified === "function") {
                opts.onVerified(me, resolvedRole);
            }
            return me;
        } catch (_) {
            return null;
        }
    }

    window.parseHospitalJwtClaims = parseHospitalJwtClaims;
    window.getHospitalAccountRole = getHospitalAccountRole;
    window.isHospitalStaff = isHospitalStaff;
    window.clearHospitalSessionStorage = clearHospitalSessionStorage;
    window.guardOwnerOnlyPage = guardOwnerOnlyPage;
    window.applyHospitalRoleRestrictions = applyHospitalRoleRestrictions;
    window.verifyHospitalSessionRole = verifyHospitalSessionRole;

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", applyHospitalRoleRestrictions);
    } else {
        applyHospitalRoleRestrictions();
    }
})();
