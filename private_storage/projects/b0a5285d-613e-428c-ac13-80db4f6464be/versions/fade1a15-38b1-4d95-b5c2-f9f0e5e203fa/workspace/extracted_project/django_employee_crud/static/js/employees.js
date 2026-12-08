(() => {
    "use strict";

    const API_URL = "/api/v1/employees/";
    const elements = {
        total: document.getElementById("total-employees"),
        currentCount: document.getElementById("current-page-count"),
        loading: document.getElementById("loading-state"),
        error: document.getElementById("error-state"),
        errorMessage: document.getElementById("error-message"),
        tableWrapper: document.getElementById("table-wrapper"),
        tableBody: document.getElementById("employee-table-body"),
        empty: document.getElementById("empty-state"),
        search: document.getElementById("search-input"),
        status: document.getElementById("status-filter"),
        summary: document.getElementById("pagination-summary"),
        pageIndicator: document.getElementById("page-indicator"),
        previous: document.getElementById("previous-page"),
        next: document.getElementById("next-page"),
        modal: document.getElementById("employee-modal"),
        modalTitle: document.getElementById("modal-title"),
        form: document.getElementById("employee-form"),
        formError: document.getElementById("form-error"),
        save: document.getElementById("save-employee"),
        toast: document.getElementById("toast"),
    };

    const state = { page: 1, totalPages: 1, count: 0, editingId: null, searchTimer: null, toastTimer: null };
    const csrfToken = document.querySelector('[name="csrfmiddlewaretoken"]')?.value || getCookie("csrftoken");

    function getCookie(name) {
        const prefix = `${name}=`;
        const item = document.cookie.split(";").map(value => value.trim()).find(value => value.startsWith(prefix));
        return item ? decodeURIComponent(item.slice(prefix.length)) : "";
    }

    async function apiRequest(url, options = {}) {
        const method = (options.method || "GET").toUpperCase();
        const headers = { Accept: "application/json", ...(options.headers || {}) };
        if (options.body) headers["Content-Type"] = "application/json";
        if (!["GET", "HEAD", "OPTIONS"].includes(method)) headers["X-CSRFToken"] = csrfToken;

        const response = await fetch(url, {
            ...options,
            method,
            headers,
            credentials: "same-origin",
        });

        if (response.status === 204) return null;
        const contentType = response.headers.get("content-type") || "";
        const payload = contentType.includes("application/json") ? await response.json() : null;
        if (!response.ok) {
            if (response.status === 401 || response.status === 403) {
                throw new Error("Your session may have expired or the request was rejected. Refresh the page and sign in again.");
            }
            throw new Error(formatApiError(payload) || `Request failed (${response.status}).`);
        }
        return payload;
    }

    function formatApiError(payload) {
        if (!payload) return "";
        if (typeof payload.detail === "string") return payload.detail;
        return Object.entries(payload).map(([field, messages]) => {
            const text = Array.isArray(messages) ? messages.join(" ") : String(messages);
            return `${field.replaceAll("_", " ")}: ${text}`;
        }).join(" · ");
    }

    function escapeHtml(value) {
        return String(value ?? "").replace(/[&<>"']/g, char => ({
            "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
        }[char]));
    }

    function formatDate(value) {
        if (!value) return "—";
        const date = new Date(`${value}T00:00:00`);
        return Number.isNaN(date.getTime()) ? escapeHtml(value) : new Intl.DateTimeFormat(undefined, {
            day: "2-digit", month: "short", year: "numeric",
        }).format(date);
    }

    function renderRows(employees) {
        elements.tableBody.innerHTML = employees.map(employee => {
            const initials = `${employee.first_name?.[0] || ""}${employee.last_name?.[0] || ""}`.toUpperCase();
            const active = employee.status === "active";
            return `
                <tr class="transition hover:bg-slate-50/70">
                    <td class="whitespace-nowrap px-5 py-4">
                        <div class="flex items-center gap-3">
                            <span class="flex h-9 w-9 items-center justify-center rounded-full bg-indigo-50 text-xs font-semibold text-indigo-700">${escapeHtml(initials)}</span>
                            <span>
                                <span class="block text-sm font-semibold text-slate-900">${escapeHtml(employee.full_name || `${employee.first_name} ${employee.last_name}`)}</span>
                                <span class="mt-0.5 block text-xs text-slate-500">${escapeHtml(employee.email)}</span>
                            </span>
                        </div>
                    </td>
                    <td class="whitespace-nowrap px-5 py-4 text-sm text-slate-600">${escapeHtml(employee.department)}</td>
                    <td class="whitespace-nowrap px-5 py-4 text-sm text-slate-600">${escapeHtml(employee.job_title)}</td>
                    <td class="whitespace-nowrap px-5 py-4 text-sm text-slate-600">${formatDate(employee.date_joined)}</td>
                    <td class="whitespace-nowrap px-5 py-4"><span class="inline-flex rounded-full px-2.5 py-1 text-xs font-semibold ${active ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-600"}">${active ? "Active" : "Inactive"}</span></td>
                    <td class="whitespace-nowrap px-5 py-4 text-right">
                        <div class="flex justify-end gap-2">
                            <button type="button" data-action="edit" data-id="${employee.id}" class="rounded-md px-2.5 py-1.5 text-xs font-semibold text-indigo-700 hover:bg-indigo-50">Edit</button>
                            <button type="button" data-action="delete" data-id="${employee.id}" data-name="${escapeHtml(employee.full_name)}" class="rounded-md px-2.5 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50">Delete</button>
                        </div>
                    </td>
                </tr>`;
        }).join("");
    }

    function setView(view) {
        elements.loading.classList.toggle("hidden", view !== "loading");
        elements.error.classList.toggle("hidden", view !== "error");
        elements.tableWrapper.classList.toggle("hidden", view !== "table");
        elements.empty.classList.toggle("hidden", view !== "empty");
    }

    async function loadEmployees() {
        setView("loading");
        const params = new URLSearchParams({ page: String(state.page), page_size: "10", ordering: "last_name,first_name" });
        const search = elements.search.value.trim();
        const status = elements.status.value;
        if (search) params.set("search", search);
        if (status) params.set("status", status);

        try {
            const data = await apiRequest(`${API_URL}?${params.toString()}`);
            state.count = data.count;
            state.totalPages = Math.max(1, Math.ceil(data.count / 10));
            if (state.page > state.totalPages) {
                state.page = state.totalPages;
                return loadEmployees();
            }
            elements.total.textContent = data.count.toLocaleString();
            elements.currentCount.textContent = data.results.length.toLocaleString();
            const start = data.count ? ((state.page - 1) * 10) + 1 : 0;
            const end = Math.min(state.page * 10, data.count);
            elements.summary.textContent = `Showing ${start}–${end} of ${data.count} employees`;
            elements.pageIndicator.textContent = `Page ${state.page} of ${state.totalPages}`;
            elements.previous.disabled = state.page <= 1;
            elements.next.disabled = state.page >= state.totalPages;
            renderRows(data.results);
            setView(data.results.length ? "table" : "empty");
        } catch (error) {
            elements.errorMessage.textContent = error.message;
            setView("error");
        }
    }

    function openModal(employee = null) {
        state.editingId = employee?.id ?? null;
        elements.form.reset();
        elements.formError.classList.add("hidden");
        elements.modalTitle.textContent = employee ? "Edit employee" : "Add employee";
        elements.save.textContent = employee ? "Save changes" : "Save employee";
        if (employee) {
            for (const field of ["first_name", "last_name", "email", "phone", "job_title", "department", "date_joined", "status"]) {
                elements.form.elements[field].value = employee[field] ?? "";
            }
        } else {
            elements.form.elements.status.value = "active";
        }
        elements.modal.classList.remove("hidden");
        elements.modal.classList.add("flex");
        document.getElementById("first_name").focus();
    }

    function closeModal() {
        elements.modal.classList.add("hidden");
        elements.modal.classList.remove("flex");
        state.editingId = null;
    }

    function showToast(message) {
        elements.toast.textContent = message;
        elements.toast.classList.remove("hidden");
        window.clearTimeout(state.toastTimer);
        state.toastTimer = window.setTimeout(() => elements.toast.classList.add("hidden"), 3200);
    }

    function showFormError(message) {
        elements.formError.textContent = message;
        elements.formError.classList.remove("hidden");
    }

    async function saveEmployee(event) {
        event.preventDefault();
        elements.save.disabled = true;
        elements.save.textContent = "Saving…";
        elements.formError.classList.add("hidden");
        const formData = new FormData(elements.form);
        const payload = Object.fromEntries(formData.entries());
        const isEditing = Boolean(state.editingId);
        const url = isEditing ? `${API_URL}${state.editingId}/` : API_URL;
        const method = isEditing ? "PUT" : "POST";
        try {
            await apiRequest(url, { method, body: JSON.stringify(payload) });
            closeModal();
            showToast(isEditing ? "Employee updated successfully." : "Employee created successfully.");
            state.page = 1;
            await loadEmployees();
        } catch (error) {
            showFormError(error.message);
        } finally {
            elements.save.disabled = false;
            elements.save.textContent = isEditing ? "Save changes" : "Save employee";
        }
    }

    async function handleTableAction(event) {
        const button = event.target.closest("button[data-action]");
        if (!button) return;
        const id = button.dataset.id;
        const action = button.dataset.action;
        if (action === "edit") {
            try {
                const employee = await apiRequest(`${API_URL}${id}/`);
                openModal(employee);
            } catch (error) {
                showToast(error.message);
            }
        }
        if (action === "delete") {
            const name = button.dataset.name || "this employee";
            if (!window.confirm(`Delete ${name}? This action cannot be undone.`)) return;
            button.disabled = true;
            try {
                await apiRequest(`${API_URL}${id}/`, { method: "DELETE" });
                showToast("Employee deleted successfully.");
                await loadEmployees();
            } catch (error) {
                showToast(error.message);
                button.disabled = false;
            }
        }
    }

    document.getElementById("open-create-modal").addEventListener("click", () => openModal());
    document.getElementById("close-modal").addEventListener("click", closeModal);
    document.getElementById("cancel-modal").addEventListener("click", closeModal);
    elements.modal.addEventListener("click", event => { if (event.target === elements.modal) closeModal(); });
    elements.form.addEventListener("submit", saveEmployee);
    elements.tableBody.addEventListener("click", handleTableAction);
    elements.previous.addEventListener("click", () => { if (state.page > 1) { state.page -= 1; loadEmployees(); } });
    elements.next.addEventListener("click", () => { if (state.page < state.totalPages) { state.page += 1; loadEmployees(); } });
    document.getElementById("retry-button").addEventListener("click", loadEmployees);
    elements.search.addEventListener("input", () => {
        window.clearTimeout(state.searchTimer);
        state.searchTimer = window.setTimeout(() => { state.page = 1; loadEmployees(); }, 300);
    });
    elements.status.addEventListener("change", () => { state.page = 1; loadEmployees(); });
    document.addEventListener("keydown", event => { if (event.key === "Escape" && !elements.modal.classList.contains("hidden")) closeModal(); });

    loadEmployees();
})();
