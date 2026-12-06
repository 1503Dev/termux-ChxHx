(function () {
  "use strict";

  var STORAGE_KEY = "chxhx.demo.ledger.v1";
  var CATEGORIES = {
    expense: [
      { id: "food", name: "餐饮", icon: "🍜" },
      { id: "transport", name: "交通", icon: "🚌" },
      { id: "shopping", name: "购物", icon: "🛍" },
      { id: "home", name: "居住", icon: "🏠" },
      { id: "fun", name: "娱乐", icon: "🎬" },
      { id: "health", name: "医疗", icon: "💊" },
      { id: "other", name: "其他", icon: "✦" }
    ],
    income: [
      { id: "salary", name: "工资", icon: "💼" },
      { id: "bonus", name: "奖金", icon: "🎁" },
      { id: "parttime", name: "兼职", icon: "🧩" },
      { id: "other-income", name: "其他", icon: "✦" }
    ]
  };
  var FILTERS = { all: "全部", expense: "支出", income: "收入" };

  var state = loadState();
  var filter = "all";
  var activeType = "expense";
  var toastTimer = null;

  function el(id) {
    return document.getElementById(id);
  }

  function pad2(n) {
    return n < 10 ? "0" + n : String(n);
  }

  function todayISO() {
    var d = new Date();
    return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate());
  }

  function currentMonth() {
    return todayISO().slice(0, 7);
  }

  function emptyState() {
    return { version: 1, transactions: [] };
  }

  function loadState() {
    try {
      var raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return emptyState();
      var data = JSON.parse(raw);
      if (!data || !Array.isArray(data.transactions)) return emptyState();
      data.transactions = data.transactions.filter(function (tx) {
        return tx && typeof tx.amount === "number" && typeof tx.date === "string";
      });
      return data;
    } catch (err) {
      return emptyState();
    }
  }

  function saveState() {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
      return true;
    } catch (err) {
      toast("保存失败：手机存储空间可能不足");
      return false;
    }
  }

  function formatMoney(value) {
    var number = Number(value) || 0;
    var sign = number < 0 ? "-" : "";
    number = Math.abs(number);
    var parts = number.toFixed(2).split(".");
    parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    return sign + "¥" + parts.join(".");
  }

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function categoryOf(type, id) {
    var list = CATEGORIES[type] || CATEGORIES.expense;
    for (var i = 0; i < list.length; i++) {
      if (list[i].id === id) return list[i];
    }
    return { id: id, name: "其他", icon: "✦" };
  }

  function monthTransactions() {
    var month = currentMonth();
    return state.transactions.filter(function (tx) {
      return String(tx.date).slice(0, 7) === month;
    }).sort(function (a, b) {
      if (a.date === b.date) return String(b.id).localeCompare(String(a.id));
      return a.date < b.date ? 1 : -1;
    });
  }

  function filteredTransactions() {
    var list = monthTransactions();
    if (filter === "all") return list;
    return list.filter(function (tx) { return tx.type === filter; });
  }

  function totals(list) {
    var income = 0;
    var expense = 0;
    for (var i = 0; i < list.length; i++) {
      var amount = Number(list[i].amount) || 0;
      if (list[i].type === "income") income += amount;
      else expense += amount;
    }
    return { income: income, expense: expense, balance: income - expense };
  }

  function dateLabel(date) {
    var today = todayISO();
    if (date === today) return "今天";
    var yesterday = new Date();
    yesterday.setDate(yesterday.getDate() - 1);
    if (date === yesterday.getFullYear() + "-" + pad2(yesterday.getMonth() + 1) + "-" + pad2(yesterday.getDate())) {
      return "昨天";
    }
    var parts = String(date).split("-");
    if (parts.length === 3) return Number(parts[1]) + "月" + Number(parts[2]) + "日";
    return date;
  }

  function renderBalance() {
    var sum = totals(monthTransactions());
    el("balance").textContent = formatMoney(sum.balance);
    el("income").textContent = formatMoney(sum.income);
    el("expense").textContent = formatMoney(sum.expense);
  }

  function renderList() {
    var list = filteredTransactions();
    el("count").textContent = list.length + " 笔";
    var box = el("tx-list");
    var empty = el("empty");
    if (!list.length) {
      box.innerHTML = "";
      empty.classList.remove("hidden");
      return;
    }
    empty.classList.add("hidden");
    var html = "";
    for (var i = 0; i < list.length; i++) {
      var tx = list[i];
      var category = categoryOf(tx.type, tx.category);
      var isIncome = tx.type === "income";
      var sign = isIncome ? "+" : "-";
      html += '<article class="tx-item">' +
        '<span class="tx-icon" aria-hidden="true">' + escapeHtml(category.icon) + '</span>' +
        '<div class="tx-main">' +
          '<div class="tx-title"><b>' + escapeHtml(category.name) + '</b>' +
            '<span>' + escapeHtml(dateLabel(tx.date)) + '</span></div>' +
          (tx.note ? '<p class="tx-note">' + escapeHtml(tx.note) + '</p>' : '<p class="tx-note">无备注</p>') +
        '</div>' +
        '<span class="tx-amount ' + (isIncome ? "income" : "expense") + '">' + sign + formatMoney(tx.amount) + '</span>' +
        '<button class="tx-delete" type="button" data-id="' + escapeHtml(tx.id) + '" aria-label="删除这笔记录">×</button>' +
      '</article>';
    }
    box.innerHTML = html;
  }

  function renderStats() {
    var list = monthTransactions().filter(function (tx) { return tx.type === "expense"; });
    var total = 0;
    var grouped = {};
    for (var i = 0; i < list.length; i++) {
      var amount = Number(list[i].amount) || 0;
      total += amount;
      grouped[list[i].category] = (grouped[list[i].category] || 0) + amount;
    }
    el("stats-total").textContent = formatMoney(total);
    el("stats-month").textContent = currentMonth().replace("-", " 年 ") + " 月";
    var rows = Object.keys(grouped).map(function (id) {
      return { id: id, amount: grouped[id], category: categoryOf("expense", id) };
    }).sort(function (a, b) { return b.amount - a.amount; });
    if (!rows.length) {
      el("bars").innerHTML = '<p class="stat-note">还没有支出记录，先记一笔吧。</p>';
      el("stats-note").textContent = "本月没有支出";
      el("insight").textContent = "记账不是为了限制自己，而是看清钱去了哪里。";
      return;
    }
    var max = rows[0].amount || 1;
    var html = "";
    for (var j = 0; j < rows.length && j < 7; j++) {
      var row = rows[j];
      var width = Math.max(4, Math.round(row.amount / max * 100));
      html += '<div class="bar-row">' +
        '<span class="bar-label">' + escapeHtml(row.category.name) + '</span>' +
        '<span class="bar-track"><span class="bar-fill" style="width:' + width + '%"></span></span>' +
        '<span class="bar-value">' + formatMoney(row.amount) + '</span>' +
      '</div>';
    }
    el("bars").innerHTML = html;
    el("stats-note").textContent = "共 " + list.length + " 笔支出 · 最大分类：" + rows[0].category.name;
    el("insight").textContent = "本月" + rows[0].category.name + "花得最多，共 " + formatMoney(rows[0].amount) +
      "，占支出的 " + Math.round(rows[0].amount / total * 100) + "%。";
  }

  function renderFilters() {
    var buttons = document.querySelectorAll("[data-filter]");
    for (var i = 0; i < buttons.length; i++) {
      var active = buttons[i].getAttribute("data-filter") === filter;
      buttons[i].className = "filter" + (active ? " active" : "");
      buttons[i].setAttribute("aria-pressed", active ? "true" : "false");
    }
  }

  function renderAll() {
    renderBalance();
    renderFilters();
    renderList();
    renderStats();
  }

  function switchView(name) {
    var views = ["list", "stats", "settings"];
    for (var i = 0; i < views.length; i++) {
      var view = el("view-" + views[i]);
      if (view) view.className = "view" + (views[i] === name ? " active" : "");
      var tab = el("tab-" + views[i]);
      if (tab) tab.className = "tab" + (views[i] === name ? " active" : "");
    }
    window.scrollTo(0, 0);
  }

  function showTab(name) {
    switchView(name);
  }

  function fillCategories(type) {
    var select = el("category");
    var list = CATEGORIES[type] || CATEGORIES.expense;
    var html = "";
    for (var i = 0; i < list.length; i++) {
      html += '<option value="' + list[i].id + '">' + list[i].name + '</option>';
    }
    select.innerHTML = html;
  }

  function setType(type) {
    activeType = type;
    var segments = document.querySelectorAll("[data-type]");
    for (var i = 0; i < segments.length; i++) {
      var active = segments[i].getAttribute("data-type") === type;
      segments[i].className = "segment" + (active ? " active" : "");
      segments[i].setAttribute("aria-pressed", active ? "true" : "false");
    }
    fillCategories(type);
  }

  function openSheet() {
    setType("expense");
    el("tx-form").reset();
    el("date").value = todayISO();
    el("sheet").classList.remove("hidden");
    el("sheet-backdrop").classList.remove("hidden");
    window.setTimeout(function () {
      try { el("amount").focus(); } catch (err) {}
    }, 120);
  }

  function closeSheet() {
    el("sheet").classList.add("hidden");
    el("sheet-backdrop").classList.add("hidden");
  }

  function toast(message) {
    var box = el("toast");
    box.textContent = message;
    box.classList.add("show");
    if (toastTimer) window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () {
      box.classList.remove("show");
    }, 2300);
  }

  function addTransaction(event) {
    event.preventDefault();
    var amount = parseFloat(el("amount").value);
    if (!isFinite(amount) || amount <= 0) {
      toast("请输入大于 0 的金额");
      el("amount").focus();
      return;
    }
    var tx = {
      id: "tx-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 7),
      type: activeType,
      amount: Math.round(amount * 100) / 100,
      category: el("category").value || (activeType === "income" ? "other-income" : "other"),
      note: String(el("note").value || "").trim().slice(0, 40),
      date: el("date").value || todayISO()
    };
    state.transactions.push(tx);
    if (saveState()) {
      closeSheet();
      renderAll();
      toast(activeType === "income" ? "收入已记下" : "支出已记下");
    }
  }

  function deleteTransaction(id) {
    var target = null;
    for (var i = 0; i < state.transactions.length; i++) {
      if (state.transactions[i].id === id) { target = state.transactions[i]; break; }
    }
    if (!target) return;
    if (!window.confirm("删除这笔 " + formatMoney(target.amount) + " 的记录？")) return;
    state.transactions = state.transactions.filter(function (tx) { return tx.id !== id; });
    saveState();
    renderAll();
    toast("记录已删除");
  }

  function sampleTransactions() {
    var now = new Date();
    var year = now.getFullYear();
    var month = now.getMonth();
    var days = [1, 2, 4, 6, 9, 12, 15, 18];
    var templates = [
      { type: "expense", amount: 28, category: "food", note: "楼下面馆" },
      { type: "expense", amount: 4, category: "transport", note: "地铁" },
      { type: "income", amount: 8000, category: "salary", note: "本月工资" },
      { type: "expense", amount: 129, category: "shopping", note: "日用品" },
      { type: "expense", amount: 45, category: "fun", note: "电影票" },
      { type: "expense", amount: 18, category: "food", note: "早餐" },
      { type: "expense", amount: 2600, category: "home", note: "房租" },
      { type: "income", amount: 300, category: "bonus", note: "项目奖金" }
    ];
    var list = [];
    for (var i = 0; i < templates.length; i++) {
      var day = Math.min(days[i], 28);
      var t = templates[i];
      list.push({
        id: "seed-" + i + "-" + Date.now().toString(36),
        type: t.type,
        amount: t.amount,
        category: t.category,
        note: t.note,
        date: year + "-" + pad2(month + 1) + "-" + pad2(day)
      });
    }
    return list;
  }

  function loadSample() {
    if (state.transactions.length && !window.confirm("载入示例会替换当前所有记录，继续？")) return;
    state.transactions = sampleTransactions();
    saveState();
    renderAll();
    switchView("list");
    toast("示例数据已载入");
  }

  function clearAll() {
    if (!state.transactions.length) {
      toast("目前没有记录");
      return;
    }
    if (!window.confirm("确定清空全部记录？此操作无法撤销。")) return;
    state.transactions = [];
    saveState();
    renderAll();
    toast("已清空");
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text);
    }
    var box = el("export-box");
    box.value = text;
    box.focus();
    box.select();
    try {
      document.execCommand("copy");
    } catch (err) {
      return Promise.reject(err);
    }
    return Promise.resolve();
  }

  function exportData() {
    var text = JSON.stringify(state, null, 2);
    copyText(text).then(function () {
      toast("备份 JSON 已复制到剪贴板");
    }).catch(function () {
      el("export-box").value = text;
      toast("已放入隐藏文本框，可长按选择复制");
    });
  }

  function bindEvents() {
    el("btn-add").addEventListener("click", openSheet);
    el("btn-empty-add").addEventListener("click", openSheet);
    el("btn-close").addEventListener("click", closeSheet);
    el("sheet-backdrop").addEventListener("click", closeSheet);
    el("tx-form").addEventListener("submit", addTransaction);
    el("btn-seed").addEventListener("click", loadSample);
    el("btn-sample").addEventListener("click", loadSample);
    el("btn-clear").addEventListener("click", clearAll);
    el("btn-export").addEventListener("click", exportData);

    var segments = document.querySelectorAll("[data-type]");
    for (var i = 0; i < segments.length; i++) {
      segments[i].addEventListener("click", function () {
        setType(this.getAttribute("data-type"));
      });
    }

    var filters = document.querySelectorAll("[data-filter]");
    for (var j = 0; j < filters.length; j++) {
      filters[j].addEventListener("click", function () {
        filter = this.getAttribute("data-filter") || "all";
        renderFilters();
        renderList();
      });
    }

    var tabs = document.querySelectorAll("[data-view]");
    for (var k = 0; k < tabs.length; k++) {
      tabs[k].addEventListener("click", function () {
        showTab(this.getAttribute("data-view"));
      });
    }

    el("tx-list").addEventListener("click", function (event) {
      var button = event.target;
      while (button && button !== this && !button.getAttribute("data-id")) {
        button = button.parentNode;
      }
      if (button && button !== this) {
        deleteTransaction(button.getAttribute("data-id"));
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") closeSheet();
    });
  }

  function registerServiceWorker() {
    if (!("serviceWorker" in navigator)) return;
    if (location.protocol !== "http:" && location.protocol !== "https:") return;
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("sw.js").catch(function () {
        // 离线缓存不可用不影响主流程
      });
    });
  }

  function init() {
    bindEvents();
    setType("expense");
    el("date").value = todayISO();
    renderAll();
    registerServiceWorker();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
