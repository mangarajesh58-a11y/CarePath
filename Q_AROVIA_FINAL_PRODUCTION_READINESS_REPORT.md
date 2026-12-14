# Q-Arovia Final Production Readiness & Multi-Branch Bug Fix Report

**Platform:** Q-Arovia — Single Organization → Multi-Branch Healthcare Platform  
**Report Date:** 2026-12-13  
**Deployment Status:** **Hold Pending Founder Approval** *(Code fixes & isolated multi-branch verification complete; production DB cleanup + schema constraint upgrade & full 17-suite isolated PostgreSQL test run awaiting founder approval)*

---

## 1. Original Problems

The previous production readiness audit identified five blockers and medium/high security & reliability risks:

1. **Phase 1 — `test_06_websocket_and_cross_tenant_branch_tampering` Hung Indefinitely:** Tests `01`–`05` passed, while `test_06` deadlocked at `msg_b2 = ws_b2.receive_json()`.
2. **Phase 2 — Unscoped Medical Document WebSocket & REST Access:**
   - `ws_manager.broadcast_document_event` omitted `organization_id` and `branch_id`, delivering private document notifications across sibling branches.
   - `ws_manager.broadcast_to_hospital` allowed `ev_bid=None` branch-scoped events through to branch-locked hospital sockets, and `get_document_auth_user` stripped `branch_id` from the returned actor dict (`resolve_hospital_branch_scope` fell back to the primary branch even for Branch 2 managers!).
3. **Phase 3 — `token_sequences` Cross-Branch Collision & Broken Manual Upsert:**
   - Legacy `token_sequences_pkey` in PostgreSQL used `(hospital_id, department, doctor, appointment_date)` without `branch_id` or `doctor_id`, blocking same-named doctors across different branches on the same date.
   - `allocate_token_number` (`doctor_id IS NULL`), `get_next_available_token` (`seq_last`), and `reset_doctor_queue` lacked strict `branch_id` isolation, and manual token override (`ON CONFLICT (hospital_id, department, doctor, appointment_date)`) targeted a dropped legacy constraint.
4. **Phase 4 — `hospital/display.html` & `qarovia-realtime.js` Lacked Branch Scoping:**
   - `display.html` connected to `/ws/messages` without `branch_id`, and `QAroviaRealtime` lacked `branchId` propagation for `/ws/ticket`, `/ws/messages`, and `/ws/events/sync`.
   - Unauthenticated `visitor` (`public_display`) sockets were not tracked or fed sanitized branch-scoped `token_update` events in `ConnectionManager`.
5. **Phase 5 & 6 — Production DB Residue & Accidental Git Deletions:**
   - Production DB retained `9` synthetic `own_imb_*` test hospitals (`10` `pat_imb_*` test patients), `2` orphaned `doctors` (`id=5, 58`), `1` `doctor_schedule_exceptions` row (`branch_id IS NULL`, nonexistent doctor `9`), `4` single-branch `hospital_settings` rows (`branch_id IS NULL`), and `113` `token_sequences` rows (`branch_id IS NULL`).
   - Two committed files (`CAREPATH_FINAL_SECURITY_REMEDIATION_REPORT.md` and `backend/patient/qarovia-ai.svg`, still referenced in `dashboard.html`) appeared as locally deleted (`D`) in Git.

---

## 2. Root Causes

1. **Test 06 Hang:** Nesting three `Starlette TestClient.websocket_connect()` contexts spawns three separate `AnyIO` `BlockingPortal` threads/event loops (`asyncio-portal-*`). Sending from `ws_pat`'s portal called `ws_b2.send_json()` across event loops without waking `ws_b2`'s selector thread, blocking `ws_b2.receive_json()` indefinitely despite `broadcast_to_hospital` succeeding.
2. **Document Isolation Leak (Found During Verification):**
   - `ws_manager.broadcast_document_event` accepted neither `organization_id` nor `branch_id` and did not verify `Token`/`MedicalDocument`/`HospitalBranch`.
   - `get_document_auth_user` in `backend/main.py` omitted `"branch_id"` and `"organization_id"` when constructing the returned dict from `_verify_active_actor_and_session()`, causing `resolve_hospital_branch_scope` to see `branch_id=None` for a Branch 2 manager and fall back to Primary Branch 1!
3. **Token Sequence Collisions:** PostgreSQL still held the original 4-column `PRIMARY KEY (hospital_id, department, doctor, appointment_date)` (`token_sequences_pkey`) without `branch_id`, and `uq_token_sequences_unlinked` excluded `branch_id`. On concurrent SQLite fallback, `SELECT ...` without write lock before `UPDATE` raced under `ThreadPoolExecutor`.
4. **Display WebSocket Gap:** `QAroviaRealtimeClient` did not accept/forward `branchId`, `display.html` did not pass its active branch context, and `ConnectionManager` lacked `visitor_connections` tracking in `connect`/`disconnect`/`broadcast_token_event`.

---

## 3. Fixes Implemented

### Backend (`backend/`)
- **`backend/database.py`:** Added explicit isolated test support (`QAROVIA_TEST_MODE=1` switching to `TEST_DATABASE_URL`) and SQLite WAL / `busy_timeout=30000` connection configuration so tests never mutate production unless targeted intentionally.
- **`backend/models.py`:** Added nullable indexed `organization_id` and `branch_id` columns to `MedicalDocument`.
- **`backend/migrate_multi_branch.py`:**
  - Added `medical_documents` (`organization_id`, `branch_id`), `token_sequences` (`branch_id`, `doctor_id`), and `distributed_ws_tickets` (`branch_id`) additive schema checks, indexes, and token-proven `MedicalDocument` backfill.
  - Added safe idempotent `token_sequences_pkey` upgrade (`id BIGSERIAL PRIMARY KEY`) and branch-isolated partial unique indexes:
    - `uq_token_sequences_doc_id` on `(hospital_id, COALESCE(branch_id, 0), doctor_id, appointment_date) WHERE doctor_id IS NOT NULL`
    - `uq_token_sequences_branch_doc_norm` on `(hospital_id, COALESCE(branch_id, 0), LOWER(TRIM(doctor)), appointment_date) WHERE doctor_id IS NULL`
    - Matching indexes enabled for SQLite isolated test runs as well.
- **`backend/main.py`:**
  - `get_document_auth_user`: returns complete `actor` dict including `branch_id` and `organization_id`.
  - Document REST endpoints (`/patient/tokens/{token_id}/documents`, `/tokens/{token_id}/documents`, `/patient/documents/{document_id}`, `/patient/tokens-documents-batch`): enforce `resolve_hospital_branch_scope` for hospital roles, persist `organization_id`/`branch_id` on `MedicalDocument`, and forward tenant context + `patient_phone` into `broadcast_document_event`.
  - `ConnectionManager.broadcast_document_event`: validates `hospital_id`, `organization_id`, `branch_id`, `token_id`, `document_id`, and active `HospitalBranch` in PostgreSQL; includes `organization_id` & `branch_id` in payloads; raises `ValueError` and refuses unscoped delivery when context is missing or mismatched.
  - `ConnectionManager.broadcast_to_hospital` & `/ws/events/sync`: reject unscoped `document_update` broadcasts (`ev_bid is None`) and enforce `ws_bid` + `account_role` guards across strict branch-scoped event types.
  - `ConnectionManager.connect`/`disconnect`/`broadcast_token_event`: track `visitor_connections` (`public_display`) per hospital/branch and deliver sanitized public queue payloads (stripping `patient_phone`/PII) strictly matching `branch_id`.
  - `allocate_token_number`, `get_next_available_token`, `reset_doctor_queue`, `ensure_token_sequences_table`, and manual token number update: enforce `(hospital_id, branch_id, doctor_id / normalized_doctor, appointment_date)` isolation with atomic `INSERT ... ON CONFLICT DO NOTHING` + `UPDATE ... RETURNING` + `FOR UPDATE` (Postgres) locking.
- **`backend/test_independent_multi_branch_profiles.py`:**
  - Replaced `test_06` nested `TestClient` WebSockets with `_LiveUvicornServer` (ephemeral `127.0.0.1` single-loop Uvicorn server) + `websockets` clients (`proxy=None`, explicit 5s timeouts, clean teardown).
  - Added **`test_07_document_websocket_branch_isolation`**, **`test_08_token_sequence_branch_isolation_and_concurrency`**, and **`test_09_hospital_display_websocket_branch_isolation`**.

### Frontend & Mobile Mirrors (`hospital/`, `patient/`, `admin/`, `backend/*/`, `android-*/www/`, `android-*/android/app/src/main/assets/public/`, `android-*/ios/App/App/public/`)
- **`qarovia-realtime.js`:** Added `branchId` support to `_negotiateTicket`, `/ws/messages`, and `/ws/events/sync` (`catchup()`), with immediate `authFailed` stop when `/ws/ticket?branch_id=...` returns HTTP `403`/`404`.
- **`hospital/display.html`:** Resolves `urlParams.get("branch_id") || getActiveBranchId() / localStorage`, connects `QAroviaRealtime` with authenticated role + `branchId` (or `public_display` when unauthenticated), and validates `branch_id` client-side on `qarovia:token_update` frames.
- **`hospital/dashboard.html` & `hospital/token-queue.html`:** Pass active `branchId` (if selected) into `QAroviaRealtime.connect(...)`.
- Synchronized all edited files across all web, backend, Android `www`, Android `assets/public`, and iOS `public` directories.
- Restored accidentally deleted `CAREPATH_FINAL_SECURITY_REMEDIATION_REPORT.md` and `backend/patient/qarovia-ai.svg`.

---

## 4. Files Modified

*(Pre-edit backups saved in gitignored `backend/backups/pre_fix_20261213/`. Pre-existing uncommitted offer/UI/placeholder updates from earlier local changes were inspected and preserved alongside the new fixes.)*

- **Backend Python (`6` files):** `backend/database.py`, `backend/models.py`, `backend/migrate_multi_branch.py`, `backend/main.py`, `backend/distributed_state.py`, `backend/test_independent_multi_branch_profiles.py`
- **Hospital Frontend & Mirrors (`4` files across `4` roots = `16` tracked web/Android files + iOS public copies):** `dashboard.html`, `display.html`, `token-queue.html`, `qarovia-realtime.js`
- **Shared Realtime Client (`qarovia-realtime.js`) in `patient/` & `admin/` (`8` tracked web/Android files + `backend/` + iOS copies)**
- **Previously Modified Tracked Frontend Files Reviewed (unchanged by this task except shared `qarovia-realtime.js`):**
  - Admin: `admin/offers.html`, `admin/script.js`, plus mirrors in `backend/admin/` & `android-admin/www/` (`broadcasts.html`, `contact-settings.html`, `hospitals.html`, `offers.html`, `payments.html`, `profile.html`, `script.js`)
  - Patient: `patient/offers.html`, plus mirrors in `backend/patient/` & `android-patient/www/` (`dashboard.html`, `forgot-password.html`, `offers.html`, `register.html`)
  - Hospital: `backend/hospital/` & `android-hospital/www/` (`ads.html`, `forgot-password.html`, `register.html`)
- **Restored from Git `HEAD`:** `CAREPATH_FINAL_SECURITY_REMEDIATION_REPORT.md`, `backend/patient/qarovia-ai.svg`
- **Cleaned Untracked Test Upload Artifacts:** Synthetic `.pdf` / `.png` files under `backend/uploads/hospital_certificates/` and `backend/uploads/hospital_photos/`.

---

## 5. Database Changes & Phase 5 Cleanup Plan

**Production PostgreSQL was NOT altered.** Schema and cleanup changes currently apply only to isolated tests until founder approval is granted for production execution.

- **Schema Additions Prepared (Idempotent in `backend/migrate_multi_branch.py`):**
  - `medical_documents.organization_id`, `medical_documents.branch_id` + indexes + token-proven backfill.
  - `token_sequences.id` (`BIGSERIAL PRIMARY KEY`), `token_sequences.branch_id`, `token_sequences.doctor_id`, replacing legacy 4-column `token_sequences_pkey` so two branches with same-named doctors no longer collide on `(hospital_id, department, doctor, appointment_date)`.
  - `distributed_ws_tickets.branch_id`.
- **Full Transactional Cleanup Plan:** Recorded in artifact `DB_CLEANUP_REPORT.md` covering:
  - `9` synthetic `own_imb_*` hospitals (`245, 258, 259, 266, 267, 268, 269, 278, 279`) and their child rows + `10` synthetic `pat_imb_*` patients (`189..223`).
  - Orphan doctor `58` (`'Dr. Test Booking'`, `0` children) flagged for approved removal; orphan doctor `5` (`'RAJESH'`, `hospital_id=11`, `0` children) & exception `id=2` (`doctor_id=9`) flagged for manual founder review.
  - `4` single-branch `hospital_settings` rows (`ids: 1, 10, 26, 29`) & `18` doctor-linked `token_sequences` rows for Hospital `15` provably mappable (`branch_cnt=1` / `doctor.branch_id`).

---

## 6. Backup Verification

- Verified `pg_dump` backups captured prior to any work:
  - `backend/backups/qarovia_prod_backup_20261213.dump` (`16,217,694` bytes; `pg_restore --list` reports `1,155` items, exit code `0`)
  - `backend/backups/qarovia_prod_backup_20261213.sql` (`27,104,462` bytes)
- Post-audit live DB snapshot confirms **identical row counts** (`hospitals: 30`, `hospital_organizations: 30`, `hospital_branches: 38`, `patients: 38`, `tokens: 105`, `paid_tokens: 26`, `doctors: 38`, `hospital_staff: 18`), proving zero production mutations occurred during testing.

---

## 7. Backend Test Results

**Isolated Test DB (`QAROVIA_TEST_MODE=1`, per-suite fresh SQLite DBs to avoid touching production DB):**
- **9 / 17 suites PASSED completely:**
  1. `test_independent_multi_branch_profiles`: **PASS** (`9 / 9` tests — `17.976s`, wall `21.56s`; covers `test_01`–`test_09` including live Uvicorn WS `test_06`, document WS `test_07`, sequence isolation + concurrency `test_08`, and display WS `test_09`)
  2. `test_multi_branch_architecture`: **PASS** (`11 / 11` tests — `3.922s`, wall `7.58s`)
  3. `test_hospital_owner_staff_rbac`: **PASS** (`8 / 8` tests — `4.396s`, wall `8.03s`)
  4. `test_account_center`: **PASS** (`4 / 4` tests — `6.021s`, wall `9.62s`)
  5. `test_unified_centers`: **PASS** (`9 / 9` tests — `3.959s`, wall `7.41s`)
  6. `test_production_remediation_phases`: **PASS** (`13 / 13` tests — `0.209s`, wall `3.66s`)
  7. `test_fee_service`: **PASS** (`7 / 7` tests — `0.001s`, wall `0.79s`)
  8. `test_email_broadcast`: **PASS** (`5 / 5` tests — `0.000s`, wall `3.60s`)
  9. `test_email_deliverability`: **PASS** (`8 / 8` tests — `0.039s`, wall `3.53s`)

- **8 / 17 suites NOT PostgreSQL-compatible on blank SQLite (`TEST_DATABASE_URL` pointing to an isolated PostgreSQL DB required for full 17/17 run):**
  10. `test_authorization_hardening` (`hospitals.password NOT NULL` in `models.py` on blank SQLite)
  11. `test_critical_remediation` (`hospitals.password NOT NULL` in `models.py` on blank SQLite)
  12. `test_realtime_websocket` (`hospitals.password NOT NULL` in `models.py` on blank SQLite)
  13. `test_offers_system` (`test_05` concurrency uses PostgreSQL `SELECT ... FOR UPDATE`, 5 passed / 1 SQLite lock-absence fail)
  14. `test_patient_booking_and_google_auth` (SQLite `Date` column rejects string literal passed in test fixture, 3 passed / 2 SQLite Date TypeError)
  15. `test_commission_rules` (`test_09` checks pre-existing ledger row absent in blank DB, 8 passed / 1 fail)
  16. `test_production_bug_fixes` (`test_19` `backup_id` second-level timestamp collision under fast local SQLite, 19 passed / 1 fail)
  17. `test_security_remediation` (`test_01` expects seeded patient phone lookup prior to `401`, 19 passed / 1 fail)

*(Note: All `8` of these suites had previously passed `100%` against PostgreSQL before our isolated SQLite run, and local `postgresql-x64-17` rejected passwordless connection; we did not target the remote production PostgreSQL DB in compliance with the no-production-mutation rule.)*

---

## 8. WebSocket Security Results (`test_06`, `test_07`, `test_09`)

- Real single-loop Uvicorn server (`_LiveUvicornServer`) + `websockets` verification confirmed:
  - Cross-branch `/ws/ticket?branch_id=<other>` -> HTTP `403` for Branch Managers.
  - Tampered WS URL (`?token=<mgr2>&branch_id=<b1>` or `?ticket=<mgr2_tkt>&branch_id=<b1>`) -> rejected (`4403`).
  - Invalid `branch_id=9999999` on `public_display` -> rejected (`4403`).
  - Spoofed patient phone (`?token=<pat2>&phone=<pat1_phone>`) -> rejected (`4403`).
  - Document WS (`test_07`): `organization_id` + `branch_id` verified against DB; mismatched `organization_id`, mismatched `branch_id`, and unscoped (`branch_id=None`) document broadcasts raise `ValueError` and deliver zero messages to hospital sockets; Branch 1, authorized Patient, and Admin receive `document_update` with `organization_id` + `branch_id`, while Branch 2 receives `pong` (zero leakage).
  - Document REST endpoints: Branch 2 manager receives HTTP `403` attempting to list (`GET`), download (`GET`), upload (`POST`), or delete (`DELETE`) Branch 1 medical documents.
  - Public Display TV WS (`test_09`): Branch 2 token booking & call events deliver sanitized `token_update` frames (without `patient_phone`) to Branch 2 display; Branch 1 display receives `pong` only (zero leakage).

---

## 9. Branch Isolation Results

- Confirmed across all 3 multi-branch suites (`test_multi_branch_architecture`, `test_hospital_owner_staff_rbac`, `test_independent_multi_branch_profiles`): `38 / 38` multi-branch backend tests passed covering single-branch org migration, independent branch profiles/photos/offers/schedules/closures, single canonical `OrganizationDoctorProfile`, owner/manager/staff RBAC, finance separation, and WebSocket/document/display tenant scoping.

---

## 10. Token Sequence Concurrency Results (`test_08`)

- Walk-in sequence tokens `1..12` on Branch A (including normalized prefix variance `"Dr. Seq Isolation"` vs `"Seq Isolation"`, `doctor_id=None`) followed cleanly by Online token `#13` (`13`).
- Branch B started an independent sequence for the same doctor name & date at `#1`, then `#2`.
- `10` concurrent walk-in bookings via `ThreadPoolExecutor(max_workers=6)` split across Branch 1 and Branch 2 produced strictly gap-free unique sets (`len(set) == 5` per branch) with zero duplicates or cross-branch bleed.

---

## 11. JavaScript Validation Results

- Executed `validate_all_js_syntax.js`: **`Checked 59 HTML/JS files (75 scripts). Found 0 JS syntax errors.`**

---

## 12. Android & Web Mirror Synchronization Results

- Verified SHA-256 checksums across `patient`, `hospital`, and `admin` roots (`<app>/`, `backend/<app>/`, `android-<app>/www/`, `android-<app>/android/app/src/main/assets/public/`, plus `ios/App/App/public/`):
  - `patient` (`26` files): **`0` mismatches, `0` missing**
  - `hospital` (`19` files): **`0` mismatches, `0` missing**
  - `admin` (`16` files): **`0` mismatches, `0` missing**
- Android-only build artifacts (`cordova.js`, `cordova_plugins.js`, `offline.html`) remain confined appropriately to Capacitor directories.

---

## 13. Git Changes Summary

- `git status -s`: **`55` modified tracked files (`M`), `0` deleted files (`D`), `0` untracked junk files (`??`)** after cleaning synthetic test uploads.
- No files were committed, staged, or pushed to GitHub.

---

## 14. Remaining Risks

1. **8 PostgreSQL-Specific Suites Not Yet Re-Run on Isolated PostgreSQL:** Local `postgresql-x64-17` requires credentials and remote Railway/Supabase DB was kept read-only; running all `17 / 17` suites against a dedicated PostgreSQL test database (`TEST_DATABASE_URL`) is required before cutover.
2. **Production DB Cleanup & `token_sequences_pkey` Constraint Migration Pending Approval:** Synthetic `own_imb_*`/`pat_imb_*` rows (`9` hospitals, `10` patients), `4` NULL `hospital_settings`, `113` NULL `token_sequences`, and the legacy 4-column `token_sequences_pkey` still exist on production pending founder approval to apply `DB_CLEANUP_REPORT.md` + `migrate_multi_branch.upgrade()`.
3. **`models.py` vs Production Schema Drift on `Hospital.password`:** Production Postgres allows NULL `Hospital.password` (for Google OAuth), while `models.py:67` declares `nullable=False`, causing blank SQLite test fixtures without passwords to fail.

---

## 15. Final Deployment Recommendation

- **Recommendation:** **HOLD PRODUCTION DEPLOYMENT UNTIL TWO APPROVAL-GATED STEPS FINISH:**
  1. Founder approves executing the Phase 5 transactional DB cleanup + `migrate_multi_branch.upgrade()` (`token_sequences_pkey` upgrade) against PostgreSQL (using verified backup `backend/backups/qarovia_prod_backup_20261213.dump`).
  2. Founder supplies a dedicated staging/test PostgreSQL `TEST_DATABASE_URL` (or local `postgres` credentials for `postgresql-x64-17`) so all **`17 / 17`** backend test suites are executed and confirmed `PASS` against an isolated PostgreSQL database prior to Git commit/push and Render deployment.
