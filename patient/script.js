/* =========================================================
   Q-Arovia - Patient Dashboard
   ========================================================= */

const API = "https://carepath-3q9q.onrender.com";
const FRONTEND = "https://carepath-patient-mx5v.vercel.app";

let PLATFORM_FEE = parseInt(localStorage.getItem("qarovia_platform_fee") || "10", 10);


// =========================================================
// GLOBAL DATA
// =========================================================

let hospitals = [];

let selectedHospital = null;

let selectedDoctor = null;

let paymentInProgress = false;


// =========================================================
// SAFE RESPONSE READER
// =========================================================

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
// =========================================================
// GET READABLE ERROR MESSAGE
// =========================================================

function getErrorMessage(data, fallback) {

    if (!data) {
        return fallback;
    }

    if (typeof data.detail === "string") {
        return data.detail;
    }

    if (data.detail && typeof data.detail === "object") {

        if (data.detail.message) {
            return data.detail.message;
        }

        if (data.detail.error) {
            return data.detail.error;
        }

        return JSON.stringify(data.detail);
    }

    if (typeof data.message === "string") {
        return data.message;
    }

    return fallback;
}


// =========================================================
// PAGE LOAD
// =========================================================



document.addEventListener("DOMContentLoaded", async function () {
    console.log("Q-Arovia patient dashboard loaded.");

    loadPatientName();
    setupEvents();
    if (document.getElementById("hospital")) {
        loadHospitals();
    }

    const params = new URLSearchParams(window.location.search);
    const cashfreeOrderId = params.get("cashfree_order_id");

    if (!cashfreeOrderId) return;

    // Prevent duplicate verification if the page is refreshed.
    if (localStorage.getItem("verifiedCashfreeOrderId") === cashfreeOrderId) {
        return;
    }

    const hospitalName = localStorage.getItem("selectedHospitalName");
    const department = localStorage.getItem("selectedDepartment");
    const doctorName = localStorage.getItem("selectedDoctorName");
    const patientName = localStorage.getItem("patientName");

    if (!hospitalName || !department || !doctorName || !patientName) {
        console.error("Saved booking details are missing.");
        showMessage(
            "Booking details are missing. Please contact Q-Arovia support before retrying.",
            "error"
        );
        return;
    }

    localStorage.setItem("cashfreeOrderId", cashfreeOrderId);
    showScriptPaymentModal("verifying", "Confirming payment status with Cashfree...", cashfreeOrderId);

        try {
        localStorage.removeItem("tokenNumber");

        await createTokenAfterPayment(
            cashfreeOrderId,
            hospitalName,
            department,
            doctorName,
            patientName
        );

        if (localStorage.getItem("tokenNumber")) {
            localStorage.setItem("verifiedCashfreeOrderId", cashfreeOrderId);

            window.history.replaceState(
                {},
                document.title,
                window.location.pathname
            );
        } else {
            throw new Error("Token was not created after payment verification.");
        }
    } catch (error) {
        console.error("Cashfree return handling failed:", error);
        showScriptPaymentModal("failed", error.message || "Payment verification failed. Please retry payment.", cashfreeOrderId);
        showMessage(
            error.message || "Payment verification failed. Please contact Q-Arovia support.",
            "error"
        );
    }
});

// =========================================================
// LOAD PATIENT NAME
// =========================================================

function loadPatientName() {

    const patientName =
        localStorage.getItem("patientName");

    const element =
        document.getElementById("patientName");


    if (element) {

        element.textContent =
            patientName || "Patient";

    }

}


// =========================================================
// =========================================================
// SETUP EVENTS
// =========================================================

function setupEvents() {
    const hospitalSelect = document.getElementById("hospital");
    const departmentSelect = document.getElementById("department");
    const doctorSelect = document.getElementById("doctor");
    const continueBtn = document.getElementById("continueBtn");
    const logoutButton = document.getElementById("logoutButton");

    if (hospitalSelect) {
        hospitalSelect.addEventListener("change", hospitalSelected);
    }

    if (departmentSelect) {
        departmentSelect.addEventListener("change", departmentSelected);
    }

    if (doctorSelect) {
        doctorSelect.addEventListener("change", doctorSelected);
    }

    if (continueBtn) {
        continueBtn.addEventListener("click", continueAndGetToken);
    }

    if (logoutButton) {
        logoutButton.addEventListener("click", logout);
    }
}


// =========================================================
// LOAD HOSPITALS
// =========================================================

async function loadHospitals() {

    const hospitalSelect =
        document.getElementById("hospital");

    if (!hospitalSelect) {
        return;
    }


    const populateHospitalDropdown = (hospList) => {
        hospitalSelect.innerHTML = `<option value="">Select Hospital</option>`;
        if (!hospList || hospList.length === 0) {
            hospitalSelect.innerHTML = `<option value="">No hospitals available</option>`;
            updateFeeDisplay();
            updatePaymentButton();
            return;
        }
        hospList.forEach(function (h) {
            const opt = document.createElement("option");
            opt.value = h.id;
            opt.textContent = h.city ? `${h.name} - ${h.city}` : h.name;
            hospitalSelect.appendChild(opt);
        });
        hospitalSelect.disabled = false;
    };

    // Wait for live hospitals API before populating dropdown
    hospitals = [];
    hospitalSelect.disabled = true;
    hospitalSelect.innerHTML = `
        <option value="">
            Loading hospitals...
        </option>
    `;

    const hospController = new AbortController();
    const hospTimer = setTimeout(() => hospController.abort(), 15000);
    try {

        const response =
            await fetch(
                `${API}/hospitals`,
                { cache: "no-store", signal: hospController.signal }
            );


        const data =
            await readResponse(
                response
            );


        console.log(
            "Hospitals response:",
            data
        );


        if (!response.ok) {

            throw new Error(
                getErrorMessage(
                    data,
                    `HTTP ${response.status} — Unable to load hospitals.`
                )
            );

        }


        hospitals =
            Array.isArray(data)
                ? data
                : data.hospitals || [];

        populateHospitalDropdown(hospitals);

    } catch (error) {

        console.error(
            "Hospital loading error:",
            error
        );

        const reason = (error && error.name === "AbortError")
            ? "Request timed out after 15s"
            : ((error && error.message) || "Unable to load hospitals.");

        hospitalSelect.innerHTML = `
            <option value="">
                Failed to load hospitals: ${reason}
            </option>
        `;


        showMessage(
            reason,
            "error"
        );

    } finally {
        clearTimeout(hospTimer);
    }

}


// =========================================================
// HOSPITAL SELECTED
// =========================================================

async function hospitalSelected() {

    const hospitalSelect =
        document.getElementById("hospital");


    if (!hospitalSelect) {
        return;
    }


    const hospitalId =
        hospitalSelect.value;


    selectedHospital = null;

    selectedDoctor = null;


    resetDepartment();

    resetDoctor();


    if (!hospitalId) {

        localStorage.removeItem(
            "selectedHospitalTokenFee"
        );

        updateFeeDisplay();

        updatePaymentButton();

        return;

    }


    const hospital =
        hospitals.find(
            function (item) {

                return String(item.id) ===
                    String(hospitalId);

            }
        );


    if (!hospital) {

        showMessage(
            "Hospital information not found.",
            "error"
        );

        return;

    }


    selectedHospital =
        hospital;


    console.log(
        "Selected hospital:",
        selectedHospital
    );


    /*
        Store only for display/reference.
        Backend remains the source of truth
        for payment amount.
    */

    localStorage.setItem(
        "selectedHospitalId",
        String(hospital.id)
    );


    localStorage.setItem(
        "selectedHospitalName",
        hospital.name || ""
    );


    localStorage.setItem(
        "selectedHospitalTokenFee",
        String(
            Number(hospital.token_fee || 0)
        )
    );


    updateFeeDisplay();

    updatePaymentButton();


    await loadDepartments(
        hospitalId
    );

}


// =========================================================
// RESET DEPARTMENT
// =========================================================

function resetDepartment() {

    const departmentSelect =
        document.getElementById(
            "department"
        );


    if (!departmentSelect) {
        return;
    }


    departmentSelect.innerHTML = `
        <option value="">
            Select Department
        </option>
    `;


    departmentSelect.disabled = true;

}


// =========================================================
// LOAD DEPARTMENTS
// =========================================================

async function loadDepartments(
    hospitalId
) {

    const departmentSelect =
        document.getElementById(
            "department"
        );


    if (!departmentSelect) {
        return;
    }


    departmentSelect.disabled = true;


    departmentSelect.innerHTML = `
        <option value="">
            Loading departments...
        </option>
    `;


    try {

        const response =
            await fetch(
                `${API}/hospitals/${hospitalId}/departments`
            );


        const data =
            await readResponse(
                response
            );


        if (!response.ok) {

            throw new Error(
                getErrorMessage(
                data,
                "Unable to load departments."
                )
            );

        }


        const departments =
            Array.isArray(data)
                ? data
                : data.departments || [];


        departmentSelect.innerHTML = `
            <option value="">
                Select Department
            </option>
        `;


        if (departments.length === 0) {

            departmentSelect.innerHTML = `
                <option value="">
                    No departments available
                </option>
            `;

            return;

        }


        departments.forEach(
            function (department) {

                let departmentName = "";


                if (
                    typeof department ===
                    "string"
                ) {

                    departmentName =
                        department;

                } else {

                    departmentName =
                        department.name ||
                        department.department ||
                        "";

                }


                if (!departmentName) {
                    return;
                }


                const option =
                    document.createElement(
                        "option"
                    );


                option.value =
                    departmentName;


                option.textContent =
                    departmentName;


                departmentSelect.appendChild(
                    option
                );

            }
        );


        if (
            departmentSelect.options.length > 1
        ) {

            departmentSelect.disabled =
                false;

        }


    } catch (error) {

        console.error(
            "Department loading error:",
            error
        );


        departmentSelect.innerHTML = `
            <option value="">
                Failed to load departments
            </option>
        `;


        showMessage(
            error.message ||
            "Unable to load departments.",
            "error"
        );

    }

}


// =========================================================
// DEPARTMENT SELECTED
// =========================================================

async function departmentSelected() {

    const hospitalSelect =
        document.getElementById(
            "hospital"
        );

    const departmentSelect =
        document.getElementById(
            "department"
        );


    if (
        !hospitalSelect ||
        !departmentSelect
    ) {
        return;
    }


    const hospitalId =
        hospitalSelect.value;


    const department =
        departmentSelect.value;


    resetDoctor();


    updateFeeDisplay();

    updatePaymentButton();


    if (
        !hospitalId ||
        !department
    ) {

        return;

    }


    await loadDoctors(
        hospitalId,
        department
    );

}


// =========================================================
// RESET DOCTOR
// =========================================================

function resetDoctor() {

    const doctorSelect =
        document.getElementById(
            "doctor"
        );


    if (!doctorSelect) {
        return;
    }


    doctorSelect.innerHTML = `
        <option value="">
            Select Doctor
        </option>
    `;


    doctorSelect.disabled = true;


    selectedDoctor = null;

}


// =========================================================
// LOAD DOCTORS
// =========================================================

async function loadDoctors(
    hospitalId,
    department
) {

    const doctorSelect =
        document.getElementById(
            "doctor"
        );


    if (!doctorSelect) {
        return;
    }


    doctorSelect.disabled = true;


    doctorSelect.innerHTML = `
        <option value="">
            Loading doctors...
        </option>
    `;


    try {

        /*
            We load doctors from the hospital.

            The backend may return:
            - only selected department doctors
            - all hospital doctors

            Therefore we filter again here.
        */

        const response =
            await fetch(
                `${API}/hospitals/${hospitalId}/doctors`
            );


        const data =
            await readResponse(
                response
            );


        if (!response.ok) {

            throw new Error(
                getErrorMessage(
                data,
                "Unable to load doctors."
                )
            );

        }


        let doctors =
            Array.isArray(data)
                ? data
                : data.doctors || [];


        doctors =
            doctors.filter(
                function (doctor) {
                    const docDept = String(doctor.department || "").trim().toLowerCase();
                    const selDept = String(department || "").trim().toLowerCase();
                    if (!selDept || selDept === "all" || selDept === "all departments") return true;
                    return docDept === selDept || docDept.includes(selDept) || selDept.includes(docDept);
                }
            );


        doctorSelect.innerHTML = `
            <option value="">
                Select Doctor
            </option>
        `;


        if (doctors.length === 0) {

            doctorSelect.innerHTML = `
                <option value="">
                    No doctors available
                </option>
            `;

            return;

        }


        doctors.forEach(
            function (doctor) {

                const option =
                    document.createElement(
                        "option"
                    );


                option.value =
                    doctor.id;


                option.dataset.name =
                    doctor.name || "Doctor";


                option.textContent =
                    doctor.specialization
                        ? `${doctor.name} - ${doctor.specialization}`
                        : doctor.name;


                doctorSelect.appendChild(
                    option
                );

            }
        );


        doctorSelect.disabled =
            false;


    } catch (error) {

        console.error(
            "Doctor loading error:",
            error
        );


        doctorSelect.innerHTML = `
            <option value="">
                Failed to load doctors
            </option>
        `;


        showMessage(
            error.message ||
            "Unable to load doctors.",
            "error"
        );

    }

}


// =========================================================
// DOCTOR SELECTED
// =========================================================

function doctorSelected() {

    const doctorSelect =
        document.getElementById(
            "doctor"
        );


    if (!doctorSelect) {
        return;
    }


    const doctorId =
        doctorSelect.value;


    selectedDoctor = null;


    if (doctorId) {

        const option =
            doctorSelect.options[
                doctorSelect.selectedIndex
            ];


        if (option) {

            selectedDoctor = {

                id:
                    doctorId,

                name:
                    option.dataset.name ||
                    option.textContent.trim()

            };

        }

    }


    updateFeeDisplay();

    updatePaymentButton();

}


// =========================================================
// TOKEN FEE
// =========================================================

function getTokenFee() {

    if (
        selectedHospital &&
        selectedHospital.token_fee !==
        undefined &&
        selectedHospital.token_fee !==
        null
    ) {

        const fee =
            Number(
                selectedHospital.token_fee
            );


        if (
            Number.isFinite(fee) &&
            fee >= 0
        ) {

            return fee;

        }

    }


    return 0;

}


// =========================================================

async function fetchDynamicPlatformFee() {
    try {
        const res = await fetch(`${API}/platform/fee?t=${Date.now()}`);
        if (res.ok) {
            const data = await res.json();
            if (typeof data.platform_fee === "number") {
                PLATFORM_FEE = data.platform_fee;
                localStorage.setItem("qarovia_platform_fee", String(PLATFORM_FEE));
                if (typeof updateFeeDisplay === "function") {
                    updateFeeDisplay();
                }
            }
        }
    } catch (err) {
        console.warn("Could not fetch latest platform fee:", err);
    }
}
fetchDynamicPlatformFee();

// PLATFORM FEE
// =========================================================

function getPlatformFee() {

    return PLATFORM_FEE;

}


// =========================================================
// TOTAL
// =========================================================

function getTotalAmount() {

    return (
        getTokenFee() +
        getPlatformFee()
    );

}


// =========================================================
// UPDATE FEE DISPLAY
// =========================================================

function updateFeeDisplay() {

    const tokenFeeElement =
        document.getElementById(
            "tokenFee"
        );

    const platformFeeElement =
        document.getElementById(
            "platformFee"
        );

    const totalAmountElement =
        document.getElementById(
            "totalAmount"
        );


    const tokenFee =
        getTokenFee();


    const platformFee =
        getPlatformFee();


    const total =
        tokenFee +
        platformFee;


    if (tokenFeeElement) {

        tokenFeeElement.textContent =
            `₹${tokenFee}`;

    }


    if (platformFeeElement) {

        platformFeeElement.textContent =
            `₹${platformFee}`;

    }


    if (totalAmountElement) {

        totalAmountElement.textContent =
            `₹${total}`;

    }

}


// =========================================================
// PAYMENT BUTTON
// =========================================================

function updatePaymentButton() {

    const button =
        document.getElementById(
            "continueBtn"
        );


    if (!button) {
        return;
    }


    updateFeeDisplay();


    const hospitalSelect =
        document.getElementById(
            "hospital"
        );

    const departmentSelect =
        document.getElementById(
            "department"
        );

    const doctorSelect =
        document.getElementById(
            "doctor"
        );


    const hospitalValue =
        hospitalSelect
            ? hospitalSelect.value
            : "";


    const departmentValue =
        departmentSelect
            ? departmentSelect.value
            : "";


    const doctorValue =
        doctorSelect
            ? doctorSelect.value
            : "";


    if (
        hospitalValue &&
        departmentValue &&
        doctorValue &&
        !paymentInProgress
    ) {

        button.disabled = false;


        button.textContent =
            `💳 Continue & Pay ₹${getTotalAmount()}`;

        return;

    }


    button.disabled = true;


    if (paymentInProgress) {

        button.textContent =
            "Processing...";

    }

    else if (!hospitalValue) {

        button.textContent =
            "💳 Select Hospital";

    }

    else if (!departmentValue) {

        button.textContent =
            "💳 Select Department";

    }

    else if (!doctorValue) {

        button.textContent =
            "💳 Select Doctor";

    }

    else {

        button.textContent =
            "💳 Continue";

    }

}


// =========================================================
// CONTINUE & PAY
// =========================================================


async function continueAndGetToken() {
    if (paymentInProgress) return;

    const hospitalSelect = document.getElementById("hospital");
    const departmentSelect = document.getElementById("department");
    const doctorSelect = document.getElementById("doctor");

    if (!hospitalSelect || !departmentSelect || !doctorSelect) {
        showMessage("Booking form is not available.", "error");
        return;
    }

    const hospitalId = hospitalSelect.value;
    const department = departmentSelect.value;
    const doctorId = doctorSelect.value;
    const patientName = localStorage.getItem("patientName");

    if (!patientName) {
        showMessage("Please login first.", "error");
        return;
    }

    if (!hospitalId || !department || !doctorId) {
        showMessage("Please select a hospital, department, and doctor.", "error");
        return;
    }

    if (!selectedHospital || !selectedDoctor) {
        showMessage("Hospital or doctor information is unavailable.", "error");
        return;
    }

    const hospitalName = selectedHospital.name;
    const doctorName = selectedDoctor.name;

    if (!hospitalName || !doctorName) {
        showMessage("Hospital or doctor name is missing.", "error");
        return;
    }

    if (typeof Cashfree === "undefined") {
        showMessage("Cashfree SDK is not loaded. Please refresh the page.", "error");
        return;
    }

    clearOldBookingData();

    paymentInProgress = true;
    updatePaymentButton();

    try {
        const response = await fetch(`${API}/api/create-order`, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "Authorization": `Bearer ${localStorage.getItem("patientToken") || localStorage.getItem("patient_token") || localStorage.getItem("token") || ""}`
            },
            body: JSON.stringify({
    patient_name: patientName,
    hospital: hospitalName,
    department: department,
    doctor: doctorName,
    appointment_date:
        document.getElementById("appointmentDate")?.value || null
})
        });

        const order = await readResponse(response);

        if (!response.ok) {
            throw new Error(
                getErrorMessage(order, "Unable to create Cashfree order.")
            );
        }

        if (!order.order_id || !order.payment_session_id) {
            throw new Error("Cashfree did not return a valid payment session.");
        }

        localStorage.setItem("selectedHospitalId", String(hospitalId));
        localStorage.setItem("selectedHospitalName", hospitalName);
        localStorage.setItem("selectedDoctorId", String(doctorId));
        localStorage.setItem("selectedDoctorName", doctorName);
        localStorage.setItem("selectedDepartment", department);
        localStorage.setItem("selectedTokenFee", String(order.token_fee));
        localStorage.setItem("selectedPlatformFee", String(order.platform_fee));
        localStorage.setItem("selectedTotalAmount", String(order.total_amount));

        // Keep the order ID for the verification step after checkout.
        localStorage.setItem("cashfreeOrderId", order.order_id);

        const cashfree = Cashfree({
            mode: (order && order.cashfree_mode) || "sandbox"
        });

        const result = await cashfree.checkout({
            paymentSessionId: order.payment_session_id,
            redirectTarget: "_self"
        });

        // If checkout reports an immediate error, allow another attempt.
        if (result && result.error) {
            throw new Error(
                result.error.message || "Unable to open Cashfree checkout."
            );
        }

        } catch (error) {
        console.error("Cashfree verification error:", error);

        showScriptPaymentModal("failed", error.message || "Payment failed or could not be completed.", localStorage.getItem("cashfreeOrderId") || null);
        showMessage(
            error.message || "Unable to verify payment or create token.",
            "error"
        );

        resetPaymentButton();

         }
}


// Compatibility name retained temporarily; this function now opens Cashfree.
function openRazorpay(
    order,
    hospitalName,
    department,
    doctorName,
    patientName
) {
    if (typeof Cashfree === "undefined") {
        showMessage("Cashfree SDK is not loaded.", "error");
        resetPaymentButton();
        return;
    }

    if (!order || !order.payment_session_id) {
        showMessage("Cashfree payment session is missing.", "error");
        resetPaymentButton();
        return;
    }

    try {
        const cashfree = Cashfree({
            mode: (order && order.cashfree_mode) || "sandbox"
        });

        cashfree.checkout({
            paymentSessionId: order.payment_session_id,
            redirectTarget: "_self"
        }).catch(function (error) {
            console.error("Cashfree checkout error:", error);
            showMessage("Unable to open Cashfree checkout.", "error");
            resetPaymentButton();
        });
    } catch (error) {
        console.error("Cashfree initialization error:", error);
        showMessage("Unable to initialize Cashfree checkout.", "error");
        resetPaymentButton();
    }
}
// =========================================================
function showScriptPaymentModal(mode, detailText = "", orderId = null, tokenObj = null) {
    let modal = document.getElementById("qaScriptPaymentModal");
    if (!modal) {
        if (!document.getElementById("qaScriptPaymentStyles")) {
            const st = document.createElement("style");
            st.id = "qaScriptPaymentStyles";
            st.textContent = `
                #qaScriptPaymentModal { position: fixed; inset: 0; z-index: 99999; background: rgba(15, 23, 42, 0.72); backdrop-filter: blur(6px); display: flex; align-items: center; justify-content: center; padding: 18px; }
                .qa-pm-card { width: 100%; max-width: 440px; background: #ffffff; color: #0f172a; border-radius: 18px; padding: 26px 22px; text-align: center; box-shadow: 0 24px 48px rgba(0, 0, 0, 0.25); position: relative; overflow: hidden; }
                .qa-pm-badge { width: 78px; height: 78px; margin: 0 auto 14px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 36px; font-weight: 900; color: #fff; }
                .qa-pm-confetti { position: absolute; inset: 0; pointer-events: none; overflow: hidden; }
                .qa-pm-piece { position: absolute; top: -12px; width: 8px; height: 13px; border-radius: 2px; animation: qaPmFall linear forwards; }
                .qa-pm-bar-track { width: 100%; height: 8px; background: #dcfce7; border-radius: 999px; overflow: hidden; margin-top: 10px; }
                .qa-pm-bar-fill { width: 12%; height: 100%; background: linear-gradient(90deg, #10b981, #0284c7); transition: width 2.1s ease-out; }
                @keyframes qaPmFall { 0% { transform: translateY(0) rotate(0deg); opacity: 1; } 100% { transform: translateY(380px) rotate(520deg); opacity: 0; } }
            `;
            document.head.appendChild(st);
        }
        modal = document.createElement("div");
        modal.id = "qaScriptPaymentModal";
        document.body.appendChild(modal);
    }
    const esc = v => String(v ?? "").replace(/[&<>"']/g, s => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" }[s]));

    if (mode === "close") {
        modal.remove();
        return;
    }
    if (mode === "verifying") {
        modal.innerHTML = `<div class="qa-pm-card"><div style="font-size:38px;margin-bottom:10px;">⏳</div><h3 style="margin:0 0 8px;">Verifying Payment...</h3><p style="margin:0;color:#475569;font-size:14px;">${esc(detailText)}</p></div>`;
        return;
    }
    if (mode === "celebrate") {
        const tokNum = tokenObj && tokenObj.token_number ? tokenObj.token_number : "";
        modal.innerHTML = `
            <div class="qa-pm-card">
                <div class="qa-pm-confetti" id="qaPmConfetti"></div>
                <div class="qa-pm-badge" style="background:linear-gradient(135deg,#10b981,#059669);position:relative;z-index:2;">✓</div>
                <h2 style="margin:0 0 6px;color:#065f46;position:relative;z-index:2;">🎉 Payment Successful!</h2>
                <p style="margin:0 0 12px;color:#475569;font-size:14px;position:relative;z-index:2;">Celebrating your verified booking while generating your token...</p>
                <div style="background:#f0fdf4;border:1.5px solid #86efac;border-radius:12px;padding:12px 14px;text-align:left;position:relative;z-index:2;">
                    <div style="font-size:13.5px;font-weight:700;color:#166534;margin-bottom:6px;">✔ Payment Verified</div>
                    <div id="qaPmTokenStep" style="font-size:13.5px;font-weight:700;color:#0f172a;">⚡ Generating your OPD Token...</div>
                    <div class="qa-pm-bar-track"><div class="qa-pm-bar-fill" id="qaPmBarFill"></div></div>
                </div>
            </div>
        `;
        const ch = document.getElementById("qaPmConfetti");
        if (ch) {
            const cols = ["#10b981", "#0284c7", "#f59e0b", "#ec4899", "#8b5cf6"];
            for (let i = 0; i < 32; i++) {
                const sp = document.createElement("span");
                sp.className = "qa-pm-piece";
                sp.style.left = `${Math.random() * 100}%`;
                sp.style.background = cols[i % cols.length];
                sp.style.animationDuration = `${1.5 + Math.random() * 1.2}s`;
                ch.appendChild(sp);
            }
        }
        requestAnimationFrame(() => {
            const bf = document.getElementById("qaPmBarFill");
            if (bf) bf.style.width = "100%";
        });
        setTimeout(() => {
            const stEl = document.getElementById("qaPmTokenStep");
            if (stEl) stEl.textContent = tokNum ? `🎟️ OPD Token #${tokNum} Generated!` : "🎟️ OPD Token Generated!";
        }, 1200);
        return;
    }
    if (mode === "failed") {
        modal.innerHTML = `
            <div class="qa-pm-card">
                <div class="qa-pm-badge" style="background:linear-gradient(135deg,#ef4444,#dc2626);">✕</div>
                <h2 style="margin:0 0 6px;color:#991b1b;">Payment Failed</h2>
                <p style="margin:0 0 12px;color:#475569;font-size:14px;">Your OPD token was not generated because payment failed.</p>
                <div style="background:#fef2f2;border:1.5px solid #fecaca;border-radius:12px;padding:12px 14px;color:#991b1b;font-size:13.5px;margin-bottom:14px;">
                    ${esc(detailText || "Payment was declined or cancelled.")}
                    ${orderId ? `<div style="margin-top:6px;font-size:12px;color:#7f1d1d;">Order ID: ${esc(orderId)}</div>` : ""}
                </div>
                <button type="button" onclick="showScriptPaymentModal('close')" style="width:100%;padding:12px;background:#0284c7;color:#fff;border:none;border-radius:10px;font-weight:700;font-size:15px;cursor:pointer;">🔄 Retry Payment</button>
            </div>
        `;
    }
}
window.showScriptPaymentModal = showScriptPaymentModal;

// CREATE TOKEN AFTER PAYMENT
// =========================================================


async function createTokenAfterPayment(
    cashfreeOrderId,
    hospitalName,
    department,
    doctorName,
    patientName
) {
    const button = document.getElementById("continueBtn");

    if (!button) return;

    button.disabled = true;
    button.textContent = "Verifying Cashfree Payment...";
    showScriptPaymentModal("verifying", "Verifying Cashfree payment...", cashfreeOrderId);

    try {
        const verifyController = new AbortController();
        const verifyTimer = setTimeout(() => verifyController.abort(), 18000);
        let response;
        try {
            response = await fetch(`${API}/payments/verify`, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "Authorization": `Bearer ${localStorage.getItem("patientToken") || localStorage.getItem("patient_token") || localStorage.getItem("token") || ""}`
                },
                signal: verifyController.signal,
                body: JSON.stringify({
                    patient_name: patientName,
                    hospital: hospitalName,
                    department: department,
                    doctor: doctorName,
                    cashfree_order_id: cashfreeOrderId
                })
            });
        } finally {
            clearTimeout(verifyTimer);
        }

        const data = await readResponse(response);

        if (!response.ok) {
            throw new Error(
                getErrorMessage(data, "Cashfree payment verification failed.")
            );
        }

        const token = data.token || data;

        if (!token || token.token_number === undefined) {
            throw new Error("The server did not return token information.");
        }

        const paymentId =
            token.cashfree_payment_id ||
            data.cashfree_payment_id ||
            "";

        if (token.id) {
            localStorage.setItem("tokenId", String(token.id));
        }

        localStorage.setItem("tokenNumber", String(token.token_number));
        localStorage.setItem("tokenHospital", token.hospital || hospitalName);
        localStorage.setItem("hospital", token.hospital || hospitalName);
        localStorage.setItem("tokenDepartment", token.department || department);
        localStorage.setItem("department", token.department || department);
        localStorage.setItem("tokenDoctor", token.doctor || doctorName);
        localStorage.setItem("doctor", token.doctor || doctorName);
        localStorage.setItem("tokenStatus", token.status || "waiting");
        localStorage.setItem("tokenFee", String(token.token_fee ?? 0));
        localStorage.setItem("platformFee", String(token.platform_fee ?? 10));
        localStorage.setItem(
            "totalAmount",
            String(token.total_amount ?? data.total_amount ?? 0)
        );
        localStorage.setItem("paymentStatus", "Paid");
        localStorage.setItem("cashfreeOrderId", cashfreeOrderId);

        if (paymentId) {
            localStorage.setItem("paymentId", String(paymentId));
        }

        // Cache booked token for instant 0ms history display in my-tokens.html
        try {
            const appointmentDate = token.appointment_date || document.getElementById("appointmentDate")?.value || new Date().toISOString().split("T")[0];
            const fee = Number(token.token_fee ?? 0);
            const platformFee = Number(token.platform_fee ?? 10);
            const total = Number(token.total_amount ?? data.total_amount ?? (fee + platformFee));
            const roomVal = token.doctor_room_number || token.room_number || "Consultation Room";
            const patientEmail = token.patient_email || localStorage.getItem("patientEmail") || "";

            const newTokenEntry = {
                id: token.id || ("tk_" + Date.now()),
                token_number: token.token_number || 1,
                patient_name: patientName,
                doctor: token.doctor || doctorName,
                department: token.department || department,
                hospital: token.hospital || hospitalName,
                appointment_date: appointmentDate,
                status: token.status || "waiting",
                doctor_room_number: roomVal,
                patient_email: patientEmail,
                total_amount: total,
                token_fee: fee,
                platform_fee: platformFee,
                payment_status: "paid",
                payment_id: paymentId,
                order_id: cashfreeOrderId,
                created_at: token.created_at || new Date().toISOString()
            };

            const cachedRaw = localStorage.getItem("qarovia_cached_tokens") || "[]";
            const cachedList = JSON.parse(cachedRaw);
            const updatedList = [newTokenEntry, ...cachedList.filter(x => String(x.id) !== String(newTokenEntry.id))];
            localStorage.setItem("qarovia_cached_tokens", JSON.stringify(updatedList));
            localStorage.setItem("qarovia_all_booked_tokens", JSON.stringify(updatedList));
            localStorage.setItem("lastBookedTokenDetails", JSON.stringify({
                token: newTokenEntry,
                appointmentDate: appointmentDate,
                hospital: token.hospital || hospitalName,
                department: token.department || department,
                doctor: token.doctor || doctorName,
                orderId: cashfreeOrderId,
                paymentId: paymentId,
                fee: fee,
                platformFee: platformFee,
                total: total,
                roomVal: roomVal,
                bData: {
                    patient_name: patientName,
                    patient_email: patientEmail
                }
            }));
        } catch (e) {
            console.warn("Error caching booked token in script.js:", e);
        }

        showMessage(
            `Payment verified! Token #${token.token_number} confirmed. Generating your receipt...`,
            "success"
        );

        button.textContent = "Token Confirmed ✓";
        showScriptPaymentModal("celebrate", "", cashfreeOrderId, token);

        setTimeout(() => {
            window.location.href = `token.html?token_id=${encodeURIComponent(token.id)}&order_id=${encodeURIComponent(cashfreeOrderId)}&receipt=true&celebrated=1`;
        }, 2400);

    } catch (error) {
        console.error("Cashfree verification error:", error);
        const reason = (error && error.name === "AbortError")
            ? "Payment verification timed out."
            : (error.message || "Unable to verify payment or create token.");
        showScriptPaymentModal("failed", reason, cashfreeOrderId);
        showMessage(reason, "error");
        resetPaymentButton();
    }
}
// =========================================================
// CLEAR OLD BOOKING DATA
// =========================================================

function clearOldBookingData() {

    const keys = [

        "tokenId",

        "tokenNumber",

        "tokenHospital",

        "tokenDepartment",

        "tokenDoctor",

        "tokenStatus",

        "tokenFee",

        "platformFee",

        "totalAmount",

        "hospital",

        "department",

        "doctor",

        "paymentStatus",

        "currentToken",

        "peopleAhead",

        "qarovia_cached_tokens",

        "allTokens",

        "patientTokens"

    ];


    keys.forEach(
        function (key) {

            localStorage.removeItem(
                key
            );

        }
    );

}


// =========================================================
// RESET PAYMENT BUTTON
// =========================================================

function resetPaymentButton() {

    paymentInProgress =
        false;


    updatePaymentButton();

}


// =========================================================
// MESSAGE
// =========================================================

function showMessage(
    message,
    type = "success"
) {

    const element =
        document.getElementById(
            "message"
        );


    if (!element) {

        console.log(
            message
        );

        return;

    }


    element.textContent =
        message;


    element.className =
        `message ${type}`;

}


// =========================================================
// LOGOUT
// =========================================================

function logout() {

    const keys = [

        "patientId",

        "patient_id",

        "patientName",

        "patient_name",

        "full_name",

        "patientEmail",

        "patient_email",

        "patientPhone",

        "patient_phone",

        "patient",

        "patient_logged_in",

        "patientToken",

        "patient_token",

        "token",

        "refreshToken",

        "refresh_token",

        "qarovia_cached_tokens",

        "allTokens",

        "patientTokens",

        "patientPicture",

        "googleId",

        "patientAccessToken",

        "selectedHospitalId",

        "selectedHospitalName",

        "selectedDoctorId",

        "selectedDoctorName",

        "selectedDepartment",

        "selectedTokenFee",

        "selectedPlatformFee",

        "selectedTotalAmount",

        "selectedHospitalTokenFee",

        "tokenId",

        "tokenNumber",

        "token",

        "tokenHospital",

        "tokenDepartment",

        "tokenDoctor",

        "tokenStatus",

        "tokenFee",

        "platformFee",

        "totalAmount",

        "hospital",

        "department",

        "doctor",

        "paymentStatus",

        "currentToken",

        "peopleAhead",

        "qarovia_cached_tokens",

        "allTokens",

        "patientTokens"

    ];


    keys.forEach(
        function (key) {

            localStorage.removeItem(
                key
            );

        }
    );


    window.location.href =
        "index.html";

}

// =========================================================
// LIVE USER PRESENCE HEARTBEAT
// =========================================================

function sendPatientHeartbeat() {
    try {
        const patientId = localStorage.getItem("patientId");
        const patientName = localStorage.getItem("patientName");
        const patientEmail = localStorage.getItem("patientEmail");
        const patientPhone = localStorage.getItem("patientPhone");
        const token = localStorage.getItem("patientToken") || localStorage.getItem("token") || "";

        const payload = {
            user_id: patientId ? String(patientId) : (patientPhone || patientEmail || "guest_patient"),
            user_role: "patient",
            user_name: patientName || (patientPhone ? `Patient (${patientPhone})` : "Active Patient"),
            user_email: patientEmail || null,
            user_phone: patientPhone || null,
            current_page: window.location.pathname.split("/").pop() || "patient_app"
        };

        const headers = { "Content-Type": "application/json" };
        if (token) {
            headers["Authorization"] = `Bearer ${token}`;
        }

        fetch(`${API}/api/heartbeat`, {
            method: "POST",
            headers: headers,
            body: JSON.stringify(payload)
        }).catch(() => {});
    } catch (e) {}
}

if (typeof window !== "undefined") {
    setTimeout(sendPatientHeartbeat, 1500);
    setInterval(sendPatientHeartbeat, 45000);
}
