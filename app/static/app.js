const TOKEN_KEY = "task_tracker_token";

const els = {
  alert: document.getElementById("alert-banner"),
  backendBadge: document.getElementById("backend-badge"),
  userBadge: document.getElementById("user-badge"),
  logoutBtn: document.getElementById("logout-btn"),
  authSection: document.getElementById("auth-section"),
  appSection: document.getElementById("app-section"),
  tabLogin: document.getElementById("tab-login"),
  tabRegister: document.getElementById("tab-register"),
  loginForm: document.getElementById("login-form"),
  registerForm: document.getElementById("register-form"),
  taskForm: document.getElementById("task-form"),
  filterStatus: document.getElementById("filter-status"),
  filterPriority: document.getElementById("filter-priority"),
  taskList: document.getElementById("task-list"),
  emptyState: document.getElementById("empty-state"),
  statTotal: document.getElementById("stat-total"),
  statTodo: document.getElementById("stat-todo"),
  statInProgress: document.getElementById("stat-in-progress"),
  statDone: document.getElementById("stat-done"),
  editDialog: document.getElementById("edit-dialog"),
  editForm: document.getElementById("edit-form"),
  cancelEdit: document.getElementById("cancel-edit"),
};

function getToken() {
  return localStorage.getItem(TOKEN_KEY) || "";
}

function setToken(token) {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

function showAlert(message) {
  if (!message) {
    els.alert.hidden = true;
    els.alert.textContent = "";
    return;
  }
  els.alert.textContent = message;
  els.alert.hidden = false;
}

async function apiFetch(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  const token = getToken();
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  const response = await fetch(path, { ...options, headers });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || `Request failed (${response.status})`);
  }
  return payload;
}

function switchAuthTab(mode) {
  const isLogin = mode === "login";
  els.tabLogin.classList.toggle("active", isLogin);
  els.tabRegister.classList.toggle("active", !isLogin);
  els.tabLogin.setAttribute("aria-selected", String(isLogin));
  els.tabRegister.setAttribute("aria-selected", String(!isLogin));
  els.loginForm.hidden = !isLogin;
  els.registerForm.hidden = isLogin;
  showAlert("");
}

function setLoggedInUI(user) {
  const loggedIn = Boolean(user);
  els.authSection.hidden = loggedIn;
  els.appSection.hidden = !loggedIn;
  els.logoutBtn.hidden = !loggedIn;
  els.userBadge.hidden = !loggedIn;
  els.userBadge.textContent = user ? `@${user.username}` : "";
}

function formatLabel(value) {
  return value.replace("_", " ");
}

function renderTasks(tasks) {
  els.taskList.replaceChildren();
  els.emptyState.hidden = tasks.length > 0;

  for (const task of tasks) {
    const item = document.createElement("article");
    item.className = "task-item";

    const main = document.createElement("div");
    main.className = "task-main";

    const title = document.createElement("h3");
    title.className = "task-title";
    title.textContent = task.title;
    main.appendChild(title);

    if (task.description) {
      const desc = document.createElement("p");
      desc.className = "task-desc";
      desc.textContent = task.description;
      main.appendChild(desc);
    }

    const pills = document.createElement("div");
    pills.className = "task-pills";

    const statusPill = document.createElement("span");
    statusPill.className = `pill ${task.status === "done" ? "pill-done" : ""}`;
    statusPill.textContent = formatLabel(task.status);

    const priorityPill = document.createElement("span");
    priorityPill.className = `pill pill-${task.priority}`;
    priorityPill.textContent = `${task.priority} priority`;

    pills.append(statusPill, priorityPill);
    main.appendChild(pills);

    const actions = document.createElement("div");
    actions.className = "task-actions";

    const nextStatus = task.status === "todo" ? "in_progress" : task.status === "in_progress" ? "done" : "todo";
    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "btn btn-secondary btn-sm";
    toggleBtn.textContent = `Mark ${formatLabel(nextStatus)}`;
    toggleBtn.addEventListener("click", () => updateTaskStatus(task.id, nextStatus));

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-secondary btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditDialog(task));

    const deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "btn btn-danger btn-sm";
    deleteBtn.textContent = "Delete";
    deleteBtn.addEventListener("click", () => deleteTask(task.id));

    actions.append(toggleBtn, editBtn, deleteBtn);
    item.append(main, actions);
    els.taskList.appendChild(item);
  }
}

async function refreshDashboard() {
  const params = new URLSearchParams();
  if (els.filterStatus.value) params.set("status", els.filterStatus.value);
  if (els.filterPriority.value) params.set("priority", els.filterPriority.value);
  const query = params.toString() ? `?${params.toString()}` : "";

  const [tasksData, statsData] = await Promise.all([
    apiFetch(`/api/tasks${query}`),
    apiFetch("/api/tasks/stats"),
  ]);

  renderTasks(tasksData.tasks);
  els.statTotal.textContent = String(statsData.total);
  els.statTodo.textContent = String(statsData.by_status.todo || 0);
  els.statInProgress.textContent = String(statsData.by_status.in_progress || 0);
  els.statDone.textContent = String(statsData.by_status.done || 0);
}

async function updateTaskStatus(taskId, status) {
  try {
    showAlert("");
    await apiFetch(`/api/tasks/${taskId}`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    });
    await refreshDashboard();
  } catch (err) {
    showAlert(err.message);
  }
}

async function deleteTask(taskId) {
  try {
    showAlert("");
    await apiFetch(`/api/tasks/${taskId}`, { method: "DELETE" });
    await refreshDashboard();
  } catch (err) {
    showAlert(err.message);
  }
}

function openEditDialog(task) {
  document.getElementById("edit-id").value = String(task.id);
  document.getElementById("edit-title").value = task.title;
  document.getElementById("edit-description").value = task.description || "";
  document.getElementById("edit-status").value = task.status;
  document.getElementById("edit-priority").value = task.priority;
  els.editDialog.showModal();
}

async function loadBackendInfo() {
  try {
    const info = await apiFetch("/api/info");
    if (info.backends) {
      els.backendBadge.textContent = `db: ${info.backends.database} · cache: ${info.backends.cache}`;
      els.backendBadge.hidden = false;
    }
  } catch {
    // Non-critical metadata badge
  }
}

async function bootstrap() {
  loadBackendInfo();
  if (!getToken()) {
    setLoggedInUI(null);
    return;
  }
  try {
    const data = await apiFetch("/api/auth/me");
    setLoggedInUI(data.user);
    await refreshDashboard();
  } catch {
    setToken("");
    setLoggedInUI(null);
  }
}

els.tabLogin.addEventListener("click", () => switchAuthTab("login"));
els.tabRegister.addEventListener("click", () => switchAuthTab("register"));

els.loginForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    showAlert("");
    const data = await apiFetch("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({
        username: document.getElementById("login-identifier").value,
        password: document.getElementById("login-password").value,
      }),
    });
    setToken(data.access_token);
    setLoggedInUI(data.user);
    els.loginForm.reset();
    await refreshDashboard();
  } catch (err) {
    showAlert(err.message);
  }
});

els.registerForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    showAlert("");
    const data = await apiFetch("/api/auth/register", {
      method: "POST",
      body: JSON.stringify({
        username: document.getElementById("reg-username").value,
        email: document.getElementById("reg-email").value,
        password: document.getElementById("reg-password").value,
      }),
    });
    setToken(data.access_token);
    setLoggedInUI(data.user);
    els.registerForm.reset();
    await refreshDashboard();
  } catch (err) {
    showAlert(err.message);
  }
});

els.logoutBtn.addEventListener("click", async () => {
  try {
    await apiFetch("/api/auth/logout", { method: "POST" });
  } catch {
    // Clear local session regardless
  }
  setToken("");
  setLoggedInUI(null);
  showAlert("");
});

els.taskForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    showAlert("");
    await apiFetch("/api/tasks", {
      method: "POST",
      body: JSON.stringify({
        title: document.getElementById("task-title").value,
        description: document.getElementById("task-description").value,
        priority: document.getElementById("task-priority").value,
        status: document.getElementById("task-status").value,
      }),
    });
    els.taskForm.reset();
    await refreshDashboard();
  } catch (err) {
    showAlert(err.message);
  }
});

els.editForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const taskId = document.getElementById("edit-id").value;
  try {
    showAlert("");
    await apiFetch(`/api/tasks/${taskId}`, {
      method: "PATCH",
      body: JSON.stringify({
        title: document.getElementById("edit-title").value,
        description: document.getElementById("edit-description").value,
        status: document.getElementById("edit-status").value,
        priority: document.getElementById("edit-priority").value,
      }),
    });
    els.editDialog.close();
    await refreshDashboard();
  } catch (err) {
    showAlert(err.message);
  }
});

els.cancelEdit.addEventListener("click", () => els.editDialog.close());
els.filterStatus.addEventListener("change", () => refreshDashboard().catch((err) => showAlert(err.message)));
els.filterPriority.addEventListener("change", () => refreshDashboard().catch((err) => showAlert(err.message)));

bootstrap();
