/* ChxHx Web 控制台
 */
(function () {
  "use strict";

  var TOKEN_KEY = "chxhx.token";

  var state = {
    direct: false,
    token: "",
    info: { mode: "", status: "connecting", error: "", paired: false, phone: "", workspace: "" },
    tasks: [],
    selected: null,
    logs: {},
    questions: {},
    files: { path: "", entries: [] },
    editing: null,
    ws: null,
    wsDelay: 1000,
    wsTimer: null,
    wsFailures: 0
  };

  var el = {};

  function $(id) { return document.getElementById(id); }

  function cacheEls() {
    [
      "phoneLabel", "statusPill", "statusText", "pairButton", "banner", "taskList", "queueMeta",
      "workspaceLabel", "refreshButton", "prompt", "mode", "maxSteps", "sendButton", "cancelButton",
      "runMeta", "questionBox", "log", "fileMeta", "crumbs", "uploadInput", "filesRefresh", "fileList",
      "editor", "editorPath", "saveFile", "downloadFile", "closeEditor", "editorContent", "editorHint",
      "toasts", "pairModal", "pairCode", "pairSubmit", "pairClose", "pairError"
    ].forEach(function (id) { el[id] = $(id); });
  }

  // -- 小工具 ---------------------------------------------------------------
  function toast(message, kind) {
    var node = document.createElement("div");
    node.className = "toast " + (kind === "error" ? "toast-error" : kind === "ok" ? "toast-ok" : "");
    node.textContent = message;
    el.toasts.appendChild(node);
    setTimeout(function () {
      if (node.parentNode) { node.parentNode.removeChild(node); }
    }, kind === "error" ? 6000 : 3500);
  }

  function banner(message, kind) {
    if (!message) { el.banner.classList.add("hidden"); return; }
    el.banner.textContent = message;
    el.banner.className = "banner" + (kind === "info" ? " info" : "");
  }

  function authHeaders() {
    var headers = {};
    if (state.direct && state.token) { headers["X-ChxHx-Token"] = state.token; }
    return headers;
  }

  function saveToken(token) {
    state.token = token || "";
    try {
      if (state.token) { localStorage.setItem(TOKEN_KEY, state.token); }
      else { localStorage.removeItem(TOKEN_KEY); }
    } catch (err) { /* 隐私模式下 localStorage 不可用，忽略 */ }
  }

  function loadToken() {
    try { state.token = localStorage.getItem(TOKEN_KEY) || ""; } catch (err) { state.token = ""; }
  }

  function api(path, options) {
    options = options || {};
    var init = { method: options.method || "GET", headers: authHeaders() };
    if (options.json !== undefined) {
      init.body = JSON.stringify(options.json);
      init.headers["Content-Type"] = "application/json";
    }
    return fetch(path, init).then(function (resp) {
      return resp.text().then(function (text) {
        var data = {};
        try { data = text ? JSON.parse(text) : {}; } catch (err) { data = { ok: false, error: text }; }
        if (resp.status === 401) {
          if (state.direct) { saveToken(""); }
          setUnpaired("还没有配对：请输入手机端显示的配对码。");
        }
        if (!resp.ok || data.ok === false) {
          var message = data.error || ("请求失败（HTTP " + resp.status + "）");
          var error = new Error(message);
          error.status = resp.status;
          error.data = data;
          throw error;
        }
        return data;
      });
    });
  }

  function timeLabel(value) {
    if (!value) { return ""; }
    var text = String(value).replace("T", " ");
    return text.slice(0, 19);
  }

  function prettySize(bytes) {
    bytes = Number(bytes || 0);
    if (bytes < 1024) { return bytes + " B"; }
    if (bytes < 1024 * 1024) { return (bytes / 1024).toFixed(1) + " KB"; }
    return (bytes / 1024 / 1024).toFixed(2) + " MB";
  }

  // -- 连接状态 -------------------------------------------------------------
  function setUnpaired(message) {
    state.info.paired = false;
    state.info.status = "unpaired";
    state.info.error = message || "";
    renderConnection();
  }

  function renderConnection() {
    var info = state.info;
    var endpoint = state.direct ? (info.host || location.host) : (info.phone || "未配置");
    el.phoneLabel.textContent = "手机端：" + endpoint;
    el.phoneLabel.className = "pill pill-muted";

    var pill = el.statusPill;
    if (info.status === "online") {
      el.statusText.textContent = "已连接手机端";
      pill.className = "pill pill-ok";
      banner("");
    } else if (info.status === "unpaired") {
      el.statusText.textContent = "未配对";
      pill.className = "pill pill-warn";
      banner(info.error || "还没有配对：点击右上角『配对 / 重连』输入手机端显示的配对码。", "info");
    } else if (info.status === "offline") {
      el.statusText.textContent = "连接断开 · 重连中";
      pill.className = "pill pill-off";
      banner(info.error || "与手机端的连接断开，正在自动重连…", "");
    } else {
      el.statusText.textContent = "连接中…";
      pill.className = "pill pill-warn";
      banner("正在连接手机端 " + endpoint + " …", "info");
    }
  }

  function loadInfo() {
    return api("/api/info").then(function (data) {
      // 手机端直连模式：/api/info 带 mode=direct / need_code=true
      state.direct = (data.mode === "direct") || data.need_code === true;
      data.host = location.host;
      state.info = Object.assign({}, state.info, data);
      if (state.direct) {
        if (!data.paired && state.token) { saveToken(""); }
        state.info.paired = !!data.paired;
        state.info.status = data.paired ? (state.ws ? "online" : "connecting") : "unpaired";
        if (!data.paired) { state.info.error = "还没有配对：请输入手机端显示的配对码。"; }
      }
      renderConnection();
      return state.info;
    }).catch(function (err) {
      state.info.status = "offline";
      state.info.error = "读取服务信息失败：" + err.message;
      renderConnection();
    });
  }

  function loadState() {
    if (!state.info.paired && state.info.status !== "online") { return Promise.resolve(); }
    return api("/api/state").then(function (data) {
      state.tasks = data.tasks || [];
      el.workspaceLabel.textContent = "工作区：" + (data.workspace || "—");
      if (data.workspace) { el.workspaceLabel.title = data.workspace; }
      renderTasks();
      el.queueMeta.textContent = "排队 " + (data.pending || 0) + " · 共 " + state.tasks.length;
      if (!state.selected && state.tasks.length) {
        selectTask(state.tasks[state.tasks.length - 1].id);
      } else if (state.selected) {
        var found = state.tasks.filter(function (t) { return t.id === state.selected; })[0];
        if (found) { renderRunHeader(found); }
      }
      return data;
    }).catch(function (err) {
      if (err.status !== 401) { toast("读取状态失败：" + err.message, "error"); }
    });
  }

  // -- 任务列表 -------------------------------------------------------------
  function statusBadge(status) {
    var map = {
      queued: "排队中", running: "运行中", done: "已完成", failed: "失败", cancelled: "已取消"
    };
    var node = document.createElement("span");
    node.className = "badge badge-" + status;
    node.textContent = map[status] || status;
    return node;
  }

  function renderTasks() {
    el.taskList.innerHTML = "";
    if (!state.tasks.length) {
      var empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = "还没有任务。写下需求，手机端会立刻开始。";
      el.taskList.appendChild(empty);
      return;
    }
    state.tasks.slice().reverse().forEach(function (task) {
      var card = document.createElement("div");
      card.className = "task-card" + (task.id === state.selected ? " active" : "");
      card.onclick = function () { selectTask(task.id); };

      var top = document.createElement("div");
      top.className = "task-top";
      var mode = document.createElement("span");
      mode.className = "muted small";
      mode.textContent = (task.mode || "code") + " · " + timeLabel(task.created).slice(11);
      top.appendChild(mode);
      top.appendChild(statusBadge(task.status || "queued"));
      card.appendChild(top);

      var prompt = document.createElement("div");
      prompt.className = "task-prompt";
      prompt.textContent = task.prompt || "";
      card.appendChild(prompt);

      var sub = document.createElement("div");
      sub.className = "task-sub";
      sub.textContent = task.id + (task.steps ? " · " + task.steps + " 步" : "");
      card.appendChild(sub);

      el.taskList.appendChild(card);
    });
  }

  function selectedTask() {
    return state.tasks.filter(function (t) { return t.id === state.selected; })[0] || null;
  }

  function renderRunHeader(task) {
    if (!task) { el.runMeta.textContent = "空闲"; return; }
    var parts = [task.id, task.mode || "code", task.status];
    if (task.steps) { parts.push(task.steps + " 步"); }
    if (task.started) { parts.push("开始 " + timeLabel(task.started).slice(11)); }
    el.runMeta.textContent = parts.join(" · ");
    var running = task.status === "running" || task.status === "queued";
    el.cancelButton.classList.toggle("hidden", !running);
    el.cancelButton.dataset.taskId = task.id;
  }

  function selectTask(taskId) {
    state.selected = taskId;
    renderTasks();
    var task = selectedTask();
    renderRunHeader(task);
    el.log.innerHTML = "";
    streamNodes = {};
    if (!task) { return; }
    api("/api/tasks/" + encodeURIComponent(taskId)).then(function (data) {
      var detail = data.task || {};
      state.logs[taskId] = (detail.logs || []).map(function (entry) {
        return { seq: entry.seq, kind: entry.kind, text: entry.text, stream: !!entry.stream, closed: !entry.stream };
      });
      renderLog(taskId);
      if ((detail.questions || []).length) {
        detail.questions.forEach(function (item) {
          if (item.status === "pending") {
            state.questions[item.id] = { task: taskId, questions: item.questions };
          }
        });
        renderQuestions();
      }
      renderRunHeader(detail);
    }).catch(function (err) {
      if (err.status !== 401) { toast("读取任务日志失败：" + err.message, "error"); }
    });
  }

  // -- 日志 -----------------------------------------------------------------
  function lineClass(kind) {
    if (kind === "error") { return "log-error"; }
    if (kind === "warn") { return "log-warn"; }
    if (kind === "ok") { return "log-ok"; }
    if (kind === "step") { return "log-step"; }
    if (kind === "info") { return "log-info"; }
    if (kind === "reasoning") { return "log-reasoning"; }
    return "log-out";
  }

  function appendLogNode(entry) {
    var node = document.createElement("div");
    node.className = "log-line " + lineClass(entry.kind || (entry.stream ? "reasoning" : "out"));
    node.textContent = entry.text;
    if (entry.stream) { node.dataset.stream = "1"; }
    el.log.appendChild(node);
    while (el.log.childNodes.length > 2000) { el.log.removeChild(el.log.firstChild); }
    el.log.scrollTop = el.log.scrollHeight;
    return node;
  }

  function renderLog(taskId) {
    el.log.innerHTML = "";
    streamNodes = {};
    var entries = state.logs[taskId] || [];
    entries.forEach(appendLogNode);
  }

  var streamNodes = {};

  function pushLogEntry(taskId, entry) {
    var entries = state.logs[taskId] || (state.logs[taskId] = []);
    if (entries.length && entries[entries.length - 1].stream && !entries[entries.length - 1].closed) {
      entries[entries.length - 1].closed = true;
    }
    entries.push({ seq: entry.seq, kind: entry.kind, text: entry.text, stream: false, closed: true });
    if (entries.length > 2000) { entries.shift(); }
    if (taskId === state.selected) {
      streamNodes[taskId] = null;
      appendLogNode(entry);
    }
  }

  function pushLogDelta(taskId, text, kind) {
    var entries = state.logs[taskId] || (state.logs[taskId] = []);
    var last = entries[entries.length - 1];
    if (last && last.stream && !last.closed) {
      last.text += text;
    } else {
      last = { kind: kind || "reasoning", text: text, stream: true, closed: false };
      entries.push(last);
      if (taskId === state.selected) {
        streamNodes[taskId] = appendLogNode(last);
      }
    }
    if (taskId === state.selected && streamNodes[taskId]) {
      streamNodes[taskId].textContent = last.text;
      el.log.scrollTop = el.log.scrollHeight;
    }
  }

  // -- 提问（ask_question） --------------------------------------------------
  function renderQuestions() {
    var ids = Object.keys(state.questions);
    el.questionBox.innerHTML = "";
    if (!ids.length) {
      el.questionBox.classList.add("hidden");
      return;
    }
    el.questionBox.classList.remove("hidden");
    var shown = 0;
    ids.forEach(function (qid) {
      var item = state.questions[qid];
      if (item.task !== state.selected) { return; }
      shown += 1;
      var wrap = document.createElement("div");
      var head = document.createElement("div");
      head.className = "question-title";
      head.textContent = "Agent 需要你确认（" + item.questions.length + " 个问题）";
      wrap.appendChild(head);

      (item.questions || []).forEach(function (question, qIndex) {
        var block = document.createElement("div");
        block.className = "question-item";
        var title = document.createElement("div");
        title.className = "question-title";
        title.textContent = (qIndex + 1) + ". " + question.question + (question.multi === false ? "（单选）" : "（可多选）");
        block.appendChild(title);
        var row = document.createElement("div");
        row.className = "option-row";
        (question.options || []).forEach(function (option) {
          var label = document.createElement("label");
          label.className = "option";
          var input = document.createElement("input");
          input.type = question.multi === false ? "radio" : "checkbox";
          input.name = qid + "-" + (question.id || ("q" + (qIndex + 1)));
          input.value = option;
          label.appendChild(input);
          label.appendChild(document.createTextNode(option));
          row.appendChild(label);
        });
        block.appendChild(row);
        wrap.appendChild(block);
      });

      var actions = document.createElement("div");
      actions.className = "question-actions";
      var skip = document.createElement("button");
      skip.className = "btn btn-ghost small";
      skip.textContent = "跳过（让 Agent 自己决定）";
      skip.onclick = function () { submitAnswers(qid, item, true); };
      var submit = document.createElement("button");
      submit.className = "btn btn-primary small";
      submit.textContent = "提交回答";
      submit.onclick = function () { submitAnswers(qid, item); };
      actions.appendChild(skip);
      actions.appendChild(submit);
      wrap.appendChild(actions);

      el.questionBox.appendChild(wrap);
    });
    if (!shown) { el.questionBox.classList.add("hidden"); }
  }

  function submitAnswers(qid, item, skip) {
    var answers = {};
    if (!skip) {
      (item.questions || []).forEach(function (question, qIndex) {
        var key = question.id || ("q" + (qIndex + 1));
        var picks = [];
        var inputs = el.questionBox.querySelectorAll('input[name="' + qid + "-" + key + '"]');
        Array.prototype.forEach.call(inputs, function (input) {
          if (input.checked) { picks.push(input.value); }
        });
        if (picks.length) { answers[key] = picks; }
      });
      if (!Object.keys(answers).length) {
        toast("至少选一个选项，或者点『跳过』", "error");
        return;
      }
    }
    api("/api/questions/" + encodeURIComponent(qid), { method: "POST", json: { answers: answers } })
      .then(function () {
        delete state.questions[qid];
        renderQuestions();
        toast(skip ? "已跳过，Agent 会按默认继续" : "已提交回答", "ok");
      })
      .catch(function (err) { toast("提交失败：" + err.message, "error"); });
  }

  // -- 任务操作 -------------------------------------------------------------
  function submitTask() {
    var prompt = el.prompt.value.trim();
    if (!prompt) { toast("先写下任务描述", "error"); return; }
    var payload = { prompt: prompt, mode: el.mode.value };
    if (el.maxSteps.value) { payload.max_steps = parseInt(el.maxSteps.value, 10); }
    el.sendButton.disabled = true;
    api("/api/tasks", { method: "POST", json: payload }).then(function (data) {
      el.prompt.value = "";
      var task = data.task;
      upsertTask(task);
      selectTask(task.id);
      toast("任务已下发到手机端：" + task.id, "ok");
    }).catch(function (err) {
      toast("提交失败：" + err.message, "error");
    }).then(function () { el.sendButton.disabled = false; });
  }

  function cancelTask() {
    var taskId = el.cancelButton.dataset.taskId;
    if (!taskId) { return; }
    api("/api/tasks/" + encodeURIComponent(taskId) + "/cancel", { method: "POST", json: {} })
      .then(function () { toast("已请求取消", "ok"); })
      .catch(function (err) { toast("取消失败：" + err.message, "error"); });
  }

  // -- 文件 -----------------------------------------------------------------
  function loadFiles(path) {
    if (!state.info.paired && state.info.status !== "online") { return; }
    api("/api/files?path=" + encodeURIComponent(path || "")).then(function (data) {
      state.files = { path: data.path || "", entries: data.entries || [], root: data.root };
      el.fileMeta.textContent = state.files.entries.length + " 项";
      renderFiles();
    }).catch(function (err) {
      if (err.status !== 401) { toast("读取文件列表失败：" + err.message, "error"); }
    });
  }

  function renderFiles() {
    el.crumbs.innerHTML = "";
    var rootLink = document.createElement("span");
    rootLink.textContent = "工作区根目录";
    rootLink.onclick = function () { loadFiles(""); };
    el.crumbs.appendChild(rootLink);
    var parts = state.files.path ? state.files.path.split("/") : [];
    parts.forEach(function (part, index) {
      el.crumbs.appendChild(document.createTextNode(" / "));
      var link = document.createElement("span");
      link.textContent = part;
      link.onclick = function () { loadFiles(parts.slice(0, index + 1).join("/")); };
      el.crumbs.appendChild(link);
    });

    el.fileList.innerHTML = "";
    if (!state.files.entries.length) {
      var empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = "（空目录）";
      el.fileList.appendChild(empty);
      return;
    }
    state.files.entries.forEach(function (entry) {
      var row = document.createElement("div");
      row.className = "file-row";
      var name = document.createElement("span");
      name.className = "file-name";
      name.textContent = (entry.type === "dir" ? "📁 " : "📄 ") + entry.name;
      var size = document.createElement("span");
      size.className = "file-size";
      size.textContent = entry.type === "dir" ? "" : prettySize(entry.size);
      row.appendChild(name);
      row.appendChild(size);
      row.onclick = function () {
        if (entry.type === "dir") { loadFiles(entry.path); }
        else { openFile(entry.path); }
      };
      el.fileList.appendChild(row);
    });
  }

  function openFile(path) {
    api("/api/file?path=" + encodeURIComponent(path)).then(function (data) {
      state.editing = { path: data.path, sha256: data.sha256, binary: data.binary };
      el.editor.classList.remove("hidden");
      el.editorPath.textContent = data.path + " · " + prettySize(data.size);
      el.editorContent.value = data.binary ? "" : (data.content || "");
      el.editorContent.disabled = !!data.binary;
      el.saveFile.disabled = !!data.binary;
      el.editorHint.textContent = data.binary
        ? "二进制文件不能在线编辑，请下载查看。"
        : "保存会带上手机端版本号校验（base_sha256），冲突会提示先下载最新版。";
    }).catch(function (err) {
      if (err.status === 403) {
        toast("查看被拒绝：" + err.message, "error");
      } else if (err.status !== 401) {
        toast("打开文件失败：" + err.message, "error");
      }
    });
  }

  function uploadUrl(path, baseSha) {
    var base = state.direct ? "/api/file" : "/api/upload";
    var url = base + "?path=" + encodeURIComponent(path);
    if (baseSha !== undefined && baseSha !== null) {
      url += "&base_sha256=" + encodeURIComponent(baseSha);
    }
    return url;
  }

  function postBytes(path, bytes, baseSha) {
    return fetch(uploadUrl(path, baseSha), {
      method: "POST",
      body: bytes,
      headers: Object.assign({ "Content-Type": "application/octet-stream" }, authHeaders())
    }).then(function (resp) {
      return resp.text().then(function (text) {
        var data = {};
        try { data = text ? JSON.parse(text) : {}; } catch (err) { data = { ok: false, error: text }; }
        if (resp.status === 401) {
          if (state.direct) { saveToken(""); }
          setUnpaired("还没有配对：请输入手机端显示的配对码。");
        }
        return { status: resp.status, data: data };
      });
    });
  }

  function saveFile() {
    if (!state.editing) { return; }
    var path = state.editing.path;
    var bytes = new TextEncoder().encode(el.editorContent.value);
    postBytes(path, bytes, state.editing.sha256 || "").then(function (result) {
      if (result.status === 200 && result.data.ok) {
        state.editing.sha256 = result.data.sha256;
        el.editorHint.textContent = "已保存到手机端（sha256 " + result.data.sha256.slice(0, 12) + "…）";
        toast("已保存到手机端", "ok");
        loadFiles(state.files.path);
        return;
      }
      if (result.status === 409) {
        el.editorHint.textContent = "冲突：手机端文件已被修改，请先点『下载』取最新版本再改。";
        toast("保存冲突：文件已在手机端被修改，请先下载最新版本。", "error");
        return;
      }
      toast("保存失败：" + (result.data.error || ("HTTP " + result.status)), "error");
    }).catch(function (err) { toast("保存失败：" + err.message, "error"); });
  }

  function uploadFile() {
    var file = el.uploadInput.files && el.uploadInput.files[0];
    if (!file) { return; }
    var dir = state.files.path ? state.files.path + "/" : "";
    var targetPath = dir + file.name;
    var reader = new FileReader();
    reader.onload = function () {
      var bytes = new Uint8Array(reader.result);
      var existing = state.files.entries.filter(function (e) {
        return e.name === file.name && e.type === "file";
      })[0];
      var finish = function (baseSha) {
        postBytes(targetPath, bytes, baseSha).then(function (result) {
          if (result.status === 200 && result.data.ok) {
            toast("已上传到手机工作区：" + targetPath, "ok");
            loadFiles(state.files.path);
          } else if (result.status === 409) {
            toast("上传冲突：手机端同名文件已被修改，请先下载最新版本。", "error");
          } else {
            toast("上传失败：" + (result.data.error || result.status), "error");
          }
        }).catch(function (err) { toast("上传失败：" + err.message, "error"); });
      };
      if (existing) {
        api("/api/file?path=" + encodeURIComponent(targetPath))
          .then(function (data) { finish(data.sha256 || ""); })
          .catch(function () { finish(""); });
      } else {
        finish(null);
      }
    };
    reader.readAsArrayBuffer(file);
    el.uploadInput.value = "";
  }

  function downloadUrl(path) {
    if (state.direct) {
      return "/api/file?path=" + encodeURIComponent(path) +
        "&raw=1&token=" + encodeURIComponent(state.token);
    }
    return "/api/download?path=" + encodeURIComponent(path);
  }

  // -- WebSocket ------------------------------------------------------------
  function wsUrl() {
    var proto = location.protocol === "https:" ? "wss://" : "ws://";
    if (state.direct) {
      return proto + location.host + "/api/ws?token=" + encodeURIComponent(state.token);
    }
    return proto + location.host + "/api/events";
  }

  function closeWS() {
    if (state.wsTimer) { clearTimeout(state.wsTimer); state.wsTimer = null; }
    if (state.ws) {
      try { state.ws.onclose = null; state.ws.close(); } catch (err) { /* ignore */ }
      state.ws = null;
    }
  }

  function connectWS() {
    closeWS();
    if (state.direct && !state.token) { return; }
    var ws;
    try {
      ws = new WebSocket(wsUrl());
    } catch (err) {
      scheduleReconnect();
      return;
    }
    state.ws = ws;
    ws.onopen = function () {
      state.wsDelay = 1000;
      state.wsFailures = 0;
      if (state.direct) {
        state.info.paired = true;
        state.info.status = "online";
        state.info.error = "";
        renderConnection();
      }
      loadState();
      loadFiles(state.files.path);
    };
    ws.onmessage = function (event) {
      var data;
      try { data = JSON.parse(event.data); } catch (err) { return; }
      handleEvent(data);
    };
    ws.onclose = function () {
      state.ws = null;
      state.wsFailures += 1;
      if (state.direct && state.info.paired) {
        state.info.status = "offline";
        state.info.error = "与手机端服务的连接断开，正在重连…";
        renderConnection();
      }
      if (state.direct && state.wsFailures >= 2) { verifyPairing(); }
      scheduleReconnect();
    };
    ws.onerror = function () { /* onclose 会跟着触发 */ };
  }

  function scheduleReconnect() {
    if (state.wsTimer) { return; }
    var delay = state.wsDelay;
    state.wsDelay = Math.min(8000, state.wsDelay * 2);
    state.wsTimer = setTimeout(function () {
      state.wsTimer = null;
      connectWS();
    }, delay);
  }

  function verifyPairing() {
    return api("/api/info").then(function (data) {
      if (state.direct && !data.paired) {
        saveToken("");
        setUnpaired("配对已失效，请重新输入手机端显示的配对码。");
        openPairModal("配对已失效，请重新输入手机端显示的配对码。");
      }
    }).catch(function () { /* 手机暂时不可达：继续重连 */ });
  }

  function handleEvent(event) {
    if (!event || !event.type) { return; }
    if (event.type === "bridge") {
      state.info.status = event.status;
      state.info.error = event.error || "";
      if (event.status === "online") {
        state.info.paired = true;
        renderConnection();
        loadState();
        loadFiles(state.files.path);
        return;
      }
      renderConnection();
      return;
    }
    if (event.type === "hello" || event.type === "state") {
      var snapshot = event.state;
      if (event.type === "hello") {
        if (state.direct) {
          state.info.paired = true;
          state.info.status = "online";
          state.info.error = "";
          closePairModal();
          renderConnection();
        }
        if (event.server && event.server.workspace) {
          el.workspaceLabel.textContent = "工作区：" + event.server.workspace;
          el.workspaceLabel.title = event.server.workspace;
        }
      }
      if (snapshot && snapshot.tasks) {
        state.tasks = snapshot.tasks;
        el.queueMeta.textContent = "排队 " + (snapshot.pending || 0) + " · 共 " + state.tasks.length;
        renderTasks();
      }
      return;
    }
    if (event.type === "task") {
      upsertTask(event.task);
      return;
    }
    if (event.type === "log") {
      pushLogEntry(event.task, event.entry);
      return;
    }
    if (event.type === "log_append") {
      pushLogDelta(event.task, event.text, event.kind);
      return;
    }
    if (event.type === "question") {
      state.questions[event.id] = { task: event.task, questions: event.questions || [] };
      if (event.task === state.selected) {
        renderQuestions();
        toast("Agent 有问题要问你", "ok");
      }
      return;
    }
    if (event.type === "question_closed") {
      delete state.questions[event.id];
      renderQuestions();
      return;
    }
    if (event.type === "file") {
      if (event.path) { loadFiles(state.files.path); }
      return;
    }
    if (event.type === "bye") {
      if (state.direct) {
        state.info.status = "offline";
        state.info.error = "手机端服务已停止，正在等待它重新启动…";
      } else {
        state.info.status = "offline";
        state.info.error = "手机端服务已停止";
      }
      renderConnection();
    }
  }

  function upsertTask(task) {
    if (!task || !task.id) { return; }
    var found = false;
    for (var i = 0; i < state.tasks.length; i++) {
      if (state.tasks[i].id === task.id) {
        state.tasks[i] = Object.assign({}, state.tasks[i], task);
        found = true;
        break;
      }
    }
    if (!found) { state.tasks.push(task); }
    renderTasks();
    var queue = state.tasks.filter(function (t) { return t.status === "queued"; }).length;
    el.queueMeta.textContent = "排队 " + queue + " · 共 " + state.tasks.length;
    if (task.id === state.selected) {
      renderRunHeader(selectedTask());
    }
  }

  // -- 配对弹窗 -------------------------------------------------------------
  function openPairModal(message) {
    el.pairModal.classList.remove("hidden");
    el.pairError.textContent = message || "";
    el.pairCode.focus();
  }

  function closePairModal() {
    el.pairModal.classList.add("hidden");
    el.pairError.textContent = "";
  }

  function submitPair() {
    var code = el.pairCode.value.trim().toUpperCase();
    if (!code) { el.pairError.textContent = "请输入配对码。"; return; }
    el.pairSubmit.disabled = true;
    api("/api/pair", { method: "POST", json: { code: code } }).then(function (data) {
      if (state.direct) {
        saveToken(data.token || "");
        if (!state.token) { throw new Error("手机端没有返回配对令牌。"); }
        state.info.paired = true;
        state.info.status = "connecting";
        state.info.error = "";
        if (data.workspace) {
          el.workspaceLabel.textContent = "工作区：" + data.workspace;
          el.workspaceLabel.title = data.workspace;
        }
      } else {
        state.info = Object.assign({}, state.info, data.info || {});
        state.info.paired = true;
        state.info.status = "online";
      }
      closePairModal();
      el.pairCode.value = "";
      renderConnection();
      toast("配对成功，已连上手机端", "ok");
      connectWS();
      loadState();
      loadFiles("");
    }).catch(function (err) {
      el.pairError.textContent = err.message;
    }).then(function () { el.pairSubmit.disabled = false; });
  }

  // -- 启动 -----------------------------------------------------------------
  function bind() {
    el.refreshButton.onclick = function () { loadState(); loadFiles(state.files.path); };
    el.filesRefresh.onclick = function () { loadFiles(state.files.path); };
    el.sendButton.onclick = submitTask;
    el.cancelButton.onclick = cancelTask;
    el.prompt.addEventListener("keydown", function (event) {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") { submitTask(); }
    });
    el.saveFile.onclick = saveFile;
    el.downloadFile.onclick = function () {
      if (!state.editing) { return; }
      window.location = downloadUrl(state.editing.path);
    };
    el.closeEditor.onclick = function () {
      el.editor.classList.add("hidden");
      state.editing = null;
    };
    el.uploadInput.onchange = uploadFile;
    el.pairButton.onclick = function () { openPairModal(""); };
    el.pairSubmit.onclick = submitPair;
    el.pairClose.onclick = closePairModal;
    el.pairCode.addEventListener("keydown", function (event) {
      if (event.key === "Enter") { submitPair(); }
    });
    el.pairCode.addEventListener("input", function () {
      el.pairCode.value = el.pairCode.value.toUpperCase();
    });
  }

  function start() {
    cacheEls();
    bind();
    loadToken();
    loadInfo().then(function (info) {
      if (!info.paired) {
        if (state.direct || info.status === "unpaired") {
          openPairModal(info.error || "还没有配对：请输入手机端显示的配对码。");
        }
        renderConnection();
        return;
      }
      loadState();
      loadFiles("");
      renderConnection();
      connectWS();
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
