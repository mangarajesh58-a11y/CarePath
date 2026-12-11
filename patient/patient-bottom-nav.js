/**
 * Q-Arovia Patient App — Shared Permanent Bottom Navigation
 * Single reusable 4-tab navigation bar across all patient app pages:
 *   1. Hospitals (hospital icon)   -> dashboard.html
 *   2. Doctors   (stethoscope icon) -> doctor.html
 *   3. Tokens    (ticket icon)      -> my-tokens.html
 *   4. Profile   (user-round icon)  -> profile.html
 */
(function () {
  "use strict";

  var NAV_ID = "qarovia-patient-bottom-nav";
  var STYLE_ID = "qarovia-shared-bottom-nav-styles";
  var WEB_HIDE_STYLE_ID = "qarovia-web-no-bottom-nav-styles";
  var WEB_HIDE_CLASS = "qarovia-web-no-bottom-nav";
  var PAGE_HIDE_STYLE_ID = "qarovia-page-no-nav-styles";
  var ALLOWED_NAV_FILES = {
    "dashboard.html": true,
    "doctor.html": true,
    "my-tokens.html": true,
    "profile.html": true
  };

  function getCurrentPageFile() {
    var path = (window.location.pathname || "").toLowerCase();
    return path.split("/").pop() || "dashboard.html";
  }

  function isAllowedNavPage() {
    return !!ALLOWED_NAV_FILES[getCurrentPageFile()];
  }

  function isNativeMobileApp() {
    try {
      var cap = window.Capacitor;
      if (cap) {
        if (typeof cap.isNativePlatform === "function") {
          return !!cap.isNativePlatform();
        }
        if (typeof cap.getPlatform === "function") {
          var platform = cap.getPlatform();
          return platform === "android" || platform === "ios";
        }
        if (cap.isNative === true) {
          return true;
        }
      }
      if (window.androidBridge && typeof window.androidBridge.postMessage === "function") {
        return true;
      }
      if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.bridge) {
        return true;
      }
      if (window.location && window.location.protocol === "capacitor:") {
        return true;
      }
    } catch (_) {}
    return false;
  }

  function injectWebHideStyles() {
    if (document.getElementById(WEB_HIDE_STYLE_ID)) return;
    var style = document.createElement("style");
    style.id = WEB_HIDE_STYLE_ID;
    style.textContent =
      "html." + WEB_HIDE_CLASS + "," +
      "html." + WEB_HIDE_CLASS + " body {" +
      "  padding-bottom: env(safe-area-inset-bottom, 0px) !important;" +
      "}" +
      "html." + WEB_HIDE_CLASS + " nav.mobile-bottom-dock," +
      "html." + WEB_HIDE_CLASS + " #" + NAV_ID + " {" +
      "  display: none !important;" +
      "}" +
      "html.qarovia-hide-page-nav header.topbar .desktop-top-nav," +
      "html.qarovia-hide-page-nav header.topbar .desktop-nav-link," +
      "html.qarovia-hide-page-nav nav.mobile-bottom-dock," +
      "html.qarovia-hide-page-nav #" + NAV_ID + " {" +
      "  display: none !important;" +
      "}" +
      "@media (max-width: 767px) {" +
      "  html." + WEB_HIDE_CLASS + ":not(.qarovia-hide-page-nav) header.topbar," +
      "  html." + WEB_HIDE_CLASS + ":not(.qarovia-hide-page-nav) header.topbar .topbar-inner {" +
      "    flex-wrap: wrap !important;" +
      "    row-gap: 8px !important;" +
      "  }" +
      "  html." + WEB_HIDE_CLASS + ":not(.qarovia-hide-page-nav) header.topbar .desktop-top-nav {" +
      "    display: flex !important;" +
      "    order: 3 !important;" +
      "    width: 100% !important;" +
      "    flex-basis: 100% !important;" +
      "    flex-wrap: wrap !important;" +
      "    align-items: center !important;" +
      "    justify-content: flex-start !important;" +
      "    gap: 6px !important;" +
      "    padding-top: 8px !important;" +
      "    border-top: 1px solid rgba(148, 163, 184, 0.22) !important;" +
      "  }" +
      "  html." + WEB_HIDE_CLASS + ":not(.qarovia-hide-page-nav) header.topbar .desktop-top-nav .desktop-nav-link {" +
      "    display: inline-flex !important;" +
      "    flex: 1 1 auto !important;" +
      "    justify-content: center !important;" +
      "    align-items: center !important;" +
      "    min-width: 0 !important;" +
      "    padding: 6px 10px !important;" +
      "    font-size: 12px !important;" +
      "    gap: 4px !important;" +
      "    white-space: nowrap !important;" +
      "  }" +
      "  html." + WEB_HIDE_CLASS + ":not(.qarovia-hide-page-nav) header.topbar .desktop-top-nav .desktop-nav-icon {" +
      "    font-size: 14px !important;" +
      "  }" +
      "}";
    (document.head || document.documentElement).appendChild(style);
  }

  function hideNavOnDisallowedPage() {
    if (document.documentElement) {
      document.documentElement.classList.add("qarovia-hide-page-nav");
    }
    if (!document.getElementById(PAGE_HIDE_STYLE_ID)) {
      var st = document.createElement("style");
      st.id = PAGE_HIDE_STYLE_ID;
      st.textContent =
        "html.qarovia-hide-page-nav header.topbar .desktop-top-nav," +
        "html.qarovia-hide-page-nav nav.mobile-bottom-dock," +
        "html.qarovia-hide-page-nav #" + NAV_ID + " { display: none !important; }" +
        "html.qarovia-hide-page-nav, html.qarovia-hide-page-nav body { padding-bottom: env(safe-area-inset-bottom, 0px) !important; }";
      (document.head || document.documentElement).appendChild(st);
    }
    removeBottomNavFromWebsite();
    var topNavs = document.querySelectorAll("header.topbar .desktop-top-nav");
    for (var j = 0; j < topNavs.length; j++) {
      if (topNavs[j].parentNode) topNavs[j].parentNode.removeChild(topNavs[j]);
    }
  }

  function removeBottomNavFromWebsite() {
    injectWebHideStyles();
    if (document.documentElement) {
      document.documentElement.classList.add(WEB_HIDE_CLASS);
    }
    if (document.body) {
      document.body.classList.remove("qarovia-has-bottom-nav");
    }
    var sharedStyle = document.getElementById(STYLE_ID);
    if (sharedStyle && sharedStyle.parentNode) {
      sharedStyle.parentNode.removeChild(sharedStyle);
    }
    var sharedNav = document.getElementById(NAV_ID);
    if (sharedNav && sharedNav.parentNode) {
      sharedNav.parentNode.removeChild(sharedNav);
    }
    var existingDocks = document.querySelectorAll("nav.mobile-bottom-dock");
    for (var i = 0; i < existingDocks.length; i++) {
      if (existingDocks[i].parentNode) {
        existingDocks[i].parentNode.removeChild(existingDocks[i]);
      }
    }
  }

  var ICONS = {
    hospital:
      '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M12 6v4"/>' +
      '<path d="M14 14h-4"/>' +
      '<path d="M14 18h-4"/>' +
      '<path d="M14 8h-4"/>' +
      '<path d="M18 12h2a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2h2"/>' +
      '<path d="M18 22V4a2 2 0 0 0-2-2H8a2 2 0 0 0-2 2v18"/>' +
      "</svg>",
    stethoscope:
      '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M11 2v2"/>' +
      '<path d="M5 2v2"/>' +
      '<path d="M5 3H4a2 2 0 0 0-2 2v4a6 6 0 0 0 12 0V5a2 2 0 0 0-2-2h-1"/>' +
      '<path d="M8 15a6 6 0 0 0 12 0v-3"/>' +
      '<circle cx="20" cy="10" r="2"/>' +
      "</svg>",
    ticket:
      '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M2 9a3 3 0 0 1 0 6v2a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-2a3 3 0 0 1 0-6V7a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2Z"/>' +
      '<path d="M13 5v2"/>' +
      '<path d="M13 17v2"/>' +
      '<path d="M13 11v2"/>' +
      "</svg>",
    userRound:
      '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<circle cx="12" cy="8" r="5"/>' +
      '<path d="M20 21a8 8 0 0 0-16 0"/>' +
      "</svg>"
  };

  var ITEMS = [
    { id: "hospitals", label: "Hospitals", href: "dashboard.html", icon: ICONS.hospital },
    { id: "doctors", label: "Doctors", href: "doctor.html", icon: ICONS.stethoscope },
    { id: "tokens", label: "Tokens", href: "my-tokens.html", icon: ICONS.ticket },
    { id: "profile", label: "Profile", href: "profile.html", icon: ICONS.userRound }
  ];

  function resolveActiveSection() {
    var path = (window.location.pathname || "").toLowerCase();
    var file = path.split("/").pop() || "dashboard.html";

    if (file === "doctor.html" || file === "token.html") {
      return "doctors";
    }
    if (file === "my-tokens.html") {
      return "tokens";
    }
    if (
      file === "profile.html" ||
      file === "offers.html" ||
      file === "contact.html" ||
      file === "privacy.html" ||
      file === "terms.html" ||
      file === "refund.html" ||
      file === "delete-account.html"
    ) {
      return "profile";
    }
    return "hospitals";
  }

  function injectStyles() {
    if (document.getElementById(STYLE_ID)) return;
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent =
      "body.qarovia-has-bottom-nav {" +
      "  padding-bottom: calc(86px + env(safe-area-inset-bottom, 0px)) !important;" +
      "}" +
      "#" + NAV_ID + ".mobile-bottom-dock {" +
      "  position: fixed !important;" +
      "  bottom: 0 !important;" +
      "  left: 0 !important;" +
      "  right: 0 !important;" +
      "  z-index: 9990 !important;" +
      "  background: rgba(10, 20, 42, 0.96) !important;" +
      "  backdrop-filter: blur(24px) !important;" +
      "  -webkit-backdrop-filter: blur(24px) !important;" +
      "  border-top: 1px solid rgba(34, 50, 84, 0.95) !important;" +
      "  padding: 6px 12px calc(env(safe-area-inset-bottom, 0px) + 8px) 12px !important;" +
      "  box-shadow: 0 -8px 25px rgba(0, 0, 0, 0.5) !important;" +
      "  display: flex !important;" +
      "  justify-content: space-around !important;" +
      "  align-items: center !important;" +
      "  flex-wrap: nowrap !important;" +
      "  width: 100% !important;" +
      "  max-width: 600px !important;" +
      "  margin: 0 auto !important;" +
      "  min-height: calc(64px + env(safe-area-inset-bottom, 0px)) !important;" +
      "  box-sizing: border-box !important;" +
      "}" +
      "#" + NAV_ID + " .dock-item {" +
      "  flex: 1 1 0 !important;" +
      "  display: flex !important;" +
      "  flex-direction: column !important;" +
      "  align-items: center !important;" +
      "  justify-content: center !important;" +
      "  gap: 3px !important;" +
      "  text-decoration: none !important;" +
      "  color: #94a3bd !important;" +
      "  font-family: inherit !important;" +
      "  font-size: 11px !important;" +
      "  font-weight: 700 !important;" +
      "  line-height: 1.2 !important;" +
      "  padding: 6px 8px !important;" +
      "  border-radius: 12px !important;" +
      "  min-width: 0 !important;" +
      "  box-sizing: border-box !important;" +
      "  transition: color 0.18s ease, transform 0.15s ease !important;" +
      "  -webkit-tap-highlight-color: transparent !important;" +
      "}" +
      "#" + NAV_ID + " .dock-item:active {" +
      "  transform: scale(0.92) !important;" +
      "}" +
      "#" + NAV_ID + " .dock-item:focus-visible {" +
      "  outline: 2px solid #38bdf8 !important;" +
      "  outline-offset: 2px !important;" +
      "}" +
      "#" + NAV_ID + " .dock-item.active," +
      "#" + NAV_ID + " .dock-item[aria-current='page'] {" +
      "  color: #38bdf8 !important;" +
      "}" +
      "#" + NAV_ID + " .dock-item .dock-icon {" +
      "  width: 20px !important;" +
      "  height: 20px !important;" +
      "  display: inline-flex !important;" +
      "  align-items: center !important;" +
      "  justify-content: center !important;" +
      "  flex: none !important;" +
      "  color: inherit !important;" +
      "}" +
      "#" + NAV_ID + " .dock-item.active .dock-icon," +
      "#" + NAV_ID + " .dock-item[aria-current='page'] .dock-icon {" +
      "  filter: drop-shadow(0 0 8px rgba(56, 189, 248, 0.55)) !important;" +
      "}" +
      "#" + NAV_ID + " .dock-label {" +
      "  display: block !important;" +
      "  white-space: nowrap !important;" +
      "}" +
      "@media (min-width: 601px) {" +
      "  #" + NAV_ID + ".mobile-bottom-dock {" +
      "    border-left: 1px solid rgba(34, 50, 84, 0.95) !important;" +
      "    border-right: 1px solid rgba(34, 50, 84, 0.95) !important;" +
      "    border-top-left-radius: 16px !important;" +
      "    border-top-right-radius: 16px !important;" +
      "  }" +
      "}" +
      "@media print {" +
      "  #" + NAV_ID + ".mobile-bottom-dock { display: none !important; }" +
      "  body.qarovia-has-bottom-nav { padding-bottom: 0 !important; }" +
      "}";
    (document.head || document.documentElement).appendChild(style);
  }

  function buildNav(activeSection) {
    var nav = document.createElement("nav");
    nav.id = NAV_ID;
    nav.className = "mobile-bottom-dock";
    nav.setAttribute("aria-label", "Patient Navigation");

    ITEMS.forEach(function (item) {
      var link = document.createElement("a");
      link.href = item.href;
      link.className = "dock-item" + (item.id === activeSection ? " active" : "");
      link.setAttribute("data-nav-id", item.id);
      if (item.id === activeSection) {
        link.setAttribute("aria-current", "page");
      }

      var iconSpan = document.createElement("span");
      iconSpan.className = "dock-icon";
      iconSpan.setAttribute("aria-hidden", "true");
      iconSpan.innerHTML = item.icon;

      var labelSpan = document.createElement("span");
      labelSpan.className = "dock-label";
      labelSpan.textContent = item.label;

      link.appendChild(iconSpan);
      link.appendChild(labelSpan);
      nav.appendChild(link);
    });

    return nav;
  }

  function updateActiveState() {
    var nav = document.getElementById(NAV_ID);
    if (!nav) return;
    var activeSection = resolveActiveSection();
    var links = nav.querySelectorAll(".dock-item[data-nav-id]");
    for (var i = 0; i < links.length; i++) {
      var link = links[i];
      var isCurrent = link.getAttribute("data-nav-id") === activeSection;
      link.classList.toggle("active", isCurrent);
      if (isCurrent) {
        link.setAttribute("aria-current", "page");
      } else {
        link.removeAttribute("aria-current");
      }
    }
  }

  function mountSharedBottomNav() {
    if (!isAllowedNavPage()) {
      hideNavOnDisallowedPage();
      return;
    }

    if (document.documentElement) {
      document.documentElement.classList.remove("qarovia-hide-page-nav");
    }

    if (!isNativeMobileApp()) {
      removeBottomNavFromWebsite();
      return;
    }

    if (document.documentElement) {
      document.documentElement.classList.remove(WEB_HIDE_CLASS);
    }
    var webHideStyle = document.getElementById(WEB_HIDE_STYLE_ID);
    if (webHideStyle && webHideStyle.parentNode) {
      webHideStyle.parentNode.removeChild(webHideStyle);
    }

    if (!document.body) return;
    injectStyles();
    document.body.classList.add("qarovia-has-bottom-nav");

    // Remove any legacy per-page bottom navs so only one shared bar exists
    var existingDocks = document.querySelectorAll("nav.mobile-bottom-dock");
    for (var i = 0; i < existingDocks.length; i++) {
      if (existingDocks[i].id !== NAV_ID) {
        existingDocks[i].parentNode.removeChild(existingDocks[i]);
      }
    }

    var activeSection = resolveActiveSection();
    var nav = document.getElementById(NAV_ID);
    if (!nav) {
      nav = buildNav(activeSection);
      document.body.appendChild(nav);
    } else {
      updateActiveState();
    }
  }

  if (!isAllowedNavPage()) {
    hideNavOnDisallowedPage();
  } else if (!isNativeMobileApp()) {
    removeBottomNavFromWebsite();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountSharedBottomNav);
  } else {
    mountSharedBottomNav();
  }

  window.addEventListener("pageshow", function () {
    mountSharedBottomNav();
    updateActiveState();
  });
})();
