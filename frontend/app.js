const API = "/api/issues";
const list = document.querySelector("#issue-list");
const dialog = document.querySelector("#issue-dialog");
const form = document.querySelector("#issue-form");
const notice = document.querySelector("#notice");
let issues = [];
let editingId = null;

async function request(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...options.headers },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error || `Request failed (${response.status})`);
  }
  return response.status === 204 ? null : response.json();
}

function showNotice(message, success = false) {
  notice.textContent = message;
  notice.className = success ? "notice success" : "notice";
  notice.hidden = false;
  window.setTimeout(() => { notice.hidden = true; }, 4500);
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}

function statusClass(status) {
  return status === "Done" ? "status-done" : status === "In Progress" ? "status-progress" : "status-open";
}

function render() {
  const query = document.querySelector("#search").value.trim().toLowerCase();
  const status = document.querySelector("#status-filter").value;
  const visible = issues.filter((issue) =>
    (!status || issue.status === status) &&
    `${issue.title} ${issue.description} ${issue.assignee}`.toLowerCase().includes(query)
  );
  document.querySelector("#issue-count").textContent = `${visible.length} issue${visible.length === 1 ? "" : "s"}`;
  document.querySelector("#empty-state").hidden = visible.length > 0;
  list.innerHTML = visible.map((issue) => `
    <tr>
      <td><span class="issue-key">TRK-${issue.id}</span><span class="issue-title">${escapeHtml(issue.title)}</span></td>
      <td><span class="badge ${statusClass(issue.status)}">${escapeHtml(issue.status)}</span></td>
      <td><span class="priority-${issue.priority.toLowerCase()}">● ${escapeHtml(issue.priority)}</span></td>
      <td>${escapeHtml(issue.assignee || "Unassigned")}</td>
      <td>${new Date(issue.updated_at).toLocaleDateString()}</td>
      <td><div class="row-actions"><button class="icon-button" data-edit="${issue.id}" aria-label="Edit ${escapeHtml(issue.title)}">✎</button><button class="icon-button" data-delete="${issue.id}" aria-label="Delete ${escapeHtml(issue.title)}">×</button></div></td>
    </tr>`).join("");
}

async function loadIssues() {
  try {
    issues = await request(API);
    render();
    document.querySelector("#api-status").textContent = "online";
  } catch (error) {
    list.innerHTML = `<tr><td class="loading" colspan="6">${escapeHtml(error.message)}. Try refreshing.</td></tr>`;
    document.querySelector("#api-status").textContent = "offline";
    document.querySelector(".status-dot").style.background = "#de350b";
  }
}

function openCreate() {
  editingId = null;
  form.reset();
  document.querySelector("#dialog-title").textContent = "Create issue";
  document.querySelector("#save-issue").textContent = "Create issue";
  dialog.showModal();
}

function openEdit(issue) {
  editingId = issue.id;
  form.elements.title.value = issue.title;
  form.elements.description.value = issue.description;
  form.elements.status.value = issue.status;
  form.elements.priority.value = issue.priority;
  form.elements.assignee.value = issue.assignee;
  document.querySelector("#dialog-title").textContent = `Edit TRK-${issue.id}`;
  document.querySelector("#save-issue").textContent = "Save changes";
  dialog.showModal();
}

document.querySelector("#open-create").addEventListener("click", openCreate);
document.querySelector("#empty-create").addEventListener("click", openCreate);
document.querySelector("#search").addEventListener("input", render);
document.querySelector("#status-filter").addEventListener("change", render);

list.addEventListener("click", async (event) => {
  const editButton = event.target.closest("[data-edit]");
  const deleteButton = event.target.closest("[data-delete]");
  if (editButton) {
    openEdit(issues.find((issue) => issue.id === Number(editButton.dataset.edit)));
  }
  if (deleteButton) {
    const id = Number(deleteButton.dataset.delete);
    if (!window.confirm(`Delete TRK-${id}? This cannot be undone.`)) return;
    try {
      await request(`${API}/${id}`, { method: "DELETE" });
      showNotice(`TRK-${id} deleted.`, true);
      await loadIssues();
    } catch (error) {
      showNotice(error.message);
    }
  }
});

form.addEventListener("submit", async (event) => {
  if (event.submitter?.value === "cancel") return;
  event.preventDefault();
  const values = Object.fromEntries(new FormData(form));
  const isEditing = editingId !== null;
  try {
    await request(isEditing ? `${API}/${editingId}` : API, {
      method: isEditing ? "PATCH" : "POST",
      body: JSON.stringify(values),
    });
    dialog.close();
    showNotice(isEditing ? "Issue updated." : "Issue created.", true);
    await loadIssues();
  } catch (error) {
    showNotice(error.message);
  }
});

fetch("/health/ready").catch(() => {});
loadIssues();
