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

    // ---- drag to reorder ---------------------------------------------------
    // Grab the dots on the left of a row and move it (mouse, finger or pen):
    // the row lifts off the sheet like a card, follows the pointer, and the
    // rows it passes slide out of its way. With the dots focused, the up /
    // down arrow keys move it too. The new order is saved when it is dropped.
    const list = document.getElementById("todoList");
    if (list) {
        const calm = window.matchMedia("(prefers-reduced-motion: reduce)");
        const rows = () => Array.from(list.querySelectorAll(":scope > .todo-item"));
        const shown = () => rows().filter((r) => r.offsetParent !== null);

        function renumber() {
            rows().forEach((row, i) => {
                const badge = row.querySelector(".todo-id");
                if (badge) badge.textContent = String(i + 1);
            });
        }

        const currentOrder = () => rows().map((r) => r.dataset.id).join(",");
        let savedOrder = currentOrder();
        let saveTimer = null;

        function saveOrder() {
            const order = currentOrder();
            if (order === savedOrder) return;
            savedOrder = order;
            post(list.dataset.reorderUrl, new URLSearchParams({ order, week: page.dataset.week })).catch(() => {
                window.location.reload(); // couldn't save -- show what the server has
            });
        }

        // Run `change` (which reorders the DOM) and slide every other row from
        // where it was to where it now is.
        function slideRows(change, except) {
            const before = new Map(shown().map((r) => [r, r.getBoundingClientRect().top]));
            change();
            if (calm.matches) return;
            shown().forEach((r) => {
                if (r === except || !before.has(r)) return;
                const dy = before.get(r) - r.getBoundingClientRect().top;
                if (Math.abs(dy) < 1) return;
                r.animate(
                    [{ transform: `translateY(${dy}px)` }, { transform: "translateY(0)" }],
                    { duration: 200, easing: "cubic-bezier(.2,.8,.2,1)" }
                );
            });
        }

        // ---- pointer (mouse / touch / pen)
        let dragging = null;

        // Put the lifted row under the pointer (it stays in its slot in the
        // DOM; only its drawing is offset).
        function carry() {
            const row = dragging.row;
            row.style.transform = "none";
            const natural = row.getBoundingClientRect().top;
            dragging.ty = dragging.y - dragging.grab - natural;
            row.style.transform = `translateY(${dragging.ty}px) scale(1.015)`;
        }

        // Move the row in the DOM once its centre passes the middle of a neighbour.
        function sortByPosition() {
            const row = dragging.row;
            const vis = shown();
            const at = vis.indexOf(row);
            let top = list.getBoundingClientRect().top;
            const mids = new Map();
            vis.forEach((r) => {
                mids.set(r, top + r.offsetHeight / 2);
                top += r.offsetHeight;
            });
            const centre = dragging.y - dragging.grab + row.offsetHeight / 2;
            let moved = null;
            for (let i = vis.length - 1; i > at; i--) {
                if (centre > mids.get(vis[i])) {
                    moved = () => list.insertBefore(row, vis[i].nextElementSibling);
                    break;
                }
            }
            if (!moved) {
                for (let i = 0; i < at; i++) {
                    if (centre < mids.get(vis[i])) {
                        moved = () => list.insertBefore(row, vis[i]);
                        break;
                    }
                }
            }
            if (moved) slideRows(moved, row);
        }

        list.addEventListener("pointerdown", (event) => {
            const handle = event.target.closest(".todo-drag");
            if (!handle || (event.pointerType === "mouse" && event.button !== 0)) return;
            event.preventDefault();
            const row = handle.closest(".todo-item");
            dragging = {
                row,
                handle,
                id: event.pointerId,
                y: event.clientY,
                grab: event.clientY - row.getBoundingClientRect().top,
                ty: 0,
            };
            try {
                handle.setPointerCapture(event.pointerId);
            } catch (err) {
                /* capture is only an extra; the list-level listeners still get the moves */
            }
            row.classList.add("is-dragging");
            list.classList.add("is-sorting");
            carry();
        });

        list.addEventListener("pointermove", (event) => {
            if (!dragging || event.pointerId !== dragging.id) return;
            dragging.y = event.clientY;
            sortByPosition();
            carry();
            // keep the row in view while dragging near the top / bottom edge
            if (dragging.y < 70) window.scrollBy(0, -14);
            else if (dragging.y > window.innerHeight - 70) window.scrollBy(0, 14);
        });

        function endDrag(event) {
            if (!dragging || event.pointerId !== dragging.id) return;
            const { row, handle } = dragging;
            const from = row.getBoundingClientRect().top;
            row.style.transform = "";
            const dy = from - row.getBoundingClientRect().top;
            dragging = null;
            // settle into the slot
            if (!calm.matches && Math.abs(dy) > 1) {
                row.animate(
                    [{ transform: `translateY(${dy}px) scale(1.015)` }, { transform: "translateY(0) scale(1)" }],
                    { duration: 180, easing: "cubic-bezier(.2,.8,.2,1)" }
                );
            }
            row.classList.remove("is-dragging");
            list.classList.remove("is-sorting");
            handle.focus({ preventScroll: true });
            renumber();
            saveOrder();
        }
        list.addEventListener("pointerup", endDrag);
        list.addEventListener("pointercancel", endDrag);

        // ---- keyboard
        list.addEventListener("keydown", (event) => {
            const handle = event.target.closest(".todo-drag");
            if (!handle || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return;
            event.preventDefault();
            const row = handle.closest(".todo-item");
            const vis = shown();
            const at = vis.indexOf(row);
            let moved = null;
            if (event.key === "ArrowUp" && at > 0) moved = () => list.insertBefore(row, vis[at - 1]);
            else if (event.key === "ArrowDown" && at < vis.length - 1) moved = () => list.insertBefore(vis[at + 1], row);
            if (!moved) return;
            slideRows(moved, null);
            handle.focus();
            renumber();
            clearTimeout(saveTimer);
            saveTimer = setTimeout(saveOrder, 400);
        });
    }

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
