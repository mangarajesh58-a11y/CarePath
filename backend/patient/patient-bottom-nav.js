/**
 * Q-Arovia Patient App — Unified Downside (Fixed Bottom) Navigation Bar
 * Renders the exact same 5 dark-pill navigation buttons at the bottom of the screen
 * ONLY on the 4 main patient pages:
 *   1. Hospitals (dashboard.html)
 *   2. Doctors   (doctor.html)
 *   3. Tokens    (my-tokens.html)
 *   4. Offers    (offers.html) [button]
 *   5. Profile   (profile.html)
 * Hidden completely on all other pages; identical position, buttons, and styling across pages.
 */
(function () {
  "use strict";

  var NAV_ID = "qarovia-patient-bottom-nav";
  var STYLE_ID = "qarovia-shared-bottom-nav-styles";
  var TOP_HIDE_STYLE_ID = "qarovia-hide-top-nav-styles";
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

  function resolveActiveSection() {
    var file = getCurrentPageFile();
    if (file === "doctor.html") return "doctors";
    if (file === "my-tokens.html") return "tokens";
    if (file === "profile.html") return "profile";
    if (file === "dashboard.html") return "hospitals";
    return "";
  }

  var ICONS = {
    hospital:
      '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M12 6v4"/>' +
      '<path d="M14 14h-4"/>' +
      '<path d="M14 18h-4"/>' +
      '<path d="M14 8h-4"/>' +
      '<path d="M18 12h2a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2h2"/>' +
      '<path d="M18 22V4a2 2 0 0 0-2-2H8a2 2 0 0 0-2 2v18"/>' +
      "</svg>",
    stethoscope:
      '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M11 2v2"/>' +
      '<path d="M5 2v2"/>' +
      '<path d="M5 3H4a2 2 0 0 0-2 2v4a6 6 0 0 0 12 0V5a2 2 0 0 0-2-2h-1"/>' +
      '<path d="M8 15a6 6 0 0 0 12 0v-3"/>' +
      '<circle cx="20" cy="10" r="2"/>' +
      "</svg>",
    ticket:
      '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M2 9a3 3 0 0 1 0 6v2a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-2a3 3 0 0 1 0-6V7a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2Z"/>' +
      '<path d="M13 5v2"/>' +
      '<path d="M13 17v2"/>' +
      '<path d="M13 11v2"/>' +
      "</svg>",
    gift:
      '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<rect x="3" y="8" width="18" height="4" rx="1"/>' +
      '<path d="M12 8v13"/>' +
      '<path d="M19 12v7a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-7"/>' +
      '<path d="M7.5 8a2.5 2.5 0 0 1 0-5A4.8 8 0 0 1 12 8a4.8 8 0 0 1 4.5-5 2.5 2.5 0 0 1 0 5"/>' +
      "</svg>",
    user:
      '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/>' +
      '<circle cx="12" cy="7" r="4"/>' +
      "</svg>"
  };

  var ITEMS = [
    { id: "hospitals", label: "Hospitals", href: "dashboard.html", icon: ICONS.hospital },
    { id: "doctors", label: "Doctors", href: "doctor.html", icon: ICONS.stethoscope },
    { id: "tokens", label: "Tokens", href: "my-tokens.html", icon: ICONS.ticket },
    { id: "offers", label: "Offers", href: "offers.html", icon: ICONS.gift },
    { id: "profile", label: "Profile", href: "profile.html", icon: ICONS.user }
  ];

  function suppressTopNavEverywhere() {
    if (!document.getElementById(TOP_HIDE_STYLE_ID)) {
      var st = document.createElement("style");
      st.id = TOP_HIDE_STYLE_ID;
      st.textContent =
        "header.topbar .desktop-top-nav," +
        ".desktop-top-nav," +
        "nav.mobile-bottom-dock:not(#" + NAV_ID + ") {" +
        "  display: none !important;" +
        "}";
      (document.head || document.documentElement).appendChild(st);
    }
    if (document.body) {
      var topNavs = document.querySelectorAll("header.topbar .desktop-top-nav");
      for (var i = 0; i < topNavs.length; i++) {
        if (topNavs[i].parentNode) topNavs[i].parentNode.removeChild(topNavs[i]);
      }
      var legacyDocks = document.querySelectorAll("nav.mobile-bottom-dock");
      for (var j = 0; j < legacyDocks.length; j++) {
        if (legacyDocks[j].id !== NAV_ID && legacyDocks[j].parentNode) {
          legacyDocks[j].parentNode.removeChild(legacyDocks[j]);
        }
      }
    }
  }

  function removeNavCompletely() {
    suppressTopNavEverywhere();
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
  }

  function injectDownsideStyles() {
    if (document.getElementById(STYLE_ID)) return;
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent =
      "body.qarovia-has-bottom-nav {" +
      "  padding-bottom: calc(82px + env(safe-area-inset-bottom, 0px)) !important;" +
      "}" +
      "#" + NAV_ID + ".qarovia-downside-nav {" +
      "  position: fixed !important;" +
      "  bottom: 0 !important;" +
      "  left: 0 !important;" +
      "  right: 0 !important;" +
      "  z-index: 9995 !important;" +
      "  background: rgba(10, 20, 42, 0.98) !important;" +
      "  backdrop-filter: blur(20px) !important;" +
      "  -webkit-backdrop-filter: blur(20px) !important;" +
      "  border-top: 1px solid rgba(56, 189, 248, 0.16) !important;" +
      "  padding: 8px 12px calc(env(safe-area-inset-bottom, 0px) + 8px) 12px !important;" +
      "  box-shadow: 0 -8px 28px rgba(2, 6, 23, 0.45) !important;" +
      "  display: flex !important;" +
      "  justify-content: center !important;" +
      "  align-items: center !important;" +
      "  width: 100% !important;" +
      "  box-sizing: border-box !important;" +
      "}" +
      "#" + NAV_ID + " .q-nav-track {" +
      "  display: flex !important;" +
      "  align-items: center !important;" +
      "  justify-content: center !important;" +
      "  gap: 8px !important;" +
      "  width: 100% !important;" +
      "  max-width: 720px !important;" +
      "  margin: 0 auto !important;" +
      "  flex-wrap: nowrap !important;" +
      "}" +
      "#" + NAV_ID + " .q-nav-pill {" +
      "  flex: 1 1 0 !important;" +
      "  display: inline-flex !important;" +
      "  flex-direction: row !important;" +
      "  align-items: center !important;" +
      "  justify-content: center !important;" +
      "  gap: 6px !important;" +
      "  padding: 9px 12px !important;" +
      "  border-radius: 14px !important;" +
      "  color: #cbd5e1 !important;" +
      "  text-decoration: none !important;" +
      "  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif !important;" +
      "  font-size: 13px !important;" +
      "  font-weight: 700 !important;" +
      "  line-height: 1.1 !important;" +
      "  border: 1px solid rgba(255, 255, 255, 0.08) !important;" +
      "  background: rgba(17, 26, 48, 0.88) !important;" +
      "  white-space: nowrap !important;" +
      "  min-width: 0 !important;" +
      "  box-sizing: border-box !important;" +
      "  transition: background 0.18s ease, color 0.18s ease, border-color 0.18s ease, box-shadow 0.18s ease !important;" +
      "  -webkit-tap-highlight-color: transparent !important;" +
      "}" +
      "#" + NAV_ID + " .q-nav-pill:hover {" +
      "  color: #ffffff !important;" +
      "  background: rgba(30, 41, 75, 0.95) !important;" +
      "  border-color: rgba(148, 163, 184, 0.25) !important;" +
      "}" +
      "#" + NAV_ID + " .q-nav-pill.active," +
      "#" + NAV_ID + " .q-nav-pill[aria-current='page'] {" +
      "  color: #38bdf8 !important;" +
      "  background: rgba(12, 39, 68, 0.92) !important;" +
      "  border-color: rgba(56, 189, 248, 0.65) !important;" +
      "  box-shadow: 0 0 14px rgba(56, 189, 248, 0.24) !important;" +
      "}" +
      "#" + NAV_ID + " .q-nav-icon {" +
      "  display: inline-flex !important;" +
      "  align-items: center !important;" +
      "  justify-content: center !important;" +
      "  flex: none !important;" +
      "  color: inherit !important;" +
      "}" +
      "#" + NAV_ID + " .q-nav-label {" +
      "  display: inline-block !important;" +
      "  overflow: hidden !important;" +
      "  text-overflow: ellipsis !important;" +
      "}" +
      "@media (max-width: 520px) {" +
      "  #" + NAV_ID + ".qarovia-downside-nav { padding: 7px 6px calc(env(safe-area-inset-bottom, 0px) + 7px) 6px !important; }" +
      "  #" + NAV_ID + " .q-nav-track { gap: 4px !important; }" +
      "  #" + NAV_ID + " .q-nav-pill { padding: 8px 4px !important; font-size: 11px !important; gap: 3px !important; border-radius: 11px !important; }" +
      "  #" + NAV_ID + " .q-nav-icon svg { width: 14px !important; height: 14px !important; }" +
      "}" +
      "@media print {" +
      "  #" + NAV_ID + ".qarovia-downside-nav { display: none !important; }" +
      "  body.qarovia-has-bottom-nav { padding-bottom: 0 !important; }" +
      "}";
    (document.head || document.documentElement).appendChild(style);
  }

  function buildNav(activeSection) {
    var nav = document.createElement("nav");
    nav.id = NAV_ID;
    nav.className = "qarovia-downside-nav";
    nav.setAttribute("aria-label", "Patient Navigation");

    var track = document.createElement("div");
    track.className = "q-nav-track";

    ITEMS.forEach(function (item) {
      var link = document.createElement("a");
      link.href = item.href;
      link.className = "q-nav-pill" + (item.id === activeSection ? " active" : "");
      link.setAttribute("data-nav-id", item.id);
      if (item.id === activeSection) {
        link.setAttribute("aria-current", "page");
      }

      var iconSpan = document.createElement("span");
      iconSpan.className = "q-nav-icon";
      iconSpan.setAttribute("aria-hidden", "true");
      iconSpan.innerHTML = item.icon;

      var labelSpan = document.createElement("span");
      labelSpan.className = "q-nav-label";
      labelSpan.textContent = item.label;

      link.appendChild(iconSpan);
      link.appendChild(labelSpan);
      track.appendChild(link);
    });

    nav.appendChild(track);
    return nav;
  }

  function updateActiveState() {
    var nav = document.getElementById(NAV_ID);
    if (!nav) return;
    var activeSection = resolveActiveSection();
    var links = nav.querySelectorAll(".q-nav-pill[data-nav-id]");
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

  function mountDownsideNav() {
    suppressTopNavEverywhere();
    if (!isAllowedNavPage()) {
      removeNavCompletely();
      return;
    }
    if (!document.body) return;

    injectDownsideStyles();
    document.body.classList.add("qarovia-has-bottom-nav");

    var activeSection = resolveActiveSection();
    var nav = document.getElementById(NAV_ID);
    if (!nav) {
      nav = buildNav(activeSection);
      document.body.appendChild(nav);
    } else {
      updateActiveState();
    }
  }

  suppressTopNavEverywhere();
  if (!isAllowedNavPage()) {
    removeNavCompletely();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountDownsideNav);
  } else {
    mountDownsideNav();
  }

  window.addEventListener("pageshow", function () {
    mountDownsideNav();
    updateActiveState();
  });
})();
