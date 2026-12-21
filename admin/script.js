// =====================================================
// Q-AROVIA ADMIN JAVASCRIPT
// =====================================================

const REMOTE_API = "https://carepath-3q9q.onrender.com";
const LOCAL_API = "http://127.0.0.1:8000";

function resolveApiBase() {
    const saved = localStorage.getItem("qarovia_api");
    if (saved) return saved.replace(/\/+$/, "");
    return REMOTE_API;
}

let API = resolveApiBase();
const FRONTEND = "https://carepath-admin.vercel.app";

// Pre-warm backend immediately on load to reduce Render cold-start lag
try {
    fetch(`${API}/health`).catch(() => {});
} catch (_) {}

function switchApi(newUrl) {
    API = newUrl.replace(/\/+$/, "");
    localStorage.setItem("qarovia_api", API);
    alert(`Backend API set to: ${API}\nReloading page...`);
    window.location.reload();
}
window.switchApi = switchApi;

// =====================================================
// ROBUST FETCH WITH RETRY & AUTO-SWITCH
// =====================================================

let adminRefreshPromise = null;
let adminAuthRedirecting = false;

function decodeAdminJwtPayload(token) {
    try {
        const parts = String(token || "").split(".");
        if (parts.length < 2) return null;
        let b64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
        while (b64.length % 4) b64 += "=";
        return JSON.parse(atob(b64));
    } catch (_) {
        return null;
    }
}

function handleAdminSessionExpired() {
    if (adminAuthRedirecting) return;
    adminAuthRedirecting = true;
    try {
        if (typeof QAroviaRealtime !== "undefined" && typeof QAroviaRealtime.disconnect === "function") {
            QAroviaRealtime.disconnect(true);
        }
    } catch (_) {}
    localStorage.removeItem("adminLoggedIn");
    localStorage.removeItem("adminEmail");
    localStorage.removeItem("adminRole");
    localStorage.removeItem("adminToken");
    localStorage.removeItem("adminRefreshToken");
    localStorage.removeItem("adminSubRole");
    localStorage.removeItem("adminName");
    localStorage.removeItem("adminPermissions");
    window.location.replace("index.html");
}
window.handleAdminSessionExpired = handleAdminSessionExpired;

async function refreshAdminToken() {
    if (adminRefreshPromise) return adminRefreshPromise;
    const rt = localStorage.getItem("adminRefreshToken") || "";
    const tok = getAdminToken();
    if (!rt) return false;

    adminRefreshPromise = (async () => {
        try {
            const res = await fetch(`${API}/auth/refresh`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    refresh_token: rt,
                    access_token: tok || undefined
                })
            });
            if (!res.ok) return false;
            const data = await res.json();
            if (data && data.access_token) {
                localStorage.setItem("adminToken", data.access_token);
                if (data.refresh_token) {
                    localStorage.setItem("adminRefreshToken", data.refresh_token);
                }
                if (data.admin) {
                    localStorage.setItem("adminSubRole", data.admin.role || "superadmin");
                    localStorage.setItem("adminName", data.admin.name || "Administrator");
                    localStorage.setItem("adminPermissions", JSON.stringify(data.admin.permissions || ["*"]));
                }
                return true;
            }
        } catch (err) {
            console.warn("Admin token refresh failed:", err);
        } finally {
            adminRefreshPromise = null;
        }
        return false;
    })();
    return adminRefreshPromise;
}
window.refreshAdminToken = refreshAdminToken;

async function ensureValidAdminSession() {
    if (!requireAdminLogin()) return false;
    const tok = getAdminToken();
    const payload = decodeAdminJwtPayload(tok);
    if (payload && payload.exp && (payload.exp * 1000) <= (Date.now() + 5000)) {
        const refreshed = await refreshAdminToken();
        if (!refreshed) {
            handleAdminSessionExpired();
            return false;
        }
    }
    return true;
}
window.ensureValidAdminSession = ensureValidAdminSession;

async function fetchWithRetry(url, options = {}, retries = 1, delayMs = 600) {
    const runAttempt = async (targetUrl, reqOptions = options) => {
        const hasSignal = reqOptions && reqOptions.signal;
        if (hasSignal) return await fetch(targetUrl, reqOptions);
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 15000);
        try {
            return await fetch(targetUrl, { cache: "no-store", ...reqOptions, signal: controller.signal });
        } catch (err) {
            if (err && err.name === "AbortError") {
                throw new Error("Request timed out after 15s (server did not respond).");
            }
            throw err;
        } finally {
            clearTimeout(timer);
        }
    };

    const handleUnauthorizedIfNeeded = async (resp) => {
        if (!resp || resp.status !== 401) return resp;
        const hadAuthHeader = Boolean(
            (options && options.headers && (options.headers.Authorization || options.headers.authorization)) ||
            getAdminToken()
        );
        if (!hadAuthHeader) return resp;
        const refreshed = await refreshAdminToken();
        if (refreshed) {
            const newTok = getAdminToken();
            const retryHeaders = {
                ...(options && options.headers ? options.headers : {}),
                Authorization: `Bearer ${newTok}`
            };
            const retryResp = await runAttempt(url, { ...options, headers: retryHeaders });
            if (retryResp.status !== 401) return retryResp;
        }
        handleAdminSessionExpired();
        return resp;
    };

    try {
        const resp = await runAttempt(url, options);
        return await handleUnauthorizedIfNeeded(resp);
    } catch (err) {
        if (retries <= 0) throw err;
        console.warn(`Fetch failed (${url}), retrying after ${delayMs}ms:`, err);

        const isLocal = window.location.hostname === "localhost" ||
                        window.location.hostname === "127.0.0.1" ||
                        window.location.protocol === "file:";

        if (isLocal && API !== LOCAL_API) {
            try {
                const localTest = await fetch(`${LOCAL_API}/health`, { signal: AbortSignal.timeout(1500) });
                if (localTest.ok) {
                    API = LOCAL_API;
                    localStorage.setItem("qarovia_api", LOCAL_API);
                    console.log("Auto-switched to active local FastAPI backend:", LOCAL_API);
                    if (typeof url === "string" && url.startsWith(REMOTE_API)) {
                        url = url.replace(REMOTE_API, LOCAL_API);
                    }
                }
            } catch (_) {}
        }

        await new Promise(r => setTimeout(r, delayMs));
        const retryResp = await runAttempt(url, options);
        return await handleUnauthorizedIfNeeded(retryResp);
    }
}

// =====================================================
// SAFE RESPONSE READER
// =====================================================

async function readResponse(response) {
    const text = await response.text();

    if (!text) {
        return {};
    }

    try {
        return JSON.parse(text);
    } catch (error) {
        return {
            detail: text
        };
    }
}

// =====================================================
// ADMIN AUTHENTICATION HEADERS
// =====================================================

function getAdminToken() {
    return localStorage.getItem("adminToken") || sessionStorage.getItem("adminToken") || "";
}
window.getAdminToken = getAdminToken;

function getAdminAuthHeaders(extraHeaders = {}) {
    const token = getAdminToken();

    return {
        ...extraHeaders,
        ...(token
            ? {
                  Authorization: `Bearer ${token}`
              }
            : {})
    };
}

// =====================================================
// REQUIRE ADMIN LOGIN
// =====================================================

function requireAdminLogin() {
    const token = localStorage.getItem("adminToken");
    const role = localStorage.getItem("adminRole");

    if (!token || role !== "admin") {
        alert(
            "Your admin session is missing or expired. Please login again."
        );

        localStorage.removeItem("adminLoggedIn");
        localStorage.removeItem("adminEmail");
        localStorage.removeItem("adminRole");
        localStorage.removeItem("adminToken");

        window.location.replace("index.html");
        return false;
    }

    return true;
}
window.requireAdminLogin = requireAdminLogin;

// =====================================================
// PAGE LOAD
// =====================================================

document.addEventListener("DOMContentLoaded", async function () {
    console.log("Q-Arovia Admin started.");

    const path = window.location.pathname.toLowerCase();

    console.log("Current page:", path);

    const isLoginPage =
        path === "" ||
        path === "/" ||
        path.endsWith("/") ||
        path.endsWith("/admin") ||
        path.endsWith("/admin/") ||
        path.endsWith("/index.html") ||
        path.endsWith("index.html") ||
        document.getElementById("adminLoginButton") !== null;

    if (!isLoginPage) {
        if (!(await ensureValidAdminSession())) {
            return;
        }
    } else {
        const emailIn = document.getElementById("adminEmail");
        const passIn = document.getElementById("adminPassword");
        [emailIn, passIn].forEach(input => {
            if (input) {
                input.addEventListener("keydown", function (e) {
                    if (e.key === "Enter") {
                        e.preventDefault();
                        adminLogin();
                    }
                });
            }
        });
    }

    if (path.includes("dashboard.html")) {
        loadDashboard();
        updateHeroDateTime();
        setInterval(updateHeroDateTime, 30000);
    }

    if (path.includes("hospitals.html")) {
        loadHospitals();
        const commParam = new URLSearchParams(window.location.search);
        if (commParam.get("open_comm") === "true") {
            setTimeout(() => {
                if (typeof openGeneralDirectCommunicationModal === "function") {
                    openGeneralDirectCommunicationModal();
                }
            }, 800);
        }
    }

    if (path.includes("patients.html")) {
        if (typeof loadAdminPatients === "function") {
            loadAdminPatients();
        }
    }

    if (path.includes("payments.html")) {
        loadPayments();
        if (typeof loadHospitalLedger === "function") loadHospitalLedger();
        if (typeof loadSettlementsHistory === "function") loadSettlementsHistory();
        if (typeof loadFailedRefunds === "function") loadFailedRefunds();
    }

    if (path.includes("tokens.html")) {
        loadTokens();
    }

    if (path.includes("online-users.html")) {
        loadOnlineUsers();
        setInterval(loadOnlineUsers, 15000);
    }

    if (isLoginPage) {
        console.log("Admin login page loaded.");
    }
});

// =====================================================
// ADMIN LOGIN
// =====================================================

async function adminLogin() {
    const btn = document.getElementById("adminLoginButton");
    const emailInput = document.getElementById("adminEmail");
    const passwordInput = document.getElementById("adminPassword");

    const email =
        emailInput?.value.trim().toLowerCase() || "";

    const password =
        passwordInput?.value || "";

    if (!email || !password) {
        showLoginMessage(
            "Please enter your email and password.",
            "error"
        );
        return;
    }

    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<span>Logging in...</span>';
    }

    try {
        showLoginMessage(
            "Logging in...",
            "success"
        );

        const response = await fetchWithRetry(
            `${API}/admin/login`,
            {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({
                    email: email,
                    password: password
                })
            },
            1,
            2000
        );

        const data = await readResponse(response);

        console.log(
            "Admin login status:",
            response.status
        );

        console.log(
            "Admin login response:",
            data
        );

        if (!response.ok) {
            showLoginMessage(
                getErrorMessage(
                    data,
                    `Login failed (HTTP ${response.status}).`
                ),
                "error"
            );
            return;
        }

        if (!data.access_token) {
            throw new Error(
                "Login succeeded, but authentication token was not returned."
            );
        }

        localStorage.setItem(
            "adminLoggedIn",
            "true"
        );

        localStorage.setItem(
            "adminEmail",
            email
        );

        localStorage.setItem(
            "adminRole",
            "admin"
        );

        localStorage.setItem(
            "adminToken",
            data.access_token
        );

        if (data.refresh_token) {
            localStorage.setItem(
                "adminRefreshToken",
                data.refresh_token
            );
        }

        if (data.admin) {
            localStorage.setItem("adminSubRole", data.admin.role || "superadmin");
            localStorage.setItem("adminName", data.admin.name || "Administrator");
            localStorage.setItem("adminPermissions", JSON.stringify(data.admin.permissions || ["*"]));
        }

        showLoginMessage(
            "Login successful! Opening dashboard...",
            "success"
        );

        // Immediate 0ms transition to dashboard
        window.location.replace("dashboard.html");

    } catch (error) {
        console.error(
            "Admin login connection error:",
            error
        );

        showLoginMessage(
            error.message ||
            "Cannot connect to Q-Arovia backend. Please verify your internet connection or server status.",
            "error"
        );
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = '<span>Login</span> <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><line x1="5" y1="12" x2="19" y2="12"></line><polyline points="12 5 19 12 12 19"></polyline></svg>';
        }
    }
}
window.adminLogin = adminLogin;

// =====================================================
// GOOGLE ADMIN LOGIN
// =====================================================

async function handleGoogleLogin(response) {
    if (
        !response ||
        !response.credential
    ) {
        showLoginMessage(
            "Google login failed. Please try again.",
            "error"
        );
        return;
    }

    try {
        showLoginMessage(
            "Verifying Google account...",
            "success"
        );

        const result = await fetchWithRetry(
            `${API}/auth/google`,
            {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({
                    credential: response.credential,
                    role: "admin"
                })
            },
            1,
            2000
        );

        const data =
            await readResponse(result);

        console.log(
            "Google login status:",
            result.status
        );

        console.log(
            "Google login response:",
            data
        );

        if (!result.ok) {
            showLoginMessage(
                getErrorMessage(
                    data,
                    `Google login failed (HTTP ${result.status}).`
                ),
                "error"
            );
            return;
        }

        if (!data.access_token) {
            throw new Error(
                "Google login succeeded, but authentication token was not returned."
            );
        }

        localStorage.setItem(
            "adminLoggedIn",
            "true"
        );

        localStorage.setItem(
            "adminEmail",
            data.admin?.email ||
            data.user?.email ||
            data.email ||
            "Google Admin"
        );

        localStorage.setItem(
            "adminRole",
            "admin"
        );

        localStorage.setItem(
            "adminToken",
            data.access_token
        );

        if (data.refresh_token) {
            localStorage.setItem(
                "adminRefreshToken",
                data.refresh_token
            );
        }

        if (data.admin) {
            localStorage.setItem("adminSubRole", data.admin.role || "superadmin");
            localStorage.setItem("adminName", data.admin.name || "Administrator");
            localStorage.setItem("adminPermissions", JSON.stringify(data.admin.permissions || ["*"]));
        }

        showLoginMessage(
            "Google login successful. Opening dashboard...",
            "success"
        );

        // Immediate 0ms transition to dashboard
        window.location.replace("dashboard.html");

    } catch (error) {
        console.error(
            "Google login connection error:",
            error
        );

        showLoginMessage(
            error.message ||
            "Cannot connect to Q-Arovia backend.",
            "error"
        );
    }
}
window.handleGoogleLogin = handleGoogleLogin;

// =====================================================
// LOGIN MESSAGE
// =====================================================

function showLoginMessage(
    message,
    type = "success"
) {
    const element =
        document.getElementById(
            "loginMessage"
        );

    if (!element) {
        alert(message);
        return;
    }

    element.textContent = message;

    element.className =
        `message ${type}`;
}

// =====================================================
// ADMIN LOGOUT
// =====================================================

function adminLogout() {
    try {
        const tok = localStorage.getItem("adminToken");
        const ref = localStorage.getItem("adminRefreshToken");
        if (tok) {
            fetch(`${API}/auth/logout`, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    Authorization: `Bearer ${tok}`,
                },
                body: JSON.stringify({ refresh_token: ref || null }),
                keepalive: true,
            }).catch(() => {});
        }
    } catch (_) {}

    localStorage.removeItem("adminLoggedIn");
    localStorage.removeItem("adminEmail");
    localStorage.removeItem("adminRole");
    localStorage.removeItem("adminToken");
    localStorage.removeItem("adminRefreshToken");
    localStorage.removeItem("adminSubRole");
    localStorage.removeItem("adminName");
    localStorage.removeItem("adminPermissions");

    window.location.replace("index.html");
}

// =====================================================
// OPEN HOSPITALS
// =====================================================

function openHospitals() {
    window.location.href =
        "hospitals.html";
}

// =====================================================
// OPEN PAYMENTS
// =====================================================

function openPayments() {
    window.location.href =
        "payments.html";
}

// =====================================================
// OPEN TOKENS
// =====================================================

function openTokens() {
    window.location.href =
        "tokens.html";
}

// =====================================================
// BACK TO DASHBOARD
// =====================================================

function goDashboard() {
    window.location.href =
        "dashboard.html";
}

// =====================================================
// FAST CACHE HYDRATION (0ms)
// =====================================================

function hydrateAdminDashboardFromCache() {
    try {
        const raw = localStorage.getItem("qarovia_admin_dash_cache");
        if (raw) {
            const data = JSON.parse(raw);
            if (data.hospitalCount !== undefined && document.getElementById("hospitalCount")) {
                document.getElementById("hospitalCount").textContent = data.hospitalCount;
            }
            if (data.platformRevenue !== undefined && document.getElementById("platformRevenue")) {
                document.getElementById("platformRevenue").textContent = data.platformRevenue;
            }
            if (data.tokenRevenue !== undefined && document.getElementById("tokenRevenue")) {
                document.getElementById("tokenRevenue").textContent = data.tokenRevenue;
            }
            if (data.totalCollected !== undefined && document.getElementById("totalCollected")) {
                document.getElementById("totalCollected").textContent = data.totalCollected;
            }
            if (data.totalTokens !== undefined && document.getElementById("totalTokens")) {
                document.getElementById("totalTokens").textContent = data.totalTokens;
            }
        }
    } catch(e) {}
}

function saveAdminDashboardToCache() {
    try {
        const cache = {
            hospitalCount: document.getElementById("hospitalCount")?.textContent,
            platformRevenue: document.getElementById("platformRevenue")?.textContent,
            tokenRevenue: document.getElementById("tokenRevenue")?.textContent,
            totalCollected: document.getElementById("totalCollected")?.textContent,
            totalTokens: document.getElementById("totalTokens")?.textContent,
            savedAt: Date.now()
        };
        localStorage.setItem("qarovia_admin_dash_cache", JSON.stringify(cache));
    } catch(e) {}
}

// =====================================================
// LIVE HERO DATE & TIME
// =====================================================

function updateHeroDateTime() {
    const el = document.getElementById("heroDateTimeDisplay");
    if (!el) return;
    try {
        const now = new Date();
        const dateStr = now.toLocaleDateString("en-IN", {
            weekday: "short",
            day: "numeric",
            month: "short",
            year: "numeric"
        });
        const timeStr = now.toLocaleTimeString("en-IN", {
            hour: "2-digit",
            minute: "2-digit",
            hour12: true
        });
        el.textContent = `🕒 ${dateStr} • ${timeStr} IST`;
    } catch (e) {
        el.textContent = "🕒 Live";
    }
}
window.updateHeroDateTime = updateHeroDateTime;

// =====================================================
// LOAD ADMIN DASHBOARD (PARALLEL & INSTANT)
// =====================================================

async function loadDashboard() {
    console.log(
        "Loading admin dashboard (live parallel load)..."
    );

    try {
        // Parallel high-speed fetch instead of sequential blocking
        const settled = await Promise.allSettled([
            loadDashboardHospitals(),
            loadRevenue(),
            loadAdminCollectionSummary(),
            loadAnalytics(),
            loadOnlineUsersCount(),
            loadDashboardPatientsCount(),
            loadDirectAdPricing(),
            loadAdminPatients(),
            loadTokens(),
            loadOnlineUsers()
        ]);
        const failures = settled.filter(r => r.status === "rejected").map(r => (r.reason && r.reason.message) || "Request failed");
        if (failures.length > 0) {
            showMessage(`Some dashboard sections failed to load: ${failures[0]}`, "error");
        }
    } catch (error) {
        console.error(
            "Dashboard loading error:",
            error
        );

        showMessage(
            error.message ||
            "Unable to load dashboard.",
            "error"
        );
    }
}

// =====================================================
// LOAD HOSPITAL COUNT
// =====================================================

async function loadDashboardHospitals() {
    const hospitalCount =
        document.getElementById(
            "hospitalCount"
        );

    try {
        const response = await fetchWithRetry(
            `${API}/admin/hospitals`,
            {
                headers:
                    getAdminAuthHeaders()
            }
        );

        const data =
            await readResponse(response);

        if (!response.ok) {
            throw new Error(
                getErrorMessage(
                    data,
                    `HTTP ${response.status}`
                )
            );
        }

        const hospitals =
            Array.isArray(data)
                ? data
                : data.hospitals || [];

        allLoadedHospitals = hospitals;

        if (hospitalCount) {
            hospitalCount.textContent =
                hospitals.length;
        }

        const cardHosp = document.getElementById("cardHospitalCount");
        if (cardHosp) cardHosp.textContent = `${hospitals.length} Hospitals`;

        const noticeSelect = document.getElementById("directNoticeTargetHospital");
        if (noticeSelect && hospitals.length > 0) {
            let opts = '<option value="all">All Registered Hospitals (Platform-wide)</option>';
            hospitals.forEach(h => {
                opts += `<option value="${h.id}">${escapeHtml(h.name || "Hospital")} (${escapeHtml(h.city || "OPD")})</option>`;
            });
            noticeSelect.innerHTML = opts;
        }

    } catch (error) {
        console.error(
            "Hospital count error:",
            error
        );

        if (hospitalCount) {
            hospitalCount.textContent = "!";
            hospitalCount.title = error.message || "Failed to load";
        }

        throw error;
    }
}

// =====================================================
// LOAD REVENUE
// =====================================================

async function loadRevenue() {
    try {
        const response = await fetchWithRetry(
            `${API}/admin/revenue`,
            {
                headers:
                    getAdminAuthHeaders()
            },
            0
        );

        const data =
            await readResponse(response);

        if (!response.ok) {
            throw new Error(
                getErrorMessage(
                    data,
                    `HTTP ${response.status}`
                )
            );
        }

        console.log(
            "Revenue response:",
            data
        );

        const tokenRevenueValue =
            Number(
                data.token_revenue || 0
            );

        const platformRevenueValue =
            Number(
                data.platform_revenue ??
                data.total_revenue ??
                0
            );

        const totalCollectedValue =
            Number(
                data.total_collected ??
                (
                    tokenRevenueValue +
                    platformRevenueValue
                )
            );

        const totalTokens =
            Number(
                data.total_tokens || 0
            );

        const platformRevenue =
            document.getElementById(
                "platformRevenue"
            );

        if (platformRevenue) {
            platformRevenue.textContent =
                `₹${platformRevenueValue}`;
        }

        const platformRevenue2 =
            document.getElementById(
                "platformRevenue2"
            );

        if (platformRevenue2) {
            platformRevenue2.textContent =
                `₹${platformRevenueValue}`;
        }

        const tokenRevenue =
            document.getElementById(
                "tokenRevenue"
            );

        if (tokenRevenue) {
            tokenRevenue.textContent =
                `₹${tokenRevenueValue}`;
        }

        const bannerAdsRevenueValue = Number(data.banner_ads_revenue ?? data.ads_revenue ?? 0);
        const videoAdsRevenueValue = Number(data.video_ads_revenue ?? 0);
        const devTotalValue = Number(data.developer_total_revenue ?? (platformRevenueValue + bannerAdsRevenueValue + videoAdsRevenueValue));

        const bannerAdsEl = document.getElementById("bannerAdsRevenue");
        if (bannerAdsEl) {
            bannerAdsEl.textContent = `₹${bannerAdsRevenueValue}`;
        }

        const videoAdsEl = document.getElementById("videoAdsRevenue");
        if (videoAdsEl) {
            videoAdsEl.textContent = `₹${videoAdsRevenueValue}`;
        }

        const adsRevenue = document.getElementById("adsRevenue");
        if (adsRevenue) {
            adsRevenue.textContent = `₹${bannerAdsRevenueValue + videoAdsRevenueValue}`;
        }

        const developerTotalRevenue = document.getElementById("developerTotalRevenue");
        if (developerTotalRevenue) {
            developerTotalRevenue.textContent = `₹${devTotalValue}`;
        }

        const totalCollected =
            document.getElementById(
                "totalCollected"
            );

        if (totalCollected) {
            totalCollected.textContent =
                `₹${totalCollectedValue}`;
        }

        const heroTodayGross = document.getElementById("heroTodayGross");
        if (heroTodayGross) {
            heroTodayGross.textContent = `₹${totalCollectedValue}`;
        }

        const tokenCount =
            document.getElementById(
                "tokenCount"
            );

        if (tokenCount) {
            tokenCount.textContent =
                totalTokens;
        }

        const paymentCount =
            document.getElementById(
                "paymentCount"
            );

        if (paymentCount) {
            paymentCount.textContent =
                totalTokens;
        }

        const cardToken = document.getElementById("cardTokenCount");
        if (cardToken) cardToken.textContent = `${totalTokens} Bookings`;
        const cardSettled = document.getElementById("cardSettledAmount");
        if (cardSettled) cardSettled.textContent = `₹${totalCollectedValue}`;

    } catch (error) {
        console.error(
            "Revenue loading error:",
            error
        );

        throw error;
    }
}

// =====================================================
// LOAD HOSPITALS
// =====================================================

function renderHospitalsTable(hospitals) {
    const tableBody = document.getElementById("hospitalTableBody");
    if (!tableBody) return;

    if (!hospitals || hospitals.length === 0) {
        tableBody.innerHTML = `
            <tr>
                <td colspan="9" class="loading">
                    No hospitals registered yet.
                </td>
            </tr>
        `;
        return;
    }

    // Check clinical license expiry across hospitals
    const alertBanner = document.getElementById("licenseExpiryAlertBanner");
    if (alertBanner) {
        const expCount = hospitals.filter(h => h.license_status === "EXPIRED" || h.license_status === "EXPIRING_SOON").length;
        if (expCount > 0) {
            const expiredCount = hospitals.filter(h => h.license_status === "EXPIRED").length;
            const soonCount = hospitals.filter(h => h.license_status === "EXPIRING_SOON").length;
            const alertText = document.getElementById("licenseAlertText");
            if (alertText) {
                alertText.textContent = `${expiredCount > 0 ? `${expiredCount} license(s) EXPIRED! ` : ''}${soonCount > 0 ? `${soonCount} license(s) expiring within 30 days.` : ''} Clinical Establishment compliance required.`;
            }
            alertBanner.style.display = "block";
        } else {
            alertBanner.style.display = "none";
        }
    }

    tableBody.innerHTML = "";

    hospitals.forEach(function (hospital) {
        const row = document.createElement("tr");
        const status = String(hospital.approval_status || "PENDING").toUpperCase();
        const published = hospital.is_published === true;

        let statusClass = "pending";
        if (status === "APPROVED") statusClass = "approved";
        if (status === "REJECTED") statusClass = "rejected";

        const hospitalId = Number(hospital.id);
        const approveButton = status !== "APPROVED" ? `
            <button class="approve-btn" onclick="approveHospital(${hospitalId})">✅ Approve</button>
        ` : "";
        const rejectButton = status !== "REJECTED" ? `
            <button class="reject-btn" onclick="rejectHospital(${hospitalId})">❌ Reject</button>
        ` : "";
        const publishButton = status === "APPROVED" && !published ? `
            <button class="publish-btn" onclick="publishHospital(${hospitalId})">📢 Publish</button>
        ` : "";
        const unpublishButton = published ? `
            <button class="unpublish-btn" onclick="unpublishHospital(${hospitalId})">🚫 Unpublish</button>
        ` : "";

        const rawImg = hospital.image_url || hospital.photo_url || "";
        const thumbUrl = rawImg
            ? (/^https?:\/\//i.test(rawImg) || rawImg.startsWith("data:")
                ? rawImg
                : `${API}${rawImg.startsWith("/") ? "" : "/"}${rawImg}`)
            : `${API}/hospital-photos/hospital_${hospitalId}.jpg`;

        row.innerHTML = `
            <td>${escapeHtml(hospital.id ?? "-")}</td>
            <td>
                <div style="display: flex; align-items: center; gap: 10px;">
                    <img
                        src="${thumbUrl}"
                        alt="${escapeHtml(hospital.name || 'Hospital')}"
                        style="width: 44px; height: 44px; border-radius: 8px; object-fit: cover; border: 1px solid #e2e8f0; background: #f8fafc; flex-shrink: 0;"
                        onerror="this.onerror=null; this.src='https://images.unsplash.com/photo-1586773860418-d37222d8fce3?auto=format&fit=crop&w=120&q=80';"
                    >
                    <div>
                        <strong>${escapeHtml(hospital.name || "-")}</strong>
                        ${(Number(hospital.branches_count || 0) > 0 || (Array.isArray(hospital.branches) && hospital.branches.length > 0)) ? `
                            <div style="font-size:11px; color:#1d4ed8; font-weight:700; margin-top:2px;">
                                📍 ${Number(hospital.branches_count || hospital.branches.length)} Branch${Number(hospital.branches_count || hospital.branches.length) === 1 ? "" : "es"}${(Array.isArray(hospital.branches) && hospital.branches.length > 1) ? ": " + hospital.branches.slice(0, 3).map(b => escapeHtml(b.branch_name || b.city || ("#" + b.id))).join(", ") : ""}
                            </div>
                        ` : ""}
                    </div>
                </div>
            </td>
            <td>${escapeHtml(hospital.city || "-")}</td>
            <td>
                <div><strong>${escapeHtml(hospital.license_id || "Not provided")}</strong></div>
                ${hospital.license_status === "EXPIRED" ? `
                    <span style="display: inline-block; background: #fee2e2; color: #b91c1c; font-size: 11px; font-weight: 800; padding: 2px 8px; border-radius: 999px; margin-top: 4px;">⚠️ EXPIRED (${Math.abs(hospital.days_to_license_expiry)}d ago)</span>
                ` : (hospital.license_status === "EXPIRING_SOON" ? `
                    <span style="display: inline-block; background: #fef3c7; color: #b45309; font-size: 11px; font-weight: 800; padding: 2px 8px; border-radius: 999px; margin-top: 4px;">⏳ Expiring in ${hospital.days_to_license_expiry}d</span>
                ` : (hospital.license_expiry_date ? `
                    <span style="display: inline-block; background: #dcfce7; color: #15803d; font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 999px; margin-top: 4px;">✓ Valid (${hospital.license_expiry_date})</span>
                ` : ""))}
            </td>
            <td>₹${Number(hospital.token_fee || 0)}</td>
            <td>
                <span class="status ${statusClass}">${escapeHtml(status)}</span>
                ${hospital.rejection_reason ? `
                    <div style="font-size: 11px; color: #b91c1c; margin-top: 4px; max-width: 140px; line-height: 1.2; word-break: break-word;">
                        <strong>Reason:</strong> ${escapeHtml(hospital.rejection_reason)}
                    </div>
                ` : ""}
            </td>
            <td>
                <span class="${published ? "published" : "not-published"}">${published ? "YES" : "NO"}</span>
            </td>
            <td>${Number(hospital.doctor_count || 0)}</td>
            <td>
                <div class="action-buttons">
                    <button class="view-btn" onclick="viewHospital(${hospitalId})">👁 View</button>
                    <button class="view-btn" style="background: #2563eb; color: #ffffff; font-weight: 700; border: none;" onclick="openDirectCommModal(${hospitalId}, '${escapeHtml(hospital.name || 'Hospital')}', '${escapeHtml(hospital.phone || '')}', '${escapeHtml(hospital.city || '')}')" title="Send direct notice, WhatsApp or call">💬 Message</button>
                    ${approveButton}
                    ${rejectButton}
                    ${publishButton}
                    ${unpublishButton}
                    <button class="delete-btn" onclick="deleteHospital(${hospitalId})">🗑 Delete</button>
                </div>
            </td>
        `;
        tableBody.appendChild(row);
    });
}
window.renderHospitalsTable = renderHospitalsTable;

async function loadHospitals() {
    const tableBody = document.getElementById("hospitalTableBody");
    if (!tableBody) return;

    window.allLoadedHospitals = [];
    tableBody.innerHTML = `
        <tr>
            <td colspan="9" class="loading">Loading hospitals from Q-Arovia...</td>
        </tr>
    `;

    try {
        const response = await fetchWithRetry(`${API}/admin/hospitals`, {
            headers: getAdminAuthHeaders()
        });
        const data = await readResponse(response);
        if (!response.ok) {
            throw new Error(getErrorMessage(data, `HTTP ${response.status}`));
        }

        const hospitals = Array.isArray(data) ? data : data.hospitals || [];
        window.allLoadedHospitals = hospitals;
        renderHospitalsTable(hospitals);
    } catch (error) {
        console.error("Hospital loading error:", error);

        const otherApi = API === REMOTE_API ? LOCAL_API : REMOTE_API;
        const otherLabel = API === REMOTE_API ? "Localhost (127.0.0.1:8000)" : "Render Cloud Server";

        tableBody.innerHTML = `
            <tr>
                <td colspan="9" class="loading" style="padding: 24px 16px; text-align: center;">
                    <div style="max-width: 520px; margin: 0 auto; text-align: center;">
                        <div style="font-size: 22px; font-weight: bold; margin-bottom: 8px;">❌ Unable to Load Hospitals</div>
                        <div style="color: #b91c1c; font-size: 14px; margin-bottom: 14px;">
                            ${escapeHtml(error.message || "Failed to fetch from backend.")}
                        </div>
                        <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px; margin-bottom: 16px; font-size: 13px; text-align: left; line-height: 1.5;">
                            <strong>Active API:</strong> <code>${escapeHtml(API)}</code>
                        </div>
                        <div style="display: flex; gap: 10px; justify-content: center; flex-wrap: wrap;">
                            <button type="button" onclick="loadHospitals()" style="background: #1976d2; color: white; border: none; padding: 8px 18px; border-radius: 6px; cursor: pointer; font-weight: 600;">🔄 Retry</button>
                            <button type="button" onclick="switchApi('${otherApi}')" style="background: #475569; color: white; border: none; padding: 8px 18px; border-radius: 6px; cursor: pointer; font-weight: 600;">⚡ Switch to ${otherLabel}</button>
                        </div>
                    </div>
                </td>
            </tr>
        `;
    }
}
window.loadHospitals = loadHospitals;

let currentHospitalDetailsId = null;
let allLoadedHospitals = [];
let currentDirectCommHospitalId = null;


// =====================================================
// VIEW HOSPITAL
// =====================================================

async function viewHospital(id) {
    const hospitalId =
        Number(id);

    if (
        !Number.isInteger(hospitalId) ||
        hospitalId <= 0
    ) {
        showMessage(
            "Invalid hospital ID.",
            "error"
        );
        return;
    }

    const modal =
        document.getElementById(
            "hospitalDetailsModal"
        );

    const nameElement =
        document.getElementById(
            "modalHospitalName"
        );

    const detailsElement =
        document.getElementById(
            "hospitalDetailsContent"
        );

    const certificateName =
        document.getElementById(
            "certificateFileName"
        );

    const certificateViewer =
        document.getElementById(
            "certificateViewer"
        );

    const hospitalPhotoPreview =
        document.getElementById(
            "hospitalPhotoPreview"
        );

    const hospitalPhotoMessage =
        document.getElementById(
            "hospitalPhotoMessage"
        );

    const messageElement =
        document.getElementById(
            "certificateModalMessage"
        );

    const verifyButton =
        document.getElementById(
            "verifyCertificateButton"
        );

    const rejectButton =
        document.getElementById(
            "rejectCertificateButton"
        );

    if (
        !modal ||
        !nameElement ||
        !detailsElement ||
        !certificateName ||
        !certificateViewer
    ) {
        showMessage(
            "Hospital details modal is missing from hospitals.html.",
            "error"
        );
        return;
    }

    currentHospitalDetailsId =
        hospitalId;

    modal.style.display =
        "block";

    nameElement.textContent =
        "Loading hospital...";

    detailsElement.textContent =
        "Loading hospital details...";

    certificateName.textContent =
        "Checking certificate...";

    certificateViewer.src =
        "about:blank";

    if (hospitalPhotoPreview) {
        hospitalPhotoPreview.style.display =
            "none";

        hospitalPhotoPreview.removeAttribute(
            "src"
        );
    }

    if (hospitalPhotoMessage) {
        hospitalPhotoMessage.textContent =
            "Loading hospital photo...";
    }

    if (messageElement) {
        messageElement.textContent =
            "";
    }

    if (verifyButton) {
        verifyButton.disabled =
            true;
    }

    if (rejectButton) {
        rejectButton.disabled =
            true;
    }

    try {
        // =====================================================
        // LOAD HOSPITAL DETAILS
        // =====================================================

        const response =
            await fetch(
                `${API}/admin/hospitals/${hospitalId}`,
                {
                    headers:
                        getAdminAuthHeaders()
                }
            );

        const hospital =
            await readResponse(
                response
            );

        if (!response.ok) {
            throw new Error(
                getErrorMessage(
                    hospital,
                    "Could not load hospital details."
                )
            );
        }

        nameElement.textContent =
            hospital.name ||
            hospital.hospital_name ||
            "Hospital Details";

        // =====================================================
        // HOSPITAL PHOTO
        // =====================================================

        let imagePath =
            hospital.image_url ||
            hospital.photo_url ||
            hospital.hospital_photo_url ||
            "";

        // Direct database base64 fallback if image_url is missing
        if (!imagePath && hospital.photo_base64 && typeof hospital.photo_base64 === "string") {
            imagePath = hospital.photo_base64.startsWith("data:")
                ? hospital.photo_base64
                : `data:image/jpeg;base64,${hospital.photo_base64}`;
        }

        // Guaranteed fallback so cover photo is NEVER missing
        if (!imagePath) {
            imagePath = `${API}/hospital-photos/hospital_${hospital.id || id}.jpg`;
        }

        if (
            hospitalPhotoPreview &&
            hospitalPhotoMessage
        ) {
            const photoUrl =
                /^https?:\/\//i.test(imagePath) || imagePath.startsWith("data:")
                    ? imagePath
                    : `${API}${
                          imagePath.startsWith("/")
                              ? ""
                              : "/"
                      }${imagePath}`;

            hospitalPhotoPreview.onload =
                () => {
                    hospitalPhotoPreview.style.display =
                        "block";

                    hospitalPhotoMessage.textContent =
                        "Hospital cover photo loaded.";
                };

            hospitalPhotoPreview.onerror =
                () => {
                    // 1. If file URL failed, try database base64 if available
                    if (hospital.photo_base64 && typeof hospital.photo_base64 === "string" && !hospitalPhotoPreview.src.startsWith("data:")) {
                        const b64Src = hospital.photo_base64.startsWith("data:")
                            ? hospital.photo_base64
                            : `data:image/jpeg;base64,${hospital.photo_base64}`;
                        hospitalPhotoPreview.onerror = () => {
                            hospitalPhotoPreview.onerror = null;
                            hospitalPhotoPreview.src = "https://images.unsplash.com/photo-1586773860418-d37222d8fce3?auto=format&fit=crop&w=900&q=80";
                            hospitalPhotoMessage.textContent = "Default medical cover photo loaded.";
                        };
                        hospitalPhotoPreview.src = b64Src;
                        return;
                    }

                    // 2. High quality curated fallback photo so cover is never missing
                    hospitalPhotoPreview.onerror = null;
                    hospitalPhotoPreview.src = "https://images.unsplash.com/photo-1586773860418-d37222d8fce3?auto=format&fit=crop&w=900&q=80";
                    hospitalPhotoMessage.textContent = "Default medical cover photo loaded.";
                };

            hospitalPhotoPreview.src =
                photoUrl;
        }

        // =====================================================
        // HOSPITAL DETAILS
        // =====================================================

        const fields = [
            [
                "Hospital Name",
                hospital.name ||
                hospital.hospital_name
            ],

            [
                "City",
                hospital.city
            ],

            [
                "Address",
                hospital.address
            ],

            [
                "License ID",
                hospital.license_id ||
                hospital.registration_number
            ],

            [
                "Token Fee",
                hospital.token_fee == null
                    ? ""
                    : `₹${hospital.token_fee}`
            ],

            [
                "Approval Status",
                hospital.approval_status
            ],

            [
                "Published",
                hospital.is_published
                    ? "Yes"
                    : "No"
            ],

            [
                "Certificate Status",
                hospital.certificate_verification_status ||
                "PENDING"
            ],

            [
                "Issuing Authority",
                hospital.issuing_authority
            ],

            [
                "License Expiry Date",
                hospital.license_expiry_date
            ]
        ];

        detailsElement.replaceChildren();

        fields.forEach(
            ([label, value]) => {
                const paragraph =
                    document.createElement(
                        "p"
                    );

                const strong =
                    document.createElement(
                        "strong"
                    );

                strong.textContent =
                    `${label}: `;

                paragraph.appendChild(
                    strong
                );

                paragraph.appendChild(
                    document.createTextNode(
                        value === undefined ||
                        value === null ||
                        value === ""
                            ? "Not provided"
                            : String(value)
                    )
                );

                detailsElement.appendChild(
                    paragraph
                );
            }
        );

        // Multi-branch & Staff Overview (Organization -> Branches -> Managers & Staff)
        const ovContainer = document.createElement("div");
        ovContainer.id = "adminMultiBranchOverviewBlock";
        ovContainer.style.cssText = "margin-top:14px;padding:12px;border:1px solid #cbd5e1;border-radius:10px;background:#f8fafc;";
        ovContainer.innerHTML = `<div style="font-size:12.5px;color:#64748b;">Loading organization branches &amp; staff accounts...</div>`;
        detailsElement.appendChild(ovContainer);

        fetch(`${API}/admin/hospitals/${hospitalId}/overview`, { headers: getAdminAuthHeaders() })
            .then(r => r.ok ? r.json() : null)
            .then(ov => {
                if (!ov) { ovContainer.style.display = "none"; return; }
                const org = ov.organization || {};
                const branches = Array.isArray(ov.branches) ? ov.branches : [];
                const staff = Array.isArray(ov.staff) ? ov.staff : [];
                const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
                ovContainer.innerHTML = `
                    <div style="font-weight:800;font-size:14px;color:#0f172a;margin-bottom:8px;">🏢 Organization &amp; Branches (${branches.length})</div>
                    <div style="font-size:12.5px;color:#334155;margin-bottom:8px;">
                        <strong>Org ID:</strong> #${esc(org.id || hospitalId)} • <strong>Owner:</strong> ${esc(ov.hospital?.email || hospital.email || "—")}
                    </div>
                    <div style="display:grid;gap:6px;margin-bottom:12px;">
                        ${branches.map(b => `
                            <div style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:8px 10px;font-size:12.5px;">
                                <strong>${esc(b.branch_name || b.name)}</strong> ${b.is_primary ? '<span style="background:#dcfce7;color:#166534;padding:1px 6px;border-radius:999px;font-size:11px;font-weight:700;">Main</span>' : ''}
                                <span style="color:#64748b;">(${esc(b.branch_code || ("BR-" + b.id))})</span>
                                <div style="color:#475569;margin-top:2px;">${esc([b.address, b.city].filter(Boolean).join(", ") || "—")} • 📞 ${esc(b.phone || "—")}</div>
                                <div style="color:#0369a1;font-weight:600;margin-top:2px;">Doctors: ${b.doctors_count ?? 0} • Tokens: ${b.tokens_count ?? 0} • 📸 ${(b.photos || []).length || b.photo_count || 0} photos</div>
                                ${Array.isArray(b.specialties) && b.specialties.length ? `<div style="color:#64748b;margin-top:2px;">Specialties: ${esc(b.specialties.join(", "))}</div>` : ""}
                            </div>
                        `).join("") || '<div style="font-size:12px;color:#64748b;">No branches recorded.</div>'}
                    </div>
                    <div style="font-weight:800;font-size:13.5px;color:#0f172a;margin-bottom:6px;">👥 Branch Managers &amp; Staff (${staff.length})</div>
                    <div style="display:grid;gap:6px;">
                        ${staff.map(s => `
                            <div style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:8px 10px;font-size:12px;">
                                <strong>${esc(s.full_name)}</strong>
                                <span style="background:#eef2ff;color:#3730a3;padding:1px 6px;border-radius:999px;font-size:11px;font-weight:700;">${s.role === "branch_manager" ? "Branch Manager" : esc(s.role)}</span>
                                ${s.branch_name ? `<span style="background:#fef3c7;color:#92400e;padding:1px 6px;border-radius:999px;font-size:11px;font-weight:700;">${esc(s.branch_name)}</span>` : ""}
                                <span style="color:${s.is_active ? "#15803d" : "#b91c1c"};font-weight:700;">• ${s.is_active ? "Active" : "Inactive"}</span>
                                <div style="color:#475569;margin-top:2px;">${esc(s.email)}${s.username ? ` • @${esc(s.username)}` : ""}</div>
                            </div>
                        `).join("") || '<div style="font-size:12px;color:#64748b;">Single-branch / no staff accounts created.</div>'}
                    </div>
                `;
            })
            .catch(() => { ovContainer.style.display = "none"; });

        // =====================================================
        // CERTIFICATE
        // IMPORTANT:
        // Do NOT depend on certificate metadata from
        // /admin/hospitals/{id}.
        //
        // The protected certificate endpoint is the
        // source of truth for whether the file exists.
        // =====================================================

        const certificateStatus =
            String(
                hospital.certificate_verification_status ||
                "PENDING"
            ).toUpperCase();

        let hasCertificate = false;

        try {
            await loadProtectedCertificate(
                hospitalId,
                certificateViewer
            );

            // The protected endpoint returned the
            // certificate successfully.
            hasCertificate = true;

            certificateName.textContent =
                hospital.certificate_original_name
                    ? `File: ${hospital.certificate_original_name}`
                    : "Hospital registration certificate uploaded.";

        } catch (certificateError) {
            console.error(
                "Certificate loading error:",
                certificateError
            );

            certificateName.textContent =
                "No certificate uploaded for this hospital.";

            certificateViewer.src =
                "about:blank";

            if (messageElement) {
                messageElement.textContent =
                    certificateError.message ||
                    "Unable to load hospital certificate.";
            }
        }

        // =====================================================
        // CERTIFICATE ACTION BUTTONS
        // =====================================================

        if (verifyButton) {
            verifyButton.disabled = certificateStatus === "VERIFIED";
        }

        if (rejectButton) {
            rejectButton.disabled =
                !hasCertificate ||
                certificateStatus === "REJECTED";
        }
        { setupHospitalDirectCommunication(hospital, hospitalId);
        }

    } catch (error) {
        console.error(
            "View hospital error:",
            error
        );

        detailsElement.textContent =
            error.message ||
            "Unable to load hospital details.";

        certificateName.textContent =
            "Certificate could not be loaded.";

        certificateViewer.src =
            "about:blank";

        if (hospitalPhotoPreview) {
            hospitalPhotoPreview.style.display =
                "none";
        }

        if (hospitalPhotoMessage) {
            hospitalPhotoMessage.textContent =
                "Unable to load hospital photo.";
        }

        if (messageElement) {
            messageElement.textContent =
                error.message ||
                "Unable to load hospital details.";
        }
    }
}

// =====================================================
// LOAD PROTECTED CERTIFICATE
// =====================================================

async function loadProtectedCertificate(
    hospitalId,
    viewer
) {
    if (!viewer) {
        throw new Error(
            "Certificate viewer is missing."
        );
    }

    const token =
        localStorage.getItem(
            "adminToken"
        );

    if (!token) {
        throw new Error(
            "Admin authentication token is missing."
        );
    }

    const response =
        await fetch(
            `${API}/admin/hospitals/${hospitalId}/certificate`,
            {
                method: "GET",
                headers: {
                    Authorization:
                        `Bearer ${token}`
                }
            }
        );

    if (!response.ok) {
        const data =
            await readResponse(
                response
            );

        throw new Error(
            getErrorMessage(
                data,
                `Unable to load certificate (HTTP ${response.status}).`
            )
        );
    }

    const blob =
        await response.blob();

    if (!blob || blob.size === 0) {
        throw new Error(
            "Certificate file is empty."
        );
    }

    const blobUrl =
        URL.createObjectURL(blob);

    // Release previous certificate URL.
    if (viewer.dataset.blobUrl) {
        URL.revokeObjectURL(
            viewer.dataset.blobUrl
        );
    }

    viewer.dataset.blobUrl =
        blobUrl;

    viewer.src =
        blobUrl;
}

// =====================================================
// CLOSE HOSPITAL DETAILS
// =====================================================

function closeHospitalDetails() { resetHospitalDirectCommunication();
    const modal =
        document.getElementById(
            "hospitalDetailsModal"
        );

    const viewer =
        document.getElementById(
            "certificateViewer"
        );

    if (modal) {
        modal.style.display =
            "none";
    }

    if (viewer) {
        if (viewer.dataset.blobUrl) {
            URL.revokeObjectURL(
                viewer.dataset.blobUrl
            );

            delete viewer.dataset.blobUrl;
        }

        viewer.src =
            "about:blank";
    }

    currentHospitalDetailsId =
        null;
}

// =====================================================
// VERIFY HOSPITAL CERTIFICATE
// =====================================================

async function verifyHospitalCertificate(id) {
    const hospitalId =
        Number(id);

    if (
        !Number.isInteger(hospitalId) ||
        hospitalId <= 0
    ) {
        showMessage(
            "Invalid hospital ID.",
            "error"
        );
        return false;
    }

    if (
        !confirm(
            "Are you sure you want to verify this hospital certificate?"
        )
    ) {
        return false;
    }

    try {
        const response =
            await fetch(
                `${API}/admin/hospitals/${hospitalId}/certificate/verify`,
                {
                    method: "PUT",
                    headers:
                        getAdminAuthHeaders({
                            "Content-Type":
                                "application/json"
                        })
                }
            );

        const data =
            await readResponse(
                response
            );

        if (!response.ok) {
            throw new Error(
                getErrorMessage(
                    data,
                    "Certificate verification failed."
                )
            );
        }

        showMessage(
            data.message ||
            "Hospital certificate verified successfully.",
            "success"
        );

        const numVerifyId = Number(id);
        if (Array.isArray(window.allLoadedHospitals)) {
            const target = window.allLoadedHospitals.find(h => Number(h.id) === numVerifyId);
            if (target) {
                target.certificate_verification_status = "VERIFIED";
            }
            try {
                localStorage.setItem("qarovia_cache_admin_hospitals", JSON.stringify(window.allLoadedHospitals));
            } catch (e) {}
            if (typeof renderHospitalsTable === "function") {
                renderHospitalsTable(window.allLoadedHospitals);
            }
        }

        loadHospitals();

        return true;

    } catch (error) {
        console.error(
            "Certificate verification error:",
            error
        );

        showMessage(
            error.message ||
            "Unable to verify certificate.",
            "error"
        );

        return false;
    }
}

// =====================================================
// REJECT HOSPITAL CERTIFICATE
// =====================================================

async function rejectHospitalCertificate(id) {
    const hospitalId =
        Number(id);

    if (
        !Number.isInteger(hospitalId) ||
        hospitalId <= 0
    ) {
        showMessage(
            "Invalid hospital ID.",
            "error"
        );
        return false;
    }

    const reason =
        prompt(
            "Enter the reason for rejecting this certificate:"
        );

    if (reason === null) {
        return false;
    }

    if (!reason.trim()) {
        showMessage(
            "Please enter a rejection reason.",
            "error"
        );
        return false;
    }

    if (
        !confirm(
            "Are you sure you want to reject this certificate?"
        )
    ) {
        return false;
    }

    try {
        const response =
            await fetch(
                `${API}/admin/hospitals/${hospitalId}/certificate/reject`,
                {
                    method: "PUT",
                    headers:
                        getAdminAuthHeaders({
                            "Content-Type":
                                "application/json"
                        }),
                    body:
                        JSON.stringify({
                            reason:
                                reason.trim()
                        })
                }
            );

        const data =
            await readResponse(
                response
            );

        if (!response.ok) {
            throw new Error(
                getErrorMessage(
                    data,
                    "Certificate rejection failed."
                )
            );
        }

        showMessage(
            data.message ||
            "Hospital certificate rejected successfully.",
            "success"
        );

        const numRejId = Number(id);
        if (Array.isArray(window.allLoadedHospitals)) {
            const target = window.allLoadedHospitals.find(h => Number(h.id) === numRejId);
            if (target) {
                target.certificate_verification_status = "REJECTED";
                target.rejection_reason = reason;
            }
            try {
                localStorage.setItem("qarovia_cache_admin_hospitals", JSON.stringify(window.allLoadedHospitals));
            } catch (e) {}
            if (typeof renderHospitalsTable === "function") {
                renderHospitalsTable(window.allLoadedHospitals);
            }
        }

        loadHospitals();

        return true;

    } catch (error) {
        console.error(
            "Certificate rejection error:",
            error
        );

        showMessage(
            error.message ||
            "Unable to reject certificate.",
            "error"
        );

        return false;
    }
}

// =====================================================
// VERIFY FROM MODAL
// =====================================================

async function verifyHospitalCertificateFromModal() {
    const id =
        currentHospitalDetailsId;

    if (!id) {
        showMessage(
            "Please open a hospital first.",
            "error"
        );
        return;
    }

    const success =
        await verifyHospitalCertificate(
            id
        );

    if (
        success &&
        currentHospitalDetailsId === id
    ) {
        await viewHospital(id);
    }
}

// =====================================================
// REJECT FROM MODAL
// =====================================================

async function rejectHospitalCertificateFromModal() {
    const id =
        currentHospitalDetailsId;

    if (!id) {
        showMessage(
            "Please open a hospital first.",
            "error"
        );
        return;
    }

    const success =
        await rejectHospitalCertificate(
            id
        );

    if (
        success &&
        currentHospitalDetailsId === id
    ) {
        await viewHospital(id);
    }
}

// =====================================================
// APPROVE HOSPITAL
// =====================================================

async function approveHospital(id) {
    const confirmed =
        confirm(
            "Are you sure you want to approve this hospital?"
        );

    if (!confirmed) {
        return;
    }

    await hospitalAction(
        id,
        "approve"
    );
}

// =====================================================
// REJECT HOSPITAL
// =====================================================

async function rejectHospital(id) {
    const reason =
        prompt(
            "Enter rejection reason:"
        );

    if (reason === null) {
        return;
    }

    if (!reason.trim()) {
        alert(
            "Please enter a rejection reason."
        );
        return;
    }

    await hospitalAction(
        id,
        "reject",
        reason.trim()
    );
}

// =====================================================
// PUBLISH HOSPITAL
// =====================================================

async function publishHospital(id) {
    const confirmed =
        confirm(
            "Publish this hospital to the Patient App?"
        );

    if (!confirmed) {
        return;
    }

    await hospitalAction(
        id,
        "publish"
    );
}

// =====================================================
// UNPUBLISH HOSPITAL
// =====================================================

async function unpublishHospital(id) {
    const confirmed =
        confirm(
            "Unpublish this hospital from the Patient App?"
        );

    if (!confirmed) {
        return;
    }

    await hospitalAction(
        id,
        "unpublish"
    );
}

// =====================================================
// DELETE HOSPITAL (SOFT DELETION WITH EXPLICIT CONFIRMATION)
// =====================================================

let pendingDeleteHospitalId = null;

function deleteHospital(id) {
    pendingDeleteHospitalId = id;
    const hosp = (window.allLoadedHospitals || []).find(h => Number(h.id) === Number(id)) || {};

    const modal = document.getElementById("deleteHospitalModal");
    if (!modal) {
        // Fallback
        if (confirm(`WARNING: Are you sure you want to delete ${hosp.name || 'this hospital'} (ID: ${id})?\n\nType OK to confirm deletion.`)) {
            hospitalAction(id, "delete");
        }
        return;
    }

    const nameEl = document.getElementById("delModalHospitalName");
    if (nameEl) nameEl.textContent = hosp.name || `Hospital #${id}`;
    const idEl = document.getElementById("delModalHospitalId");
    if (idEl) idEl.textContent = `#${id}`;
    const cityEl = document.getElementById("delModalHospitalCity");
    if (cityEl) cityEl.textContent = hosp.city || "Not specified";

    const input = document.getElementById("delModalConfirmInput");
    if (input) input.value = "";

    const btn = document.getElementById("delModalConfirmBtn");
    if (btn) {
        btn.disabled = true;
        btn.style.cursor = "not-allowed";
        btn.style.opacity = "0.5";
    }

    modal.style.display = "flex";
}

function closeDeleteHospitalModal() {
    pendingDeleteHospitalId = null;
    const modal = document.getElementById("deleteHospitalModal");
    if (modal) modal.style.display = "none";
}

function onDeleteHospitalInput(val) {
    const btn = document.getElementById("delModalConfirmBtn");
    if (!btn) return;
    if ((val || "").trim() === "DELETE") {
        btn.disabled = false;
        btn.style.cursor = "pointer";
        btn.style.opacity = "1";
    } else {
        btn.disabled = true;
        btn.style.cursor = "not-allowed";
        btn.style.opacity = "0.5";
    }
}

async function executeConfirmedHospitalDeletion() {
    if (!pendingDeleteHospitalId) return;
    const input = document.getElementById("delModalConfirmInput");
    if (!input || input.value.trim() !== "DELETE") {
        alert("Please type DELETE to confirm hospital removal.");
        return;
    }

    const idToDelete = pendingDeleteHospitalId;
    closeDeleteHospitalModal();

    await hospitalAction(
        idToDelete,
        "delete"
    );
}

function deleteHospitalFromDetailsModal() {
    if (typeof currentHospitalDetailsId !== "undefined" && currentHospitalDetailsId) {
        const targetId = currentHospitalDetailsId;
        closeHospitalDetails();
        deleteHospital(targetId);
    }
}

window.deleteHospital = deleteHospital;
window.closeDeleteHospitalModal = closeDeleteHospitalModal;
window.onDeleteHospitalInput = onDeleteHospitalInput;
window.executeConfirmedHospitalDeletion = executeConfirmedHospitalDeletion;
window.deleteHospitalFromDetailsModal = deleteHospitalFromDetailsModal;

// =====================================================
// HOSPITAL ACTION
// APPROVE / REJECT / PUBLISH / UNPUBLISH / DELETE
// =====================================================

async function hospitalAction(
    id,
    action,
    reason = ""
) {
    try {
        let method = "PUT";

        let url =
            `${API}/admin/hospitals/${id}`;

        if (action === "delete") {
            method = "DELETE";

        } else if (action === "approve") {
            url =
                `${API}/admin/hospitals/${id}/approve`;

        } else if (action === "reject") {
            url =
                `${API}/admin/hospitals/${id}/reject`;

        } else if (action === "publish") {
            url =
                `${API}/admin/hospitals/${id}/publish`;

        } else if (action === "unpublish") {
            url =
                `${API}/admin/hospitals/${id}/unpublish`;

        } else {
            throw new Error(
                "Unknown hospital action."
            );
        }

        const options = {
            method: method,
            headers:
                getAdminAuthHeaders({
                    "Content-Type":
                        "application/json"
                })
        };

        if (action === "reject") {
            options.body =
                JSON.stringify({
                    reason:
                        reason
                });

        } else if (action === "approve") {
            options.body =
                JSON.stringify({});
        }

        console.log(
            "Hospital action:",
            action
        );

        console.log(
            "Request URL:",
            url
        );

        const response =
            await fetch(
                url,
                options
            );

        const data =
            await readResponse(
                response
            );

        console.log(
            "Hospital action response:",
            data
        );

        if (!response.ok) {
            throw new Error(
                getErrorMessage(
                    data,
                    `HTTP ${response.status}`
                )
            );
        }

        showMessage(
            data.message ||
            `Hospital ${action} completed successfully.`,
            "success"
        );

        // Optimistic in-memory update for 0ms instant table responsiveness
        const numActionId = Number(id);
        if (Array.isArray(window.allLoadedHospitals)) {
            if (action === "delete") {
                window.allLoadedHospitals = window.allLoadedHospitals.filter(h => Number(h.id) !== numActionId);
            } else {
                const target = window.allLoadedHospitals.find(h => Number(h.id) === numActionId);
                if (target) {
                    if (action === "approve") {
                        target.approval_status = "APPROVED";
                    } else if (action === "reject") {
                        target.approval_status = "REJECTED";
                        target.rejection_reason = reason || "Rejected by admin";
                    } else if (action === "publish") {
                        target.is_published = true;
                    } else if (action === "unpublish") {
                        target.is_published = false;
                    }
                }
            }
            try {
                localStorage.setItem("qarovia_cache_admin_hospitals", JSON.stringify(window.allLoadedHospitals));
            } catch (e) {}
            if (typeof renderHospitalsTable === "function") {
                renderHospitalsTable(window.allLoadedHospitals);
            }
        }

        // Silent background sync without blocking UI
        loadHospitals();

    } catch (error) {
        console.error(
            "Hospital action error:",
            error
        );

        showMessage(
            error.message ||
            "Unable to complete hospital action.",
            "error"
        );
    }
}

// =====================================================
// LOAD TOKENS & 360° CONSULTATION DOSSIER
// ADMIN USES /admin/tokens
// =====================================================

window.allAdminTokens = [];

async function loadTokens() {
    const tokenTableBody = document.getElementById("tokenTableBody");
    if (!tokenTableBody) return;

    window.allAdminTokens = [];
    tokenTableBody.innerHTML = `
        <tr>
            <td colspan="12" class="loading">Loading tokens and 360° dossiers...</td>
        </tr>
    `;

    try {
        const response = await fetchWithRetry(`${API}/admin/tokens?limit=150`, {
            headers: getAdminAuthHeaders()
        });

        const data = await readResponse(response);

        if (!response.ok) {
            throw new Error(getErrorMessage(data, `HTTP ${response.status}`));
        }

        const tokens = Array.isArray(data) ? data : data.tokens || [];
        window.allAdminTokens = tokens;

        renderTokensTable(tokens);
    } catch (error) {
        console.error("Token loading error:", error);
        tokenTableBody.innerHTML = `
            <tr>
                <td colspan="12" class="loading" style="padding:20px;color:#b91c1c;">
                    ❌ Unable to load tokens: ${escapeHtml(error.message || "Network or server error.")}
                    <div style="margin-top:10px;"><button type="button" onclick="loadTokens()" style="background:#1976d2;color:#fff;border:none;padding:7px 16px;border-radius:6px;cursor:pointer;font-weight:600;">🔄 Retry</button></div>
                </td>
            </tr>
        `;
    }
}
window.loadTokens = loadTokens;

function renderTokensTable(tokens) {
    const tokenTableBody = document.getElementById("tokenTableBody");
    if (!tokenTableBody) return;

    if (!tokens || tokens.length === 0) {
        tokenTableBody.innerHTML = `
            <tr>
                <td colspan="12" class="loading">No tokens found.</td>
            </tr>
        `;
        return;
    }

    tokenTableBody.innerHTML = "";

    tokens.forEach(function (token) {
        const row = document.createElement("tr");

        const paymentStatus = String(token.payment_status || "-").toUpperCase();
        const tokenStatus = String(token.status || "-").toUpperCase();

        row.innerHTML = `
            <td>${escapeHtml(token.id ?? "-")}</td>
            <td><strong>${escapeHtml(token.patient_name || "-")}</strong></td>
            <td>
                <div>${escapeHtml(token.hospital || "-")}</div>
                ${token.branch_name && token.branch_name !== token.hospital ? `<div style="font-size:11px;color:#0284c7;font-weight:700;">📍 ${escapeHtml(token.branch_name)}</div>` : ""}
            </td>
            <td>${escapeHtml(token.department || "-")}</td>
            <td>${escapeHtml(token.doctor || "-")}</td>
            <td><strong style="color: #0284c7;">#${escapeHtml(token.token_number ?? "-")}</strong></td>
            <td>₹${Number(token.token_fee || 0)}</td>
            <td>₹${Number(token.platform_fee || 0)}</td>
            <td><strong>₹${Number(token.total_amount || (Number(token.token_fee || 0) + Number(token.platform_fee || 0)))}</strong></td>
            <td>
                <span class="status ${paymentStatus === "PAID" ? "status-paid" : "status-waiting"}">
                    ${escapeHtml(paymentStatus)}
                </span>
            </td>
            <td>
                <span class="status ${
                    tokenStatus === "SERVING" ? "status-serving" :
                    tokenStatus === "COMPLETED" ? "status-completed" : "status-waiting"
                }">
                    ${escapeHtml(tokenStatus)}
                </span>
            </td>
            <td style="text-align: center;">
                <div style="display: inline-flex; align-items: center; gap: 6px;">
                    <button type="button" onclick="openTokenDossier(${token.id})" style="padding: 6px 10px; background: #0284c7; color: white; border: none; border-radius: 6px; font-size: 11.5px; font-weight: 700; cursor: pointer; display: inline-flex; align-items: center; gap: 4px;">
                        🔍 Dossier
                    </button>
                    <div class="row-kebab-container">
                        <button type="button" class="btn-row-kebab" onclick="toggleRowKebab('tokenKebab_${token.id}', event)" title="More options">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor">
                                <circle cx="12" cy="5" r="2.2"></circle>
                                <circle cx="12" cy="12" r="2.2"></circle>
                                <circle cx="12" cy="19" r="2.2"></circle>
                            </svg>
                        </button>
                        <div id="tokenKebab_${token.id}" class="row-kebab-menu">
                            <button type="button" onclick="openTokenDossier(${token.id})"><span>🔍</span> View 360° Dossier</button>
                            <button type="button" onclick="copyToClipboard('${escapeHtml(String(token.token_number || ''))}', 'Token #${escapeHtml(String(token.token_number || ''))} copied!')"><span>📋</span> Copy Token Number</button>
                            ${token.patient_full_details?.phone ? `<a href="tel:${escapeHtml(token.patient_full_details.phone)}"><span>📞</span> Call Patient</a>` : ''}
                            ${token.patient_full_details?.email ? `<a href="mailto:${escapeHtml(token.patient_full_details.email)}"><span>✉️</span> Email Patient</a>` : ''}
                        </div>
                    </div>
                </div>
            </td>
        `;

        tokenTableBody.appendChild(row);
    });
}
window.renderTokensTable = renderTokensTable;

function filterTokens() {
    if (!window.allAdminTokens) return;
    const query = (document.getElementById("tokenSearchInput")?.value || "").toLowerCase().trim();
    const statusVal = (document.getElementById("tokenStatusFilter")?.value || "").toLowerCase().trim();
    const paymentVal = (document.getElementById("tokenPaymentFilter")?.value || "").toUpperCase().trim();

    let filtered = window.allAdminTokens.filter(t => {
        const idStr = String(t.id || "");
        const tokenNum = String(t.token_number || "");
        const pName = String(t.patient_name || "").toLowerCase();
        const pPhone = String(t.patient_full_details?.phone || "").toLowerCase();
        const pEmail = String(t.patient_full_details?.email || "").toLowerCase();
        const hName = String(t.hospital || "").toLowerCase();
        const docName = String(t.doctor || "").toLowerCase();
        const dept = String(t.department || "").toLowerCase();

        const matchesQuery = !query || idStr.includes(query) || tokenNum.includes(query) || pName.includes(query) || pPhone.includes(query) || pEmail.includes(query) || hName.includes(query) || docName.includes(query) || dept.includes(query);
        const matchesStatus = !statusVal || String(t.status || "").toLowerCase() === statusVal;
        const matchesPayment = !paymentVal || String(t.payment_status || "").toUpperCase() === paymentVal;

        return matchesQuery && matchesStatus && matchesPayment;
    });

    renderTokensTable(filtered);
}
window.filterTokens = filterTokens;

function exportTokensCSV() {
    if (!window.allAdminTokens || window.allAdminTokens.length === 0) {
        alert("No tokens available to export.");
        return;
    }

    let csv = "data:text/csv;charset=utf-8,";
    csv += "Token ID,Token Number,Patient Name,Patient Phone,Patient Email,Age,Gender,Blood Group,Patient Address,Hospital Name,Hospital Phone,Department,Doctor,Room,Appointment Date,Queue Status,Payment Status,Token Fee (INR),Platform Fee (INR),Total Amount (INR),Razorpay Order ID,Razorpay Payment ID\n";

    window.allAdminTokens.forEach(t => {
        const p = t.patient_full_details || {};
        const h = t.hospital_details || {};
        const patName = t.patient_name || p.full_name || p.name || p.patient_name || '';
        csv += `"${t.id || ''}","${t.token_number || ''}","${patName.replace(/"/g, '""')}","${p.phone || ''}","${p.email || ''}","${p.age || ''}","${p.gender || ''}","${p.blood_group || ''}","${(p.address || '').replace(/"/g, '""')}","${(t.hospital || h.name || '').replace(/"/g, '""')}","${h.phone || ''}","${(t.department || '').replace(/"/g, '""')}","${(t.doctor || '').replace(/"/g, '""')}","${t.room_number || ''}","${t.appointment_date || ''}","${t.status || ''}","${t.payment_status || ''}",${t.token_fee || 0},${t.platform_fee || 0},${t.total_amount || 0},"${t.razorpay_order_id || ''}","${t.razorpay_payment_id || ''}"\n`;
    });

    const uri = encodeURI(csv);
    const link = document.createElement("a");
    link.href = uri;
    link.download = `Q-Arovia_Tokens_Master_${Date.now()}.csv`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
}
window.exportTokensCSV = exportTokensCSV;

function openTokenDossier(tokenId) {
    const modal = document.getElementById("tokenDossierModal");
    const body = document.getElementById("tokenDossierBody");
    if (!modal || !body) return;

    modal.style.display = "flex";
    body.innerHTML = `<p style="text-align: center; color: #94a3b8; padding: 24px;">Loading token dossier #${tokenId}...</p>`;

    const token = (window.allAdminTokens || []).find(t => t.id === tokenId);
    if (!token) {
        body.innerHTML = `<p style="text-align: center; color: #dc2626; padding: 24px;">Token record #${tokenId} not found.</p>`;
        return;
    }

    const p = token.patient_full_details || {};
    const h = token.hospital_details || {};

    const bloodBadge = p.blood_group ? `<span class="badge-tag badge-blood">🩸 ${escapeHtml(p.blood_group)}</span>` : '<span style="color: #94a3b8;">Not specified</span>';
    const statusBadge = `<span class="status ${token.status === "serving" ? "status-serving" : token.status === "completed" ? "status-completed" : "status-waiting"}">${escapeHtml(String(token.status || "").toUpperCase())}</span>`;
    const paymentBadge = `<span class="status ${token.payment_status === "PAID" ? "status-paid" : "status-waiting"}">${escapeHtml(String(token.payment_status || "PENDING").toUpperCase())}</span>`;

    body.innerHTML = `
        <!-- PATIENT FULL IDENTITY SECTION -->
        <div class="dossier-section">
            <h4>👤 Patient Identity & Demographic Profile</h4>
            <div class="dossier-grid">
                <div class="dossier-item">
                    <label>Full Patient Name</label>
                    <strong>${escapeHtml(p.full_name || p.name || p.patient_name || token.patient_name || "Unknown")}</strong>
                </div>
                <div class="dossier-item">
                    <label>Phone Number</label>
                    <strong>${escapeHtml(p.phone || "—")}</strong>
                </div>
                <div class="dossier-item">
                    <label>Email Address</label>
                    <strong>${escapeHtml(p.email || "—")}</strong>
                </div>
                <div class="dossier-item">
                    <label>Age / Gender</label>
                    <strong>${p.age ? p.age + " yrs" : "—"} / ${escapeHtml(p.gender || "—")}</strong>
                </div>
                <div class="dossier-item">
                    <label>Blood Group</label>
                    <div>${bloodBadge}</div>
                </div>
                <div class="dossier-item">
                    <label>Emergency Contact</label>
                    <strong>${escapeHtml(p.emergency_contact || "—")}</strong>
                </div>
                <div class="dossier-item" style="grid-column: 1 / -1;">
                    <label>Full Address / City</label>
                    <strong>${escapeHtml(p.address || "—")}</strong>
                </div>
            </div>
        </div>

        <!-- HOSPITAL & DOCTOR CONSULTATION DETAILS -->
        <div class="dossier-section" style="border-left: 4px solid #2563eb;">
            <h4>🏥 Hospital & Doctor Consultation Venue</h4>
            <div class="dossier-grid">
                <div class="dossier-item">
                    <label>Hospital Name</label>
                    <strong style="color: #1e40af; font-size: 15px;">${escapeHtml(token.hospital || h.name || "—")}</strong>
                </div>
                <div class="dossier-item">
                    <label>Department / Speciality</label>
                    <strong>${escapeHtml(token.department || "—")}</strong>
                </div>
                <div class="dossier-item">
                    <label>Consulting Doctor</label>
                    <strong style="color: #0f172a;">${escapeHtml(token.doctor || "—")}</strong>
                </div>
                <div class="dossier-item">
                    <label>Consultation Room #</label>
                    <strong>${escapeHtml(token.room_number || "—")}</strong>
                </div>
                <div class="dossier-item">
                    <label>Hospital Phone</label>
                    <strong>${escapeHtml(h.phone || "—")}</strong>
                </div>
                <div class="dossier-item">
                    <label>Hospital Location / District</label>
                    <strong>${escapeHtml(h.address || h.district || "—")}</strong>
                </div>
            </div>
        </div>

        <!-- TOKEN QUEUE & STATUS DETAILS -->
        <div class="dossier-section" style="border-left: 4px solid #0284c7;">
            <h4>🎫 Token Queue & Appointment Details</h4>
            <div class="dossier-grid">
                <div class="dossier-item">
                    <label>Token Number</label>
                    <strong style="font-size: 20px; color: #0284c7;">#${escapeHtml(token.token_number ?? "—")}</strong>
                </div>
                <div class="dossier-item">
                    <label>Live Queue Status</label>
                    <div style="margin-top: 4px;">${statusBadge}</div>
                </div>
                <div class="dossier-item">
                    <label>Appointment Date</label>
                    <strong>${escapeHtml(token.appointment_date || "—")}</strong>
                </div>
                <div class="dossier-item">
                    <label>Estimated Wait / ETA</label>
                    <strong>${escapeHtml(token.estimated_time || "15 mins")}</strong>
                </div>
            </div>
        </div>

        <!-- PAYMENT AUDIT & TRANSACTION BREAKDOWN -->
        <div class="dossier-section" style="border-left: 4px solid #16a34a;">
            <h4>💳 Financial Settlement & Payment Audit</h4>
            <div class="dossier-grid">
                <div class="dossier-item">
                    <label>Doctor Consultation Fee</label>
                    <strong>₹${Number(token.token_fee || 0)}</strong>
                </div>
                <div class="dossier-item">
                    <label>Platform Convenience Fee</label>
                    <strong>₹${Number(token.platform_fee || 0)}</strong>
                </div>
                <div class="dossier-item">
                    <label>Total Gross Amount</label>
                    <strong style="font-size: 18px; color: #16a34a;">₹${Number(token.total_amount || (Number(token.token_fee || 0) + Number(token.platform_fee || 0)))}</strong>
                </div>
                <div class="dossier-item">
                    <label>Payment Gateway Status</label>
                    <div style="margin-top: 4px;">${paymentBadge}</div>
                </div>
                <div class="dossier-item">
                    <label>Razorpay Order ID</label>
                    <strong style="font-family: monospace; font-size: 12px;">${escapeHtml(token.razorpay_order_id || "—")}</strong>
                </div>
                <div class="dossier-item">
                    <label>Razorpay Payment ID</label>
                    <strong style="font-family: monospace; font-size: 12px; color: #0284c7;">${escapeHtml(token.razorpay_payment_id || "—")}</strong>
                </div>
            </div>
        </div>
    `;
}
window.openTokenDossier = openTokenDossier;

function closeTokenDossier() {
    const modal = document.getElementById("tokenDossierModal");
    if (modal) modal.style.display = "none";
}
window.closeTokenDossier = closeTokenDossier;

// =====================================================
// LOAD PAYMENTS
// ADMIN USES /admin/tokens
// =====================================================

function renderPaymentsTable(tokens) {
    const paymentTableBody = document.getElementById("paymentTableBody");
    if (!paymentTableBody) return;

    if (!tokens || tokens.length === 0) {
        paymentTableBody.innerHTML = `
            <tr>
                <td colspan="10" class="loading">No payment records found.</td>
            </tr>
        `;
        return;
    }

    paymentTableBody.innerHTML = "";
    tokens.forEach(function (token) {
        const row = document.createElement("tr");
        const paymentStatus = String(token.payment_status || "PENDING").toUpperCase();

        row.innerHTML = `
            <td>${escapeHtml(token.id ?? "-")}</td>
            <td>${escapeHtml(token.patient_name || "-")}</td>
            <td>
                <div>${escapeHtml(token.hospital || "-")}</div>
                ${token.branch_name && token.branch_name !== token.hospital ? `<div style="font-size:11px;color:#0284c7;font-weight:700;">📍 ${escapeHtml(token.branch_name)}</div>` : ""}
            </td>
            <td>${escapeHtml(token.department || "-")}</td>
            <td>${escapeHtml(token.doctor || "-")}</td>
            <td>₹${Number(token.token_fee || 0)}</td>
            <td>₹${Number(token.platform_fee || 0)}</td>
            <td>₹${Number(token.total_amount || 0)}</td>
            <td>
                <span class="status ${paymentStatus === "PAID" ? "status-paid" : "status-waiting"}">
                    ${escapeHtml(paymentStatus)}
                </span>
            </td>
            <td>${escapeHtml(token.razorpay_payment_id || "-")}</td>
        `;
        paymentTableBody.appendChild(row);
    });
}
window.renderPaymentsTable = renderPaymentsTable;

async function loadPayments() {
    const paymentTableBody = document.getElementById("paymentTableBody");
    if (!paymentTableBody) return;

    paymentTableBody.innerHTML = `
        <tr>
            <td colspan="10" class="loading">Loading payments...</td>
        </tr>
    `;

    try {
        const response = await fetchWithRetry(`${API}/admin/tokens?limit=150`, {
            headers: getAdminAuthHeaders()
        });
        const data = await readResponse(response);
        if (!response.ok) {
            throw new Error(getErrorMessage(data, `HTTP ${response.status}`));
        }

        const tokens = Array.isArray(data) ? data : data.tokens || [];
        renderPaymentsTable(tokens);
    } catch (error) {
        console.error("Payment loading error:", error);
        paymentTableBody.innerHTML = `
            <tr>
                <td colspan="10" class="loading" style="padding:20px;color:#b91c1c;">
                    ❌ Unable to load payments: ${escapeHtml(error.message || "Network or server error.")}
                    <div style="margin-top:10px;"><button type="button" onclick="loadPayments()" style="background:#1976d2;color:#fff;border:none;padding:7px 16px;border-radius:6px;cursor:pointer;font-weight:600;">🔄 Retry</button></div>
                </td>
            </tr>
        `;
    }
}
window.loadPayments = loadPayments;

function showMessage(
    message,
    type = "success"
) {
    const element =
        document.getElementById(
            "message"
        );

    if (!element) {
        alert(message);
        return;
    }

    element.textContent =
        message;

    element.className =
        `message ${type}`;

    setTimeout(
        function () {
            element.textContent =
                "";

            element.className =
                "message";
        },
        4000
    );
}

// =====================================================
// ERROR MESSAGE FORMATTER
// =====================================================

function getErrorMessage(
    data,
    fallback = "Request failed."
) {
    if (!data) {
        return fallback;
    }

    if (
        typeof data.detail ===
        "string"
    ) {
        return data.detail;
    }

    if (
        Array.isArray(data.detail)
    ) {
        return data.detail
            .map(
                function (item) {
                    if (
                        typeof item ===
                        "string"
                    ) {
                        return item;
                    }

                    if (
                        item &&
                        typeof item ===
                        "object"
                    ) {
                        const location =
                            Array.isArray(
                                item.loc
                            )
                                ? item.loc.join(
                                      " → "
                                  )
                                : "";

                        const message =
                            item.msg ||
                            "Invalid value";

                        return location
                            ? `${location}: ${message}`
                            : message;
                    }

                    return String(item);
                }
            )
            .join("\n");
    }

    if (
        data.message &&
        typeof data.message ===
        "string"
    ) {
        return data.message;
    }

    return fallback;
}

// =====================================================
// HTML ESCAPE
// =====================================================

function escapeHtml(value) {
    const div =
        document.createElement(
            "div"
        );

    div.textContent =
        String(value ?? "");

    return div.innerHTML;
}

// =====================================================
// EXPORT FUNCTIONS
// =====================================================

window.adminLogin =
    adminLogin;

window.handleGoogleLogin =
    handleGoogleLogin;

window.adminLogout =
    adminLogout;

window.openHospitals =
    openHospitals;

window.openPayments =
    openPayments;

window.openTokens =
    openTokens;

window.goDashboard =
    goDashboard;

window.loadDashboard =
    loadDashboard;

window.loadHospitals =
    loadHospitals;

window.loadTokens =
    loadTokens;

window.loadPayments =
    loadPayments;

window.viewHospital =
    viewHospital;

window.closeHospitalDetails =
    closeHospitalDetails;

window.verifyHospitalCertificate =
    verifyHospitalCertificate;

window.rejectHospitalCertificate =
    rejectHospitalCertificate;

window.adminUploadHospitalPhoto = adminUploadHospitalPhoto;
window.adminUploadHospitalCertificate = adminUploadHospitalCertificate;
window.verifyHospitalCertificateFromModal =
    verifyHospitalCertificateFromModal;

window.rejectHospitalCertificateFromModal =
    rejectHospitalCertificateFromModal;

window.approveHospital =
    approveHospital;

window.rejectHospital =
    rejectHospital;

window.publishHospital =
    publishHospital;

window.unpublishHospital =
    unpublishHospital;

window.deleteHospital =
    deleteHospital;

window.hospitalAction =
    hospitalAction;

window.showMessage =
    showMessage;

// =====================================================
// ADMIN UPLOAD HOSPITAL PHOTO
// =====================================================
async function adminUploadHospitalPhoto() {
    const id = currentHospitalDetailsId;
    if (!id) {
        alert("Please open a hospital first.");
        return;
    }
    const fileInput = document.getElementById("adminPhotoFileInput");
    if (!fileInput || !fileInput.files || !fileInput.files[0]) {
        alert("Please select an image file (JPG, PNG, or WEBP) first.");
        return;
    }

    const formData = new FormData();
    formData.append("photo", fileInput.files[0]);

    const token = localStorage.getItem("adminToken");
    try {
        const res = await fetch(`${API}/admin/hospitals/${id}/photo`, {
            method: "POST",
            headers: {
                Authorization: `Bearer ${token}`
            },
            body: formData
        });
        const data = await readResponse(res);
        if (!res.ok) {
            throw new Error(getErrorMessage(data, "Failed to upload photo"));
        }
        showMessage("Hospital cover photo updated successfully!", "success");
        await viewHospital(id);
    } catch (err) {
        alert(err.message || "Failed to upload photo");
    }
}

// =====================================================
// ADMIN UPLOAD HOSPITAL CERTIFICATE
// =====================================================
async function adminUploadHospitalCertificate() {
    const id = currentHospitalDetailsId;
    if (!id) {
        alert("Please open a hospital first.");
        return;
    }
    const fileInput = document.getElementById("adminCertificateFileInput");
    if (!fileInput || !fileInput.files || !fileInput.files[0]) {
        alert("Please select a certificate file (PDF, JPG, or PNG) first.");
        return;
    }

    const formData = new FormData();
    formData.append("certificate", fileInput.files[0]);

    const token = localStorage.getItem("adminToken");
    try {
        const res = await fetch(`${API}/admin/hospitals/${id}/certificate`, {
            method: "POST",
            headers: {
                Authorization: `Bearer ${token}`
            },
            body: formData
        });
        const data = await readResponse(res);
        if (!res.ok) {
            throw new Error(getErrorMessage(data, "Failed to upload certificate"));
        }
        showMessage("Hospital certificate updated successfully!", "success");
        await viewHospital(id);
    } catch (err) {
        alert(err.message || "Failed to upload certificate");
    }
}


// =====================================================
// DIRECT COMMUNICATION (ADMIN <-> HOSPITAL)
// =====================================================

function setupHospitalDirectCommunication(hospital, hospitalId) {
    resetHospitalDirectCommunication();

    const rawPhone = hospital.phone || "";
    const cleanPhone = String(rawPhone).replace(/[^0-9]/g, "");

    const btnWhatsApp = document.getElementById("btnHospitalWhatsApp");
    if (btnWhatsApp) {
        if (cleanPhone) {
            const waNumber = cleanPhone.length === 10 ? `91${cleanPhone}` : cleanPhone;
            btnWhatsApp.href = `https://wa.me/${waNumber}?text=${encodeURIComponent(`Hello ${hospital.name || "Hospital"}, this is Q-Arovia Platform Admin.`)}`;
            btnWhatsApp.style.display = "inline-flex";
        } else {
            btnWhatsApp.style.display = "none";
        }
    }

    const btnCall = document.getElementById("btnHospitalCall");
    if (btnCall) {
        if (cleanPhone) {
            btnCall.href = `tel:${cleanPhone}`;
            btnCall.style.display = "inline-flex";
        } else {
            btnCall.style.display = "none";
        }
    }

    loadHospitalMessages(hospitalId);
}

function resetHospitalDirectCommunication() {
    const container = document.getElementById("hospitalMessagesContainer");
    if (container) {
        container.innerHTML = `<div style="text-align: center; color: #64748b; font-size: 13px; padding: 10px 0;">Loading conversation...</div>`;
    }
    const subjInput = document.getElementById("adminMsgSubject");
    if (subjInput) subjInput.value = "";
    const textInput = document.getElementById("adminMsgText");
    if (textInput) textInput.value = "";
}

async function loadHospitalMessages(hospitalId) {
    const container = document.getElementById("hospitalMessagesContainer");
    if (!container) return;

    container.innerHTML = `
        <div style="text-align: center; color: #64748b; font-size: 13px; padding: 12px 0;">
            💬 Loading conversation messages...
        </div>
    `;

    try {
        const response = await fetch(`${API}/admin/hospitals/${hospitalId}/messages`, {
            headers: getAdminAuthHeaders()
        });

        const data = await readResponse(response);

        if (!response.ok) {
            throw new Error(getErrorMessage(data, "Unable to load conversation"));
        }

        const messages = Array.isArray(data.messages) ? data.messages : [];

        if (messages.length === 0) {
            container.innerHTML = `
                <div style="text-align: center; color: #94a3b8; font-size: 13px; padding: 25px 10px; background: white; border-radius: 8px; border: 1px dashed #cbd5e1;">
                    <div style="font-size: 24px; margin-bottom: 6px;">💬</div>
                    <strong style="color: #475569;">No messages exchanged yet</strong>
                    <div style="font-size: 12px; margin-top: 4px; color: #64748b;">
                        Send your first direct message, inquiry, or compliance notice below.
                    </div>
                </div>
            `;
            return;
        }

        container.innerHTML = messages.map(msg => {
            const isAdmin = (msg.sender_role || "").toLowerCase() === "admin";
            const align = isAdmin ? "flex-end" : "flex-start";
            const bubbleBg = isAdmin ? "#2563eb" : "#ffffff";
            const textColor = isAdmin ? "#ffffff" : "#0f172a";
            const border = isAdmin ? "none" : "1px solid #e2e8f0";
            const senderTag = isAdmin ? "Platform Admin (You)" : (msg.sender_name || "Hospital Staff");
            const timeStr = msg.created_at ? new Date(msg.created_at).toLocaleString() : "";
            const isUrgent = msg.priority === "urgent";
            const isCompliance = msg.priority === "compliance";

            let priorityBadge = "";
            if (isUrgent) {
                priorityBadge = `<span style="background: ${isAdmin ? '#ef4444' : '#fee2e2'}; color: ${isAdmin ? '#fff' : '#b91c1c'}; font-size: 10px; font-weight: 800; padding: 2px 6px; border-radius: 4px; text-transform: uppercase;">🚨 URGENT</span>`;
            } else if (isCompliance) {
                priorityBadge = `<span style="background: ${isAdmin ? '#f59e0b' : '#fef3c7'}; color: ${isAdmin ? '#fff' : '#b45309'}; font-size: 10px; font-weight: 800; padding: 2px 6px; border-radius: 4px; text-transform: uppercase;">⚠️ COMPLIANCE</span>`;
            }

            const emailTag = msg.sent_via_email 
                ? `<span style="font-size: 11px; opacity: 0.85; margin-left: 6px;">📧 Dispatched to email</span>` 
                : "";

            return `
                <div style="display: flex; flex-direction: column; align-self: ${align}; max-width: 85%;">
                    <div style="font-size: 11px; color: #64748b; margin-bottom: 3px; display: flex; gap: 6px; align-items: center; justify-content: ${isAdmin ? 'flex-end' : 'flex-start'};">
                        <strong>${escapeHtml(senderTag)}</strong>
                        <span>•</span>
                        <span>${timeStr}</span>
                        ${emailTag}
                    </div>
                    <div style="background: ${bubbleBg}; color: ${textColor}; border: ${border}; border-radius: 12px; padding: 11px 15px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); font-size: 13px; line-height: 1.45;">
                        ${priorityBadge ? `<div style="margin-bottom: 6px;">${priorityBadge}</div>` : ''}
                        ${msg.subject ? `<div style="font-weight: 700; margin-bottom: 4px; font-size: 13.5px;">${escapeHtml(msg.subject)}</div>` : ''}
                        <div style="white-space: pre-wrap; word-break: break-word;">${escapeHtml(msg.message || '')}</div>
                    </div>
                </div>
            `;
        }).join("");

        container.scrollTop = container.scrollHeight;
    } catch (err) {
        console.error("Load messages error:", err);
        container.innerHTML = `
            <div style="color: #ef4444; font-size: 13px; text-align: center; padding: 14px;">
                Failed to load conversation: ${escapeHtml(err.message)}
            </div>
        `;
    }
}

async function sendDirectMessageToHospital() {
    if (!currentHospitalDetailsId) {
        alert("Please open a hospital first.");
        return;
    }

    const textInput = document.getElementById("adminMsgText");
    const subjInput = document.getElementById("adminMsgSubject");
    const prioSelect = document.getElementById("adminMsgPriority");
    const emailCheck = document.getElementById("adminMsgSendEmail");
    const btn = document.getElementById("btnAdminSendMsg");

    const message = textInput ? textInput.value.trim() : "";
    if (!message) {
        alert("Please enter a message for the hospital.");
        if (textInput) textInput.focus();
        return;
    }

    const subject = subjInput ? subjInput.value.trim() : "";
    const priority = prioSelect ? prioSelect.value : "normal";
    const sendEmail = emailCheck ? emailCheck.checked : true;

    if (btn) {
        btn.disabled = true;
        btn.innerHTML = "⏳ Sending...";
    }

    try {
        const response = await fetch(`${API}/admin/hospitals/${currentHospitalDetailsId}/messages`, {
            method: "POST",
            headers: {
                ...getAdminAuthHeaders(),
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                subject: subject || null,
                message: message,
                priority: priority,
                send_email: sendEmail
            })
        });

        const data = await readResponse(response);

        if (!response.ok) {
            throw new Error(getErrorMessage(data, "Could not send direct message"));
        }

        if (textInput) textInput.value = "";
        if (subjInput) subjInput.value = "";

        showMessage(
            data.email_dispatched 
                ? "Message sent to hospital and email copy dispatched!" 
                : "Message delivered to hospital dashboard!",
            "success"
        );

        await loadHospitalMessages(currentHospitalDetailsId);
    } catch (err) {
        console.error("Send message error:", err);
        alert(err.message || "Failed to send message to hospital");
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = "🚀 Send Message";
        }
    }
}


// =====================================================
// DEDICATED DIRECT COMMUNICATION MODAL FUNCTIONS
// =====================================================

function switchHospitalModalTab(tabName) {
    const detailsTab = document.getElementById("hospitalModalDetailsTab");
    const commTab = document.getElementById("hospitalModalCommTab");
    const btnDetails = document.getElementById("tabBtnDetails");
    const btnComm = document.getElementById("tabBtnComm");

    if (tabName === "comm") {
        if (detailsTab) detailsTab.style.display = "none";
        if (commTab) commTab.style.display = "block";
        if (btnDetails) {
            btnDetails.style.background = "#f1f5f9";
            btnDetails.style.color = "#475569";
        }
        if (btnComm) {
            btnComm.style.background = "#2563eb";
            btnComm.style.color = "#ffffff";
        }
    } else {
        if (detailsTab) detailsTab.style.display = "block";
        if (commTab) commTab.style.display = "none";
        if (btnDetails) {
            btnDetails.style.background = "#2563eb";
            btnDetails.style.color = "#ffffff";
        }
        if (btnComm) {
            btnComm.style.background = "#f1f5f9";
            btnComm.style.color = "#475569";
        }
    }
}

async function openDirectCommModal(hospitalId, hospitalName = "", hospitalPhone = "", hospitalCity = "") {
    const modal = document.getElementById("directCommModal");
    if (!modal) {
        // Fallback: If dedicated modal is missing, open via viewHospital
        await viewHospital(hospitalId);
        switchHospitalModalTab("comm");
        return;
    }

    currentDirectCommHospitalId = Number(hospitalId);
    currentHospitalDetailsId = Number(hospitalId);

    // If name wasn't passed, find in allLoadedHospitals
    if (!hospitalName && Array.isArray(allLoadedHospitals)) {
        const found = allLoadedHospitals.find(h => Number(h.id) === currentDirectCommHospitalId);
        if (found) {
            hospitalName = found.name || found.hospital_name || "";
            hospitalPhone = found.phone || "";
            hospitalCity = found.city || "";
        }
    }

    const titleEl = document.getElementById("commModalHospitalBadge");
    if (titleEl) {
        titleEl.textContent = hospitalName ? `${hospitalName} (ID: ${hospitalId})` : `Hospital #${hospitalId}`;
    }

    const cityEl = document.getElementById("commModalCityBadge");
    if (cityEl) {
        cityEl.textContent = hospitalCity ? `📍 ${hospitalCity}` : "";
    }

    const pickerEl = document.getElementById("commModalHospitalPicker");
    if (pickerEl) pickerEl.style.display = "none";

    // Clean Phone for WhatsApp and Call
    const cleanPhone = String(hospitalPhone || "").replace(/[^0-9]/g, "");
    const btnWhatsApp = document.getElementById("commModalWhatsAppBtn");
    if (btnWhatsApp) {
        if (cleanPhone) {
            const waNumber = cleanPhone.length === 10 ? `91${cleanPhone}` : cleanPhone;
            btnWhatsApp.href = `https://wa.me/${waNumber}?text=${encodeURIComponent(`Hello ${hospitalName || "Hospital"}, this is Q-Arovia Platform Admin.`)}`;
            btnWhatsApp.style.display = "inline-flex";
        } else {
            btnWhatsApp.style.display = "none";
        }
    }

    const btnCall = document.getElementById("commModalCallBtn");
    if (btnCall) {
        if (cleanPhone) {
            btnCall.href = `tel:${cleanPhone}`;
            btnCall.style.display = "inline-flex";
        } else {
            btnCall.style.display = "none";
        }
    }

    // Reset inputs
    const subjInput = document.getElementById("commModalMsgSubject");
    if (subjInput) subjInput.value = "";
    const textInput = document.getElementById("commModalMsgText");
    if (textInput) textInput.value = "";

    modal.style.display = "block";
    await loadDirectCommMessages(currentDirectCommHospitalId);
}

function closeDirectCommModal() {
    const modal = document.getElementById("directCommModal");
    if (modal) modal.style.display = "none";
    currentDirectCommHospitalId = null;
}

function renderDirectCommMessages(messages, container) {
    if (!container) return;
    if (!messages || messages.length === 0) {
        container.innerHTML = `
            <div style="text-align: center; color: #94a3b8; font-size: 13px; padding: 30px 10px; background: white; border-radius: 8px; border: 1px dashed #cbd5e1;">
                <div style="font-size: 28px; margin-bottom: 6px;">💬</div>
                <strong style="color: #475569; font-size: 14px;">No messages exchanged yet</strong>
                <div style="font-size: 12px; margin-top: 4px; color: #64748b;">
                    Send your first direct message, inquiry, or compliance notice below.
                </div>
            </div>
        `;
        return;
    }

    container.innerHTML = messages.map(msg => {
        const isAdmin = (msg.sender_role || "").toLowerCase() === "admin";
        const align = isAdmin ? "flex-end" : "flex-start";
        const bubbleBg = isAdmin ? "#2563eb" : "#ffffff";
        const textColor = isAdmin ? "#ffffff" : "#0f172a";
        const border = isAdmin ? "none" : "1px solid #e2e8f0";
        const senderTag = isAdmin ? "Platform Admin (You)" : (msg.sender_name || "Hospital Staff");
        const timeStr = msg.created_at ? new Date(msg.created_at).toLocaleString() : "";
        const isUrgent = msg.priority === "urgent";
        const isCompliance = msg.priority === "compliance";

        let priorityBadge = "";
        if (isUrgent) {
            priorityBadge = `<span style="background: ${isAdmin ? '#ef4444' : '#fee2e2'}; color: ${isAdmin ? '#fff' : '#b91c1c'}; font-size: 10px; font-weight: 800; padding: 2px 6px; border-radius: 4px; text-transform: uppercase;">🚨 URGENT</span>`;
        } else if (isCompliance) {
            priorityBadge = `<span style="background: ${isAdmin ? '#f59e0b' : '#fef3c7'}; color: ${isAdmin ? '#fff' : '#b45309'}; font-size: 10px; font-weight: 800; padding: 2px 6px; border-radius: 4px; text-transform: uppercase;">⚠️ COMPLIANCE</span>`;
        }

        const emailTag = msg.sent_via_email 
            ? `<span style="font-size: 11px; opacity: 0.85; margin-left: 6px;">📩 Dispatched to email</span>` 
            : "";

        return `
            <div style="display: flex; flex-direction: column; align-self: ${align}; max-width: 85%;">
                <div style="font-size: 11px; color: #64748b; margin-bottom: 3px; display: flex; gap: 6px; align-items: center; justify-content: ${isAdmin ? 'flex-end' : 'flex-start'};">
                    <strong>${escapeHtml(senderTag)}</strong>
                    <span>•</span>
                    <span>${timeStr}</span>
                    ${emailTag}
                </div>
                <div style="background: ${bubbleBg}; color: ${textColor}; border: ${border}; border-radius: 12px; padding: 11px 15px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); font-size: 13px; line-height: 1.45;">
                    ${priorityBadge ? `<div style="margin-bottom: 6px;">${priorityBadge}</div>` : ''}
                    ${msg.subject ? `<div style="font-weight: 700; margin-bottom: 4px; font-size: 13.5px;">${escapeHtml(msg.subject)}</div>` : ''}
                    <div style="white-space: pre-wrap; word-break: break-word;">${escapeHtml(msg.message || '')}</div>
                </div>
            </div>
        `;
    }).join("");

    container.scrollTop = container.scrollHeight;
}

function openGeneralDirectCommunicationModal() {
    const modal = document.getElementById("directCommModal");
    if (!modal) return;

    const pickerEl = document.getElementById("commModalHospitalPicker");
    const selectEl = document.getElementById("commModalHospitalSelect");

    // Hydrate allLoadedHospitals from cache if empty
    if (!Array.isArray(allLoadedHospitals) || allLoadedHospitals.length === 0) {
        try {
            const cachedRaw = localStorage.getItem("qarovia_cache_admin_hospitals");
            if (cachedRaw) {
                const cached = JSON.parse(cachedRaw);
                if (Array.isArray(cached) && cached.length > 0) {
                    window.allLoadedHospitals = cached;
                }
            }
        } catch (e) {}
    }

    if (pickerEl && selectEl && Array.isArray(allLoadedHospitals) && allLoadedHospitals.length > 0) {
        pickerEl.style.display = "block";
        selectEl.innerHTML = allLoadedHospitals.map(h => 
            `<option value="${h.id}">${escapeHtml(h.name || 'Hospital')} (ID: ${h.id}${h.city ? ', ' + h.city : ''})</option>`
        ).join("");

        const first = allLoadedHospitals[0];
        openDirectCommModal(first.id, first.name, first.phone, first.city);
        pickerEl.style.display = "block";
        selectEl.value = String(first.id);
    } else {
        if (typeof loadHospitals === "function") {
            loadHospitals().then(() => {
                if (Array.isArray(allLoadedHospitals) && allLoadedHospitals.length > 0) {
                    openGeneralDirectCommunicationModal();
                } else {
                    alert("No registered hospitals available.");
                }
            });
        }
    }
}

async function loadDirectCommMessages(hospitalId) {
    const container = document.getElementById("commModalMessagesContainer");
    if (!container) return;

    container.innerHTML = `
        <div style="text-align: center; color: #64748b; font-size: 13px; padding: 20px 0;">
            💬 Loading conversation messages...
        </div>
    `;

    try {
        const response = await fetchWithRetry(`${API}/admin/hospitals/${hospitalId}/messages?limit=100`, {
            headers: getAdminAuthHeaders()
        });

        const data = await readResponse(response);

        if (!response.ok) {
            throw new Error(getErrorMessage(data, `HTTP ${response.status} — Unable to load conversation`));
        }

        const messages = Array.isArray(data.messages) ? data.messages : [];
        renderDirectCommMessages(messages, container);
    } catch (err) {
        console.error("Load direct comm messages error:", err);
        container.innerHTML = `
            <div style="color: #b91c1c; font-size: 13px; text-align: center; padding: 14px;">
                Failed to load conversation: ${escapeHtml(err.message)}
                <div style="margin-top:8px;"><button type="button" onclick="loadDirectCommMessages(${Number(hospitalId) || 0})" style="background:#1976d2;color:#fff;border:none;padding:5px 12px;border-radius:6px;cursor:pointer;font-size:12px;">🔄 Retry</button></div>
            </div>
        `;
    }
}

async function sendCommModalMessage() {
    if (!currentDirectCommHospitalId) {
        alert("Please select a hospital first.");
        return;
    }

    const textInput = document.getElementById("commModalMsgText");
    const subjInput = document.getElementById("commModalMsgSubject");
    const prioSelect = document.getElementById("commModalMsgPriority");
    const emailCheck = document.getElementById("commModalSendEmail");
    const btn = document.getElementById("btnCommModalSend");

    const message = textInput ? textInput.value.trim() : "";
    if (!message) {
        alert("Please enter a message for the hospital.");
        if (textInput) textInput.focus();
        return;
    }

    const subject = subjInput ? subjInput.value.trim() : "";
    const priority = prioSelect ? prioSelect.value : "normal";
    const sendEmail = emailCheck ? emailCheck.checked : true;

    if (btn) {
        btn.disabled = true;
        btn.innerHTML = "⏳ Sending...";
    }

    try {
        const response = await fetch(`${API}/admin/hospitals/${currentDirectCommHospitalId}/messages`, {
            method: "POST",
            headers: {
                ...getAdminAuthHeaders(),
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                subject: subject || null,
                message: message,
                priority: priority,
                send_email: sendEmail
            })
        });

        const data = await readResponse(response);

        if (!response.ok) {
            throw new Error(getErrorMessage(data, "Could not send direct message"));
        }

        if (textInput) textInput.value = "";
        if (subjInput) subjInput.value = "";

        showMessage(
            data.email_dispatched 
                ? "Message sent to hospital and email copy dispatched!" 
                : "Message delivered to hospital dashboard!",
            "success"
        );

        await loadDirectCommMessages(currentDirectCommHospitalId);
    } catch (err) {
        console.error("Send message error:", err);
        alert(err.message || "Failed to send message to hospital");
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = "🚀 Send Message";
        }
    }
}

window.openDirectCommModal = openDirectCommModal;
window.closeDirectCommModal = closeDirectCommModal;
window.openGeneralDirectCommunicationModal = openGeneralDirectCommunicationModal;

function openDirectHospitalComm(target = 'all') {
    if (typeof openGeneralDirectCommunicationModal === "function") {
        openGeneralDirectCommunicationModal();
    }
}

function onCommHospitalSelectChange(hospitalId) {
    if (!hospitalId) return;
    currentDirectCommHospitalId = Number(hospitalId);
    if (typeof loadDirectCommMessages === "function") {
        loadDirectCommMessages(currentDirectCommHospitalId);
    }
}

function switchHospitalModalTab(tabName) {
    const chatTab = document.getElementById("commModalChatTab");
    const infoTab = document.getElementById("commModalInfoTab");
    const chatContent = document.getElementById("commModalChatContent");
    const infoContent = document.getElementById("commModalInfoContent");
    if (chatTab) chatTab.classList.toggle("active", tabName === "chat");
    if (infoTab) infoTab.classList.toggle("active", tabName === "info");
    if (chatContent) chatContent.style.display = tabName === "chat" ? "block" : "none";
    if (infoContent) infoContent.style.display = tabName === "info" ? "block" : "none";
}

function refreshCurrentCommMessages() {
    const select = document.getElementById("commModalHospitalSelect");
    const hospitalId = currentDirectCommHospitalId || (select ? select.value : null);
    if (hospitalId && typeof loadDirectCommMessages === "function") {
        loadDirectCommMessages(Number(hospitalId));
    }
}

window.openDirectHospitalComm = openDirectHospitalComm;
window.onCommHospitalSelectChange = onCommHospitalSelectChange;
window.switchHospitalModalTab = switchHospitalModalTab;
window.refreshCurrentCommMessages = refreshCurrentCommMessages;
window.sendCommModalMessage = sendCommModalMessage;

window.addEventListener("DOMContentLoaded", function() {
    const directCommModalEl = document.getElementById("directCommModal");
    if (directCommModalEl) {
        directCommModalEl.addEventListener("click", function(e) {
            if (e.target === directCommModalEl) {
                closeDirectCommModal();
            }
        });
    }
});


// =====================================================
// LICENSE EXPIRY FILTER (HOSPITALS PAGE)
// =====================================================

function filterExpiringLicenses() {
    const list = window.allLoadedHospitals || [];
    const expiring = list.filter(h => h.license_status === "EXPIRED" || h.license_status === "EXPIRING_SOON");
    if (expiring.length === 0) {
        alert("No expired or expiring licenses found.");
        return;
    }
    alert(`Found ${expiring.length} hospital(s) with expiring/expired licenses. Reviewing compliance...`);
}
window.filterExpiringLicenses = filterExpiringLicenses;

// =====================================================
// PAYMENT TABS & HOSPITAL BALANCE LEDGER
// =====================================================

let currentPaymentTab = "transactions";

function switchPaymentSection(section) {
    currentPaymentTab = section;
    const transSec = document.getElementById("sectionTransactions");
    const ledgerSec = document.getElementById("sectionLedger");
    const refundsSec = document.getElementById("sectionRefunds");

    const btnTrans = document.getElementById("tabBtnTransactions");
    const btnLedger = document.getElementById("tabBtnLedger");
    const btnRefunds = document.getElementById("tabBtnRefunds");

    if (btnTrans) btnTrans.classList.toggle("active", section === "transactions");
    if (btnLedger) btnLedger.classList.toggle("active", section === "ledger");
    if (btnRefunds) btnRefunds.classList.toggle("active", section === "refunds");

    if (transSec) transSec.style.display = section === "transactions" ? "block" : "none";
    if (ledgerSec) ledgerSec.style.display = section === "ledger" ? "block" : "none";
    if (refundsSec) refundsSec.style.display = section === "refunds" ? "block" : "none";

    if (section === "transactions") loadPayments();
    if (section === "ledger") loadHospitalLedger();
    if (section === "refunds") loadFailedRefunds();
}
window.switchPaymentSection = switchPaymentSection;

let currentCommissionRate = 10.0;

async function loadCommissionSettings() {
    const badge = document.getElementById("commissionBadge");
    const input = document.getElementById("inputCommissionRate");
    const lastUpdateEl = document.getElementById("commissionLastUpdated");
    if (!badge && !input) return;

    try {
        const response = await fetchWithRetry(`${API}/admin/commission`, {
            headers: getAdminAuthHeaders()
        });
        if (response.status === 401) { requireAdminLogin(); return; }
        const data = await readResponse(response);
        if (data.success && typeof data.commission_percentage !== "undefined") {
            currentCommissionRate = parseFloat(data.commission_percentage);
            if (badge) badge.textContent = `Active: ${currentCommissionRate.toFixed(2)}%`;
            if (input && !input.matches(":focus")) input.value = currentCommissionRate.toFixed(2);
            if (lastUpdateEl) {
                if (data.last_update && data.last_update.updated_at) {
                    const dt = new Date(data.last_update.updated_at);
                    lastUpdateEl.textContent = `Last updated: ${dt.toLocaleDateString()} at ${dt.toLocaleTimeString()} by ${data.last_update.admin_email || 'Admin'}`;
                } else if (data.updated_at) {
                    const dt = new Date(data.updated_at);
                    lastUpdateEl.textContent = `Last updated: ${dt.toLocaleDateString()} at ${dt.toLocaleTimeString()}`;
                } else {
                    lastUpdateEl.textContent = "Standard default commission active.";
                }
            }
        }
    } catch (err) {
        console.warn("Could not load commission configuration:", err);
    }
}
window.loadCommissionSettings = loadCommissionSettings;

async function submitCommissionUpdate() {
    const input = document.getElementById("inputCommissionRate");
    const btn = document.getElementById("btnUpdateCommission");
    if (!input || !btn) return;

    const rawVal = input.value.trim();
    if (!rawVal) {
        showCommissionAlert("Please enter a valid commission percentage between 0% and 100%.", "error");
        return;
    }

    const numVal = parseFloat(rawVal);
    if (isNaN(numVal) || !isFinite(numVal)) {
        showCommissionAlert("Invalid commission percentage. Please enter a valid number.", "error");
        return;
    }

    if (numVal < 0) {
        showCommissionAlert("Commission percentage cannot be negative (minimum 0%).", "error");
        return;
    }

    if (numVal > 100) {
        showCommissionAlert("Commission percentage cannot exceed 100%.", "error");
        return;
    }

    // Require admin confirmation before saving (Rule 2)
    const confirmed = window.confirm(
        `CONFIRM COMMISSION CHANGE:\n\n` +
        `Current Rate: ${currentCommissionRate.toFixed(2)}%\n` +
        `New Rate: ${numVal.toFixed(2)}%\n\n` +
        `Are you sure you want to update the Q-Arovia platform commission percentage?\n` +
        `This rate will apply to all subsequent eligible paid OPD bookings. Historical transactions remain protected.`
    );

    if (!confirmed) return;

    btn.disabled = true;
    btn.textContent = "Updating...";

    try {
        const response = await fetchWithRetry(`${API}/admin/commission`, {
            method: "PUT",
            headers: {
                ...getAdminAuthHeaders(),
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                commission_percentage: numVal,
                confirmed: true
            })
        });

        const data = await readResponse(response);
        if (!response.ok) {
            throw new Error(getErrorMessage(data, "Failed to update commission rate."));
        }

        currentCommissionRate = parseFloat(data.commission_percentage || numVal);
        showCommissionAlert(`✓ Commission percentage successfully updated to ${currentCommissionRate.toFixed(2)}%!`, "success");
        await loadCommissionSettings();
        await loadHospitalLedger();
    } catch (err) {
        console.error("Commission update error:", err);
        showCommissionAlert(err.message || "Failed to update commission settings.", "error");
    } finally {
        btn.disabled = false;
        btn.textContent = "Save Commission %";
    }
}
window.submitCommissionUpdate = submitCommissionUpdate;

function showCommissionAlert(msg, type) {
    const alertEl = document.getElementById("commissionAlert");
    if (!alertEl) {
        alert(msg);
        return;
    }
    alertEl.style.display = "block";
    if (type === "success") {
        alertEl.style.background = "#dcfce7";
        alertEl.style.color = "#166534";
        alertEl.style.border = "1px solid #86efac";
    } else {
        alertEl.style.background = "#fee2e2";
        alertEl.style.color = "#991b1b";
        alertEl.style.border = "1px solid #fca5a5";
    }
    alertEl.textContent = msg;
    setTimeout(() => {
        if (alertEl) alertEl.style.display = "none";
    }, 6000);
}

async function loadHospitalLedger() {
    loadCommissionSettings();
    const tableBody = document.getElementById("ledgerTableBody");
    if (!tableBody) return;

    tableBody.innerHTML = `<tr><td colspan="9" class="loading">Loading hospital balance ledger...</td></tr>`;

    try {
        const response = await fetchWithRetry(`${API}/admin/ledger`, {
            headers: getAdminAuthHeaders()
        });
        if (response.status === 401) { requireAdminLogin(); return; }
        const data = await readResponse(response);
        if (!response.ok) throw new Error(getErrorMessage(data, "Could not load hospital ledger."));

        const ledger = data.ledger || [];
        
        let totalOpd = 0, totalComm = 0, totalSettled = 0, totalPending = 0;
        ledger.forEach(item => {
            totalOpd += (item.total_opd_collected || 0);
            totalComm += (item.platform_commission || 0);
            totalSettled += (item.already_settled || 0);
            totalPending += (item.pending_balance || 0);
        });

        if (document.getElementById("statTotalOpd")) document.getElementById("statTotalOpd").textContent = `₹${totalOpd.toLocaleString()}`;
        if (document.getElementById("statPlatformComm")) document.getElementById("statPlatformComm").textContent = `₹${totalComm.toLocaleString()}`;
        if (document.getElementById("statSettledPayouts")) document.getElementById("statSettledPayouts").textContent = `₹${totalSettled.toLocaleString()}`;
        if (document.getElementById("statPendingPayouts")) document.getElementById("statPendingPayouts").textContent = `₹${totalPending.toLocaleString()}`;

        if (ledger.length === 0) {
            tableBody.innerHTML = `<tr><td colspan="9" class="loading">No hospitals found in ledger.</td></tr>`;
            return;
        }

        tableBody.innerHTML = ledger.map(item => {
            const hasAcct = item.payment_account_status === "ACTIVE" || Boolean(item.payment_account_number || item.payment_upi);
            const acctDetails = item.payment_upi 
                ? `UPI: ${escapeHtml(item.payment_upi)}` 
                : (item.payment_account_number ? `${escapeHtml(item.payment_account_name || 'Bank')}: ${escapeHtml(item.payment_account_number)} (${escapeHtml(item.payment_ifsc || 'IFSC')})` : "Not Provided");

            const pending = item.pending_balance || 0;
            const bankParam = encodeURIComponent(acctDetails);
            const hospNameParam = encodeURIComponent(item.hospital_name || 'Hospital');

            return `
            <tr>
                <td>
                    <strong>${escapeHtml(item.hospital_name || 'Hospital')}</strong>
                    <div style="font-size: 11px; color: #64748b;">${escapeHtml(item.city || '—')}</div>
                </td>
                <td style="font-size: 12px; color: #334155;">
                    <span style="display: inline-block; font-size: 11px; font-weight: 700; color: ${hasAcct ? '#15803d' : '#b45309'};">${hasAcct ? '✓ Verified' : '⚠️ Pending Details'}</span>
                    <div>${acctDetails}</div>
                </td>
                <td>${item.paid_tokens_count || 0}</td>
                <td>₹${(item.total_opd_collected || 0).toLocaleString()}</td>
                <td style="color: #0284c7; font-weight: 600;">₹${(item.platform_commission || 0).toLocaleString()}</td>
                <td style="font-weight: 700;">₹${(item.net_payable_to_hospital || 0).toLocaleString()}</td>
                <td style="color: #16a34a; font-weight: 700;">₹${(item.already_settled || 0).toLocaleString()}</td>
                <td style="color: ${pending > 0 ? '#ea580c' : '#64748b'}; font-weight: 800; font-size: 15px;">
                    ₹${pending.toLocaleString()}
                </td>
                <td>
                    ${pending > 0 ? `
                        <button type="button" onclick="openSettlementModal(${item.hospital_id}, '${hospNameParam}', ${pending}, '${bankParam}')" style="background: #16a34a; color: white; border: none; padding: 6px 12px; border-radius: 6px; font-size: 12px; font-weight: 700; cursor: pointer; white-space: nowrap;">
                            💸 Settle (UTR)
                        </button>
                    ` : `
                        <span style="font-size: 11px; color: #16a34a; font-weight: 700;">✓ All Settled</span>
                    `}
                </td>
            </tr>
            `;
        }).join("");

        loadSettlementsHistory();

    } catch (err) {
        console.error("Ledger error:", err);
        tableBody.innerHTML = `<tr><td colspan="9" style="color: #ef4444; padding: 20px; text-align: center;">Error loading ledger: ${err.message}</td></tr>`;
    }
}
window.loadHospitalLedger = loadHospitalLedger;

async function loadSettlementsHistory() {
    const historyBody = document.getElementById("settlementHistoryTableBody");
    if (!historyBody) return;

    try {
        const response = await fetchWithRetry(`${API}/admin/settlements`, {
            headers: getAdminAuthHeaders()
        });
        const data = await readResponse(response);
        const list = data.settlements || [];
        if (list.length === 0) {
            historyBody.innerHTML = `<tr><td colspan="7" class="loading">No payout settlements recorded yet.</td></tr>`;
            return;
        }

        historyBody.innerHTML = list.slice(0, 15).map(s => `
            <tr>
                <td><strong>${s.settlement_date || '—'}</strong></td>
                <td>${escapeHtml(s.hospital_name || 'Hospital')}</td>
                <td style="color: #16a34a; font-weight: 700;">₹${Number(s.amount).toLocaleString()}</td>
                <td><code style="background: #e2e8f0; padding: 2px 6px; border-radius: 4px; font-size: 12px;">${escapeHtml(s.utr_reference)}</code></td>
                <td style="font-size: 12px;">${escapeHtml(s.bank_name || '—')}</td>
                <td style="font-size: 12px; color: #64748b;">${escapeHtml(s.created_by || 'Admin')}</td>
                <td style="font-size: 12px; color: #64748b;">${escapeHtml(s.notes || '—')}</td>
            </tr>
        `).join("");
    } catch(e) {
        console.warn("Settlements history error:", e);
    }
}
window.loadSettlementsHistory = loadSettlementsHistory;

function openSettlementModal(hospId, hospNameParam, pendingBal, bankParam) {
    const hospName = decodeURIComponent(hospNameParam);
    const bankDetails = decodeURIComponent(bankParam);

    document.getElementById("modalHospId").value = hospId;
    document.getElementById("modalHospName").textContent = hospName;
    document.getElementById("modalBankDetails").textContent = bankDetails;
    document.getElementById("modalPendingBal").textContent = `₹${pendingBal.toLocaleString()}`;
    document.getElementById("settleAmount").value = pendingBal;
    document.getElementById("settleUtr").value = "";
    document.getElementById("settleDate").value = new Date().toISOString().split("T")[0];
    document.getElementById("settleNotes").value = "";

    document.getElementById("settleModal").style.display = "flex";
}
window.openSettlementModal = openSettlementModal;

function closeSettlementModal() {
    const modal = document.getElementById("settleModal");
    if (modal) modal.style.display = "none";
}
window.closeSettlementModal = closeSettlementModal;

async function submitSettlement(event) {
    event.preventDefault();
    const btn = document.getElementById("btnSubmitSettle");
    const hospId = document.getElementById("modalHospId").value;
    const amount = parseFloat(document.getElementById("settleAmount").value);
    const utr = document.getElementById("settleUtr").value.trim();
    const sDate = document.getElementById("settleDate").value;
    const notes = document.getElementById("settleNotes").value.trim();

    if (!amount || amount <= 0 || !utr) {
        alert("Please enter a valid settlement amount and UTR reference number.");
        return;
    }

    btn.disabled = true;
    btn.textContent = "Recording...";

    try {
        const response = await fetch(`${API}/admin/hospitals/${hospId}/settle`, {
            method: "POST",
            headers: {
                ...getAdminAuthHeaders(),
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                amount: amount,
                utr_reference: utr,
                settlement_date: sDate,
                notes: notes
            })
        });

        const data = await readResponse(response);
        if (!response.ok) throw new Error(getErrorMessage(data, "Failed to record settlement."));

        alert(`✓ Settlement of ₹${amount} recorded successfully with UTR ${utr}!`);
        closeSettlementModal();
        await loadHospitalLedger();
    } catch (err) {
        alert(err.message || "Failed to record settlement.");
    } finally {
        btn.disabled = false;
        btn.textContent = "✓ Record Settlement";
    }
}
window.submitSettlement = submitSettlement;

async function loadFailedRefunds() {
    const tableBody = document.getElementById("failedRefundsTableBody");
    if (!tableBody) return;

    tableBody.innerHTML = `<tr><td colspan="8" class="loading">Loading failed & pending refunds...</td></tr>`;

    try {
        const response = await fetchWithRetry(`${API}/admin/failed-refunds`, {
            headers: getAdminAuthHeaders()
        });
        const list = await readResponse(response);
        if (!Array.isArray(list) || list.length === 0) {
            tableBody.innerHTML = `<tr><td colspan="8" class="loading" style="color: #16a34a;">✓ No failed or pending refunds! All patient cancellations are reconciled.</td></tr>`;
            return;
        }

        tableBody.innerHTML = list.map(t => `
            <tr>
                <td><strong>#${t.token_number}</strong></td>
                <td>${escapeHtml(t.patient_name || 'Patient')}</td>
                <td>${escapeHtml(t.hospital || 'Hospital')}</td>
                <td style="font-weight: 700;">₹${t.total_amount || 0}</td>
                <td><span style="background: #fee2e2; color: #b91c1c; padding: 2px 8px; border-radius: 999px; font-weight: 700; font-size: 11px;">${escapeHtml(t.payment_status || 'Unresolved')}</span></td>
                <td><code style="font-size: 11px;">${escapeHtml(t.cashfree_order_id || '—')}</code></td>
                <td style="font-size: 12px; color: #64748b;">${escapeHtml(t.notes || 'Doctor on leave / slot cancelled')}</td>
                <td>
                    <button type="button" onclick="retryFailedRefund(${t.id})" style="background: #0284c7; color: white; border: none; padding: 6px 12px; border-radius: 6px; font-size: 12px; font-weight: 700; cursor: pointer; white-space: nowrap;">
                        🔄 Resolve / Retry
                    </button>
                </td>
            </tr>
        `).join("");
    } catch (err) {
        console.error("Failed refunds error:", err);
        tableBody.innerHTML = `<tr><td colspan="8" style="color: #ef4444; padding: 20px; text-align: center;">Error loading refunds: ${err.message}</td></tr>`;
    }
}
window.loadFailedRefunds = loadFailedRefunds;

async function retryFailedRefund(tokenId) {
    if (!confirm(`Are you sure you want to mark refund as resolved and processed for Token #${tokenId}?`)) return;

    try {
        const response = await fetch(`${API}/admin/refunds/${tokenId}/retry`, {
            method: "POST",
            headers: getAdminAuthHeaders()
        });
        const data = await readResponse(response);
        if (!response.ok) throw new Error(getErrorMessage(data, "Failed to resolve refund."));

        alert("✓ Refund has been successfully marked as resolved and REFUNDED!");
        await loadFailedRefunds();
    } catch (err) {
        alert(err.message || "Failed to retry refund.");
    }
}
window.retryFailedRefund = retryFailedRefund;

// =====================================================
// PLATFORM ANALYTICS & AUDIT LOGS
// =====================================================

async function loadAnalytics() {
    const hourlyContainer = document.getElementById("hourlyChartContainer");
    const deptContainer = document.getElementById("deptBreakdownContainer");
    if (!hourlyContainer && !deptContainer) return;

    try {
        const response = await fetchWithRetry(`${API}/admin/analytics`, {
            headers: getAdminAuthHeaders()
        });
        const data = await readResponse(response);
        if (!response.ok) {
            throw new Error(getErrorMessage(data, `HTTP ${response.status}`));
        }

        const qh = data.queue_health || {};
        const alertBanner = document.getElementById("dashLicenseAlert");
        if (alertBanner) {
            const exp30 = qh.expiring_licenses_30d || 0;
            const expired = qh.expired_licenses || 0;
            if (exp30 > 0 || expired > 0) {
                document.getElementById("dashLicenseAlertText").textContent =
                    `${expired > 0 ? `${expired} hospital license(s) EXPIRED! ` : ''}${exp30 > 0 ? `${exp30} hospital license(s) expiring within 30 days.` : ''} Clinical Establishment compliance required.`;
                alertBanner.style.display = "block";
            } else {
                alertBanner.style.display = "none";
            }
        }

        if (document.getElementById("statServing")) document.getElementById("statServing").textContent = qh.serving || 0;
        if (document.getElementById("statWaiting")) document.getElementById("statWaiting").textContent = qh.waiting || 0;
        if (document.getElementById("statCompleted")) document.getElementById("statCompleted").textContent = qh.completed || 0;
        if (document.getElementById("statDoctorsOnDuty")) document.getElementById("statDoctorsOnDuty").textContent = qh.on_duty_doctors || 0;

        const hourly = data.hourly_distribution || [];
        const maxVal = Math.max(...hourly.map(h => h.count), 1);

        const peakHours = hourly.filter(h => h.is_peak && h.count > 0);
        if (peakHours.length > 0 && document.getElementById("peakWindowBadge")) {
            const first = peakHours[0].label;
            const last = peakHours[peakHours.length - 1].label;
            document.getElementById("peakWindowBadge").textContent = `🔥 Peak Hours: ${first} – ${last}`;
        } else if (document.getElementById("peakWindowBadge")) {
            document.getElementById("peakWindowBadge").textContent = "🔥 Regular Booking Flow";
        }

        if (hourlyContainer) {
            hourlyContainer.innerHTML = hourly.map(h => {
                const heightPct = Math.max(6, Math.round((h.count / maxVal) * 100));
                return `
                <div class="hourly-col" title="${h.label}: ${h.count} tokens booked">
                    <span style="font-size: 8px; font-weight: 700; color: ${h.is_peak ? '#1d4ed8' : '#64748b'}; margin-bottom: 2px;">${h.count > 0 ? h.count : ''}</span>
                    <div class="hourly-bar ${h.is_peak ? 'peak' : ''}" style="height: ${heightPct}%;"></div>
                    <span class="hourly-lbl">${h.hour % 3 === 0 ? h.label.replace(' AM','A').replace(' PM','P') : ''}</span>
                </div>
                `;
            }).join("");
        }

        if (deptContainer) {
            const depts = data.department_breakdown || [];
            if (depts.length === 0) {
                deptContainer.innerHTML = `<p style="font-size: 13px; color: #94a3b8;">No token bookings by department yet.</p>`;
            } else {
                deptContainer.innerHTML = depts.map(d => `
                <div class="dept-bar-row">
                    <div class="dept-bar-meta">
                        <span>${escapeHtml(d.department)}</span>
                        <span>${d.count} patients (${d.percentage}%)</span>
                    </div>
                    <div class="dept-bar-track">
                        <div class="dept-bar-fill" style="width: ${d.percentage}%;"></div>
                    </div>
                </div>
                `).join("");
            }
        }

    } catch (err) {
        const msg = escapeHtml((err && err.message) || "Unable to load analytics.");
        if (hourlyContainer) hourlyContainer.innerHTML = `<p style="font-size:13px;color:#b91c1c;">❌ Unable to load hourly analytics: ${msg} <button type="button" onclick="loadAnalytics()" style="margin-left:6px;background:#1976d2;color:#fff;border:none;border-radius:4px;padding:3px 8px;cursor:pointer;">Retry</button></p>`;
        if (deptContainer) deptContainer.innerHTML = `<p style="font-size:13px;color:#b91c1c;">❌ Unable to load department breakdown: ${msg}</p>`;
    }
}
window.loadAnalytics = loadAnalytics;

async function openAuditLogModal() {
    const modal = document.getElementById("auditLogModal");
    const body = document.getElementById("auditLogBody");
    if (!modal || !body) return;

    modal.style.display = "flex";
    body.innerHTML = `<p style="text-align: center; color: #94a3b8;">Loading audit activity trail...</p>`;

    try {
        const response = await fetchWithRetry(`${API}/admin/audit-logs`, {
            headers: getAdminAuthHeaders()
        });
        const logs = await readResponse(response);
        if (!Array.isArray(logs) || logs.length === 0) {
            body.innerHTML = `<p style="text-align: center; color: #64748b; padding: 20px;">No audit log events recorded yet.</p>`;
            return;
        }

        body.innerHTML = logs.map(l => {
            let badgeBg = "#e2e8f0", badgeColor = "#334155";
            if (l.action.includes("APPROVE")) { badgeBg = "#dcfce7"; badgeColor = "#15803d"; }
            else if (l.action.includes("REJECT")) { badgeBg = "#fee2e2"; badgeColor = "#b91c1c"; }
            else if (l.action.includes("SETTLE")) { badgeBg = "#dbeafe"; badgeColor = "#1d4ed8"; }
            else if (l.action.includes("FEE")) { badgeBg = "#fef3c7"; badgeColor = "#b45309"; }

            const timeStr = l.created_at ? new Date(l.created_at).toLocaleString() : '—';

            return `
            <div class="audit-log-item">
                <span class="audit-badge" style="background: ${badgeBg}; color: ${badgeColor};">${escapeHtml(l.action)}</span>
                <div style="flex: 1;">
                    <div style="font-weight: 700; color: #0f172a;">${escapeHtml(l.details || l.action)}</div>
                    <div style="font-size: 11px; color: #64748b; margin-top: 3px;">
                        By: <strong>${escapeHtml(l.admin_email || 'Admin')}</strong> &bull; Target: ${escapeHtml(l.target_type || 'Platform')}${l.target_id ? ` #${l.target_id}` : ''} &bull; ${timeStr}
                    </div>
                </div>
            </div>
            `;
        }).join("");

    } catch (err) {
        console.error("Audit log error:", err);
        body.innerHTML = `<p style="color: #ef4444; text-align: center;">Error loading audit logs: ${err.message}</p>`;
    }
}
window.openAuditLogModal = openAuditLogModal;

function closeAuditLogModal() {
    const modal = document.getElementById("auditLogModal");
    if (modal) modal.style.display = "none";
}
window.closeAuditLogModal = closeAuditLogModal;


// =====================================================
// MASTER ADMIN TOKEN COLLECTION HISTORY (DAILY / MONTHLY)
// =====================================================
let adminCollectionTab = "daily";
let cachedAdminCollectionData = null;

async function loadAdminCollectionSummary() {
    try {
        const response = await fetchWithRetry(`${API}/admin/collection-summary`, {
            headers: getAdminAuthHeaders()
        });
        const data = await readResponse(response);

        if (!response.ok) {
            throw new Error(getErrorMessage(data, `HTTP ${response.status}`));
        }

        cachedAdminCollectionData = data;

        // Update Today and This Month KPI displays
        const todayCollEl = document.getElementById("adminTodayCollection");
        if (todayCollEl) todayCollEl.textContent = `₹${Number(data.today?.total_gross || 0).toLocaleString()}`;

        const monthCollEl = document.getElementById("adminMonthCollection");
        if (monthCollEl) monthCollEl.textContent = `₹${Number(data.this_month?.total_gross || 0).toLocaleString()}`;

        renderAdminCollectionTable();
    } catch (err) {
        console.warn("Could not load admin collection summary:", err);
        const tbody = document.getElementById("adminCollectionTableBody");
        if (tbody) {
            tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:#b91c1c;padding:16px;">❌ Failed to load collection summary: ${escapeHtml(err && err.message ? err.message : "Network error")} <button type="button" onclick="loadAdminCollectionSummary()" style="margin-left:8px;background:#7c3aed;color:#fff;border:none;border-radius:6px;padding:4px 10px;cursor:pointer;">Retry</button></td></tr>`;
        }
    }
}
window.loadAdminCollectionSummary = loadAdminCollectionSummary;

function switchAdminCollectionTab(tab) {
    adminCollectionTab = tab;
    const btnDaily = document.getElementById("adminTabDaily");
    const btnMonthly = document.getElementById("adminTabMonthly");

    if (tab === "daily") {
        if (btnDaily) {
            btnDaily.style.background = "linear-gradient(135deg, #7c3aed 0%, #6d28d9 100%)";
            btnDaily.style.color = "white";
        }
        if (btnMonthly) {
            btnMonthly.style.background = "transparent";
            btnMonthly.style.color = "#64748b";
        }
    } else {
        if (btnDaily) {
            btnDaily.style.background = "transparent";
            btnDaily.style.color = "#64748b";
        }
        if (btnMonthly) {
            btnMonthly.style.background = "linear-gradient(135deg, #7c3aed 0%, #6d28d9 100%)";
            btnMonthly.style.color = "white";
        }
    }

    renderAdminCollectionTable();
}
window.switchAdminCollectionTab = switchAdminCollectionTab;

function renderAdminCollectionTable() {
    if (!cachedAdminCollectionData) return;

    const searchInput = document.getElementById("adminCollectionSearch");
    const query = (searchInput ? searchInput.value : "").trim().toLowerCase();

    const tbody = document.getElementById("adminCollectionTableBody");
    const theadRow = document.getElementById("adminCollectionHeadRow");
    if (!tbody) return;

    if (adminCollectionTab === "daily") {
        if (theadRow) {
            theadRow.innerHTML = `
                <th style="padding: 12px 16px;">Date (Day)</th>
                <th style="padding: 12px 16px;">Total Tokens</th>
                <th style="padding: 12px 16px;">Online Paid</th>
                <th style="padding: 12px 16px;">Walk-in</th>
                <th style="padding: 12px 16px;">Hospital Share (₹)</th>
                <th style="padding: 12px 16px;">Platform Fee (₹)</th>
                <th style="padding: 12px 16px; text-align: right;">Total Gross (₹)</th>
            `;
        }

        let list = cachedAdminCollectionData.daily_history || [];
        if (query) {
            list = list.filter(item => (item.date || "").includes(query) || (item.date_display || "").toLowerCase().includes(query));
        }

        if (list.length === 0) {
            tbody.innerHTML = `<tr><td colspan="7" style="text-align: center; padding: 24px; color: #94a3b8;">No daily records found.</td></tr>`;
            return;
        }

        let html = "";
        list.forEach(item => {
            const isToday = item.date === cachedAdminCollectionData.today?.date;
            const badge = isToday ? '<span style="background: #eff6ff; color: #1d4ed8; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; margin-left: 6px; border: 1px solid #bfdbfe;">Today</span>' : '';

            html += `
                <tr style="border-bottom: 1px solid #f1f5f9; ${isToday ? 'background: #f8fafc;' : ''}">
                    <td style="padding: 12px 16px; font-weight: 700; color: #0f172a;">${item.date_display || item.date} ${badge}</td>
                    <td style="padding: 12px 16px; font-weight: 700; color: #0284c7;">${item.total_tokens}</td>
                    <td style="padding: 12px 16px; color: #059669;">${item.online_tokens}</td>
                    <td style="padding: 12px 16px; color: #d97706;">${item.walkin_tokens}</td>
                    <td style="padding: 12px 16px; font-weight: 600; color: #334155;">₹${Number(item.hospital_collection || 0).toLocaleString()}</td>
                    <td style="padding: 12px 16px; font-weight: 600; color: #7c3aed;">₹${Number(item.platform_fee || 0).toLocaleString()}</td>
                    <td style="padding: 12px 16px; text-align: right; font-weight: 800; color: #16a34a; font-size: 14px;">₹${Number(item.total_gross || 0).toLocaleString()}</td>
                </tr>
            `;
        });
        tbody.innerHTML = html;
    } else {
        // MONTHLY VIEW
        if (theadRow) {
            theadRow.innerHTML = `
                <th style="padding: 12px 16px;">Month / Year</th>
                <th style="padding: 12px 16px;">Total Tokens</th>
                <th style="padding: 12px 16px;">Online Paid</th>
                <th style="padding: 12px 16px;">Walk-in</th>
                <th style="padding: 12px 16px;">Hospital Share (₹)</th>
                <th style="padding: 12px 16px;">Platform Fee (₹)</th>
                <th style="padding: 12px 16px; text-align: right;">Total Gross (₹)</th>
            `;
        }

        let list = cachedAdminCollectionData.monthly_history || [];
        if (query) {
            list = list.filter(item => (item.month || "").includes(query) || (item.month_name || "").toLowerCase().includes(query));
        }

        if (list.length === 0) {
            tbody.innerHTML = `<tr><td colspan="7" style="text-align: center; padding: 24px; color: #94a3b8;">No monthly records found.</td></tr>`;
            return;
        }

        let html = "";
        list.forEach(item => {
            const badge = item.is_current ? '<span style="background: #fdf2f8; color: #be185d; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; margin-left: 6px; border: 1px solid #fbcfe8;">Current Month</span>' : '';

            html += `
                <tr style="border-bottom: 1px solid #f1f5f9; ${item.is_current ? 'background: #fdf4ff;' : ''}">
                    <td style="padding: 12px 16px; font-weight: 700; color: #0f172a;">${item.month_name || item.month} ${badge}</td>
                    <td style="padding: 12px 16px; font-weight: 700; color: #0284c7;">${item.total_tokens}</td>
                    <td style="padding: 12px 16px; color: #059669;">${item.online_tokens}</td>
                    <td style="padding: 12px 16px; color: #d97706;">${item.walkin_tokens}</td>
                    <td style="padding: 12px 16px; font-weight: 600; color: #334155;">₹${Number(item.hospital_collection || 0).toLocaleString()}</td>
                    <td style="padding: 12px 16px; font-weight: 600; color: #7c3aed;">₹${Number(item.platform_fee || 0).toLocaleString()}</td>
                    <td style="padding: 12px 16px; text-align: right; font-weight: 800; color: #16a34a; font-size: 14.5px;">₹${Number(item.total_gross || 0).toLocaleString()}</td>
                </tr>
            `;
        });
        tbody.innerHTML = html;
    }
}
window.renderAdminCollectionTable = renderAdminCollectionTable;

function exportAdminCollectionCSV() {
    if (!cachedAdminCollectionData) {
        alert("No collection data available to export.");
        return;
    }

    const isDaily = adminCollectionTab === "daily";
    let csv = "data:text/csv;charset=utf-8,";

    if (isDaily) {
        csv += "Date,Day,Total Tokens,Online Paid,Offline Walkin,Hospital Share (INR),Platform Fee (INR),Total Gross (INR)\n";
        (cachedAdminCollectionData.daily_history || []).forEach(r => {
            csv += `"${r.date}","${r.day_name || ''}",${r.total_tokens},${r.online_tokens},${r.walkin_tokens},${r.hospital_collection},${r.platform_fee},${r.total_gross}\n`;
        });
    } else {
        csv += "Month,Month Name,Total Tokens,Online Paid,Offline Walkin,Hospital Share (INR),Platform Fee (INR),Total Gross (INR)\n";
        (cachedAdminCollectionData.monthly_history || []).forEach(r => {
            csv += `"${r.month}","${r.month_name}",${r.total_tokens},${r.online_tokens},${r.walkin_tokens},${r.hospital_collection},${r.platform_fee},${r.total_gross}\n`;
        });
    }

    const uri = encodeURI(csv);
    const link = document.createElement("a");
    link.href = uri;
    link.download = `Q-Arovia_Platform_Collection_${isDaily ? 'Daily' : 'Monthly'}_${Date.now()}.csv`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
}
window.exportAdminCollectionCSV = exportAdminCollectionCSV;

// =====================================================
// LIVE ONLINE USERS ENGINE & DIRECTORY
// =====================================================

window.allOnlineUsers = [];
window.onlineUserFilterRole = "all";

async function loadOnlineUsersCount() {
    try {
        const response = await fetchWithRetry(`${API}/admin/online-users`, {
            headers: getAdminAuthHeaders()
        }, 0);
        if (!response.ok) return;
        const data = await readResponse(response);
        const countEl = document.getElementById("onlineUsersCount");
        if (countEl) {
            countEl.textContent = data.total_online || 0;
        }
        const headerOnlineEl = document.getElementById("headerOnlineCount");
        if (headerOnlineEl) {
            headerOnlineEl.textContent = data.total_online || 0;
        }
        const heroOnlineEl = document.getElementById("heroOnlineCount");
        if (heroOnlineEl) {
            heroOnlineEl.textContent = data.total_online || 0;
        }
    } catch (e) {
        console.warn("Could not load online users count:", e);
    }
}
window.loadOnlineUsersCount = loadOnlineUsersCount;

async function loadOnlineUsers() {
    const bodies = [
        document.getElementById("onlineUsersBody"),
        document.getElementById("directOnlineUsersBody")
    ].filter(Boolean);
    if (bodies.length === 0) return;

    bodies.forEach(b => {
        b.innerHTML = `<p style="text-align: center; color: #94a3b8; padding: 24px;">Scanning platform for active online sessions...</p>`;
    });

    try {
        const response = await fetchWithRetry(`${API}/admin/online-users`, {
            headers: getAdminAuthHeaders()
        }, 0);

        const data = await readResponse(response);
        if (!response.ok) {
            throw new Error(getErrorMessage(data, `HTTP ${response.status}`));
        }

        window.allOnlineUsers = data.users || [];

        // Update count badges
        const countAlls = [document.getElementById("onlineCountAll"), document.getElementById("directOnlineCountAll"), document.getElementById("btnOnlineCountAll")].filter(Boolean);
        countAlls.forEach(el => el.textContent = data.total_online || 0);
        const countPatients = [document.getElementById("onlineCountPatients"), document.getElementById("directOnlineCountPatients"), document.getElementById("btnOnlineCountPatients")].filter(Boolean);
        countPatients.forEach(el => el.textContent = data.patients_online || 0);
        const countHospitals = [document.getElementById("onlineCountHospitals"), document.getElementById("directOnlineCountHospitals"), document.getElementById("btnOnlineCountHospitals")].filter(Boolean);
        countHospitals.forEach(el => el.textContent = data.hospitals_online || 0);
        const dashCount = document.getElementById("onlineUsersCount");
        if (dashCount) dashCount.textContent = data.total_online || 0;
        const heroOnline = document.getElementById("heroOnlineCount");
        if (heroOnline) heroOnline.textContent = data.total_online || 0;
        const cardOnline = document.getElementById("cardOnlineCount");
        if (cardOnline) cardOnline.textContent = `${data.total_online || 0} Online`;

        renderOnlineUsers(window.onlineUserFilterRole || "all");
    } catch (error) {
        console.error("Load online users error:", error);
        bodies.forEach(b => {
            b.innerHTML = `<p style="text-align: center; color: #dc2626; padding: 24px;">Failed to fetch online users: ${escapeHtml(error.message)}</p>`;
        });
    }
}
window.loadOnlineUsers = loadOnlineUsers;

function filterOnlineUsers(role) {
    window.onlineUserFilterRole = role;

    // Update active tab styles
    const btnAlls = [document.getElementById("onlineFilterAll"), document.getElementById("directOnlineFilterAll")].filter(Boolean);
    const btnPatients = [document.getElementById("onlineFilterPatients"), document.getElementById("directOnlineFilterPatients")].filter(Boolean);
    const btnHospitals = [document.getElementById("onlineFilterHospitals"), document.getElementById("directOnlineFilterHospitals")].filter(Boolean);
    const btnDoctors = [document.getElementById("onlineFilterDoctors")].filter(Boolean);

    btnAlls.forEach(b => {
        b.style.background = role === "all" ? "#2563eb" : "#f8fafc";
        b.style.color = role === "all" ? "white" : "#475569";
        b.style.border = role === "all" ? "none" : "1px solid #cbd5e1";
    });
    btnPatients.forEach(b => {
        b.style.background = role === "patient" ? "#2563eb" : "#f8fafc";
        b.style.color = role === "patient" ? "white" : "#475569";
        b.style.border = role === "patient" ? "none" : "1px solid #cbd5e1";
    });
    btnHospitals.forEach(b => {
        b.style.background = role === "hospital" ? "#2563eb" : "#f8fafc";
        b.style.color = role === "hospital" ? "white" : "#475569";
        b.style.border = role === "hospital" ? "none" : "1px solid #cbd5e1";
    });
    btnDoctors.forEach(b => {
        b.style.background = role === "doctor" ? "#2563eb" : "#f8fafc";
        b.style.color = role === "doctor" ? "white" : "#475569";
        b.style.border = role === "doctor" ? "none" : "1px solid #cbd5e1";
    });

    renderOnlineUsers(role);
}
window.filterOnlineUsers = filterOnlineUsers;

function renderOnlineUsers(role) {
    const bodies = [
        document.getElementById("onlineUsersBody"),
        document.getElementById("directOnlineUsersBody")
    ].filter(Boolean);
    if (bodies.length === 0) return;

    let list = window.allOnlineUsers || [];
    if (role && role !== "all") {
        list = list.filter(u => {
            const r = String(u.role || "").toLowerCase();
            if (role === "doctor") {
                return r === "doctor" || r.includes("doctor");
            }
            return r === role.toLowerCase();
        });
    }

    if (list.length === 0) {
        const emptyHtml = `
            <div style="text-align: center; padding: 36px 20px; color: #94a3b8;">
                <div style="font-size: 32px; margin-bottom: 8px;">💤</div>
                <div style="font-weight: 700; color: #64748b;">No active ${role === "all" ? "users" : role + "s"} online right now</div>
                <div style="font-size: 12px; margin-top: 4px;">Active sessions within the last 3 minutes will appear here automatically.</div>
            </div>
        `;
        bodies.forEach(b => b.innerHTML = emptyHtml);
        return;
    }

    let html = `<div style="divide-y: 1px solid #f1f5f9;">`;
    list.forEach(u => {
        const isPatient = u.role === "patient";
        const isHospital = u.role === "hospital";
        const isDoctor = u.role === "doctor" || String(u.role || "").toLowerCase().includes("doctor");
        const roleBadge = isPatient
            ? `<span class="badge-tag badge-patient">👤 Patient</span>`
            : isHospital
                ? `<span class="badge-tag badge-hospital">🏥 Hospital Staff</span>`
                : isDoctor
                    ? `<span class="badge-tag" style="background: #faf5ff; color: #7c3aed;">🩺 Doctor</span>`
                    : `<span class="badge-tag badge-admin">🛡️ Admin</span>`;

        const lastActiveSec = u.last_seen_seconds_ago ?? 0;
        let timeDisplay = "Just now";
        if (lastActiveSec > 60) {
            timeDisplay = `${Math.floor(lastActiveSec / 60)} min ago`;
        } else if (lastActiveSec > 0) {
            timeDisplay = `${lastActiveSec}s ago`;
        }

        const patientId = u.patient_id || u.user_id || "";
        const canOpenDossier = isPatient && patientId;

        html += `
            <div style="display: flex; align-items: center; justify-content: space-between; padding: 14px 20px; border-bottom: 1px solid #f1f5f9; gap: 12px; flex-wrap: wrap;">
                <div style="display: flex; align-items: center; gap: 12px; min-width: 220px;">
                    <div style="position: relative; width: 38px; height: 38px; border-radius: 50%; background: #eff6ff; display: flex; align-items: center; justify-content: center; font-size: 18px; border: 1.5px solid #bfdbfe;">
                        ${isPatient ? "👤" : isHospital ? "🏥" : isDoctor ? "🩺" : "🛡️"}
                        <span style="position: absolute; bottom: 0; right: 0; width: 10px; height: 10px; border-radius: 50%; background: #22c55e; border: 2px solid white;"></span>
                    </div>
                    <div>
                        <div style="display: flex; align-items: center; gap: 8px;">
                            <strong style="color: #0f172a; font-size: 14px;">${escapeHtml(u.name || "Anonymous User")}</strong>
                            ${roleBadge}
                        </div>
                        <div style="font-size: 12px; color: #64748b; margin-top: 2px;">
                            ${escapeHtml(u.email || u.phone || "No direct contact")}
                            ${u.phone && u.email ? ` • 📞 ${escapeHtml(u.phone)}` : ""}
                        </div>
                    </div>
                </div>

                <div style="display: flex; align-items: center; gap: 16px;">
                    <div style="text-align: right;">
                        <div style="font-size: 11px; font-weight: 700; color: #64748b; text-transform: uppercase;">Current Activity</div>
                        <div style="font-size: 12.5px; color: #0284c7; font-weight: 600; font-family: monospace;">${escapeHtml(u.current_page || "Active in session")}</div>
                    </div>

                    <div style="text-align: right; min-width: 80px;">
                        <span class="badge-tag badge-online" style="display: inline-flex; align-items: center; gap: 4px;">
                            <span style="width: 6px; height: 6px; border-radius: 50%; background: #16a34a;"></span>
                            ${timeDisplay}
                        </span>
                    </div>

                    ${canOpenDossier ? `
                    <button type="button" onclick="openPatientDossier('${escapeHtml(patientId)}')" style="padding: 6px 12px; background: #e0f2fe; color: #0369a1; border: 1px solid #bae6fd; border-radius: 6px; font-size: 12px; font-weight: 700; cursor: pointer;">
                        Dossier &rarr;
                    </button>
                    ` : ""}
                </div>
            </div>
        `;
    });
    html += `</div>`;

    bodies.forEach(b => b.innerHTML = html);
}

function openOnlineUsersModal() {
    const modal = document.getElementById("onlineUsersModal");
    if (modal) {
        modal.style.display = "flex";
        loadOnlineUsers();
    }
}
window.openOnlineUsersModal = openOnlineUsersModal;

function closeOnlineUsersModal() {
    const modal = document.getElementById("onlineUsersModal");
    if (modal) modal.style.display = "none";
}
window.closeOnlineUsersModal = closeOnlineUsersModal;

// =====================================================
// MASTER PATIENTS DIRECTORY & PATIENT 360° DOSSIER
// =====================================================

window.allAdminPatients = [];

function updatePatientMetrics(patients) {
    const list = Array.isArray(patients) ? patients : [];
    const totalMetric = document.getElementById("totalPatientsMetric");
    if (totalMetric) totalMetric.textContent = list.length;

    const withTokensMetric = document.getElementById("patientsWithTokensMetric");
    const withTokensCount = list.filter(p => Number(p.total_tokens || 0) > 0).length;
    if (withTokensMetric) withTokensMetric.textContent = withTokensCount;

    const totalTokensMetric = document.getElementById("totalConsultationsMetric");
    const totalConsultations = list.reduce((acc, p) => acc + Number(p.total_tokens || 0), 0);
    if (totalTokensMetric) totalTokensMetric.textContent = totalConsultations;

    const dashCount = document.getElementById("patientCount");
    if (dashCount) dashCount.textContent = list.length;
    const cardPat = document.getElementById("cardPatientCount");
    if (cardPat) cardPat.textContent = `${list.length} Patients`;
}

async function loadDashboardPatientsCount() {
    if (window.allAdminPatients && window.allAdminPatients.length > 0) {
        updatePatientMetrics(window.allAdminPatients);
        return;
    }
    try {
        const cachedRaw = localStorage.getItem("qarovia_cache_admin_patients");
        if (cachedRaw) {
            const cached = JSON.parse(cachedRaw);
            if (Array.isArray(cached) && cached.length > 0) {
                updatePatientMetrics(cached);
                return;
            }
        }
    } catch (e) {}

    try {
        const response = await fetchWithRetry(`${API}/admin/patients`, {
            headers: getAdminAuthHeaders()
        }, 0);
        if (!response.ok) return;
        const data = await readResponse(response);
        const patients = Array.isArray(data) ? data : data.patients || [];
        updatePatientMetrics(patients);
    } catch (e) {
        console.warn("Could not load dashboard patients count:", e);
    }
}
window.loadDashboardPatientsCount = loadDashboardPatientsCount;

async function loadAdminPatients() {
    const tbody = document.getElementById("patientTableBody");
    const msg = document.getElementById("patientMessage");

    window.allAdminPatients = [];
    if (tbody) {
        tbody.innerHTML = `<tr><td colspan="10" class="loading">Loading patient database...</td></tr>`;
    }

    try {
        const response = await fetchWithRetry(`${API}/admin/patients`, {
            headers: getAdminAuthHeaders()
        });

        const data = await readResponse(response);
        if (!response.ok) {
            throw new Error(getErrorMessage(data, `HTTP ${response.status}`));
        }

        const patients = Array.isArray(data) ? data : data.patients || [];
        window.allAdminPatients = patients;

        updatePatientMetrics(patients);
        renderAdminPatients(patients);
    } catch (error) {
        console.error("Patients load error:", error);
        if (tbody) {
            tbody.innerHTML = `<tr><td colspan="10" class="loading" style="color:#b91c1c;padding:20px;">❌ Failed to load patients: ${escapeHtml(error.message)}<div style="margin-top:8px;"><button type="button" onclick="loadAdminPatients()" style="background:#1976d2;color:#fff;border:none;padding:7px 16px;border-radius:6px;cursor:pointer;font-weight:600;">🔄 Retry</button></div></td></tr>`;
        }
        if (msg) {
            msg.className = "message error";
            msg.textContent = error.message;
            msg.style.display = "block";
        }
    }
}
window.loadAdminPatients = loadAdminPatients;

function renderAdminPatients(patients) {
    const tbody = document.getElementById("patientTableBody");
    const countDisplay = document.getElementById("displayedPatientCount");
    if (!tbody) return;

    if (countDisplay) {
        countDisplay.textContent = (patients || []).length;
    }

    if (!patients || patients.length === 0) {
        tbody.innerHTML = `<tr><td colspan="10" class="loading">No patients match the search or filter criteria.</td></tr>`;
        return;
    }

    let html = "";
    patients.forEach(p => {
        const bloodBadge = p.blood_group ? `<span class="badge-tag badge-blood">🩸 ${escapeHtml(p.blood_group)}</span>` : '<span style="color: #94a3b8;">—</span>';
        const tokenBadge = `<span class="badge-tag" style="background: #eff6ff; color: #1d4ed8; border: 1px solid #bfdbfe; font-size: 12px; font-weight: 800;">🎫 ${p.total_tokens || 0}</span>`;

        html += `
            <tr>
                <td><strong>${p.id}</strong></td>
                <td>
                    <strong style="color: #0f172a; font-size: 14px;">${escapeHtml(p.full_name || p.name || p.patient_name || "Unknown Patient")}</strong>
                </td>
                <td>${p.age ? p.age + " yrs" : "—"} / ${escapeHtml(p.gender || "—")}</td>
                <td>${bloodBadge}</td>
                <td>${escapeHtml(p.phone || "—")}</td>
                <td>${escapeHtml(p.email || "—")}</td>
                <td><span style="font-size: 12.5px; color: #475569;">${escapeHtml(p.address || "—")}</span></td>
                <td style="text-align: center;">${tokenBadge}</td>
                <td><span style="font-size: 12px; color: #64748b;">${p.created_at ? p.created_at.split("T")[0] : "—"}</span></td>
                <td style="text-align: center;">
                    <div style="display: inline-flex; align-items: center; gap: 6px;">
                        <button type="button" class="btn-action btn-view" onclick="openPatientDossier(${p.id})">
                            📋 Dossier
                        </button>
                        <div class="row-kebab-container">
                            <button type="button" class="btn-row-kebab" onclick="toggleRowKebab('patientKebab_${p.id}', event)" title="More options">
                                <svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor">
                                    <circle cx="12" cy="5" r="2.2"></circle>
                                    <circle cx="12" cy="12" r="2.2"></circle>
                                    <circle cx="12" cy="19" r="2.2"></circle>
                                </svg>
                            </button>
                            <div id="patientKebab_${p.id}" class="row-kebab-menu">
                                <button type="button" onclick="openPatientDossier(${p.id})"><span>📋</span> View 360° Profile</button>
                                ${p.phone ? `<a href="tel:${escapeHtml(p.phone)}"><span>📞</span> Call Patient</a>` : ''}
                                ${p.email ? `<a href="mailto:${escapeHtml(p.email)}"><span>✉️</span> Email Patient</a>` : ''}
                                <button type="button" onclick="copyToClipboard('${p.id}', 'Patient ID #${p.id} copied!')"><span>🆔</span> Copy Patient ID</button>
                            </div>
                        </div>
                    </div>
                </td>
            </tr>
        `;
    });

    tbody.innerHTML = html;
}
window.renderAdminPatients = renderAdminPatients;

function filterPatients() {
    if (!window.allAdminPatients) return;
    const query = (document.getElementById("patientSearchInput")?.value || "").toLowerCase().trim();
    const bloodVal = (document.getElementById("patientBloodFilter")?.value || "").toUpperCase().trim();

    const filtered = window.allAdminPatients.filter(p => {
        const name = String(p.full_name || p.name || p.patient_name || "").toLowerCase();
        const phone = String(p.phone || "").toLowerCase();
        const email = String(p.email || "").toLowerCase();
        const address = String(p.address || "").toLowerCase();
        const idStr = String(p.id || "");

        const matchesQuery = !query || name.includes(query) || phone.includes(query) || email.includes(query) || address.includes(query) || idStr.includes(query);
        const matchesBlood = !bloodVal || String(p.blood_group || "").toUpperCase() === bloodVal;

        return matchesQuery && matchesBlood;
    });

    renderAdminPatients(filtered);
}
window.filterPatients = filterPatients;

function exportPatientsCSV() {
    if (!window.allAdminPatients || window.allAdminPatients.length === 0) {
        alert("No patients available to export.");
        return;
    }

    let csv = "data:text/csv;charset=utf-8,";
    csv += "Patient ID,Full Name,Age,Gender,Blood Group,Phone,Email,Address,Emergency Contact,Total Bookings,Registration Date\n";

    window.allAdminPatients.forEach(p => {
        csv += `"${p.id}","${(p.full_name || p.name || p.patient_name || '').replace(/"/g, '""')}","${p.age || ''}","${p.gender || ''}","${p.blood_group || ''}","${p.phone || ''}","${p.email || ''}","${(p.address || '').replace(/"/g, '""')}","${p.emergency_contact || ''}",${p.total_tokens || 0},"${p.created_at || ''}"\n`;
    });

    const uri = encodeURI(csv);
    const link = document.createElement("a");
    link.href = uri;
    link.download = `Q-Arovia_Patient_Directory_${Date.now()}.csv`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
}
window.exportPatientsCSV = exportPatientsCSV;

async function openPatientDossier(patientId) {
    const modal = document.getElementById("patientDossierModal");
    const body = document.getElementById("patientDossierBody");
    if (!modal || !body) return;

    modal.style.display = "flex";
    body.innerHTML = `<p style="text-align: center; color: #94a3b8; padding: 24px;">Loading patient profile #${patientId}...</p>`;

    try {
        const response = await fetch(`${API}/admin/patients/${patientId}`, {
            headers: getAdminAuthHeaders()
        });

        const data = await readResponse(response);
        if (!response.ok) {
            throw new Error(getErrorMessage(data, `HTTP ${response.status}`));
        }

        const p = data.patient || {};
        const tokens = data.tokens || [];

        const bloodBadge = p.blood_group ? `<span class="badge-tag badge-blood">🩸 ${escapeHtml(p.blood_group)}</span>` : '<span style="color: #94a3b8;">Not specified</span>';

        let tokensTableHtml = "";
        if (tokens.length === 0) {
            tokensTableHtml = `<p style="color: #94a3b8; font-size: 13px; margin: 12px 0;">No OPD consultations booked by this patient yet.</p>`;
        } else {
            tokensTableHtml = `
                <div style="overflow-x: auto; border: 1px solid #e2e8f0; border-radius: 8px; margin-top: 10px;">
                    <table style="width: 100%; border-collapse: collapse; font-size: 12.5px; text-align: left;">
                        <thead>
                            <tr style="background: #f8fafc; color: #475569; border-bottom: 1.5px solid #e2e8f0;">
                                <th style="padding: 10px 12px;">Token #</th>
                                <th style="padding: 10px 12px;">Hospital</th>
                                <th style="padding: 10px 12px;">Department</th>
                                <th style="padding: 10px 12px;">Doctor</th>
                                <th style="padding: 10px 12px;">Room</th>
                                <th style="padding: 10px 12px;">Date</th>
                                <th style="padding: 10px 12px;">Queue Status</th>
                                <th style="padding: 10px 12px;">Payment</th>
                                <th style="padding: 10px 12px; text-align: right;">Amount (₹)</th>
                            </tr>
                        </thead>
                        <tbody>
            `;

            tokens.forEach(t => {
                const isPaid = String(t.payment_status || "").toUpperCase() === "PAID";
                tokensTableHtml += `
                    <tr style="border-bottom: 1px solid #f1f5f9;">
                        <td style="padding: 10px 12px; font-weight: 800; color: #0284c7;">#${t.token_number}</td>
                        <td style="padding: 10px 12px; font-weight: 700; color: #0f172a;">${escapeHtml(t.hospital || "—")}</td>
                        <td style="padding: 10px 12px;">${escapeHtml(t.department || "—")}</td>
                        <td style="padding: 10px 12px;">${escapeHtml(t.doctor || "—")}</td>
                        <td style="padding: 10px 12px;">${escapeHtml(t.room_number || "—")}</td>
                        <td style="padding: 10px 12px; color: #64748b;">${escapeHtml(t.appointment_date || "—")}</td>
                        <td style="padding: 10px 12px;">
                            <span class="status ${t.status === "serving" ? "status-serving" : t.status === "completed" ? "status-completed" : "status-waiting"}" style="font-size: 11px;">
                                ${escapeHtml(String(t.status || "").toUpperCase())}
                            </span>
                        </td>
                        <td style="padding: 10px 12px;">
                            <span class="status ${isPaid ? "status-paid" : "status-waiting"}" style="font-size: 11px;">
                                ${escapeHtml(String(t.payment_status || "PENDING").toUpperCase())}
                            </span>
                        </td>
                        <td style="padding: 10px 12px; text-align: right; font-weight: 700; color: #16a34a;">
                            ₹${Number(t.total_amount || 0)}
                        </td>
                    </tr>
                `;
            });

            tokensTableHtml += `</tbody></table></div>`;
        }

        body.innerHTML = `
            <!-- DEMOGRAPHIC PROFILE -->
            <div class="dossier-section">
                <h4>👤 Patient Master Demographics</h4>
                <div class="dossier-grid">
                    <div class="dossier-item">
                        <label>Patient ID</label>
                        <strong>#${p.id}</strong>
                    </div>
                    <div class="dossier-item">
                        <label>Full Name</label>
                        <strong style="color: #0f172a; font-size: 15px;">${escapeHtml(p.full_name || p.name || p.patient_name || "Unknown Patient")}</strong>
                    </div>
                    <div class="dossier-item">
                        <label>Age & Gender</label>
                        <strong>${p.age ? p.age + " years old" : "—"} / ${escapeHtml(p.gender || "—")}</strong>
                    </div>
                    <div class="dossier-item">
                        <label>Blood Group</label>
                        <div>${bloodBadge}</div>
                    </div>
                    <div class="dossier-item">
                        <label>Primary Phone</label>
                        <strong>${escapeHtml(p.phone || "—")}</strong>
                    </div>
                    <div class="dossier-item">
                        <label>Email Address</label>
                        <strong>${escapeHtml(p.email || "—")}</strong>
                    </div>
                    <div class="dossier-item">
                        <label>Emergency Contact</label>
                        <strong>${escapeHtml(p.emergency_contact || "—")}</strong>
                    </div>
                    <div class="dossier-item">
                        <label>Account Created Date</label>
                        <strong>${p.created_at ? p.created_at.split("T")[0] : "—"}</strong>
                    </div>
                    <div class="dossier-item" style="grid-column: 1 / -1;">
                        <label>Residential Address / City</label>
                        <strong>${escapeHtml(p.address || "—")}</strong>
                    </div>
                </div>
            </div>

            <!-- APPOINTMENT & CONSULTATION HISTORY ACROSS ALL HOSPITALS -->
            <div class="dossier-section" style="border-left: 4px solid #7c3aed;">
                <h4>🎫 Cross-Hospital OPD Consultation History (${tokens.length} Total Bookings)</h4>
                ${tokensTableHtml}
            </div>
        `;

    } catch (error) {
        console.error("Open patient dossier error:", error);
        body.innerHTML = `<p style="text-align: center; color: #dc2626; padding: 24px;">Failed to load patient profile: ${escapeHtml(error.message)}</p>`;
    }
}
window.openPatientDossier = openPatientDossier;

function closePatientDossier() {
    const modal = document.getElementById("patientDossierModal");
    if (modal) modal.style.display = "none";
}
window.closePatientDossier = closePatientDossier;

// =========================================================
// LIVE ADMIN PRESENCE HEARTBEAT
// =========================================================
function sendAdminHeartbeat() {
    try {
        const token = localStorage.getItem("adminToken");
        if (!token) return;
        const payload = {
            user_id: "admin_1",
            user_role: "admin",
            user_name: "Master Admin",
            user_email: "admin@q-arovia.in",
            current_page: window.location.pathname.split("/").pop() || "admin_dashboard"
        };
        fetch(`${API}/api/heartbeat`, {
            method: "POST",
            headers: getAdminAuthHeaders({ "Content-Type": "application/json" }),
            body: JSON.stringify(payload)
        }).catch(() => {});
    } catch (e) {}
}
if (typeof window !== "undefined") {
    setTimeout(sendAdminHeartbeat, 2000);
    setInterval(sendAdminHeartbeat, 45000);
}

// =========================================================
// MOBILE APP NAVIGATION & THREE-DOTS (KEBAB) MENU ENGINE
// =========================================================

function toggleKebabMenu(event) {
    if (event) event.stopPropagation();
    const dropdown = document.getElementById("kebabDropdown");
    const btn = event ? event.currentTarget : null;
    if (!dropdown) return;

    const isOpen = dropdown.classList.contains("show");
    // Close other dropdowns first
    document.querySelectorAll(".kebab-dropdown.show, .row-kebab-menu.show").forEach(el => el.classList.remove("show"));

    if (!isOpen) {
        dropdown.classList.add("show");
        if (btn) btn.classList.add("active");
    } else {
        dropdown.classList.remove("show");
        if (btn) btn.classList.remove("active");
    }
}
window.toggleKebabMenu = toggleKebabMenu;

function toggleRowKebab(menuId, event) {
    if (event) event.stopPropagation();
    const menu = document.getElementById(menuId);
    if (!menu) return;

    const isOpen = menu.classList.contains("show");
    // Close other dropdowns
    document.querySelectorAll(".kebab-dropdown.show, .row-kebab-menu.show").forEach(el => el.classList.remove("show"));

    if (!isOpen) {
        menu.classList.add("show");
    }
}
window.toggleRowKebab = toggleRowKebab;

function refreshCurrentPage() {
    window.location.reload();
}
window.refreshCurrentPage = refreshCurrentPage;

function copyToClipboard(text, msg) {
    if (navigator.clipboard) {
        navigator.clipboard.writeText(text).then(() => {
            alert(msg || "Copied to clipboard!");
        }).catch(() => {
            alert("Copied: " + text);
        });
    } else {
        alert("Copied: " + text);
    }
}
window.copyToClipboard = copyToClipboard;

function highlightActiveBottomNav() {
    const path = window.location.pathname.toLowerCase();
    const navItems = {
        "dashboard.html": "navHome",
        "patients.html": "navPatients",
        "tokens.html": "navTokens",
        "hospitals.html": "navHospitals",
        "contact-settings.html": "navSettings"
    };

    let matched = false;
    for (const [page, navId] of Object.entries(navItems)) {
        const el = document.getElementById(navId);
        if (el) {
            if (path.includes(page)) {
                el.classList.add("active");
                matched = true;
            } else {
                el.classList.remove("active");
            }
        }
    }

    if (!matched && (path.endsWith("/admin/") || path.endsWith("/admin") || path.endsWith("/index.html"))) {
        const homeEl = document.getElementById("navHome");
        if (homeEl) homeEl.classList.add("active");
    }
}
window.highlightActiveBottomNav = highlightActiveBottomNav;

// Global click-away listener for three-dots menus
document.addEventListener("click", function (e) {
    if (!e.target.closest(".kebab-menu-container")) {
        const dropdown = document.getElementById("kebabDropdown");
        if (dropdown) dropdown.classList.remove("show");
        document.querySelectorAll(".btn-kebab.active").forEach(b => b.classList.remove("active"));
    }
    if (!e.target.closest(".row-kebab-container")) {
        document.querySelectorAll(".row-kebab-menu.show").forEach(m => m.classList.remove("show"));
    }
});

// =========================================================
// 8 CORE STANDALONE MODULES ROUTING ENGINE
// =========================================================

function switchDashboardModule(moduleId) {
    const routeMap = {
        onlineUsers: "online-users.html",
        patients: "patients.html",
        tokens: "tokens.html",
        hospitals: "hospitals.html",
        pricing: "contact-settings.html",
        payouts: "payments.html",
        messages: "hospitals.html?open_comm=true",
        audits: "broadcasts.html",
        overview: "dashboard.html"
    };

    if (routeMap[moduleId]) {
        window.location.href = routeMap[moduleId];
    }
}
window.switchDashboardModule = switchDashboardModule;

function switchPayoutTab(tab) {
    const tabLedger = document.getElementById("payoutTabLedger");
    const tabTokens = document.getElementById("payoutTabTokens");
    const wrapLedger = document.getElementById("payoutWrapperLedger");
    const wrapTokens = document.getElementById("payoutWrapperTokens");

    if (tab === "tokens") {
        if (tabLedger) {
            tabLedger.style.background = "#f1f5f9";
            tabLedger.style.color = "#475569";
        }
        if (tabTokens) {
            tabTokens.style.background = "#2563eb";
            tabTokens.style.color = "#ffffff";
        }
        if (wrapLedger) wrapLedger.style.display = "none";
        if (wrapTokens) wrapTokens.style.display = "block";
        if (typeof loadPayments === "function") loadPayments();
    } else {
        if (tabLedger) {
            tabLedger.style.background = "#2563eb";
            tabLedger.style.color = "#ffffff";
        }
        if (tabTokens) {
            tabTokens.style.background = "#f1f5f9";
            tabTokens.style.color = "#475569";
        }
        if (wrapLedger) wrapLedger.style.display = "block";
        if (wrapTokens) wrapTokens.style.display = "none";
        if (typeof loadHospitalLedger === "function") loadHospitalLedger();
    }
}
window.switchPayoutTab = switchPayoutTab;

async function loadDirectAdPricing() {
    try {
        const resPricing = await fetchWithRetry(`${API}/admin/ad-pricing`, {
            headers: getAdminAuthHeaders()
        }, 0);
        const dataPricing = await readResponse(resPricing);
        if (dataPricing && dataPricing.success !== false) {
            const bannerInput = document.getElementById("directBannerAdFee");
            if (bannerInput) bannerInput.value = dataPricing.banner_ad_fee ?? 999;
            const videoInput = document.getElementById("directVideoAdFee");
            if (videoInput) videoInput.value = dataPricing.video_ad_fee ?? 1999;
            const durationInput = document.getElementById("directAdDurationDays");
            if (durationInput) durationInput.value = dataPricing.ad_duration_days ?? 30;
        }

        const resContact = await fetchWithRetry(`${API}/admin/contact`, {
            headers: getAdminAuthHeaders()
        }, 0);
        const dataContact = await readResponse(resContact);
        if (dataContact && dataContact.success !== false) {
            const platformInput = document.getElementById("directPlatformFee");
            if (platformInput) platformInput.value = dataContact.platform_fee ?? 10;
        }
    } catch (e) {
        console.warn("Direct ad pricing load error:", e);
    }
}
window.loadDirectAdPricing = loadDirectAdPricing;

async function saveDirectAdPricing() {
    const btn = document.getElementById("btnSaveDirectPricing");
    const msg = document.getElementById("directPricingMsg");
    const platformFee = Number(document.getElementById("directPlatformFee")?.value || 10);
    const bannerAdFee = Number(document.getElementById("directBannerAdFee")?.value || 999);
    const videoAdFee = Number(document.getElementById("directVideoAdFee")?.value || 1999);
    const adDurationDays = Number(document.getElementById("directAdDurationDays")?.value || 30);

    if (btn) {
        btn.disabled = true;
        btn.textContent = "Saving...";
    }
    if (msg) msg.style.display = "none";

    try {
        // Save Ad Rates
        const res1 = await fetch(`${API}/admin/ad-pricing`, {
            method: "PUT",
            headers: getAdminAuthHeaders({ "Content-Type": "application/json" }),
            body: JSON.stringify({
                banner_ad_fee: bannerAdFee,
                video_ad_fee: videoAdFee,
                ad_duration_days: adDurationDays
            })
        });
        const d1 = await readResponse(res1);
        if (!res1.ok) throw new Error(d1.detail || "Failed to update ad fees");

        // Save Platform Convenience Fee
        const res2 = await fetch(`${API}/admin/contact`, {
            method: "PUT",
            headers: getAdminAuthHeaders({ "Content-Type": "application/json" }),
            body: JSON.stringify({
                platform_fee: platformFee
            })
        });
        const d2 = await readResponse(res2);

        // Update hero and revenue cards
        const heroPf = document.getElementById("heroPlatformFee");
        if (heroPf) heroPf.textContent = `₹${platformFee}`;

        if (msg) {
            msg.className = "message success";
            msg.textContent = "✅ Dynamic Ad & Platform Fees successfully updated!";
            msg.style.display = "block";
            setTimeout(() => { msg.style.display = "none"; }, 4000);
        }
    } catch (err) {
        if (msg) {
            msg.className = "message error";
            msg.textContent = "❌ " + err.message;
            msg.style.display = "block";
        }
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.textContent = "💾 Save Dynamic Pricing";
        }
    }
}
window.saveDirectAdPricing = saveDirectAdPricing;

async function loadDirectAuditTrail() {
    const listEl = document.getElementById("directAuditTrailList");
    if (!listEl) return;
    listEl.innerHTML = `<p style="text-align: center; color: #94a3b8; padding: 20px;">Fetching immutable audit logs...</p>`;

    try {
        const response = await fetch(`${API}/admin/audit-logs`, {
            headers: getAdminAuthHeaders()
        });
        const data = await readResponse(response);
        if (!response.ok) throw new Error(getErrorMessage(data, `HTTP ${response.status}`));

        const logs = data.logs || (Array.isArray(data) ? data : []);
        if (logs.length === 0) {
            listEl.innerHTML = `<p style="text-align: center; color: #94a3b8; padding: 20px;">No audit trail events recorded yet.</p>`;
            return;
        }

        let html = "";
        logs.forEach(item => {
            const action = (item.action || "AUDIT").toUpperCase();
            let badgeBg = "#f1f5f9";
            let badgeColor = "#475569";
            if (action.includes("APPROV")) { badgeBg = "#dcfce7"; badgeColor = "#166534"; }
            else if (action.includes("REJECT") || action.includes("DELETE")) { badgeBg = "#fee2e2"; badgeColor = "#991b1b"; }
            else if (action.includes("FEE") || action.includes("SETTLE")) { badgeBg = "#fef3c7"; badgeColor = "#92400e"; }

            const rawTime = item.created_at || item.timestamp;
            const timeStr = rawTime ? rawTime.replace("T", " ").slice(0, 19) : "—";

            html += `
                <div class="audit-log-item" style="display: flex; gap: 14px; padding: 14px 0; border-bottom: 1px solid #f1f5f9;">
                    <span class="audit-badge" style="background: ${badgeBg}; color: ${badgeColor}; align-self: flex-start; padding: 4px 8px; border-radius: 6px; font-size: 11px; font-weight: 800;">
                        ${escapeHtml(action)}
                    </span>
                    <div style="flex: 1;">
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;">
                            <strong style="color: #0f172a; font-size: 13.5px;">${escapeHtml(item.admin_email || "System Admin")}</strong>
                            <span style="font-size: 11px; color: #94a3b8;">${timeStr}</span>
                        </div>
                        <div style="font-size: 12.5px; color: #475569;">${escapeHtml(item.details || item.target || "Operation logged successfully.")}</div>
                    </div>
                </div>
            `;
        });
        listEl.innerHTML = html;
    } catch (e) {
        listEl.innerHTML = `<p style="text-align: center; color: #dc2626; padding: 20px;">Failed to load audit logs: ${escapeHtml(e.message)}</p>`;
    }
}
window.loadDirectAuditTrail = loadDirectAuditTrail;

async function sendDirectDashboardNotice() {
    const targetSelect = document.getElementById("directNoticeTargetHospital");
    const subjInput = document.getElementById("directNoticeSubject");
    const bodyInput = document.getElementById("directNoticeBody");
    const btn = document.getElementById("btnDispatchDashboardNotice");

    const target = targetSelect ? targetSelect.value : "all";
    const subject = subjInput ? subjInput.value.trim() : "";
    const message = bodyInput ? bodyInput.value.trim() : "";

    if (!subject) {
        alert("Please enter a notice subject.");
        if (subjInput) subjInput.focus();
        return;
    }
    if (!message) {
        alert("Please enter the message body.");
        if (bodyInput) bodyInput.focus();
        return;
    }

    const originalText = btn ? btn.textContent : "📤 Dispatch Notice Now";
    if (btn) {
        btn.disabled = true;
        btn.textContent = "⏳ Dispatching...";
    }

    try {
        let targets = [];
        if (target === "all") {
            const list = window.allLoadedHospitals || [];
            if (list.length > 0) {
                targets = list.map(h => h.id);
            } else {
                const resHosp = await fetch(`${API}/admin/hospitals`, { headers: getAdminAuthHeaders() });
                const dHosp = await readResponse(resHosp);
                const fetchedList = Array.isArray(dHosp) ? dHosp : (dHosp.hospitals || []);
                targets = fetchedList.map(h => h.id);
            }
        } else {
            targets = [Number(target)];
        }

        if (targets.length === 0) {
            alert("No registered hospitals found to dispatch notice to.");
            return;
        }

        let sentCount = 0;
        for (const hid of targets) {
            try {
                const res = await fetch(`${API}/admin/hospitals/${hid}/messages`, {
                    method: "POST",
                    headers: {
                        ...getAdminAuthHeaders(),
                        "Content-Type": "application/json"
                    },
                    body: JSON.stringify({
                        subject: subject,
                        message: message,
                        priority: "normal",
                        send_email: true
                    })
                });
                if (res.ok) sentCount++;
            } catch (err) {
                console.warn(`Error sending notice to hospital ${hid}:`, err);
            }
        }

        alert(`✅ Notice successfully dispatched to ${sentCount} hospital desk(s)!`);
        if (subjInput) subjInput.value = "";
        if (bodyInput) bodyInput.value = "";
    } catch (e) {
        alert("❌ Failed to dispatch notice: " + (e.message || "Network error"));
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.textContent = originalText;
        }
    }
}
window.sendDirectDashboardNotice = sendDirectDashboardNotice;

document.addEventListener("DOMContentLoaded", function () {
    highlightActiveBottomNav();
});

// =====================================================
// REAL-TIME WEBSOCKET MESSAGING (ADMIN COMMAND CENTER)
// =====================================================
function initAdminRealtime() {
    try {
        const token = getAdminToken();
        if (!token || typeof QAroviaRealtime === "undefined") return;

        QAroviaRealtime.connect({
            role: "admin",
            token: token,
            onMessage: (data) => {
                console.log("[Admin Realtime] Event received:", data.type);
                if (data.type === "new_patient_inquiry" || data.type === "hospital_inquiry_reply" || data.type === "admin_direct_message") {
                    if (currentDirectCommHospitalId && typeof refreshCurrentCommMessages === "function") {
                        refreshCurrentCommMessages();
                    }
                }
                if (data.type === "token_created" || data.type === "token_called" || data.type === "token_completed" || data.type === "token_skipped") {
                    if (typeof loadTokens === "function" && document.getElementById("tokensTableBody")) {
                        loadTokens();
                    }
                    if (typeof loadDashboard === "function" && document.getElementById("heroTodayTokens")) {
                        loadDashboard();
                    }
                }
            }
        });

        if (!window.__adminRealtimeAuthBound) {
            window.__adminRealtimeAuthBound = true;
            window.addEventListener("qarovia:auth_failed", async function () {
                const refreshed = await refreshAdminToken();
                if (refreshed) {
                    const newTok = getAdminToken();
                    if (newTok && typeof QAroviaRealtime !== "undefined") {
                        QAroviaRealtime.connect({ role: "admin", token: newTok });
                    }
                } else {
                    handleAdminSessionExpired();
                }
            });
        }

        window.addEventListener("qarovia:token_update", function() {
            if (typeof loadTokens === "function" && document.getElementById("tokensTableBody")) loadTokens();
            if (typeof loadDashboard === "function" && document.getElementById("heroTodayTokens")) loadDashboard();
        });

        window.addEventListener("qarovia:resume", function() {
            if (typeof loadTokens === "function" && document.getElementById("tokensTableBody")) loadTokens();
            if (typeof loadDashboard === "function" && document.getElementById("heroTodayTokens")) loadDashboard();
            if (typeof loadHospitals === "function" && document.getElementById("hospitalsTableBody")) loadHospitals();
        });
    } catch(e) {
        console.warn("Could not init admin realtime:", e);
    }
}

window.addEventListener("DOMContentLoaded", () => {
    setTimeout(() => {
        if (!adminAuthRedirecting && getAdminToken()) {
            initAdminRealtime();
        }
    }, 1500);
});
