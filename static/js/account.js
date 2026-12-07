(() => {
  const api = "/account/api/";
  const loginForm = document.querySelector("#login-form");
  const registerForm = document.querySelector("#register-form");
  const loginTab = document.querySelector("#login-tab");
  const registerTab = document.querySelector("#register-tab");
  const notice = document.querySelector("#notice");
  const authPanel = document.querySelector("#auth-panel");
  const profilePanel = document.querySelector("#profile-panel");
  const heading = document.querySelector("#auth-heading");
  const subtitle = document.querySelector("#auth-subtitle");
  let csrfToken = "";

  document.querySelector("#current-year").textContent = new Date().getFullYear();

  async function readJson(response) {
    let data = {};
    try { data = await response.json(); } catch (_) { /* handled below */ }
    if (!response.ok) throw new Error(data.error || "Something went wrong. Please try again.");
    return data;
  }

  async function refreshCsrf() {
    const response = await fetch(`${api}csrf/`, { credentials: "same-origin" });
    const data = await readJson(response);
    csrfToken = data.csrfToken;
  }

  async function apiPost(endpoint, payload) {
    if (!csrfToken) await refreshCsrf();
    const response = await fetch(`${api}${endpoint}/`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
      body: JSON.stringify(payload || {})
    });
    return readJson(response);
  }

  function showNotice(message, kind = "error") {
    notice.textContent = message;
    notice.className = `notice ${kind}`;
  }

  function clearNotice() {
    notice.textContent = "";
    notice.className = "notice hidden";
  }

  function setBusy(form, busy) {
    const button = form.querySelector("button[type='submit']");
    button.disabled = busy;
    button.querySelector("span").textContent = busy ? "Please wait…" : (form === loginForm ? "Sign in" : "Create account");
  }

  function showProfile(user) {
    authPanel.classList.add("hidden");
    profilePanel.classList.remove("hidden");
    const name = [user.first_name, user.last_name].filter(Boolean).join(" ") || user.username;
    document.querySelector("#profile-name").textContent = name;
    document.querySelector("#profile-username").textContent = `@${user.username}`;
    document.querySelector("#profile-email").textContent = user.email || "No email added";
    document.querySelector("#profile-initials").textContent =
      `${user.first_name?.[0] || user.username?.[0] || "E"}${user.last_name?.[0] || "Q"}`.toUpperCase();
  }

  function showAuth() {
    profilePanel.classList.add("hidden");
    authPanel.classList.remove("hidden");
  }

  function selectTab(tab) {
    clearNotice();
    const registering = tab === "register";
    registerForm.classList.toggle("hidden", !registering);
    loginForm.classList.toggle("hidden", registering);
    registerTab.classList.toggle("is-active", registering);
    loginTab.classList.toggle("is-active", !registering);
    registerTab.setAttribute("aria-selected", String(registering));
    loginTab.setAttribute("aria-selected", String(!registering));
    heading.textContent = registering ? "Create your account" : "Sign in to your account";
    subtitle.textContent = registering ? "A few details and your workspace is ready." : "Enter your details to access your workspace.";
  }

  loginTab.addEventListener("click", () => selectTab("login"));
  registerTab.addEventListener("click", () => selectTab("register"));

  loginForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearNotice();
    if (!loginForm.reportValidity()) return;
    const form = new FormData(loginForm);
    setBusy(loginForm, true);
    try {
      await apiPost("login", { username: form.get("username"), password: form.get("password") });
      await refreshCsrf(); // Django rotates the CSRF token when a session is established.
      const response = await fetch(`${api}me/`, { credentials: "same-origin" });
      showProfile((await readJson(response)).user);
    } catch (error) { showNotice(error.message); }
    finally { setBusy(loginForm, false); }
  });

  registerForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearNotice();
    if (!registerForm.reportValidity()) return;
    const form = new FormData(registerForm);
    setBusy(registerForm, true);
    try {
      await apiPost("register", {
        first_name: form.get("first_name"), last_name: form.get("last_name"),
        username: form.get("username"), email: form.get("email"),
        password: form.get("password"), password_confirm: form.get("password_confirm")
      });
      await refreshCsrf();
      const response = await fetch(`${api}me/`, { credentials: "same-origin" });
      showProfile((await readJson(response)).user);
    } catch (error) { showNotice(error.message); }
    finally { setBusy(registerForm, false); }
  });

  document.querySelector("#logout-button").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    clearNotice();
    try {
      await apiPost("logout");
      showAuth();
      selectTab("login");
      loginForm.reset();
      await refreshCsrf();
      showNotice("You have signed out successfully.", "success");
    } catch (error) { showNotice(error.message); }
    finally { button.disabled = false; }
  });

  (async () => {
    try {
      await refreshCsrf();
      const response = await fetch(`${api}me/`, { credentials: "same-origin" });
      if (response.ok) showProfile((await response.json()).user);
      else if (response.status !== 401) showNotice("Could not load your account. Please refresh the page.");
    } catch (_) { showNotice("Could not connect to eQA. Check your connection and refresh."); }
  })();
})();
