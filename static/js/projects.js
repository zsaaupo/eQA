(() => {
  const accountApi = "/account/api/";
  const projectApi = "/project/api/";
  const list = document.querySelector("#project-list");
  const detail = document.querySelector("#project-detail");
  const notice = document.querySelector("#workspace-notice");
  let csrfToken = "";
  let projects = [];
  let projectListRequest = 0;
  let selectedProject = null;
  const pollers = new Map();

  async function json(response) {
    let data = {};
    try { data = await response.json(); } catch (_) { /* response may be empty */ }
    if (!response.ok) {
      const message = data.detail || data.error || Object.values(data).flat().join(" ") || `Request failed (${response.status}).`;
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  async function refreshCsrf() {
    const data = await json(await fetch(`${accountApi}csrf/`, { credentials: "same-origin" }));
    csrfToken = data.csrfToken;
  }

  async function apiGet(path) {
    return json(await fetch(`${projectApi}${path}`, { credentials: "same-origin" }));
  }

  async function apiPost(path, body) {
    if (!csrfToken) await refreshCsrf();
    return json(await fetch(`${projectApi}${path}`, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
      body: JSON.stringify(body || {})
    }));
  }

  function showNotice(message, kind = "error") {
    notice.textContent = message;
    notice.className = `notice ${kind} mt-6`;
  }

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function actionButton(label, handler, extraClass = "") {
    const button = element("button", `rounded-lg border border-slate-200 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 ${extraClass}`, label);
    button.type = "button";
    button.addEventListener("click", handler);
    return button;
  }

  function renderProjects() {
    list.replaceChildren();
    document.querySelector("#project-count").textContent = `${projects.length} ${projects.length === 1 ? "project" : "projects"}`;
    if (!projects.length) {
      list.append(element("p", "rounded-xl bg-slate-50 p-4 text-sm text-slate-500", "No projects yet. Create one to get started."));
      return;
    }
    projects.forEach((project) => {
      const card = element("article", "flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-100 p-4");
      const info = element("div", "min-w-0");
      info.append(element("h3", "truncate font-semibold text-slate-900", project.name));
      info.append(element("p", "mt-1 line-clamp-2 text-sm text-slate-500", project.description || "No description"));
      const meta = project.version_count ? `${project.version_count} version${project.version_count === 1 ? "" : "s"}` : "No versions";
      info.append(element("p", "mt-2 text-xs text-slate-400", `${meta} · ${project.latest_version ? `Latest ready: v${project.latest_version}` : "No ready version"}`));
      const actions = element("div", "flex flex-wrap gap-2");
      const remove = actionButton("Delete", () => deleteProject(project, remove), "!text-red-700 hover:!bg-red-50 disabled:opacity-60");
      remove.setAttribute("aria-label", `Delete ${project.name}`);
      actions.append(actionButton("Open", () => openProject(project)), remove);
      card.append(info, actions);
      list.append(card);
    });
  }

  async function loadProjects() {
    const request = ++projectListRequest;
    const data = await apiGet("new/");
    if (request !== projectListRequest) return;
    projects = data.results || [];
    renderProjects();
  }

  async function deleteProject(project, button) {
    if (!window.confirm(`Delete “${project.name}” and all its uploaded versions? This action is permanent.`)) return;
    button.disabled = true;
    try {
      await refreshCsrf();
      await json(await fetch(`${projectApi}projects/${project.uuid}/`, {
        method: "DELETE", credentials: "same-origin", headers: { "X-CSRFToken": csrfToken }
      }));
    } catch (error) {
      button.disabled = false;
      showNotice(error.message);
      return;
    }

    if (selectedProject?.uuid === project.uuid) {
      selectedProject = null;
      detail.classList.add("hidden");
      detail.replaceChildren();
    }
    for (const [jobId, poller] of pollers) {
      if (poller.projectId !== project.uuid) continue;
      clearTimeout(poller.timer);
      pollers.delete(jobId);
    }
    projects = projects.filter((entry) => entry.uuid !== project.uuid);
    renderProjects();
    document.querySelector("#refresh-projects").focus();
    showNotice(`Deleted “${project.name}”.`, "success");
    await loadProjects().catch(() => showNotice("Project deleted. The project list could not be refreshed."));
  }

  function renderVersions(project, versions) {
    const table = element("div", "mt-5 divide-y divide-slate-100 rounded-2xl border border-slate-100");
    if (!versions.length) {
      table.append(element("p", "p-4 text-sm text-slate-500", "No uploaded versions yet."));
      return table;
    }
    versions.forEach((version) => {
      const row = element("div", "flex flex-wrap items-center justify-between gap-3 p-4");
      const copy = element("div", "min-w-0");
      copy.append(element("p", "font-medium text-slate-900", `Version ${version.version_number}${version.version_label ? ` · ${version.version_label}` : ""}`));
      copy.append(element("p", "mt-1 truncate text-sm text-slate-500", `${version.original_filename} · ${formatBytes(version.original_size)} · ${version.extraction_status}`));
      if (version.extraction_status === "READY") {
        copy.append(element("p", "mt-1 text-xs text-slate-500", `${version.extracted_file_count} files · ${version.extracted_directory_count} folders · ${formatBytes(version.extracted_size)} extracted`));
      }
      row.append(copy);
      table.append(row);
      if (version.understanding_url) {
        const link = element("a", "rounded-lg border border-slate-200 px-3 py-2 text-sm font-semibold text-indigo-700 hover:bg-slate-50", "View understanding");
        link.href = version.understanding_url;
        link.setAttribute("aria-label", `View understanding for version ${version.version_number}`);
        row.append(link);
      }
      if (version.extraction_status === "FAILED") {
        row.append(actionButton("Retry", async () => {
          try {
            const result = await apiPost(`projects/${project.uuid}/versions/${version.uuid}/retry/`);
            showNotice("Retry queued.", "success");
            watchJob(project, result.uuid);
          } catch (error) { showNotice(error.message); }
        }));
      }
    });
    return table;
  }

  async function openProject(project) {
    selectedProject = project;
    detail.classList.remove("hidden");
    detail.replaceChildren(element("p", "text-sm text-slate-500", "Loading project versions…"));
    try {
      const [projectData, versionData] = await Promise.all([
        apiGet(`projects/${project.uuid}/`),
        apiGet(`projects/${project.uuid}/versions/`)
      ]);
      if (selectedProject !== project) return;
      detail.replaceChildren();
      const heading = element("div", "flex flex-wrap items-start justify-between gap-4");
      const copy = element("div");
      copy.append(element("p", "text-sm font-semibold text-indigo-600", "Selected project"));
      copy.append(element("h2", "mt-1 text-2xl font-semibold text-slate-950", projectData.name));
      copy.append(element("p", "mt-1 text-sm text-slate-500", projectData.description || "No description"));
      heading.append(copy);
      detail.append(heading);

      const uploadBox = element("form", "mt-6 grid gap-4 rounded-2xl bg-slate-50 p-4 sm:grid-cols-[1fr_1fr_auto]");
      uploadBox.id = "upload-form";
      const fileField = element("div");
      fileField.append(element("label", "field-label", "ZIP archive"));
      const file = element("input", "field-input");
      file.type = "file"; file.name = "archive"; file.accept = ".zip,application/zip"; file.required = true;
      fileField.append(file);
      const labelField = element("div");
      labelField.append(element("label", "field-label", "Version label (optional)"));
      const label = element("input", "field-input"); label.name = "version_label"; label.maxLength = 100; label.placeholder = "e.g. Release candidate";
      labelField.append(label);
      const submit = element("button", "self-end rounded-xl bg-indigo-600 px-4 py-3 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-60", "Upload ZIP");
      submit.type = "submit";
      uploadBox.append(fileField, labelField, submit);
      uploadBox.addEventListener("submit", (event) => { event.preventDefault(); uploadVersion(project, file, label, submit); });
      detail.append(uploadBox);

      const progressWrap = element("div", "mt-4 hidden"); progressWrap.id = "upload-progress-wrap";
      progressWrap.append(element("p", "text-sm text-slate-600", "Upload progress"));
      const progress = element("progress", "mt-2 h-2 w-full accent-indigo-600"); progress.id = "upload-progress"; progress.max = 100; progress.value = 0;
      progressWrap.append(progress, element("p", "mt-1 text-xs text-slate-500", "0%")); progressWrap.lastChild.id = "upload-progress-label";
      detail.append(progressWrap);
      detail.append(element("h3", "mt-8 text-lg font-semibold text-slate-900", "Versions"));
      const versionList = renderVersions(project, versionData.results || []);
      versionList.id = "version-list";
      detail.append(versionList);
    } catch (error) {
      if (selectedProject === project) handleApiError(error);
    }
  }

  function formatBytes(value) {
    if (!Number.isFinite(value) || value <= 0) return "0 B";
    const units = ["B", "KB", "MB", "GB"];
    const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1);
    return `${(value / (1024 ** index)).toFixed(index ? 1 : 0)} ${units[index]}`;
  }

  async function uploadVersion(project, fileInput, labelInput, button) {
    const file = fileInput.files[0];
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".zip")) { showNotice("Choose a ZIP file."); return; }
    const maxBytes = 100 * 1024 * 1024;
    if (file.size > maxBytes) { showNotice("The ZIP is larger than the current 100 MB upload limit."); return; }
    try {
      await refreshCsrf();
      const form = new FormData(); form.append("archive", file); form.append("version_label", labelInput.value);
      const wrap = detail.querySelector("#upload-progress-wrap");
      const progress = detail.querySelector("#upload-progress");
      const progressLabel = detail.querySelector("#upload-progress-label");
      wrap.classList.remove("hidden"); button.disabled = true;
      const result = await new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open("POST", `${projectApi}projects/${project.uuid}/versions/upload/`);
        xhr.withCredentials = true;
        xhr.setRequestHeader("X-CSRFToken", csrfToken);
        xhr.upload.onprogress = (event) => {
          if (!event.lengthComputable) return;
          const pct = Math.round((event.loaded / event.total) * 100);
          progress.value = pct; progressLabel.textContent = `${pct}% uploaded`;
        };
        xhr.onload = () => {
          let body = {};
          try { body = JSON.parse(xhr.responseText); } catch (_) { /* formatted below */ }
          if (xhr.status >= 200 && xhr.status < 300) resolve(body);
          else reject(new Error(body.detail || body.error || (body.archive && body.archive.join(" ")) || `Upload failed (${xhr.status}).`));
        };
        xhr.onerror = () => reject(new Error("Upload failed because of a network error."));
        xhr.onabort = () => reject(new Error("Upload was cancelled."));
        xhr.send(form);
      });
      showNotice(result.message || "Upload received. Processing is queued.", "success");
      progress.value = 100; progressLabel.textContent = "Upload complete · processing queued";
      await loadProjects();
      if (selectedProject?.uuid === project.uuid) await openProject(project);
      if (projects.some((entry) => entry.uuid === project.uuid)) watchJob(project, result.data.job_id);
    } catch (error) { showNotice(error.message); }
    finally { button.disabled = false; }
  }

  function watchJob(project, jobId) {
    if (pollers.has(jobId)) return;
    const poller = { projectId: project.uuid, timer: null };
    pollers.set(jobId, poller);
    const terminal = new Set(["SUCCEEDED", "REJECTED", "FAILED", "CANCELLED"]);
    let delay = 2000;
    const poll = async () => {
      try {
        const job = await apiGet(`ingestion-jobs/${jobId}/`);
        if (!pollers.has(jobId)) return;
        const stageNames = { RECEIVING: "Queued", ARCHIVE_VALIDATION: "Validating archive", ARCHIVE_INSPECTION: "Inspecting ZIP", EXTRACTION: "Extracting files", MANIFEST_GENERATION: "Generating manifest", FINALIZATION: "Finalizing snapshot", FINALIZING: "Finalizing snapshot", COMPLETED: "Ready for analysis", RETRY_WAIT: "Waiting to retry" };
        const readable = stageNames[job.current_stage] || job.current_stage || job.status;
        const progress = job.total_files ? ` · ${job.files_processed}/${job.total_files} files · ${formatBytes(job.bytes_extracted)} extracted` : "";
        showNotice(`${readable} · ${job.progress_percentage}% · attempt ${job.attempt_count}${progress}`, job.status === "FAILED" || job.status === "REJECTED" ? "error" : "success");
        if (terminal.has(job.status)) {
          await loadProjects();
          if (!pollers.has(jobId)) return;
          if (selectedProject?.uuid === project.uuid) await openProject(project);
          if (!pollers.delete(jobId)) return;
          if (job.last_error_message) showNotice(job.last_error_message);
          else if (job.status === "SUCCEEDED") showNotice("Project is ready for analysis.", "success");
          return;
        }
        delay = Math.min(10000, Math.round(delay * 1.3));
      } catch (error) {
        if (!pollers.has(jobId)) return;
        if (error.status === 403 || error.status === 404) {
          pollers.delete(jobId);
          showNotice(error.message);
          return;
        }
      }
      poller.timer = setTimeout(poll, delay);
    };
    poll();
  }

  function handleApiError(error) {
    if (error.status === 401 || error.status === 403) {
      showNotice("Please sign in to access your projects. Redirecting to account…");
      setTimeout(() => { window.location.href = "/"; }, 1200);
    } else showNotice(error.message);
  }

  document.querySelector("#create-project-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const submit = form.querySelector("button[type='submit']");
    const data = new FormData(form);
    submit.disabled = true;
    try {
      await refreshCsrf();
      const project = await apiPost("new/", { name: data.get("name"), description: data.get("description") });
      form.reset(); showNotice("Project created.", "success");
      await loadProjects(); await openProject(project);
    } catch (error) { handleApiError(error); }
    finally { submit.disabled = false; }
  });

  document.querySelector("#refresh-projects").addEventListener("click", () => loadProjects().catch(handleApiError));

  (async () => {
    try {
      await refreshCsrf();
      const me = await json(await fetch(`${accountApi}me/`, { credentials: "same-origin" }));
      document.querySelector("#signed-in-user").textContent = me.user.username;
      await loadProjects();
    } catch (error) { handleApiError(error); }
  })();
})();
