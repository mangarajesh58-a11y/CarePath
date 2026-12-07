/**
 * Q-Arovia Hospital Multi-Branch & Role Access Control Helper
 * Supports 3 roles: hospital_owner | branch_manager | hospital_staff
 * Enforces UI gating, branch isolation context, and direct-URL protection alongside backend JWT RBAC.
 */
(function () {
    "use strict";

    var STAFF_BLOCKED_PAGE_RE = /(^|\/)(doctors|ads|offers|profile)\.html(?:[?#]|$)/i;
    var MANAGER_BLOCKED_PAGE_RE = /(^|\/)(ads|offers)\.html(?:[?#]|$)/i;
    var BRANCH_MANAGER_ALLOWED_PAGES_RE = /(^|\/)(dashboard|doctors|token-queue|profile)\.html(?:[?#]|$)/i;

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

    function getHospitalStaffInfo() {
        try {
            var raw = localStorage.getItem("hospitalStaffInfo");
            return raw ? JSON.parse(raw) : null;
        } catch (_) {
            return null;
        }
    }

    function getHospitalAccountRole() {
        var token = localStorage.getItem("hospitalToken") || "";
        var claims = parseHospitalJwtClaims(token);
        if (claims) {
            if (claims.account_role === "branch_manager" || claims.staff_role === "branch_manager") {
                return "branch_manager";
            }
            if (claims.account_role === "hospital_staff" || (claims.staff_id !== undefined && claims.staff_id !== null)) {
                return "hospital_staff";
            }
            if (claims.account_role === "hospital_owner") {
                return "hospital_owner";
            }
        }
        var staffInfo = getHospitalStaffInfo();
        if (staffInfo) {
            if ((staffInfo.account_role === "branch_manager") || (String(staffInfo.role || "").toLowerCase() === "branch_manager")) {
                return "branch_manager";
            }
            if (staffInfo.id || staffInfo.role) {
                return "hospital_staff";
            }
        }
        var storedRole = localStorage.getItem("hospitalAccountRole");
        if (storedRole === "branch_manager") return "branch_manager";
        if (storedRole === "hospital_staff") return "hospital_staff";
        return "hospital_owner";
    }

    function isHospitalOwner() {
        return getHospitalAccountRole() === "hospital_owner";
    }

    function isBranchManager() {
        return getHospitalAccountRole() === "branch_manager";
    }

    function isHospitalStaff() {
        return getHospitalAccountRole() === "hospital_staff";
    }

    function canManageBranchStaff() {
        var role = getHospitalAccountRole();
        if (role === "hospital_owner") return true;
        if (role !== "branch_manager") return false;
        var claims = parseHospitalJwtClaims(localStorage.getItem("hospitalToken") || "");
        if (claims && typeof claims.can_manage_staff === "boolean") {
            return claims.can_manage_staff;
        }
        var info = getHospitalStaffInfo();
        return Boolean(info && info.can_manage_staff);
    }

    function getHospitalBranches() {
        try {
            var raw = localStorage.getItem("hospitalBranches");
            var arr = raw ? JSON.parse(raw) : [];
            return Array.isArray(arr) ? arr : [];
        } catch (_) {
            return [];
        }
    }

    function getAssignedBranchId() {
        var claims = parseHospitalJwtClaims(localStorage.getItem("hospitalToken") || "");
        if (claims && claims.branch_id !== undefined && claims.branch_id !== null) {
            var n = Number(claims.branch_id);
            if (!isNaN(n) && n > 0) return n;
        }
        var info = getHospitalStaffInfo();
        if (info && info.branch_id) {
            var n2 = Number(info.branch_id);
            if (!isNaN(n2) && n2 > 0) return n2;
        }
        var branches = getHospitalBranches();
        if (branches.length === 1 && branches[0] && branches[0].id) {
            return Number(branches[0].id);
        }
        return null;
    }

    function getActiveBranchId() {
        var role = getHospitalAccountRole();
        if (role !== "hospital_owner") {
            return getAssignedBranchId();
        }
        var stored = localStorage.getItem("hospitalActiveBranchId");
        if (!stored || stored === "all" || stored === "null" || stored === "undefined") {
            return null;
        }
        var n = Number(stored);
        return (!isNaN(n) && n > 0) ? n : null;
    }

    function getActiveBranchObject() {
        var bid = getActiveBranchId();
        var branches = getHospitalBranches();
        if (bid) {
            for (var i = 0; i < branches.length; i++) {
                if (Number(branches[i].id) === Number(bid)) return branches[i];
            }
        }
        var info = getHospitalStaffInfo();
        if (info && (info.branch_name || info.branch_id)) {
            return {
                id: info.branch_id || bid,
                name: info.branch_name || "Assigned Branch",
                branch_name: info.branch_name || "Assigned Branch"
            };
        }
        if (branches.length === 1) return branches[0];
        return null;
    }

    function setActiveBranchId(branchId) {
        if (!isHospitalOwner()) return;
        var clean = (branchId === null || branchId === undefined || branchId === "" || branchId === "all")
            ? ""
            : String(branchId);
        if (clean) {
            localStorage.setItem("hospitalActiveBranchId", clean);
        } else {
            localStorage.removeItem("hospitalActiveBranchId");
        }
        renderHospitalBranchBanner();
        try {
            window.dispatchEvent(new CustomEvent("qarovia:branch-changed", {
                detail: { branchId: clean ? Number(clean) : null }
            }));
        } catch (_) {}
    }

    function clearHospitalSessionStorage() {
        [
            "hospitalToken",
            "hospitalRefreshToken",
            "hospitalAccountRole",
            "hospitalStaffInfo",
            "hospitalBranches",
            "hospitalActiveBranchId",
            "hospitalOrganizationId",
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

    function guardOwnerOnlyPage(redirectUrl, allowManager) {
        var target = redirectUrl || "dashboard.html";
        var tok = localStorage.getItem("hospitalToken");
        if (!tok || tok === "null" || tok === "undefined") {
            window.location.replace("index.html");
            return false;
        }
        var role = getHospitalAccountRole();
        if (role === "hospital_staff") {
            window.location.replace(target);
            return false;
        }
        if (role === "branch_manager" && !allowManager) {
            window.location.replace(target);
            return false;
        }
        return true;
    }

    function escapeSmall(s) {
        return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
            return { "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[c];
        });
    }

    function renderHospitalBranchBanner() {
        var existing = document.getElementById("qarovia-branch-context-bar");
        if (!document.body) return;
        // Skip login/register pages
        if (!localStorage.getItem("hospitalToken")) {
            if (existing) existing.remove();
            return;
        }
        var path = (window.location.pathname || "").toLowerCase();
        if (/(^|\/)(index|register|forgot-password)\.html$/i.test(path)) {
            if (existing) existing.remove();
            return;
        }

        var role = getHospitalAccountRole();
        var branches = getHospitalBranches();
        var activeBid = getActiveBranchId();
        var activeBranch = getActiveBranchObject();

        // Hide branch banner cleanly when single-branch owner hasn't added branches yet and isn't on multi-branch ops,
        // OR show clean subtle branch context chip when multiple branches or staff/manager!
        if (role === "hospital_owner" && branches.length <= 1) {
            if (existing) existing.remove();
            return;
        }

        if (!existing) {
            existing = document.createElement("div");
            existing.id = "qarovia-branch-context-bar";
            existing.style.cssText = "background:#f8fafc;border-bottom:1px solid #e2e8f0;padding:8px 16px;display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;font-family:inherit;font-size:13px;z-index:40;";
            var header = document.querySelector("header");
            if (header && header.parentNode) {
                header.parentNode.insertBefore(existing, header.nextSibling);
            } else {
                document.body.insertBefore(existing, document.body.firstChild);
            }
        }

        if (role === "hospital_owner") {
            var optionsHtml = '<option value="">All Branches (' + branches.length + ')</option>';
            for (var i = 0; i < branches.length; i++) {
                var b = branches[i];
                var bName = b.branch_name || b.name || ("Branch #" + b.id);
                var bCity = b.city ? (" — " + b.city) : "";
                var sel = (activeBid && Number(activeBid) === Number(b.id)) ? " selected" : "";
                optionsHtml += '<option value="' + escapeSmall(b.id) + '"' + sel + '>' + escapeSmall(bName + bCity + (b.is_primary ? " (Main)" : "")) + '</option>';
            }
            existing.innerHTML =
                '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">' +
                    '<span style="font-weight:700;color:#0f172a;">Hospital Branch:</span>' +
                    '<select id="qaroviaOwnerBranchSelector" aria-label="Switch Active Hospital Branch" style="padding:5px 10px;border-radius:8px;border:1px solid #cbd5e1;background:#fff;color:#0f172a;font-weight:600;font-size:13px;min-width:190px;">' +
                        optionsHtml +
                    '</select>' +
                '</div>' +
                '<div style="font-size:12px;color:#475569;font-weight:600;">' +
                    (activeBranch ? ('Viewing: <strong style="color:#0369a1;">' + escapeSmall(activeBranch.branch_name || activeBranch.name) + '</strong>') : 'Organization-wide multi-branch view') +
                '</div>';
            var selEl = document.getElementById("qaroviaOwnerBranchSelector");
            if (selEl) {
                selEl.onchange = function () {
                    setActiveBranchId(selEl.value);
                };
            }
        } else {
            var assignedLabel = (activeBranch && (activeBranch.branch_name || activeBranch.name))
                ? (activeBranch.branch_name || activeBranch.name)
                : ("Branch #" + (activeBid || "Main"));
            var roleLabel = role === "branch_manager" ? "Branch Manager" : "Branch Staff";
            existing.innerHTML =
                '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">' +
                    '<span style="background:#dbeafe;color:#1e40af;border:1px solid #93c5fd;padding:2px 9px;border-radius:999px;font-size:11.5px;font-weight:800;">' + escapeSmall(roleLabel) + '</span>' +
                    '<strong style="color:#0f172a;">' + escapeSmall(assignedLabel) + '</strong>' +
                '</div>' +
                '<span style="font-size:12px;color:#64748b;">Restricted to assigned branch only</span>';
        }
    }

    function applyHospitalRoleRestrictions() {
        var role = getHospitalAccountRole();
        var isOwner = role === "hospital_owner";
        var isManager = role === "branch_manager";
        var isStaff = role === "hospital_staff";

        if (document.body) {
            document.body.dataset.hospitalRole = role;
        }

        document.querySelectorAll("[data-owner-only]").forEach(function (el) {
            var allowManagerHere = el.hasAttribute("data-manager-allowed") || el.hasAttribute("data-owner-or-manager");
            var shouldShow = isOwner || (isManager && allowManagerHere);
            if (!shouldShow) {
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

        document.querySelectorAll("[data-owner-or-manager]").forEach(function (el) {
            if (isOwner || isManager) {
                if (el.getAttribute("data-default-display")) {
                    el.style.display = el.getAttribute("data-default-display");
                } else {
                    el.style.removeProperty("display");
                }
                el.removeAttribute("hidden");
                el.removeAttribute("aria-hidden");
            } else {
                el.style.display = "none";
                el.setAttribute("hidden", "true");
                el.setAttribute("aria-hidden", "true");
            }
        });

        // Hide navigation links pointing to restricted pages (never touch shared bottom nav)
        document.querySelectorAll("a[href]").forEach(function (link) {
            if (link.closest && link.closest("#qarovia-hospital-bottom-nav")) return;
            var href = link.getAttribute("href") || "";
            var blockLink = false;
            if (isStaff && STAFF_BLOCKED_PAGE_RE.test(href)) blockLink = true;
            if (isManager && MANAGER_BLOCKED_PAGE_RE.test(href)) blockLink = true;
            if (blockLink) {
                link.style.display = "none";
                link.setAttribute("hidden", "true");
                link.setAttribute("aria-hidden", "true");
            } else if (BRANCH_MANAGER_ALLOWED_PAGES_RE.test(href) || isOwner) {
                link.style.removeProperty("display");
                link.removeAttribute("hidden");
                link.removeAttribute("aria-hidden");
            }
        });

        var badge = document.getElementById("hospitalModeBadge");
        if (badge) {
            var staffInfo = getHospitalStaffInfo();
            var brObj = getActiveBranchObject();
            var brSuffix = brObj && (brObj.branch_name || brObj.name) ? (" • " + (brObj.branch_name || brObj.name)) : "";
            if (isStaff) {
                var staffLabel = (staffInfo && staffInfo.full_name) ? ("Staff: " + staffInfo.full_name) : "Staff Mode";
                badge.textContent = staffLabel + brSuffix;
                badge.style.background = "#eff6ff";
                badge.style.color = "#1d4ed8";
                badge.style.borderColor = "#bfdbfe";
            } else if (isManager) {
                var mgrLabel = (staffInfo && staffInfo.full_name) ? ("Manager: " + staffInfo.full_name) : "Branch Manager";
                badge.textContent = mgrLabel + brSuffix;
                badge.style.background = "#eef2ff";
                badge.style.color = "#4338ca";
                badge.style.borderColor = "#c7d2fe";
            } else {
                badge.textContent = "Hospital Owner";
                badge.style.background = "#ecfdf5";
                badge.style.color = "#047857";
                badge.style.borderColor = "#a7f3d0";
            }
        }

        renderHospitalBranchBanner();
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
            if (Array.isArray(me.branches)) {
                localStorage.setItem("hospitalBranches", JSON.stringify(me.branches));
            }
            if (me.organization_id) {
                localStorage.setItem("hospitalOrganizationId", String(me.organization_id));
            }
            if (resolvedRole !== "hospital_owner") {
                var mergedStaff = Object.assign({}, getHospitalStaffInfo() || {}, {
                    id: me.staff_id || (getHospitalStaffInfo() && getHospitalStaffInfo().id),
                    role: me.staff_role || resolvedRole,
                    account_role: resolvedRole,
                    full_name: me.staff_name || me.name,
                    branch_id: me.branch_id,
                    branch_name: me.branch && (me.branch.branch_name || me.branch.name),
                    can_manage_staff: Boolean(me.can_manage_staff),
                    can_view_branch_reports: Boolean(me.can_view_branch_reports),
                    can_view_finance: Boolean(me.can_view_finance)
                });
                localStorage.setItem("hospitalStaffInfo", JSON.stringify(mergedStaff));
                if (me.branch_id) {
                    localStorage.setItem("hospitalActiveBranchId", String(me.branch_id));
                }
            } else {
                localStorage.removeItem("hospitalStaffInfo");
            }

            if (opts.ownerOnly && resolvedRole === "hospital_staff") {
                window.location.replace(opts.redirectUrl || "dashboard.html");
                return me;
            }
            if (opts.ownerOnly && !opts.allowBranchManager && resolvedRole === "branch_manager") {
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
    window.isHospitalOwner = isHospitalOwner;
    window.isBranchManager = isBranchManager;
    window.isHospitalStaff = isHospitalStaff;
    window.canManageBranchStaff = canManageBranchStaff;
    window.getHospitalBranches = getHospitalBranches;
    window.getAssignedBranchId = getAssignedBranchId;
    window.getActiveBranchId = getActiveBranchId;
    window.getActiveBranchObject = getActiveBranchObject;
    window.setActiveBranchId = setActiveBranchId;
    window.renderHospitalBranchBanner = renderHospitalBranchBanner;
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
