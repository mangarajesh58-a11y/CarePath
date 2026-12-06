/**
 * Q-Arovia Hospital App — Shared Permanent Bottom Navigation
 * Single reusable 4-tab navigation bar across all hospital app pages:
 *   1. Home     (house icon)      -> dashboard.html
 *   2. Queue    (ticket icon)     -> token-queue.html
 *   3. Patients (users icon)      -> patients.html
 *   4. Profile  (user-round icon) -> profile.html
 */
(function () {
  "use strict";

  var NAV_ID = "qarovia-hospital-bottom-nav";
  var STYLE_ID = "qarovia-hospital-shared-bottom-nav-styles";

  var ICONS = {
    house:
      '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8"/>' +
      '<path d="M3 10a2 2 0 0 1 .709-1.528l7-5.999a2 2 0 0 1 2.582 0l7 5.999A2 2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>' +
      "</svg>",
    ticket:
      '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M2 9a3 3 0 0 1 0 6v2a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-2a3 3 0 0 1 0-6V7a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2Z"/>' +
      '<path d="M13 5v2"/>' +
      '<path d="M13 17v2"/>' +
      '<path d="M13 11v2"/>' +
      "</svg>",
    users:
      '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/>' +
      '<circle cx="9" cy="7" r="4"/>' +
      '<path d="M22 21v-2a4 4 0 0 0-3-3.87"/>' +
      '<path d="M16 3.13a4 4 0 0 1 0 7.75"/>' +
      "</svg>",
    userRound:
      '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<circle cx="12" cy="8" r="5"/>' +
      '<path d="M20 21a8 8 0 0 0-16 0"/>' +
      "</svg>"
  };

  var ITEMS = [
    { id: "home", label: "Home", href: "dashboard.html", icon: ICONS.house },
    { id: "queue", label: "Queue", href: "token-queue.html", icon: ICONS.ticket },
    { id: "patients", label: "Patients", href: "patients.html", icon: ICONS.users },
    { id: "profile", label: "Profile", href: "profile.html", icon: ICONS.userRound }
  ];

  function resolveActiveSection() {
    var path = (window.location.pathname || "").toLowerCase();
    var file = path.split("/").pop() || "dashboard.html";

    if (file === "token-queue.html") {
      return "queue";
    }
    if (file === "patients.html") {
      return "patients";
    }
    if (
      file === "profile.html" ||
      file === "doctors.html" ||
      file === "offers.html" ||
      file === "ads.html"
    ) {
      return "profile";
    }
    return "home";
  }

  function injectStyles() {
    if (document.getElementById(STYLE_ID)) return;
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent =
      "body.qarovia-has-hospital-bottom-nav {" +
      "  padding-bottom: calc(86px + env(safe-area-inset-bottom, 0px)) !important;" +
      "}" +
      "#" + NAV_ID + ".mobile-bottom-dock {" +
      "  position: fixed !important;" +
      "  bottom: 0 !important;" +
      "  left: 0 !important;" +
      "  right: 0 !important;" +
      "  z-index: 9990 !important;" +
      "  background: rgba(255, 255, 255, 0.96) !important;" +
      "  backdrop-filter: blur(20px) !important;" +
      "  -webkit-backdrop-filter: blur(20px) !important;" +
      "  border-top: 1px solid rgba(226, 232, 240, 0.95) !important;" +
      "  padding: 6px max(12px, env(safe-area-inset-right, 0px)) calc(env(safe-area-inset-bottom, 0px) + 8px) max(12px, env(safe-area-inset-left, 0px)) !important;" +
      "  box-shadow: 0 -4px 20px rgba(15, 23, 42, 0.08) !important;" +
      "  display: flex !important;" +
      "  justify-content: space-around !important;" +
      "  align-items: center !important;" +
      "  flex-wrap: nowrap !important;" +
      "  width: 100% !important;" +
      "  max-width: 640px !important;" +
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
      "  color: #64748b !important;" +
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
      "  outline: 2px solid #0284c7 !important;" +
      "  outline-offset: 2px !important;" +
      "}" +
      "#" + NAV_ID + " .dock-item.active," +
      "#" + NAV_ID + " .dock-item[aria-current='page'] {" +
      "  color: #0284c7 !important;" +
      "}" +
      "#" + NAV_ID + " .dock-item .dock-icon {" +
      "  width: 20px !important;" +
      "  height: 20px !important;" +
      "  display: inline-flex !important;" +
      "  align-items: center !important;" +
      "  justify-content: center !important;" +
      "  flex: none !important;" +
      "  color: inherit !important;" +
      "  transform: none !important;" +
      "}" +
      "#" + NAV_ID + " .dock-label {" +
      "  display: block !important;" +
      "  white-space: nowrap !important;" +
      "}" +
      "@media (min-width: 641px) {" +
      "  #" + NAV_ID + ".mobile-bottom-dock {" +
      "    border-left: 1px solid rgba(226, 232, 240, 0.95) !important;" +
      "    border-right: 1px solid rgba(226, 232, 240, 0.95) !important;" +
      "    border-top-left-radius: 18px !important;" +
      "    border-top-right-radius: 18px !important;" +
      "  }" +
      "}" +
      "@media print {" +
      "  #" + NAV_ID + ".mobile-bottom-dock { display: none !important; }" +
      "  body.qarovia-has-hospital-bottom-nav { padding-bottom: 0 !important; }" +
      "}";
    (document.head || document.documentElement).appendChild(style);
  }

  function buildNav(activeSection) {
    var nav = document.createElement("nav");
    nav.id = NAV_ID;
    nav.className = "mobile-bottom-dock";
    nav.setAttribute("aria-label", "Hospital Navigation");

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
    if (!document.body) return;
    injectStyles();
    document.body.classList.add("qarovia-has-hospital-bottom-nav");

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

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountSharedBottomNav);
  } else {
    mountSharedBottomNav();
  }

  window.addEventListener("pageshow", mountSharedBottomNav);
  window.addEventListener("popstate", updateActiveState);
  window.addEventListener("hashchange", updateActiveState);
})();
