// My Week (apps/todo) -- progressive enhancement only. Every action also works
// as a plain form post without this file.
(function () {
    "use strict";

    const page = document.querySelector(".todo-page");
    if (!page) return;

    // ---- confirm before destructive forms ---------------------------------
    page.addEventListener("submit", (event) => {
        const msg = event.target.dataset && event.target.dataset.confirm;
        if (msg && !window.confirm(msg)) event.preventDefault();
    });

    // ---- progress + row state without reloading ----------------------------
    function updateProgress(p) {
        const text = document.getElementById("todoProgressText");
        const pct = document.getElementById("todoProgressPct");
        const fill = document.getElementById("todoProgressFill");
        const bar = document.getElementById("todoProgressBar");
        const clear = document.getElementById("todoClearDoneForm");
        if (text) text.textContent = p.total ? `${p.done} of ${p.total} done` : "No tasks yet";
        if (pct) pct.textContent = `${p.pct}%`;
        if (fill) fill.style.width = `${p.pct}%`;
        if (bar) bar.setAttribute("aria-valuenow", String(p.pct));
        if (clear) clear.hidden = !p.done;
    }

    function applyRowState(item, data) {
        const slug = data.status.toLowerCase().replace(/\s+/g, "-");
        item.className = item.className.replace(/\bstatus-\S+/g, "").trim();
        item.classList.add(`status-${slug}`);
        item.classList.toggle("is-done", data.done);
        const check = item.querySelector(".todo-check");
        if (check) check.setAttribute("aria-checked", data.done ? "true" : "false");
        const select = item.querySelector(".todo-status-select");
        if (select) select.value = data.status;
        const edit = item.querySelector(".todo-edit-btn");
        if (edit) edit.dataset.status = data.status;
    }

    async function post(url, body) {
        const res = await fetch(url, {
            method: "POST",
            headers: { "X-Requested-With": "fetch" },
            credentials: "same-origin",
            body,
        });
        if (res.status === 404) {
            window.location.reload(); // the task was removed elsewhere; show the current list
            return new Promise(() => {});
        }
        if (!res.ok) throw new Error(String(res.status));
        return res.json();
    }

    // tick / untick
    page.addEventListener("submit", async (event) => {
        const form = event.target;
        if (!form.classList.contains("todo-toggle-form") || event.defaultPrevented) return;
        event.preventDefault();
        try {
            const data = await post(form.action);
            applyRowState(form.closest(".todo-item"), data);
            updateProgress(data.progress);
        } catch (err) {
            form.submit(); // fall back to a normal post + redirect
        }
    });

    // change status from the dropdown
    page.addEventListener("change", async (event) => {
        const select = event.target.closest(".todo-status-select");
        if (!select) return;
        const item = select.closest(".todo-item");
        const previous = item.querySelector(".todo-edit-btn").dataset.status;
        const body = new URLSearchParams({ status: select.value });
        try {
            const data = await post(select.dataset.url, body);
            applyRowState(item, data);
            updateProgress(data.progress);
        } catch (err) {
            select.value = previous; // couldn't save -- put it back
            window.location.reload();
        }
    });

    // ---- hide completed (remembered per browser) --------------------------
    const hideBox = document.getElementById("todoHideDone");
    const KEY = "raid.todo.hideDone";
    function applyHideDone() {
        page.classList.toggle("hide-done", !!(hideBox && hideBox.checked));
    }
    if (hideBox) {
        hideBox.checked = localStorage.getItem(KEY) === "1";
        hideBox.addEventListener("change", () => {
            localStorage.setItem(KEY, hideBox.checked ? "1" : "0");
            applyHideDone();
        });
        applyHideDone();
    }

    // ---- edit dialog -------------------------------------------------------
    const dialog = document.getElementById("todoEditDialog");
    const editForm = document.getElementById("todoEditForm");
    if (dialog && editForm) {
        page.addEventListener("click", (event) => {
            const btn = event.target.closest(".todo-edit-btn");
            if (!btn) return;
            editForm.action = `/todo/${btn.dataset.id}/edit`;
            editForm.elements.title.value = btn.dataset.title;
            editForm.elements.notes.value = btn.dataset.notes;
            editForm.elements.due.value = btn.dataset.due;
            editForm.elements.status.value = btn.dataset.status;
            editForm.elements.priority.value = btn.dataset.priority;
            if (typeof dialog.showModal === "function") dialog.showModal();
            else dialog.setAttribute("open", "");
            editForm.elements.title.focus();
        });
        document.getElementById("todoEditCancel").addEventListener("click", () => dialog.close());
        dialog.addEventListener("click", (event) => {
            if (event.target === dialog) dialog.close(); // click on the backdrop
        });
    }

    // ---- add-work dialog ---------------------------------------------------
    const addDialog = document.getElementById("todoAddDialog");
    const addOpen = document.getElementById("todoAddOpen");
    function openAdd() {
        if (!addDialog) return;
        if (typeof addDialog.showModal === "function") addDialog.showModal();
        else addDialog.setAttribute("open", "");
        const title = addDialog.querySelector('[name="title"]');
        if (title) title.focus();
    }
    if (addDialog && addOpen) {
        addOpen.addEventListener("click", openAdd);
        document.getElementById("todoAddCancel").addEventListener("click", () => addDialog.close());
        addDialog.addEventListener("click", (event) => {
            if (event.target === addDialog) addDialog.close();
        });
    }

    // ---- "/" opens the add-work dialog -------------------------------------
    document.addEventListener("keydown", (event) => {
        if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey) return;
        const tag = (document.activeElement && document.activeElement.tagName) || "";
        if (["INPUT", "TEXTAREA", "SELECT"].includes(tag)) return;
        if (addDialog) {
            event.preventDefault();
            openAdd();
        }
    });
})();
