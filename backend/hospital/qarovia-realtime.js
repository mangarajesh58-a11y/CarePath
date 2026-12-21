/**
 * Q-Arovia Real-Time & Unified Data Synchronization Engine
 * Multi-party low-latency WebSocket communication between
 * Patients, Hospitals, and Admins across Website, Android, and iOS.
 * Enforces standardized Event Taxonomy, Single-Use Ticket Authentication,
 * Exponential Backoff with Jitter, and Database-backed Catchup & REST Fallback.
 */
(function (global) {
  "use strict";

  class QAroviaRealtimeClient {
    constructor() {
      this.ws = null;
      this.reconnectAttempts = 0;
      this.maxReconnectDelay = 30000;
      this.reconnectTimer = null;
      this.heartbeatTimer = null;
      this.restPollingTimer = null;
      this.options = null;
      this.listeners = new Set();
      this.isConnected = false;
      this.status = "disconnected";
      this.lastHeartbeatAck = Date.now();
      this.lastEventId = 0;
      this.isCatchingUp = false;
      this.authFailed = false;
      this.isDestroyed = false;
      this._bindLifecycleHooks();
    }

    getBaseHttpUrl() {
      const isLocal =
        typeof window !== "undefined" &&
        (window.location.hostname === "127.0.0.1" ||
         window.location.hostname === "localhost");
      return isLocal ? "http://127.0.0.1:8000" : "https://carepath-3q9q.onrender.com";
    }

    getBaseWsUrl() {
      const isLocal =
        typeof window !== "undefined" &&
        (window.location.hostname === "127.0.0.1" ||
         window.location.hostname === "localhost");
      const wsProtocol = (typeof window !== "undefined" && window.location.protocol === "https:")
        ? "wss:"
        : (isLocal ? "ws:" : "wss:");
      const wsHost = isLocal ? "127.0.0.1:8000" : "carepath-3q9q.onrender.com";
      return `${wsProtocol}//${wsHost}`;
    }

    _getStoredToken(role) {
      if (typeof localStorage === "undefined") return "";
      try {
        if (role === "patient") {
          return localStorage.getItem("patientToken") ||
                 localStorage.getItem("patient_token") ||
                 localStorage.getItem("token") || "";
        } else if (role === "hospital") {
          return localStorage.getItem("hospitalToken") ||
                 localStorage.getItem("hospital_token") ||
                 localStorage.getItem("token") || "";
        } else if (role === "admin") {
          return localStorage.getItem("adminToken") ||
                 localStorage.getItem("admin_token") ||
                 localStorage.getItem("token") || "";
        }
        return localStorage.getItem("token") ||
               localStorage.getItem("patientToken") ||
               localStorage.getItem("hospitalToken") ||
               localStorage.getItem("adminToken") || "";
      } catch (e) {
        return "";
      }
    }

    _setStatus(newStatus, detail = {}) {
      this.status = newStatus;
      this.isConnected = (newStatus === "connected");
      if (typeof this.options?.onStatusChange === "function") {
        try { this.options.onStatusChange(newStatus, detail); } catch (e) {}
      }
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("qarovia:status", {
          detail: Object.assign({ status: newStatus }, detail)
        }));
      }
    }

    async _negotiateTicket(token, branchId = null) {
      if (!token) return null;
      try {
        let ticketUrl = `${this.getBaseHttpUrl()}/ws/ticket`;
        if (branchId) {
          ticketUrl += `?branch_id=${encodeURIComponent(String(branchId))}`;
        }
        const res = await fetch(ticketUrl, {
          method: "POST",
          headers: {
            "Authorization": `Bearer ${token}`,
            "Content-Type": "application/json"
          }
        });
        if (res.ok) {
          const data = await res.json();
          if (data && data.ticket) {
            return { ticket: data.ticket, branchId: data.branch_id ?? null };
          }
        } else if (res.status === 401 || res.status === 403 || res.status === 404) {
          return { rejected: true, status: res.status };
        }
      } catch (err) {
        console.warn("[Q-Arovia Realtime] Ticket negotiation network error, falling back to direct auth:", err);
      }
      return null;
    }

    async connect(options = {}) {
      this.isDestroyed = false;
      this.authFailed = false;

      // Merge options
      this.options = Object.assign({}, this.options, options);
      const role = this.options.role || "patient";

      // Auto-resolve token if not explicitly provided
      if (!this.options.token) {
        const discoveredToken = this._getStoredToken(role);
        if (discoveredToken) {
          this.options.token = discoveredToken;
        }
      }

      // Auto-resolve phone for patient if missing
      if (role === "patient" && !this.options.phone) {
        try {
          if (typeof getActivePatientPhone === "function") {
            const p = getActivePatientPhone();
            if (p) this.options.phone = p.replace(/[^0-9]/g, "").slice(-10);
          } else if (typeof localStorage !== "undefined") {
            const p = localStorage.getItem("patientPhone") || localStorage.getItem("phone");
            if (p) this.options.phone = p.replace(/[^0-9]/g, "").slice(-10);
          }
        } catch (e) {}
      }

      // Auto-resolve hospitalId for hospital if missing
      if ((role === "hospital" || role === "display") && !this.options.hospitalId) {
        try {
          if (typeof localStorage !== "undefined") {
            const hid = localStorage.getItem("hospitalId") || localStorage.getItem("hospital_id");
            if (hid) this.options.hospitalId = hid;
          }
        } catch (e) {}
      }

      // Check if connection parameters changed (e.g., branch switcher changed branchId); reconnect cleanly if so
      const nextBranchId = this.options.branchId || this.options.branch_id || null;
      const prevBranchId = this._connectedBranchId || null;
      if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
        if (String(nextBranchId || "") === String(prevBranchId || "") && String(this._connectedHospitalId || "") === String(this.options.hospitalId || "")) {
          return;
        }
        try { this.ws.close(1000, "Switching branch context"); } catch (_) {}
        this.ws = null;
      }
      this._connectedBranchId = nextBranchId;
      this._connectedHospitalId = this.options.hospitalId || null;

      // Clear any pending reconnect timers
      if (this.reconnectTimer) {
        clearTimeout(this.reconnectTimer);
        this.reconnectTimer = null;
      }

      this._setStatus(this.reconnectAttempts > 0 ? "reconnecting" : "connecting");

      // Attempt secure single-use ticket acquisition
      let ticket = null;
      const requestedBranchId = this.options.branchId || this.options.branch_id || null;
      if (this.options.token) {
        let ticketInfo = await this._negotiateTicket(this.options.token, requestedBranchId);
        if (ticketInfo && ticketInfo.rejected && ticketInfo.status === 401) {
          const freshToken = this._getStoredToken(role);
          if (freshToken && freshToken !== this.options.token) {
            this.options.token = freshToken;
            ticketInfo = await this._negotiateTicket(freshToken, requestedBranchId);
          }
        }
        if (ticketInfo && ticketInfo.rejected) {
          const isExpiredToken = ticketInfo.status === 401;
          const reason = isExpiredToken ? "Invalid or expired authentication token" : "Unauthorized branch access";
          const code = isExpiredToken ? 4001 : 4403;
          console.warn(`[Q-Arovia Realtime] WebSocket ticket rejected (HTTP ${ticketInfo.status}): ${reason}.`);
          this.authFailed = true;
          this._stopRestPolling();
          this._setStatus("disconnected", { code, reason, status: ticketInfo.status });
          if (typeof window !== "undefined") {
            window.dispatchEvent(new CustomEvent("qarovia:auth_failed", { detail: { code, reason, status: ticketInfo.status } }));
          }
          return;
        }
        if (ticketInfo && ticketInfo.ticket) {
          ticket = ticketInfo.ticket;
          if (ticketInfo.branchId) {
            this.options.branchId = ticketInfo.branchId;
          }
        }
      }

      const params = new URLSearchParams();
      if (ticket) {
        params.set("ticket", ticket);
      } else if (this.options.token) {
        params.set("token", this.options.token);
      }

      if (role) params.set("role", role);
      if (this.options.phone) params.set("phone", this.options.phone);
      if (this.options.hospitalId) params.set("hospital_id", String(this.options.hospitalId));
      const effectiveBranchId = this.options.branchId || this.options.branch_id || null;
      if (effectiveBranchId) params.set("branch_id", String(effectiveBranchId));

      const wsUrl = `${this.getBaseWsUrl()}/ws/messages?${params.toString()}`;
      console.log(`[Q-Arovia Realtime] Connecting to ${this.getBaseWsUrl()}/ws/messages (${role})...`);

      try {
        this.ws = new WebSocket(wsUrl);

        this.ws.onopen = async () => {
          console.log(`[Q-Arovia Realtime] Connected successfully (${role})`);
          this._setStatus("connected", { role });
          this.reconnectAttempts = 0;
          this.authFailed = false;
          this._stopRestPolling();
          this._startHeartbeat();

          if (typeof window !== "undefined") {
            window.dispatchEvent(new CustomEvent("qarovia:connected", { detail: { role } }));
            window.dispatchEvent(new CustomEvent("qarovia:sync", { detail: { reason: "connected" } }));
          }

          // Trigger database-backed catchup for any missed events while disconnected
          await this.catchup();
        };

        this.ws.onmessage = (event) => {
          try {
            const data = JSON.parse(event.data);
            if (data.type === "pong") {
              this.lastHeartbeatAck = Date.now();
              return;
            }
            this._handleIncomingMessage(data);
          } catch (err) {
            console.warn("[Q-Arovia Realtime] Frame parsing failed:", err);
          }
        };

        this.ws.onerror = (err) => {
          console.warn("[Q-Arovia Realtime] WebSocket connection error:", err);
        };

        this.ws.onclose = (event) => {
          this._setStatus("disconnected", { code: event.code, reason: event.reason });
          this._stopHeartbeat();

          // Auth failure detection (4403: Forbidden, 4001: Unauthorized, 1008: Policy Violation)
          const isAuthFailure = (event.code === 4403 || event.code === 4001 || event.code === 1008);

          if (isAuthFailure) {
            console.warn(`[Q-Arovia Realtime] WebSocket authentication rejected (code: ${event.code}, reason: ${event.reason || 'Unauthorized'}).`);

            // Check if user has re-authenticated in storage with a fresh token
            const freshToken = this._getStoredToken(role);
            if (freshToken && freshToken !== this.options?.token) {
              console.log("[Q-Arovia Realtime] Found fresh token in storage, retrying with new token...");
              this.options.token = freshToken;
              this.reconnectAttempts = 0;
              this._scheduleReconnect();
              return;
            }

            this.authFailed = true;
            this._stopRestPolling();
            if (typeof window !== "undefined") {
              window.dispatchEvent(new CustomEvent("qarovia:auth_failed", { detail: { code: event.code, reason: event.reason } }));
            }
            // Only unauthenticated public channels (e.g. display screens) should poll without a token
            if (!this.options?.token) {
              this._startRestPolling();
            }
            return;
          }

          console.log(`[Q-Arovia Realtime] Disconnected (code: ${event.code}). Auto-reconnecting...`);
          if (typeof window !== "undefined") {
            window.dispatchEvent(new CustomEvent("qarovia:disconnected", { detail: { code: event.code } }));
          }
          this._scheduleReconnect();
        };
      } catch (err) {
        console.warn("[Q-Arovia Realtime] Connection initiation error:", err);
        this._setStatus("disconnected", { error: err });
        this._scheduleReconnect();
      }
    }

    _handleIncomingMessage(data) {
      if (!data) return;

      if (data.event_id) {
        const idNum = Number(data.event_id);
        if (!isNaN(idNum) && idNum > this.lastEventId) {
          this.lastEventId = idNum;
        }
      }

      console.log("[Q-Arovia Realtime] Message received:", data.event || data.type);
      this.listeners.forEach((fn) => {
        try {
          fn(data);
        } catch (e) {
          console.error("[Q-Arovia Realtime] Listener error:", e);
        }
      });

      if (typeof this.options?.onMessage === "function") {
        try { this.options.onMessage(data); } catch (e) {}
      }

      // Dispatch events for UI reactivity
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("qarovia:realtime", { detail: data }));
        if (data.type) {
          window.dispatchEvent(new CustomEvent(`qarovia:${data.type}`, { detail: data }));
        }
        if (data.type && data.action) {
          window.dispatchEvent(new CustomEvent(`qarovia:${data.type}:${data.action}`, { detail: data }));
        }
        if (data.event) {
          window.dispatchEvent(new CustomEvent(`qarovia:${data.event}`, { detail: data }));
        }
      }
    }

    async catchup() {
      if (this.isCatchingUp || this.isDestroyed) return;
      this.isCatchingUp = true;
      try {
        const role = this.options?.role || "all";
        let channelType = role;
        let targetId = null;
        if (role === "hospital") {
          targetId = this.options?.hospitalId;
        } else if (role === "public_display" || role === "display") {
          channelType = "hospital";
          targetId = this.options?.hospitalId;
        } else if (role === "patient") {
          targetId = this.options?.phone;
        }

        let url = `${this.getBaseHttpUrl()}/ws/events/sync?since_id=${this.lastEventId || 0}&limit=100`;
        if (channelType && channelType !== "all") {
          url += `&channel_type=${encodeURIComponent(channelType)}`;
        }
        if (targetId) {
          url += `&target_id=${encodeURIComponent(targetId)}`;
        }
        const catchupBranchId = this.options?.branchId || this.options?.branch_id;
        if (catchupBranchId) {
          url += `&branch_id=${encodeURIComponent(String(catchupBranchId))}`;
        }

        const headers = {};
        const activeToken = this.options?.token || this._getStoredToken(role);
        if (activeToken) {
          headers["Authorization"] = `Bearer ${activeToken}`;
        }

        const credentialsMode = (typeof window !== "undefined" && window.location.protocol === "file:") ? "omit" : "same-origin";
        const res = await fetch(url, { headers, credentials: credentialsMode });
        if ((res.status === 401 || res.status === 403) && activeToken) {
          const code = res.status === 401 ? 4001 : 4403;
          const reason = res.status === 401 ? "Invalid or expired authentication token" : "Unauthorized catchup sync";
          console.warn(`[Q-Arovia Realtime] Catchup sync rejected (HTTP ${res.status}). Stopping realtime polling.`);
          this.authFailed = true;
          this._stopRestPolling();
          this._setStatus("disconnected", { code, reason, status: res.status });
          if (typeof window !== "undefined") {
            window.dispatchEvent(new CustomEvent("qarovia:auth_failed", { detail: { code, reason, status: res.status } }));
          }
          return;
        }
        if (res.ok) {
          const body = await res.json();
          const events = body.events || [];
          for (const ev of events) {
            if (ev.payload) {
              const p = ev.payload;
              if (ev.id) p.event_id = ev.id;
              this._handleIncomingMessage(p);
            }
            if (ev.id && ev.id > this.lastEventId) {
              this.lastEventId = ev.id;
            }
          }
          if (body.latest_id && body.latest_id > this.lastEventId) {
            this.lastEventId = body.latest_id;
          }
        }
      } catch (e) {
        console.warn("[Q-Arovia Realtime] Catchup sync failed:", e);
      } finally {
        this.isCatchingUp = false;
        if (typeof window !== "undefined") {
          window.dispatchEvent(new CustomEvent("qarovia:sync_complete"));
        }
      }
    }

    _startRestPolling() {
      if (this.restPollingTimer || this.isConnected || this.isDestroyed) return;
      // Background REST sync every 12 seconds when WebSocket is not connected
      this.restPollingTimer = setInterval(async () => {
        if (this.isConnected) {
          this._stopRestPolling();
          return;
        }
        try {
          await this.catchup();
        } catch (e) {}
      }, 12000);
    }

    _stopRestPolling() {
      if (this.restPollingTimer) {
        clearInterval(this.restPollingTimer);
        this.restPollingTimer = null;
      }
    }

    _bindLifecycleHooks() {
      if (typeof window === "undefined" || typeof document === "undefined") return;

      const triggerResume = async () => {
        if (!this.isConnected && this.options && !this.isDestroyed && !this.authFailed) {
          console.log("[Q-Arovia Realtime] App resumed/visible, reconnecting WebSocket...");
          this.connect(this.options);
        } else if (this.isConnected) {
          await this.catchup();
        }
        window.dispatchEvent(new CustomEvent("qarovia:resume"));
        window.dispatchEvent(new CustomEvent("qarovia:sync", { detail: { reason: "resume" } }));
      };

      document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible") {
          triggerResume();
        }
      });

      window.addEventListener("focus", triggerResume);
      window.addEventListener("online", () => {
        console.log("[Q-Arovia Realtime] Network online, initiating immediate sync...");
        this._setStatus("reconnecting", { reason: "online" });
        triggerResume();
      });
      window.addEventListener("offline", () => {
        this._setStatus("offline");
      });
      window.addEventListener("pageshow", (e) => {
        if (e.persisted) {
          triggerResume();
        }
      });
    }

    _startHeartbeat() {
      this._stopHeartbeat();
      this.heartbeatTimer = setInterval(() => {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
          this.ws.send(JSON.stringify({ type: "ping" }));
        }
      }, 25000);
    }

    _stopHeartbeat() {
      if (this.heartbeatTimer) {
        clearInterval(this.heartbeatTimer);
        this.heartbeatTimer = null;
      }
    }

    _scheduleReconnect() {
      if (this.isDestroyed || this.authFailed) return;
      if (this.reconnectTimer) {
        clearTimeout(this.reconnectTimer);
        this.reconnectTimer = null;
      }

      this.reconnectAttempts++;
      // Exponential backoff base 1.5, capped at 30 seconds
      const baseDelay = Math.min(1000 * Math.pow(1.5, this.reconnectAttempts - 1), this.maxReconnectDelay);
      // Random jitter 0 - 1000ms
      const jitter = Math.floor(Math.random() * 1000);
      const delay = Math.round(baseDelay + jitter);

      this._setStatus("reconnecting", { attempt: this.reconnectAttempts, delay });
      this._startRestPolling();

      this.reconnectTimer = setTimeout(() => {
        if (!this.isConnected && this.options && !this.isDestroyed && !this.authFailed) {
          this.connect(this.options);
        }
      }, delay);
    }

    on(listener) {
      if (typeof listener === "function") {
        this.listeners.add(listener);
        return () => this.listeners.delete(listener);
      }
      return () => {};
    }

    send(data) {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify(data));
        return true;
      }
      return false;
    }

    disconnect(permanent = false) {
      if (permanent) {
        this.isDestroyed = true;
        this.options = null;
      }
      if (this.reconnectTimer) {
        clearTimeout(this.reconnectTimer);
        this.reconnectTimer = null;
      }
      this._stopHeartbeat();
      this._stopRestPolling();
      if (this.ws) {
        try {
          this.ws.onclose = null;
          this.ws.close();
        } catch (e) {}
        this.ws = null;
      }
      this._setStatus("disconnected", { permanent });
    }
  }

  global.QAroviaRealtime = new QAroviaRealtimeClient();
})(typeof window !== "undefined" ? window : this);
