/**
 * AI知识库 — 前端应用 (app.js)
 * 纯原生 JavaScript，无框架依赖
 */
(function() {
'use strict';
console.log('[APP] Script loaded, version 20260712d');
var __VERSION__ = '20260712d';

// ============ Config ============
const API_BASE = '/api';
const POLL_INTERVAL = 5000;

// ============ State ============
const state = {
  mode: 'qa',
  sessionId: null,
  sessionHistory: [],
  currentLevel: 'short',
  isLoading: false,
};

// ============ Mode Config ============
var MODE_CONFIG = {
  qa: {
    label: '智能问答',
    apiPath: '/qa/stream',
    method: 'POST',
    buildBody: function(query) {
      return { query: query, top_k: 3 };
    },
    placeholder: '提出您所需了解信息...',
    quickPrompts: ['AI如何提升招聘效率？', '薪酬管理的最佳实践？', '绩效考核怎么做？'],
    renderResult: renderQAResult,
    isStream: true,
  },
  search: {
    label: '文档检索',
    apiPath: '/search',
    method: 'POST',
    buildBody: function(query) {
      return { query: query, top_k: 5, mode: 'hybrid' };
    },
    placeholder: '输入关键词检索文档...',
    quickPrompts: ['企业智能化建设方案', '数字化转型最佳实践', 'AI应用场景分析'],
    renderResult: renderSearchResult,
    isStream: false,
  },
  summarize: {
    label: '文档摘要',
    apiPath: '/summarize',
    method: 'POST',
    buildBody: function(text) {
      return { text: text, level: state.currentLevel };
    },
    placeholder: null,
    quickPrompts: [],
    renderResult: renderSummarizeResult,
    isStream: false,
    inputMode: 'textarea',
  },
  synthesize: {
    label: '综合报告',
    apiPath: '/synthesize',
    method: 'POST',
    buildBody: function(topic) {
      return { query: topic, top_k: 5, mode: 'hybrid', output_format: 'markdown' };
    },
    placeholder: null,
    quickPrompts: ['企业智能化建设方案', '数字化转型最佳实践', 'AI应用场景分析'],
    renderResult: renderSynthesizeResult,
    isStream: false,
    inputMode: 'topic',
  },
  chat: {
    label: '自由聊天',
    apiPath: '/chat/stream',
    method: 'POST',
    buildBody: function(query) {
      return { query: query, chat_mode: 'pure_chat', top_k: 3, session_id: state.sessionId || undefined };
    },
    placeholder: '自由对话...',
    quickPrompts: [],
    renderResult: renderChatResult,
    isStream: true,
  },
  library: {
    label: '知识库',
    apiPath: '/documents/list',
    method: 'GET',
    buildBody: function(query) { return {}; },
    placeholder: null,
    quickPrompts: [],
    renderResult: renderLibraryResult,
    isStream: false,
  },
  generate: {
    label: '内容生成',
    apiPath: null,  // 自定义逻辑，不走通用submit
    method: 'POST',
    buildBody: function() { return {}; },
    placeholder: null,
    quickPrompts: [],
    renderResult: renderGenerateResult,
    isStream: false,
  },
};

// ============ Init ============
function runInit() {
  // DOM 还没准备好则延迟
  if (document.readyState !== 'complete' && document.readyState !== 'interactive') {
    document.addEventListener('DOMContentLoaded', runInit);
    return;
  }

  loadHistory();
  initTheme();
  initHealth();
  initSidebar();
  initModeTabs();
  initInput();
  console.log('[INIT] app starting');
  initSummarizePanel();
  initSynthesizePanel();
  initLibraryPanel();

  // 挂载函数到全局（确保 inline onclick 能找到）
  window.doSynthesizeSubmit = doSynthesizeSubmit;
  window.doSynthesize = doSynthesize;
  window.doSummarizeSubmit = doSummarizeSubmit;
  console.log('[INIT] functions mounted to window');

  initQuickPrompts();
  initNewChat();
  initSidebarToggle();
  switchMode('qa');
}

// DOM 加载完成后执行初始化
document.addEventListener('DOMContentLoaded', runInit);
if (document.readyState !== 'loading') runInit();

// ============ Theme ============
function initTheme() {
  var btn = document.getElementById('theme-toggle');
  if (!btn) return;
  var saved = localStorage.getItem('theme') || 'light';
  if (saved === 'dark') document.documentElement.setAttribute('data-theme', 'dark');
  btn.addEventListener('click', function() {
    var isDark = document.documentElement.getAttribute('data-theme') === 'dark';
    if (isDark) {
      document.documentElement.removeAttribute('data-theme');
      localStorage.setItem('theme', 'light');
    } else {
      document.documentElement.setAttribute('data-theme', 'dark');
      localStorage.setItem('theme', 'dark');
    }
  });
}

// ============ Health Check ============
function initHealth() {
  checkHealth();
  setInterval(checkHealth, POLL_INTERVAL);
}

function checkHealth() {
  var dot = document.getElementById('status-dot');
  var text = document.getElementById('status-text');
  var vectorsEl = document.getElementById('vectors-count');
  fetch(API_BASE + '/health')
    .then(function(r) { return r.ok ? r.json() : null; })
    .then(function(d) {
      if (d) {
        dot.className = 'status-dot online';
        text.textContent = '正常';
        if (vectorsEl && d.points_count) vectorsEl.textContent = d.points_count.toLocaleString();
      } else {
        dot.className = 'status-dot offline';
        text.textContent = '离线';
      }
    })
    .catch(function() {
      dot.className = 'status-dot offline';
      text.textContent = '离线';
    });
}

// ============ Sidebar ============
function initSidebar() {
  renderHistory();
}

function renderHistory() {
  var container = document.getElementById('chat-history');
  if (!container) return;
  var sessions = state.sessionHistory;

  if (sessions.length === 0) {
    container.innerHTML = '<div class="history-empty"><p>暂无历史对话</p></div>';
    return;
  }

  // Group by date
  var groups = {};
  sessions.forEach(function(s) {
    var d = new Date(s.timestamp).toLocaleDateString('zh-CN');
    if (!groups[d]) groups[d] = [];
    groups[d].push(s);
  });

  var html = '';
  Object.keys(groups).forEach(function(date) {
    html += '<div class="history-group">';
    html += '<div class="history-date">' + escHtml(date) + '</div>';
    groups[date].forEach(function(s) {
      var active = s.id === state.sessionId ? ' active' : '';
      html += '<div class="history-item' + active + '" data-id="' + escHtml(s.id) + '">' +
        '<span class="history-item-icon">💬</span>' +
        '<span class="history-item-text">' + escHtml(s.query) + '</span></div>';
    });
    html += '</div>';
  });
  container.innerHTML = html;

  container.querySelectorAll('.history-item').forEach(function(el) {
    el.addEventListener('click', function() {
      var id = el.getAttribute('data-id');
      var session = state.sessionHistory.find(function(s) { return s.id === id; });
      if (session) loadSession(session);
    });
  });
}

function loadSession(session) {
  state.sessionId = session.id;
  var sidEl = document.getElementById('session-id-val');
  if (sidEl) sidEl.textContent = session.id.slice(0, 12);
  var sidDisplay = document.getElementById('session-id-display');
  if (sidDisplay) sidDisplay.style.display = '';
  renderHistory();
  clearMessages();
  hideEmpty();

  // Restore historical messages if available
  if (session.messages && session.messages.length > 0) {
    session.messages.forEach(function(msg) {
      if (msg.role === 'user') {
        appendUserMessage(msg.content);
      } else if (msg.role === 'ai') {
        var aiEl = appendAIMessage();
        var textEl = aiEl.querySelector('.message-text');
        if (textEl) {
          textEl.classList.remove('streaming-cursor');
          textEl.innerHTML = renderMarkdown(msg.content || '');
        }
        if (msg.sources && msg.sources.length) {
          renderSourcesInMessage(aiEl, msg.sources);
        }
        if (msg.footer) {
          var footer = aiEl.querySelector('.message-footer');
          if (footer) footer.innerHTML = msg.footer;
        }
      }
    });
    scrollToBottom();
  } else {
    showEmpty();
  }
}

function initSidebarToggle() {
  var btn = document.getElementById('sidebar-toggle');
  var sidebar = document.getElementById('sidebar');
  var overlay = document.getElementById('sidebar-overlay');
  if (!btn || !sidebar) return;
  
  btn.addEventListener('click', function() {
    sidebar.classList.toggle('mobile-open');
    if (overlay) {
      overlay.classList.toggle('mobile-open', sidebar.classList.contains('mobile-open'));
      overlay.style.display = sidebar.classList.contains('mobile-open') ? 'block' : 'none';
    }
  });
  
  // Close sidebar when overlay is clicked
  if (overlay) {
    overlay.addEventListener('click', function() {
      sidebar.classList.remove('mobile-open');
      overlay.classList.remove('mobile-open');
    });
  }
  
  // Close sidebar when a nav item is clicked (mobile)
  sidebar.querySelectorAll('[data-nav]').forEach(function(item) {
    item.addEventListener('click', function() {
      if (window.innerWidth <= 900) {
        sidebar.classList.remove('mobile-open');
        if (overlay) overlay.classList.remove('mobile-open');
      }
    });
  });
}

// ============ Mode Tabs ============
function initModeTabs() {
  var tabs = document.querySelectorAll('.mode-tab');
  console.log('[INIT] initModeTabs found', tabs.length, 'tabs');
  
  tabs.forEach(function(tab) {
    var mode = tab.getAttribute('data-mode');
    console.log('[INIT] Processing tab:', mode);
    
    // Clear all existing event listeners by replacing the element
    var newTab = tab.cloneNode(false); // shallow clone - copies attributes but not children
    newTab.innerHTML = tab.innerHTML;
    newTab.setAttribute('data-mode', mode);
    newTab.setAttribute('role', 'tab');
    newTab.className = tab.className;
    
    tab.parentNode.replaceChild(newTab, tab);
    
    // Add click listener to new tab
    newTab.addEventListener('click', function() {
      var clickedMode = newTab.getAttribute('data-mode');
      console.log('[CLICK] Tab clicked:', clickedMode);
      switchMode(clickedMode);
    });
  });
  
  console.log('[INIT] initModeTabs complete');
  
  // Also initialize sidebar nav items
  initSidebarNav();
}

function initSidebarNav() {
  var navItems = document.querySelectorAll('.sidebar-nav-item');
  navItems.forEach(function(item) {
    item.addEventListener('click', function() {
      var mode = item.getAttribute('data-mode');
      console.log('[NAV] Sidebar nav clicked:', mode);
      switchMode(mode);
    });
  });
}

function switchMode(mode) {
  console.log('[MODE] switchMode called:', mode, 'current:', state.mode);
  // Defensive: validate mode
  if (!mode || !MODE_CONFIG[mode]) {
    console.error('[MODE] Invalid mode:', mode, 'Available:', Object.keys(MODE_CONFIG));
    return;
  }
  state.mode = mode;
  var cfg = MODE_CONFIG[mode];
  var mainEl = document.getElementById('main');
  if (mainEl) mainEl.setAttribute('data-mode', mode);

  document.querySelectorAll('.mode-tab').forEach(function(t) {
    t.classList.toggle('active', t.getAttribute('data-mode') === mode);
  });
  
  // Also update sidebar nav items
  document.querySelectorAll('.sidebar-nav-item').forEach(function(item) {
    item.classList.toggle('active', item.getAttribute('data-mode') === mode);
  });

  var modeLabel = document.getElementById('current-mode-label');
  if (modeLabel) modeLabel.textContent = cfg.label;

  var inputWrapper = document.getElementById('input-wrapper');
  var summarizePanel = document.getElementById('summarize-panel');
  var synthesizePanel = document.getElementById('synthesize-panel');
  var quickPromptsEl = document.getElementById('quick-prompts');
  var emptyState = document.getElementById('empty-state');
  var libraryPanel = document.getElementById('library-panel');
  var generatePanel = document.getElementById('generate-panel');

  if (mode === 'summarize') {
    inputWrapper.style.display = 'none';
    summarizePanel.style.display = 'flex';
    synthesizePanel.classList.remove('active');
    synthesizePanel.style.display = 'none';
    if (libraryPanel) { libraryPanel.style.display = 'none'; libraryPanel.classList.remove('active'); }
    if (generatePanel) { generatePanel.style.display = 'none'; generatePanel.classList.remove('active'); }
    if (quickPromptsEl) quickPromptsEl.innerHTML = '';
    focusSummarize();
  } else if (mode === 'synthesize') {
    inputWrapper.style.display = 'none';
    summarizePanel.style.display = 'none';
    synthesizePanel.classList.add('active');
    synthesizePanel.style.display = '';
    if (libraryPanel) { libraryPanel.style.display = 'none'; libraryPanel.classList.remove('active'); }
    if (generatePanel) { generatePanel.style.display = 'none'; generatePanel.classList.remove('active'); }
    if (quickPromptsEl) quickPromptsEl.innerHTML = '';
    focusSynthesize();
  } else if (mode === 'library') {
    inputWrapper.style.display = 'none';
    summarizePanel.style.display = 'none';
    synthesizePanel.classList.remove('active');
    synthesizePanel.style.display = 'none';
    if (libraryPanel) { libraryPanel.style.display = 'flex'; libraryPanel.classList.add('active'); }
    if (generatePanel) { generatePanel.style.display = 'none'; generatePanel.classList.remove('active'); }
    if (quickPromptsEl) quickPromptsEl.innerHTML = '';
    if (emptyState) emptyState.style.display = 'none';
  } else if (mode === 'generate') {
    inputWrapper.style.display = 'none';
    summarizePanel.style.display = 'none';
    synthesizePanel.classList.remove('active');
    synthesizePanel.style.display = 'none';
    if (libraryPanel) { libraryPanel.style.display = 'none'; libraryPanel.classList.remove('active'); }
    if (generatePanel) { generatePanel.style.display = ''; generatePanel.classList.add('active'); }
    if (quickPromptsEl) quickPromptsEl.innerHTML = '';
    if (emptyState) emptyState.style.display = 'none';
    initGeneratePanel();
  } else {
    inputWrapper.style.display = 'flex';
    summarizePanel.style.display = 'none';
    synthesizePanel.classList.remove('active');
    synthesizePanel.style.display = 'none';
    if (libraryPanel) { libraryPanel.style.display = 'none'; libraryPanel.classList.remove('active'); }
    if (generatePanel) { generatePanel.style.display = 'none'; generatePanel.classList.remove('active'); }
    if (!hasMessages()) {
      renderQuickPrompts(cfg.quickPrompts);
      if (emptyState) emptyState.style.display = '';
    }
    focusInput();
  }

  clearMessages();
  var input = document.getElementById('message-input');
  if (input && mode !== 'summarize' && mode !== 'synthesize') input.focus();
}

// ============ Quick Prompts ============
function initQuickPrompts() {
  var container = document.getElementById('quick-prompts');
  if (!container) return;
  container.addEventListener('click', function(e) {
    var btn = e.target.closest('.quick-prompt');
    if (!btn) return;
    var q = btn.getAttribute('data-query');
    if (!q) return;
    var input = document.getElementById('message-input');
    if (input) input.value = q;
    doSend();
  });
}

function renderQuickPrompts(prompts) {
  var container = document.getElementById('quick-prompts');
  if (!container || !prompts || prompts.length === 0) return;
  var html = prompts.map(function(p) {
    return '<button class="quick-prompt" data-query="' + escHtml(p) + '">' + escHtml(p) + '</button>';
  }).join('');
  container.innerHTML = html;
}

// ============ Input ============
function initInput() {
  var input = document.getElementById('message-input');
  var sendBtn = document.getElementById('send-btn');
  var charNum = document.getElementById('char-num');

  if (!input || !sendBtn) return;

  autoResize(input, 5);

  input.addEventListener('input', function() {
    autoResize(input, 5);
    if (charNum) charNum.textContent = input.value.length;
    // Enable/disable send button based on input content
    var sendBtn = document.getElementById('send-btn');
    if (sendBtn) sendBtn.disabled = (input.value.trim().length === 0) || state.isLoading;
  });

  input.addEventListener('keydown', function(e) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      if (!state.isLoading) doSend();
    }
  });

  sendBtn.addEventListener('click', function() {
    if (!state.isLoading) doSend();
  });
}

function autoResize(el, maxRows) {
  el.style.height = 'auto';
  var lineH = parseInt(getComputedStyle(el).lineHeight) || 24;
  el.style.height = Math.min(el.scrollHeight, lineH * maxRows) + 'px';
}

// ============ Summarize Panel ============
function initSummarizePanel() {
  console.log('[INIT] initSummarizePanel running');
  document.querySelectorAll('.level-btn').forEach(function(btn) {
    btn.addEventListener('click', function() {
      document.querySelectorAll('.level-btn').forEach(function(b) { b.classList.remove('active'); });
      btn.classList.add('active');
      state.currentLevel = btn.getAttribute('data-level');
    });
  });

  var sendBtn = document.getElementById('send-btn');
  var summarizePanel = document.getElementById('summarize-panel');
  if (sendBtn && summarizePanel) {
    summarizePanel.addEventListener('keydown', function(e) {
      if (e.key === 'Enter' && e.ctrlKey) doSend();
    });
  }

  // 绑定摘要提交按钮（不使用 inline onclick，ES module 下函数不在全局作用域）
  var summarizeSubmitBtn = document.getElementById('summarize-submit-btn');
  if (summarizeSubmitBtn) {
    summarizeSubmitBtn.addEventListener('click', doSummarizeSubmit);
  }
}

function focusSummarize() {
  var text = document.getElementById('summarize-text');
  if (text) text.focus();
}

// ============ Synthesize Panel ============
function initSynthesizePanel() {
  console.log('[INIT] initSynthesizePanel running');
  var input = document.getElementById('synthesize-topic');
  if (!input) {
    console.log('[INIT] synthesize-topic input not found!');
    return;
  }
  input.addEventListener('keydown', function(e) {
    if (e.key === 'Enter') {
      e.preventDefault();
      var topic = input.value.trim();
      console.log('[INIT] Enter pressed, topic:', topic);
      if (topic && !state.isLoading) doSynthesize(topic);
    }
  });

  // 字符计数
  var charNum = document.getElementById('synthesize-char-num');
  input.addEventListener('input', function() {
    if (charNum) charNum.textContent = input.value.length;
  });

  // 绑定综合报告提交按钮
  var synthesizeSubmitBtn = document.getElementById('synthesize-submit-btn');
  console.log('[INIT] synthesize-submit-btn found:', !!synthesizeSubmitBtn);
  if (synthesizeSubmitBtn) {
    // 使用 capture 阶段确保事件被捕获，防止form submit导致的双次触发
    synthesizeSubmitBtn.addEventListener('click', function(e) {
      e.preventDefault(); // 防止form submit触发第二次
      console.log('[BTN] synthesize button clicked, event:', e.type);
      var topic = input.value.trim();
      console.log('[BTN] topic value:', topic);
      if (!topic) {
        if (typeof showToast === 'function') showToast('请输入主题', 'warning');
        return;
      }
      if (!state.isLoading) {
        synthesizeSubmitBtn.disabled = true;
        doSynthesize(topic);
      }
    }, true); // true = capture phase
  } else {
    console.log('[INIT] ERROR: synthesize-submit-btn NOT FOUND');
  }
}

function focusSynthesize() {
  var input = document.getElementById('synthesize-topic');
  if (input) input.focus();
}

// ============ New Chat ============


function doSynthesizeSubmit() {
  if (state.isLoading) return;
  var topic = document.getElementById('synthesize-topic');
  if (!topic) return;
  var query = topic.value.trim();
  if (!query) { showToast('请输入主题', 'warning'); return; }
  console.log('[SYNTH] doSynthesizeSubmit called, query:', query);
  doSynthesize(query);
}

function doSummarizeSubmit() {
  if (state.isLoading) return;
  var text = document.getElementById('summarize-text');
  if (!text) return;
  var content_text = text.value.trim();
  if (!content_text) { showToast('请输入文本内容', 'warning'); return; }
  setLoading(true);
  showProgressBar();
  var aiEl = appendAIMessage();
  fetch(API_BASE + '/summarize', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text: content_text, level: state.currentLevel || 'short' }),
  })
  .then(function(r) { if (!r.ok) throw new Error('请求失败'); return r.json(); })
  .then(function(data) { renderSummarizeResult(data, aiEl); hideProgressBar(); setLoading(false); scrollToBottom(); })
  .catch(function(err) { renderError(aiEl, getFriendlyError(err.message)); hideProgressBar(); showToast(getFriendlyError(err.message), 'error'); setLoading(false); });
}

function initNewChat() {
  var btn = document.getElementById('new-chat-btn');
  if (!btn) return;
  btn.addEventListener('click', function() {
    state.sessionId = null;
    state.sessionHistory = [];
    saveHistory();
    renderHistory();
    clearMessages();
    showEmpty();
    switchMode(state.mode);
  });
}

// ============ Send ============
function doSend() {
  var cfg = MODE_CONFIG[state.mode];
  var query, input;

  if (state.mode === 'summarize') {
    var textEl = document.getElementById('summarize-text');
    query = textEl ? textEl.value.trim() : '';
    if (!query) { showToast('请输入要摘要的文本', 'warning'); return; }
  } else {
    input = document.getElementById('message-input');
    query = input ? input.value.trim() : '';
    if (!query) return;
  }

  setLoading(true);
  showProgressBar();
  hideEmpty();
  addUserMessage(query);
  addToHistory(query);

  if (state.mode === 'synthesize') {
    // synthesize uses its own stream endpoint
    var topicInput = document.getElementById('synthesize-topic');
    if (topicInput) topicInput.value = '';
    var topic = query;
    doSynthesize(topic);
  } else if (state.mode === 'library') {
    // 知识库模式不通过doSend处理，由initLibraryPanel管理
    setLoading(false);
  } else {
    if (input) input.value = '';
    autoResize(input, 5);
    var charNum = document.getElementById('char-num');
    if (charNum) charNum.textContent = '0';
    // Re-enable send button when there's content; keep disabled if input is empty
    var sendBtn = document.getElementById('send-btn');
    if (sendBtn) sendBtn.disabled = (input.value.trim().length === 0) || state.isLoading;

    if (cfg.isStream) {
      // SSE streaming
      streamRequest(cfg.apiPath, cfg.buildBody(query), cfg);
    } else {
      doRequest(cfg.apiPath, cfg.buildBody(query), cfg, null, null);
    }
  }
}

var _synthController = null;
function doSynthesize(topic) {
  console.log('[SYNTH] doSynthesize START, topic:', topic);
  setLoading(true);
  showProgressBar();
  hideEmpty();
  var aiEl = appendAIMessage();
  addUserMessage(topic);
  addToHistory(topic);
  var textEl = aiEl ? aiEl.querySelector('.message-text') : null;
  if (textEl) { textEl.classList.add('streaming-cursor'); textEl.textContent = ''; }
  var body = { query: topic, top_k: 5, mode: 'hybrid', output_format: 'markdown' };
  console.log('[SYNTH] Using SSE streaming API');

  fetch(API_BASE + '/synthesize', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  .then(function(r) {
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.body.getReader();
  })
  .then(function(reader) {
    var decoder = new TextDecoder();
    var buffer = '';
    var tokenBuffer = '';

    var timeoutId = setTimeout(function() {
      reader.cancel('timeout').catch(function() {});
      if (textEl) {
        textEl.classList.remove('streaming-cursor');
        if (!tokenBuffer) renderError(aiEl, '请求超时，请重试');
      }
      setLoading(false);
    }, 120000);

    function pump() {
      return reader.read().then(function(result) {
        if (result.done) {
          clearTimeout(timeoutId);
          hideProgressBar();
          if (textEl) textEl.classList.remove('streaming-cursor');
          setLoading(false);
          return;
        }
        buffer += decoder.decode(result.value, { stream: true });
        // Parse SSE: each event block ends with double newline
        var eventBlocks = buffer.split(/\n\n/);
        buffer = eventBlocks.pop() || '';

        for (var b = 0; b < eventBlocks.length; b++) {
          var block = eventBlocks[b];
          var ev = null;
          var data = '';
          var lines2 = block.split('\n');
          for (var j = 0; j < lines2.length; j++) {
            var l = lines2[j];
            if (l.indexOf('event:') === 0) {
              var afterColon = l.slice(6).trim();
              var dataIdx = afterColon.indexOf('data:');
              if (dataIdx !== -1) {
                ev = afterColon.slice(0, dataIdx).trim();
                data = afterColon.slice(dataIdx + 5).trim();
              } else {
                ev = afterColon;
              }
            } else if (l.indexOf('data:') === 0 && ev) {
              data = l.slice(5).trim();
            }
          }
          if (!ev) continue;

          if (ev === 'sources' && data) {
            try {
              var srcData = JSON.parse(data);
              if (srcData && srcData.length) renderSourcesInMessage(aiEl, srcData);
            } catch(e) {}
          } else if (ev === 'token' && data) {
            tokenBuffer += data;
            if (textEl) textEl.textContent = tokenBuffer;
            scrollToBottom();
          } else if (ev === 'done') {
            clearTimeout(timeoutId);
            hideProgressBar();
            if (textEl) textEl.classList.remove('streaming-cursor');
            setLoading(false);
          }
        }
        return pump();
      }).catch(function(err) {
        clearTimeout(timeoutId);
        hideProgressBar();
        if (textEl) textEl.classList.remove('streaming-cursor');
        renderError(aiEl, getFriendlyError(err.message));
        setLoading(false);
      });
    }
    return pump();
  })
  .catch(function(err) {
    console.error('[SYNTH] Error:', err);
    hideProgressBar();
    if (textEl) textEl.classList.remove('streaming-cursor');
    renderError(aiEl, getFriendlyError(err.message));
    setLoading(false);
  });
}



// ============ Progress Bar ============
var _progressTimer = null;
function showProgressBar() {
  var resultArea = document.getElementById('result-area');
  if (!resultArea) return;
  // Remove existing if any
  hideProgressBar();
  var container = document.createElement('div');
  container.className = 'progress-bar-container';
  container.id = 'progress-bar';
  container.innerHTML = '<div class="progress-bar"></div>';
  resultArea.insertBefore(container, resultArea.firstChild);
}

function hideProgressBar() {
  var existing = document.getElementById('progress-bar');
  if (existing) existing.remove();
}

// ============ API: JSON ============
function doRequest(apiPath, body, cfg, onToken, startTime) {
  fetch(API_BASE + apiPath, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  .then(function(r) {
    if (!r.ok) {
      return r.json().then(function(d) { throw new Error(d.detail || '请求失败'); });
    }
    return r.json();
  })
  .then(function(data) {
    var aiEl = appendAIMessage();
    cfg.renderResult(data, aiEl);
    // Save AI response to session history
    saveAIMessageToHistory(data, cfg.label);
    hideProgressBar();
    setLoading(false);
    scrollToBottom();
  })
  .catch(function(err) {
    hideProgressBar();
    var msgs = document.getElementById('messages');
    var aiEl = msgs ? msgs.lastElementChild : null;
    if (aiEl && aiEl.classList.contains('message-ai')) {
      renderError(aiEl, getFriendlyError(err.message));
    }
    showToast(getFriendlyError(err.message), 'error');
    setLoading(false);
  });
}

function saveAIMessageToHistory(data, modeLabel) {
  if (!state.sessionId) return;
  var session = state.sessionHistory.find(function(s) { return s.id === state.sessionId; });
  if (!session) return;
  if (!session.messages) session.messages = [];

  // Extract text content from AI response
  var content = data.answer || data.content || data.summary || JSON.stringify(data, null, 2);
  var sources = data.sources || [];

  // Build footer string
  var footer = '<span class="msg-mode">' + escHtml(modeLabel || '') + '</span>';

  session.messages.push({
    role: 'ai',
    content: content,
    sources: sources,
    footer: footer
  });
  saveHistory();
}

// ============ API: SSE Stream ============
function streamRequest(apiPath, body, cfg) {
  var aiEl = appendAIMessage();
  var textEl = aiEl.querySelector('.message-text');
  if (textEl) {
    textEl.classList.add('streaming-cursor');
    textEl.textContent = '';
  }
  var startTime = Date.now();
  showProgressBar();

  fetch(API_BASE + apiPath, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  .then(function(r) {
    if (!r.ok) throw new Error('请求失败');
    return r.body.getReader();
  })
  .then(function(reader) {
    var decoder = new TextDecoder();
    var buffer = '';
    var tokenBuffer = '';

    // Safety timeout: 180s (QA embedding 首次加载可能要 60s)
    var timeoutId = setTimeout(function() {
      reader.cancel('timeout').catch(function() {});
      if (textEl) {
        textEl.classList.remove('streaming-cursor');
        if (!tokenBuffer) {
          renderError(aiEl, '请求超时，请重试');
          showToast('请求超时（180秒）', 'error');
        }
      }
      setLoading(false);
    }, 180000);

    function pump() {
      return reader.read().then(function(result) {
        if (result.done) {
        clearTimeout(timeoutId);
        hideProgressBar();
        // Process any remaining data in buffer
          if (buffer) {
            var remainingLines = buffer.split('\n');
            var currentEvent2 = '';
            for (var j = 0; j < remainingLines.length; j++) {
              var line2 = remainingLines[j];
              if (line2 === '') { currentEvent2 = ''; continue; }
              if (line2.indexOf('event:') === 0) {
                currentEvent2 = line2.slice(6).trim();
              } else if (line2.indexOf('data:') === 0 && currentEvent2) {
                var data2 = line2.slice(5).trim();
                if (currentEvent2 === 'done') {
                  try {
                    var meta = JSON.parse(data2);
                    if (meta.session_id) {
                      state.sessionId = meta.session_id;
                      var sidEl = document.getElementById('session-id-val');
                      if (sidEl) sidEl.textContent = meta.session_id.slice(0, 12);
                    }
                    if (meta.sources && meta.sources.length) {
                      renderSourcesInMessage(aiEl, meta.sources);
                    }
                  } catch(e2) {}
                  if (textEl) {
                    textEl.textContent = tokenBuffer;
                    textEl.classList.remove('streaming-cursor');
                  }
                  hideProgressBar();
                  setLoading(false);
                  return;
                }
              }
            }
          }
          // If we get here without setLoading(false), it means no 'done' event was received
          if (textEl) textEl.classList.remove('streaming-cursor');
          hideProgressBar();
          setLoading(false);
          return;
        }
        buffer += decoder.decode(result.value, { stream: true });
        var lines = buffer.split('\n');
        buffer = lines.pop() || '';

        var currentEvent = '';
        for (var i = 0; i < lines.length; i++) {
          var line = lines[i];
          if (line === '') { currentEvent = ''; continue; }
          if (line.indexOf('event:') === 0) {
            currentEvent = line.slice(6).trim();
          } else if (line.indexOf('data:') === 0 && currentEvent) {
            var data = line.slice(5).trim();
            if (currentEvent === 'sources' && data) {
              try {
                var srcData = JSON.parse(data);
                if (srcData && srcData.length) renderSourcesInMessage(aiEl, srcData);
              } catch(e) {}
            } else if (currentEvent === 'token' && data) {
              tokenBuffer += data;
              if (textEl) textEl.textContent = tokenBuffer;
              scrollToBottom();
            } else if (currentEvent === 'done' && data) {
              clearTimeout(timeoutId);
              hideProgressBar();
              var latency = Date.now() - startTime;
              try {
                var meta = JSON.parse(data);
                if (meta.session_id) {
                  state.sessionId = meta.session_id;
                  var sidEl = document.getElementById('session-id-val');
                  if (sidEl) sidEl.textContent = meta.session_id.slice(0, 12);
                }
                if (meta.sources && meta.sources.length) {
                  renderSourcesInMessage(aiEl, meta.sources);
                }
                var footer = aiEl.querySelector('.message-footer');
                if (footer) {
                  footer.innerHTML = '<span class="msg-mode">' + escHtml(cfg.label) + '</span>' +
                    '<span class="msg-latency">' + latency + 'ms</span>';
                }
              } catch(e) {}
              if (textEl) textEl.classList.remove('streaming-cursor');
              setLoading(false);
            } else if (currentEvent === 'error' && data) {
              clearTimeout(timeoutId);
              hideProgressBar();
              throw new Error(data);
            }
          }
        }
        return pump();
      });
    }
    return pump();
  })
  .catch(function(err) {
    if (err.name === 'AbortError') { hideProgressBar(); setLoading(false); return; }
    hideProgressBar();
    if (textEl) {
      textEl.classList.remove('streaming-cursor');
      renderError(aiEl, getFriendlyError(err.message));
    }
    showToast(getFriendlyError(err.message), 'error');
    setLoading(false);
  });
}

// ============ Render Results ============
function renderQAResult(data, aiEl) {
  var textEl = aiEl.querySelector('.message-text');
  if (textEl) {
    textEl.classList.remove('streaming-cursor');
    textEl.innerHTML = renderMarkdown(data.answer || '');
  }
  var sources = data.sources || [];
  if (sources.length) renderSourcesInMessage(aiEl, sources);
  var footer = aiEl.querySelector('.message-footer');
  if (footer) footer.innerHTML = '<span class="msg-mode">RAG问答</span>';
}

function renderSearchResult(data, aiEl) {
  var textEl = aiEl.querySelector('.message-text');
  if (textEl) textEl.classList.remove('streaming-cursor');
  var sources = data.sources || [];
  var mode = data.mode || 'hybrid';

  var resultsContainer = document.createElement('div');
  resultsContainer.className = 'search-results';
  resultsContainer.style.display = 'flex';
  resultsContainer.style.flexDirection = 'column';
  resultsContainer.style.gap = '12px';
  resultsContainer.style.width = '100%';

  if (sources.length === 0) {
    resultsContainer.innerHTML = '<div style="text-align:center;color:var(--text-muted);padding:20px">未找到相关文档，试试其他关键词</div>';
  } else {
    sources.forEach(function(s) {
      var card = document.createElement('div');
      card.className = 'result-card';
      var footerHTML = '<span class="chunk-info">Chunk #' + (s.chunk_id || '?') + '/' + (s.total_chunks || '?') + '</span>';
      if (s.download_url) {
        footerHTML += '<a class="result-download-btn" href="' + safeUrl(s.download_url) + '" target="_blank" title="下载文档">⬇️ 下载</a>';
      }
      card.innerHTML =
        '<div class="result-header">' +
          '<h3 class="result-title">' + escHtml(s.doc_title || '未知文档') + '</h3>' +
          '<div class="result-meta">' +
            '<span class="mode-badge ' + escHtml(mode) + '">' + escHtml(mode) + '</span>' +
            '<span class="score-badge">' + (s.vector_score || 0).toFixed(2) + '</span>' +
          '</div>' +
        '</div>' +
        '<p class="result-snippet">' + escHtml((s.text || '').slice(0, 300)) + '</p>' +
        '<div class="result-footer">' +
          footerHTML +
        '</div>';
      resultsContainer.appendChild(card);
    });
  }

  var content = aiEl.querySelector('.message-content');
  if (content) {
    content.innerHTML = '';
    content.appendChild(resultsContainer);
  }
  var footer = aiEl.querySelector('.message-footer');
  if (footer) footer.innerHTML = '<span class="msg-mode">' + escHtml(mode) + '检索</span>';
}

function renderSummarizeResult(data, aiEl) {
  var textEl = aiEl.querySelector('.message-text');
  if (textEl) {
    textEl.classList.remove('streaming-cursor');
    textEl.innerHTML = renderMarkdown(data.summary || '');
  }
  var footer = aiEl.querySelector('.message-footer');
  if (footer) {
    footer.innerHTML =
      '<span class="msg-mode">' + escHtml(data.level || 'short') + '摘要</span>' +
      '<span class="msg-latency">' + (data.metadata && data.metadata.source_length || 0) + '字原文</span>';
  }
  setLoading(false);
}

function renderSynthesizeResult(data, aiEl) {
  var textEl = aiEl.querySelector('.message-text');
  if (textEl) {
    textEl.classList.remove('streaming-cursor');
    textEl.innerHTML = renderMarkdown(data.content || '');
  }
  var sources = data.sources || [];
  if (sources.length) renderSourcesInMessage(aiEl, sources);
  var footer = aiEl.querySelector('.message-footer');
  if (footer) {
    footer.innerHTML =
      '<span class="msg-mode">综合报告</span>' +
      '<span class="msg-latency">' + escHtml(sources.length) + '篇参考文档</span>';
  }
  setLoading(false);
}

function renderChatResult(data, aiEl) {
  // chat uses SSE stream, this is for non-stream fallback
  var textEl = aiEl.querySelector('.message-text');
  if (textEl) {
    textEl.classList.remove('streaming-cursor');
    textEl.innerHTML = renderMarkdown(data.answer || '');
  }
  setLoading(false);
}

// ============ 知识库文档面板 ============
function renderLibraryResult(data, panelEl) {
  var listEl = document.getElementById('library-doc-list');
  if (!listEl) return;
  var docs = data.documents || [];
  document.getElementById('doc-total').textContent = data.total || 0;
  if (!docs.length) {
    listEl.innerHTML = '<div class="library-loading">未找到文档</div>';
    return;
  }
  // Build table with header
  var html = '<table class="library-doc-table" id="lib-doc-table"><thead><tr>';
  html += '<th class="col-name sort-active" data-sort="name" style="width:var(--col-name-w,40%)">文档名称 <span class="sort-icon">↑</span></th>';
  html += '<th class="col-date" data-sort="created_at" style="width:var(--col-date-w,140px)">上传时间 <span class="sort-icon">↕</span></th>';
  html += '<th class="col-size" data-sort="size" style="width:var(--col-size-w,90px)">大小 <span class="sort-icon">↕</span></th>';
  html += '<th class="col-action">操作</th>';
  html += '</tr></thead><tbody>';
  docs.forEach(function(doc) {
    html += '<tr>';
    html += '<td class="col-name"><span class="doc-name-text" title="' + escHtml(doc.doc_title) + '">' + escHtml(doc.doc_title) + '</span></td>';
    html += '<td class="col-date">' + (doc.created_at ? doc.created_at.slice(0, 10) : '-') + '</td>';
    html += '<td class="col-size">' + (doc.size_mb || 0) + ' MB</td>';
    html += '<td class="col-action"><a class="library-doc-download" href="' + safeUrl(doc.download_url) + '" target="_blank" download>下 载</a></td>';
    html += '</tr>';
  });
  html += '</tbody></table>';
  listEl.innerHTML = html;

  // ── 拖动调整列宽 ──────────────────────────────────────
  (function() {
    var table = document.getElementById('lib-doc-table');
    if (!table) return;
    var thead = table.querySelector('thead');
    if (!thead) return;
    var resizer = null, startX = 0, startW = 0, thRef = null;

    // 清除旧的 resize 事件
    thead.onmousedown = null;

    // 为每个可调宽度的列头（除最后一列操作列）加 resize handle
    var ths = table.querySelectorAll('thead th:not(.col-action)');
    ths.forEach(function(th) {
      var handle = document.createElement('div');
      handle.className = 'col-resize-handle';
      th.appendChild(handle);
      handle.addEventListener('mousedown', function(e) {
        e.preventDefault();
        e.stopPropagation();
        resizer = handle;
        startX = e.clientX;
        thRef = th;
        startW = th.offsetWidth;
        document.body.style.cursor = 'col-resize';
        document.body.style.userSelect = 'none';
      });
    });

    document.addEventListener('mousemove', function(e) {
      if (!resizer || !thRef) return;
      var dx = e.clientX - startX;
      var newW = Math.max(60, startW + dx);
      thRef.style.width = newW + 'px';
      // 记录到 CSS 变量
      var varName = thRef.classList.contains('col-name') ? '--col-name-w'
                  : thRef.classList.contains('col-date') ? '--col-date-w'
                  : '--col-size-w';
      table.style.setProperty(varName, newW + 'px');
    });

    document.addEventListener('mouseup', function() {
      if (resizer) {
        resizer = null;
        thRef = null;
        document.body.style.cursor = '';
        document.body.style.userSelect = '';
      }
    });
  })();
}

function initLibraryPanel() {
  console.log('[INIT] initLibraryPanel running');
  var searchInput = document.getElementById('library-search');
  if (!searchInput) return;

  // 分页状态
  var libPage = 1;
  var libPageSize = 20;
  var libSortBy = 'created_at';
  var libSortOrder = 'desc';
  var libTotalPages = 1;
  var libTotal = 0;

  function loadDocs(q, page, pageSize) {
    page = page || 1;
    pageSize = pageSize || libPageSize;
    libPage = page;
    libPageSize = pageSize;
    var listEl = document.getElementById('library-doc-list');
    if (listEl) listEl.innerHTML = '<div class="library-loading">加载中...</div>';
    var url = API_BASE + '/documents/list?page=' + page + '&page_size=' + pageSize + '&sort_by=' + libSortBy + '&sort_order=' + libSortOrder;
    if (q) url += '&q=' + encodeURIComponent(q);
    fetch(url)
      .then(function(r) { return r.json(); })
      .then(function(data) {
        renderLibraryResult(data);
        libTotal = data.total;
        libTotalPages = data.total_pages;
        libPage = data.page;
        libPageSize = data.page_size;
        updatePagination();
        // 更新每页条数选择器
        var sizeSelect = document.getElementById('page-size-select');
        if (sizeSelect) sizeSelect.value = String(libPageSize);
      })
      .catch(function() {
        var listEl = document.getElementById('library-doc-list');
        if (listEl) listEl.innerHTML = '<div class="library-loading">加载失败</div>';
      });
  }

  function updatePagination() {
    var pEl = document.getElementById('library-pagination');
    var infoEl = document.getElementById('pagination-info');
    var numsEl = document.getElementById('page-numbers');
    if (!pEl) return;
    pEl.style.display = libTotal > 0 ? 'flex' : 'none';
    if (infoEl) infoEl.textContent = libTotal + ' 条记录，第 ' + libPage + ' / ' + libTotalPages + ' 页';
    if (numsEl) {
      numsEl.innerHTML = '';
      var start = Math.max(1, libPage - 2);
      var end = Math.min(libTotalPages, libPage + 2);
      if (start > 1) {
        var span = document.createElement('span');
        span.className = 'page-ellipsis';
        span.textContent = '...';
        numsEl.appendChild(span);
      }
      for (var i = start; i <= end; i++) {
        var btn = document.createElement('button');
        btn.className = 'page-btn' + (i === libPage ? ' current' : '');
        btn.textContent = i;
        btn.addEventListener('click', function(idx) {
          return function() { loadDocs(searchInput.value.trim(), idx, libPageSize); };
        }(i));
        numsEl.appendChild(btn);
      }
      if (end < libTotalPages) {
        var span = document.createElement('span');
        span.className = 'page-ellipsis';
        span.textContent = '...';
        numsEl.appendChild(span);
      }
    }
    // 上下页按钮状态
    var firstBtn = document.getElementById('page-first');
    var prevBtn = document.getElementById('page-prev');
    var nextBtn = document.getElementById('page-next');
    var lastBtn = document.getElementById('page-last');
    if (firstBtn) firstBtn.disabled = libPage <= 1;
    if (prevBtn) prevBtn.disabled = libPage <= 1;
    if (nextBtn) nextBtn.disabled = libPage >= libTotalPages;
    if (lastBtn) lastBtn.disabled = libPage >= libTotalPages;
  }

  // 排序
  function setSort(col) {
    if (libSortBy === col) {
      libSortOrder = libSortOrder === 'asc' ? 'desc' : 'asc';
    } else {
      libSortBy = col;
      libSortOrder = 'desc';
    }
    // 更新表头样式
    document.querySelectorAll('.library-doc-table th[data-sort]').forEach(function(th) {
      th.classList.remove('sort-active');
      var icon = th.querySelector('.sort-icon');
      if (icon) icon.textContent = '';
      if (th.dataset.sort === libSortBy) {
        th.classList.add('sort-active');
        if (icon) icon.textContent = libSortOrder === 'asc' ? '↑' : '↓';
      }
    });
    loadDocs(searchInput.value.trim(), 1, libPageSize);
  }

  // 初始加载
  loadDocs('');

  // 防抖搜索
  var debounceTimer = null;
  searchInput.addEventListener('input', function() {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(function() { loadDocs(searchInput.value.trim(), 1, libPageSize); }, 300);
  });

  // 分页按钮
  var firstBtn = document.getElementById('page-first');
  var prevBtn = document.getElementById('page-prev');
  var nextBtn = document.getElementById('page-next');
  var lastBtn = document.getElementById('page-last');
  if (firstBtn) firstBtn.addEventListener('click', function() { loadDocs(searchInput.value.trim(), 1, libPageSize); });
  if (prevBtn) prevBtn.addEventListener('click', function() { loadDocs(searchInput.value.trim(), Math.max(1, libPage - 1), libPageSize); });
  if (nextBtn) nextBtn.addEventListener('click', function() { loadDocs(searchInput.value.trim(), Math.min(libTotalPages, libPage + 1), libPageSize); });
  if (lastBtn) lastBtn.addEventListener('click', function() { loadDocs(searchInput.value.trim(), libTotalPages, libPageSize); });

  // 每页条数切换
  var sizeSelect = document.getElementById('page-size-select');
  if (sizeSelect) {
    sizeSelect.addEventListener('change', function() {
      libPageSize = parseInt(sizeSelect.value, 10);
      loadDocs(searchInput.value.trim(), 1, libPageSize);
    });
  }

  // 上传按钮
  var uploadBtn = document.getElementById('library-upload-btn');
  var uploadArea = document.getElementById('library-upload-area');
  var uploadInput = document.getElementById('library-upload-input');
  if (uploadBtn && uploadArea) {
    uploadBtn.addEventListener('click', function() {
      var isHidden = uploadArea.style.display === 'none';
      uploadArea.style.display = isHidden ? 'block' : 'none';
    });
  }
  if (uploadArea && uploadInput) {
    uploadArea.addEventListener('click', function() { uploadInput.click(); });
    uploadInput.addEventListener('change', function() {
      var file = uploadInput.files[0];
      if (!file) return;
      var formData = new FormData();
      formData.append('file', file);

      // ── 进度条 UI ──
      var overlay = document.createElement('div');
      overlay.id = 'upload-progress-overlay';
      overlay.style.cssText = 'position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,0.5);z-index:99999;display:flex;align-items:center;justify-content:center;';
      var box = document.createElement('div');
      box.style.cssText = 'background:#fff;border-radius:12px;padding:30px 40px;min-width:280px;max-width:360px;box-shadow:0 4px 24px rgba(0,0,0,0.15);font-family:system-ui,sans-serif;';
      box.innerHTML = '<div style="font-size:15px;font-weight:600;color:#333;margin-bottom:16px;">📤 上传文档</div>' +
        '<div id="up-filename" style="font-size:12px;color:#888;margin-bottom:12px;word-break:break-all;"></div>' +
        '<div style="background:#e8e8e8;border-radius:8px;height:8px;overflow:hidden;margin-bottom:10px;">' +
        '<div id="up-bar" style="height:100%;background:linear-gradient(90deg,#4f9cff,#3b82f6);width:0%;transition:width 0.2s;border-radius:8px;"></div></div>' +
        '<div style="display:flex;justify-content:space-between;font-size:12px;color:#666;">' +
        '<span id="up-pct">0%</span><span id="up-size"></span></div>' +
        '<div id="up-status" style="font-size:11px;color:#aaa;margin-top:8px;text-align:center;">正在上传...</div>';
      overlay.appendChild(box);
      document.body.appendChild(overlay);
      document.getElementById('up-filename').textContent = file.name;

      // ── XMLHttpRequest + 进度 ──
      var xhr = new XMLHttpRequest();
      xhr.open('POST', API_BASE + '/docs/upload', true);

      xhr.upload.addEventListener('progress', function(e) {
        if (!e.lengthComputable) return;
        var pct = Math.round((e.loaded / e.total) * 100);
        document.getElementById('up-bar').style.width = pct + '%';
        document.getElementById('up-pct').textContent = pct + '%';
        document.getElementById('up-size').textContent = (e.loaded / 1024).toFixed(0) + ' / ' + (e.total / 1024).toFixed(0) + ' KB';
        if (pct === 100) {
          document.getElementById('up-status').textContent = '处理中，请稍候...';
          document.getElementById('up-bar').style.background = 'linear-gradient(90deg,#3b82f6,#60a5fa)';
        }
      });

      xhr.addEventListener('load', function() {
        if (xhr.status >= 200 && xhr.status < 300) {
          var d;
          try { d = JSON.parse(xhr.responseText); } catch(e) { d = {}; }
          document.getElementById('up-status').textContent = '⏳ 向量化处理中...';
          document.getElementById('up-bar').style.width = '100%';
          document.getElementById('up-pct').textContent = '100%';

          // 上传+向量化同步完成，直接显示结果
          setTimeout(function() {
            overlay.remove();
            if (d.status === 'success') {
              showToast('上传成功：' + d.doc_title + '（' + (d.chunks || 0) + ' 个片段）', 'success');
            } else {
              showToast('上传失败：' + (d.detail || '未知错误'), 'error');
            }
            uploadArea.style.display = 'none';
            uploadInput.value = '';
            loadDocs(searchInput.value.trim(), 1, libPageSize);
          }, 500);
        } else {
          document.getElementById('up-status').textContent = '❌ 上传失败';
          document.getElementById('up-bar').style.background = 'linear-gradient(90deg,#ef4444,#f87171)';
          var errMsg = '上传失败';
          try { var d2 = JSON.parse(xhr.responseText); errMsg = d2.detail || d2.message || errMsg; } catch(e){}
          setTimeout(function() { overlay.remove(); showToast(errMsg, 'error'); }, 1500);
        }
      });

      xhr.addEventListener('error', function() {
        document.getElementById('up-status').textContent = '❌ 网络错误';
        document.getElementById('up-bar').style.background = 'linear-gradient(90deg,#ef4444,#f87171)';
        setTimeout(function() { overlay.remove(); showToast('网络错误，请重试', 'error'); }, 1500);
      });

      xhr.send(formData);
    });
  }

  // ═══════════════════════════════════════════════════════════
  // 批量上传
  // ═══════════════════════════════════════════════════════════
  var batchBtn     = document.getElementById('library-batch-btn');
  var batchPanel   = document.getElementById('library-batch-panel');
  var batchCloseBtn = document.getElementById('batch-close-btn');
  var batchDropZone = document.getElementById('batch-drop-zone');
  var batchFileInput = document.getElementById('batch-file-input');
  var batchFileList = document.getElementById('batch-file-list');
  var batchFooter   = document.getElementById('batch-footer');
  var batchSummary  = document.getElementById('batch-summary');
  var batchStartBtn = document.getElementById('batch-start-btn');
  var batchCancelBtn = document.getElementById('batch-cancel-btn');

  var batchFiles = [];   // [{name, size, status, error, doc_id, _file}]
  var currentJobId = null;
  var _ignoreBatchChange = false;
  var pollTimer = null;

  // 状态图标
  var ICON = {
    pending: '⏳',
    uploading: '↑',
    processing: '⚙',
    success: '✓',
    failed: '✗',
    skipped: '—',
  };
  var STATUS_LABEL = {
    pending: '等待',
    uploading: '上传中',
    processing: '向量中',
    success: '成功',
    failed: '失败',
    skipped: '跳过',
  };

  function formatSize(bytes) {
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
    return (bytes / 1024 / 1024).toFixed(1) + ' MB';
  }

  function renderBatchList() {
    batchFileList.innerHTML = '';
    batchFiles.forEach(function(f, i) {
      var div = document.createElement('div');
      div.className = 'batch-file-item';
      var icon = ICON[f.status] || '?';
      var lbl = STATUS_LABEL[f.status] || f.status;
      var cls = f.status;
      // 文件名与错误信息来自上传响应，必须转义后再拼 HTML：
      // 文件名可含 < > " 等字符，直接拼接等于把上传者的输入当代码执行。
      var err = f.error ? '<br><span style="color:var(--danger);font-size:0.72rem">' + escHtml(f.error) + '</span>' : '';
      div.innerHTML = '<span class="batch-file-icon">' + escHtml(icon) + '</span>' +
        '<span class="batch-file-name" title="' + escHtml(f.name) + '">' + escHtml(f.name) + '</span>' +
        '<span class="batch-file-size">' + escHtml(formatSize(f.size)) + '</span>' +
        '<span class="batch-file-status ' + escHtml(cls) + '">' + escHtml(lbl) + err + '</span>';
      batchFileList.appendChild(div);
    });
    var total = batchFiles.reduce(function(s, f) { return s + f.size; }, 0);
    var done = batchFiles.filter(function(f) { return f.status === 'success' || f.status === 'failed' || f.status === 'skipped'; }).length;
    batchSummary.textContent = '已选择 ' + batchFiles.length + ' 个文件（' + formatSize(total) + '）';
    batchFooter.style.display = batchFiles.length > 0 ? 'flex' : 'none';
    batchStartBtn.disabled = currentJobId !== null;
  }

  function stopPoll() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
    if (_batchPolling) { clearTimeout(_batchPolling); _batchPolling = null; }
  }

  // ── 逐个文件串行上传（支持断点：失败继续下一个）─────────────────────────────
  var _batchPolling = null;   // 当前轮询的 doc_id
  var _batchFileIndex = 0;     // 当前上传到第几个文件（0-based）

  // ── 核心：setTimeout 竞态修复 ───────────────────────────────
  // 关键：_batchPolling 是"当前文件"的轮询 timer。
  // 当 _advanceBatch() 递增 _batchFileIndex 时，旧的 timer 会拿到过期的 fileIdx。
  // 防御：所有轮询操作都用 capturedFileIdx，轮询结果里检查 fileIdx !== _batchFileIndex。
  function _pollFileStatus(docId, capturedFileIdx) {
    console.log('[_pollFileStatus] START docId=' + docId + ' capturedFileIdx=' + capturedFileIdx + ' now_batchIdx=' + _batchFileIndex);
    // 如果当前批次索引已前进（被其他轮询驱动），停止本轮询
    if (capturedFileIdx !== _batchFileIndex) {
      console.log('[_pollFileStatus] STALE (capturedFileIdx=' + capturedFileIdx + ' !== batchIdx=' + _batchFileIndex + '), skipping');
      return;
    }
    var _pollCtrl = new AbortController();
    var _pollTimeout = setTimeout(function() {
      console.log('[_pollFileStatus] TIMEOUT after 10s, aborting and retrying...');
      _pollCtrl.abort();
    }, 10000);
    fetch(API_BASE + '/docs/upload/status/' + encodeURIComponent(docId) + '?_t=' + Date.now(), { cache: 'no-store', signal: _pollCtrl.signal })
      .then(function(r) {
        clearTimeout(_pollTimeout);
        console.log('[_pollFileStatus] fetch done. ok=' + r.ok + ' status=' + r.status + ' capturedFileIdx=' + capturedFileIdx + ' batchIdx=' + _batchFileIndex);
        if (!r.ok) {
          console.error('[_pollFileStatus] HTTP error ' + r.status + ', retrying in 2s...');
          if (capturedFileIdx === _batchFileIndex) {
            _batchPolling = setTimeout(function() { _pollFileStatus(docId, capturedFileIdx); }, 2000);
          }
          return null;
        }
        return r.json().catch(function(parseErr) {
          console.error('[_pollFileStatus] JSON parse error:', parseErr, ', retrying in 2s...');
          if (capturedFileIdx === _batchFileIndex) {
            _batchPolling = setTimeout(function() { _pollFileStatus(docId, capturedFileIdx); }, 2000);
          }
          return null;
        });
      })
      .then(function(d) {
        // 跳过：已由上面的错误处理安排重试
        if (d === null) { return; }
        // 再次检查（fetch 期间可能有竞态）
        if (capturedFileIdx !== _batchFileIndex) {
          console.log('[_pollFileStatus] STALE after fetch (capturedFileIdx=' + capturedFileIdx + ' !== batchIdx=' + _batchFileIndex + '), skipping');
          return;
        }
        console.log('[_pollFileStatus] json ok. d=' + JSON.stringify(d) + ' capturedFileIdx=' + capturedFileIdx + ' batchIdx=' + _batchFileIndex);
        var st = String(d.status);
        var isSuccess = (st === 'success');
        console.log('[_pollFileStatus] RESULT st=[' + st + '] isSuccess=' + isSuccess + ' batchIdx=' + _batchFileIndex + ' capturedFileIdx=' + capturedFileIdx);
        if (isSuccess) {
          // 成功：更新当前文件状态，推进批次
          batchFiles[capturedFileIdx].status = 'success';
          batchFiles[capturedFileIdx].doc_id = docId;
          batchFiles[capturedFileIdx].chunks = d.chunks;
          renderBatchList();
          console.log('[_pollFileStatus] SUCCESS! calling _advanceBatch');
          _advanceBatch();   // 递增 _batchFileIndex，清除 _batchPolling，开始下一个
        } else if (st === 'failed') {
          batchFiles[capturedFileIdx].status = 'failed';
          batchFiles[capturedFileIdx].error = d.error || '向量化失败';
          renderBatchList();
          console.log('[_pollFileStatus] FAILED! calling _advanceBatch');
          _advanceBatch();
        } else {
          // processing → 继续轮询（只有当前文件才继续）
          console.log('[_pollFileStatus] still processing, re-polling in 1500ms');
          renderBatchList();
          _batchPolling = setTimeout(function() { _pollFileStatus(docId, capturedFileIdx); }, 1500);
        }
      })
      .catch(function(e) {
        console.error('[_pollFileStatus] CATCH:', e.message || String(e));
        // 网络错误也继续轮询（只有当前文件）
        if (capturedFileIdx === _batchFileIndex) {
          _batchPolling = setTimeout(function() { _pollFileStatus(docId, capturedFileIdx); }, 2000);
        }
      });
  }

  function _advanceBatch() {
    clearTimeout(_batchPolling);
    _batchFileIndex++;
    if (_batchFileIndex < batchFiles.length) {
      _uploadNextFile();
    } else {
      // 全部完成
      currentJobId = null;
      batchStartBtn.disabled = false;
      _ignoreBatchChange = true; batchFileInput.value = ''; _ignoreBatchChange = false;
      var failCount = batchFiles.filter(function(f) { return f.status === 'failed'; }).length;
      if (failCount === 0) {
        showToast('批量上传完成（' + batchFiles.length + ' 个文件）', 'success');
      } else {
        showToast('批量上传完成，' + failCount + ' 个文件失败', 'error');
      }
      loadDocs('', 1, libPageSize);
    }
  }

  function _uploadNextFile() {
    var f = batchFiles[_batchFileIndex];
    console.log('[_uploadNextFile] idx=' + _batchFileIndex + ' file=' + f.name + ' _file exists=' + !!f._file);
    console.log('[_uploadNextFile] formData file entry: ' + (f._file ? 'YES name=' + f._file.name + ' size=' + f._file.size : 'NO'));
    f.status = 'uploading';
    renderBatchList();
    var formData = new FormData();
    if (f._file) formData.append('file', f._file);
    fetch(API_BASE + '/docs/upload', { method: 'POST', body: formData, cache: 'no-store' })
      .then(function(r) {
        if (!r.ok) {
          return r.json().then(function(d2) {
            throw new Error((d2.detail || 'HTTP ' + r.status));
          }).catch(function() {
            return r.text().then(function(t) { throw new Error('HTTP ' + r.status + (t ? ': ' + t.slice(0, 100) : '')); });
          });
        }
        return r.json();
      })
      .then(function(d) {
        f.status = 'processing';
        f.doc_id = d.doc_id;
        renderBatchList();
        // 开始轮询该文件状态
        _batchPolling = setTimeout(function() { _pollFileStatus(d.doc_id, _batchFileIndex); }, 1000);
      })
      .catch(function(e) {
        console.error('[_uploadNextFile] ERROR:', e.message);
        f.status = 'failed';
        f.error = e.message || '上传失败';
        renderBatchList();
        _advanceBatch();   // 失败继续下一个
      });
  }

  // 切换批量面板
  if (batchBtn) {
    batchBtn.addEventListener('click', function() {
      var isHidden = batchPanel.style.display === 'none';
      batchPanel.style.display = isHidden ? 'block' : 'none';
      uploadArea.style.display = 'none';
      if (!isHidden) {
        stopPoll();
        batchFiles = [];
        currentJobId = null;
        _ignoreBatchChange = true; batchFileInput.value = ''; _ignoreBatchChange = false;
        renderBatchList();
      }
    });
  }
  if (batchCloseBtn) {
    batchCloseBtn.addEventListener('click', function() {
      batchPanel.style.display = 'none';
      stopPoll();
    });
  }

  // 文件选择
  // 两个显式按钮触发各自对应的文件选择（避免浏览器 webkitdirectory 双重确认混用）
  var batchFileInputFolder = document.getElementById('batch-file-input-folder');
  var batchSelectFolderBtn = document.getElementById('batch-select-folder-btn');
  var batchSelectFilesBtn = document.getElementById('batch-select-files-btn');

  function handleBatchFiles(files) {
    if (!files || !files.length) return;
    batchFiles = Array.prototype.slice.call(files).map(function(f) {
      return { name: f.name, size: f.size, status: 'pending', error: '', doc_id: '', _file: f };
    });
    currentJobId = null;
    stopPoll();
    renderBatchList();
  }

  if (batchSelectFolderBtn) {
    batchSelectFolderBtn.addEventListener('click', function(e) {
      e.stopPropagation();
      // 清空 file input 确保只接收文件夹选择的文件
      if (batchFileInput) batchFileInput.value = '';
      if (batchFileInputFolder) batchFileInputFolder.click();
    });
  }
  if (batchSelectFilesBtn) {
    batchSelectFilesBtn.addEventListener('click', function(e) {
      e.stopPropagation();
      // 清空 folder input 确保只接收文件选择的文件
      if (batchFileInputFolder) batchFileInputFolder.value = '';
      if (batchFileInput) batchFileInput.click();
    });
  }
  // 监听文件夹 input 变化
  if (batchFileInputFolder) {
    batchFileInputFolder.addEventListener('change', function(e) {
      e.stopPropagation();
      if (_ignoreBatchChange) { _ignoreBatchChange = false; return; }
      handleBatchFiles(this.files);
      this.value = '';   // 用完即清，下次选择干净
    });
  }
  // 监听文件 input 变化
  if (batchFileInput) {
    batchFileInput.addEventListener('change', function(e) {
      e.stopPropagation();
      if (_ignoreBatchChange) { _ignoreBatchChange = false; return; }
      handleBatchFiles(this.files);
      this.value = '';   // 用完即清
    });
  }

  // 开始上传（逐个串行上传）
  if (batchStartBtn) {
    batchStartBtn.addEventListener('click', function() {
      if (!batchFiles.length || currentJobId) return;
      currentJobId = 'batch';   // 防止重复点击
      batchStartBtn.disabled = true;
      _batchFileIndex = 0;
      _uploadNextFile();   // 启动串行上传
    });
  }

  // 取消任务（串行模式下：停止后续上传）
  if (batchCancelBtn) {
    batchCancelBtn.addEventListener('click', function() {
      stopPoll();
      // 把剩余文件标记为取消（不再上传）
      for (var i = _batchFileIndex; i < batchFiles.length; i++) {
        if (batchFiles[i].status === 'pending' || batchFiles[i].status === 'uploading' || batchFiles[i].status === 'processing') {
          batchFiles[i].status = 'cancelled';
        }
      }
      var failCount = batchFiles.filter(function(f) { return f.status === 'failed' || f.status === 'cancelled'; }).length;
      currentJobId = null;
      batchStartBtn.disabled = false;
      renderBatchList();
      showToast('已取消，' + failCount + ' 个文件未完成', 'warn');
    });
  }

  // 暴露 setSort 到全局，供 HTML 的 onclick 调用
  window.setLibrarySort = setSort;
}

// ============ 打字机效果 ============
function typewriterEffect(el, text, speed) {
  if (!el || !text) return;
  speed = speed || 8; // 每字符毫秒数
  var i = 0;
  el.textContent = '';
  function type() {
    if (i < text.length) {
      el.textContent += text.charAt(i);
      i++;
      setTimeout(type, speed);
    }
  }
  type();
}

function renderSourcesInMessage(aiEl, sources) {
  var container = aiEl.querySelector('.message-sources');
  if (!container) {
    container = document.createElement('div');
    container.className = 'message-sources';
    var content = aiEl.querySelector('.message-content');
    if (content) content.appendChild(container);
  }
  var label = document.createElement('span');
  label.className = 'sources-label';
  label.textContent = '📚 参考来源 (' + sources.length + ')';
  container.innerHTML = '';
  container.appendChild(label);
  sources.forEach(function(s, idx) {
    var card = document.createElement('div');
    card.className = 'source-card';
    card.dataset.index = idx;
    card.dataset.expanded = 'false';

    var fullText = s.text_excerpt || s.text || '';
    var shortText = fullText.slice(0, 150);

    var headerHTML =
      '<div class="source-header">' +
        '<span class="source-icon">📄</span>' +
        '<span class="source-title">' + escHtml(s.doc_title || '未知文档') + '</span>' +
        '<span class="source-chip">#' + (s.chunk_id || '?') + '</span>' +
        '<span class="source-score">' + ((s.relevance_score || s.vector_score || 0)).toFixed(2) + '</span>';

    // Add download button if download_url is available
    if (s.download_url) {
      headerHTML += '<a class="source-download-btn" href="' + safeUrl(s.download_url) + '" target="_blank" title="下载文档">⬇️</a>';
    }

    headerHTML += '</div>';

    var excerptHTML =
      '<div class="source-excerpt' + (fullText.length <= 150 ? ' expanded' : '') + '">' +
        escHtml(fullText) +
      '</div>' +
      '<button class="source-expand-btn" aria-label="展开/收起">' +
        (fullText.length > 150 ? '🔽 展开全文' : '🔼 收起') +
      '</button>';

    card.innerHTML = headerHTML + excerptHTML;

    // Click handler for expand/collapse
    var expandBtn = card.querySelector('.source-expand-btn');
    if (expandBtn && fullText.length > 150) {
      expandBtn.addEventListener('click', function(e) {
        e.stopPropagation();
        var excerptEl = card.querySelector('.source-excerpt');
        var isExpanded = card.dataset.expanded === 'true';
        if (isExpanded) {
          excerptEl.textContent = escHtml(shortText);
          excerptEl.classList.remove('expanded');
          expandBtn.textContent = '🔽 展开全文';
          card.dataset.expanded = 'false';
        } else {
          excerptEl.textContent = escHtml(fullText);
          excerptEl.classList.add('expanded');
          expandBtn.textContent = '🔼 收起';
          card.dataset.expanded = 'true';
        }
      });
    } else if (expandBtn) {
      expandBtn.style.display = 'none';
    }

    container.appendChild(card);
  });
}

function renderError(aiEl, msg) {
  if (!aiEl) { console.error('[renderError] aiEl is null'); return; }
  var textEl = aiEl.querySelector('.message-text');
  if (textEl) {
    textEl.classList.remove('streaming-cursor');
    textEl.innerHTML = '<span style="color:var(--error)">⚠️ ' + escHtml(msg) + '</span>';
  }
}

// ============ Markdown Renderer ============
function renderMarkdown(text) {
  if (!text) return '';
  var html = escHtml(text);

  // Code blocks (must be before inline code)
  html = html.replace(/```(\w*)\n([\s\S]*?)```/g, function(match, lang, code) {
    return '<pre class="md-pre"><code>' + code.replace(/\n/g, '<br>') + '</code></pre>';
  });

  // Inline code
  html = html.replace(/`(.+?)`/g, '<code class="md-code">$1</code>');

  // Headings
  html = html.replace(/^###### (.+)$/gm, '<h6 class="md-h6">$1</h6>');
  html = html.replace(/^##### (.+)$/gm, '<h5 class="md-h5">$1</h5>');
  html = html.replace(/^#### (.+)$/gm, '<h4 class="md-h4">$1</h4>');
  html = html.replace(/^### (.+)$/gm, '<h3 class="md-h3">$1</h3>');
  html = html.replace(/^## (.+)$/gm, '<h2 class="md-h2">$1</h2>');
  html = html.replace(/^# (.+)$/gm, '<h1 class="md-h1">$1</h1>');

  // Bold and italic (after headings to avoid conflicts)
  html = html.replace(/\*\*(.+?)\*\*/g, '<strong class="md-strong">$1</strong>');
  html = html.replace(/(?!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)/g, '<em class="md-em">$1</em>');

  // Unordered lists
  html = html.replace(/^[\-\*] (.+)$/gm, '<li class="md-li-disc">$1</li>');
  // Group consecutive list items
  html = html.replace(/(<li class="md-li-disc">[\s\S]*?<\/li>\n?)+/g, function(match) {
    return '<ul class="md-ul">' + match + '</ul>';
  });

  // Ordered lists
  html = html.replace(/^\d+\. (.+)$/gm, '<li class="md-li-decimal">$1</li>');
  html = html.replace(/(<li class="md-li-decimal">[\s\S]*?<\/li>\n?)+/g, function(match) {
    return '<ol class="md-ol">' + match + '</ol>';
  });

  // Tables (simple: | col1 | col2 |)
  html = html.replace(/^\|(.+)\|$/gm, function(match, content) {
    var cells = content.split('|').map(function(c) { return c.trim(); });
    // Check if it's a separator row
    if (cells.every(function(c) { return /^[\-\:]+$/.test(c); })) {
      return '';
    }
    var isHeader = false;
    return '<tr>' + cells.map(function(c) {
      var tag = isHeader ? 'th' : 'td';
      return '<' + tag + ' class="md-td">' + c + '</' + tag + '>';
    }).join('') + '</tr>';
  });
  // Wrap table rows in table
  html = html.replace(/(<tr>[\s\S]*?<\/tr>)+/g, function(match) {
    return '<table class="md-table">' + match + '</table>';
  });

  // Blockquotes
  html = html.replace(/^&gt; (.+)$/gm, '<blockquote class="md-blockquote">$1</blockquote>');

  // Horizontal rules
  html = html.replace(/^---$/gm, '<hr class="md-hr">');

  // Paragraphs: double line breaks
  html = html.replace(/\n\n/g, '</p><p class="md-p">');
  html = '<p class="md-p">' + html + '</p>';
  // Remove empty paragraphs
  html = html.replace(/<p class="md-p"><\/p>/g, '');

  // Single line breaks within paragraphs
  html = html.replace(/<br>/g, '<br>');

  return html;
}

// ============ UI Helpers ============
function appendUserMessage(text) {
  var tpl = document.getElementById('tpl-message-user');
  if (!tpl) return;
  var clone = tpl.content.cloneNode(true);
  var textEl = clone.querySelector('.message-text');
  if (textEl) textEl.textContent = text;
  getMessages().appendChild(clone);
  scrollToBottom();
}

function appendAIMessage() {
  var tpl = document.getElementById('tpl-message-ai');
  if (!tpl) return document.createElement('div');
  var clone = tpl.content.cloneNode(true);
  var textEl = clone.querySelector('.message-text');
  if (textEl) { textEl.classList.add('streaming-cursor'); textEl.textContent = ''; }
  getMessages().appendChild(clone);
  scrollToBottom();
  return getMessages().lastElementChild;
}

function getLastAIMessage() {
  var msgs = getMessages().querySelectorAll('.message-ai');
  return msgs.length > 0 ? msgs[msgs.length - 1] : null;
}

function addUserMessage(text) {
  // handled by appendUserMessage
}

function addToHistory(query) {
  if (!query.trim()) return;
  var id = state.sessionId || (Date.now().toString(36) + Math.random().toString(36).slice(2));
  state.sessionId = id;
  var existing = state.sessionHistory.find(function(s) { return s.id === id; });
  if (!existing) {
    state.sessionHistory.unshift({
      id: id,
      query: query.slice(0, 80),
      timestamp: Date.now(),
      messages: []
    });
    if (state.sessionHistory.length > 50) state.sessionHistory.pop();
  } else {
    // Update the query preview to most recent
    existing.query = query.slice(0, 80);
    existing.timestamp = Date.now();
  }
  saveHistory();
  renderHistory();
}

// ============ Loading State ============
function setLoading(loading) {
  state.isLoading = loading;
  var btn = document.getElementById('send-btn');
  var spinner = document.getElementById('send-spinner');
  var icon = document.querySelector('.send-icon');
  var synthBtn = document.getElementById('synthesize-submit-btn');
  if (btn) btn.disabled = loading;
  if (icon) icon.style.display = loading ? 'none' : '';
  if (spinner) spinner.style.display = loading ? 'block' : 'none';
  if (synthBtn) synthBtn.disabled = loading;
}

// ============ History ============
function saveHistory() {
  try {
    localStorage.setItem('kb_sessions', JSON.stringify(state.sessionHistory));
  } catch(e) {}
}

function loadHistory() {
  try {
    var saved = localStorage.getItem('kb_sessions');
    if (saved) state.sessionHistory = JSON.parse(saved);
  } catch(e) {}
}

function clearMessages() {
  var msgs = document.getElementById('messages');
  if (msgs) msgs.innerHTML = '';
}

// ============ Utils ============
function getMessages() {
  return document.getElementById('messages') || document.createElement('div');
}

function scrollToBottom() {
  var area = document.getElementById('result-area');
  if (area) area.scrollTop = area.scrollHeight;
}

function hasMessages() {
  var msgs = document.getElementById('messages');
  return msgs && msgs.children.length > 0;
}

function showEmpty() {
  var empty = document.getElementById('empty-state');
  if (empty) empty.style.display = '';
}

function hideEmpty() {
  var empty = document.getElementById('empty-state');
  if (empty) empty.style.display = 'none';
}

function focusInput() {
  var input = document.getElementById('message-input');
  if (input) input.focus();
}

// 只允许站内相对路径与 http(s) 链接：escHtml 不会拦住 javascript: 伪协议，
// 而 href/src 里的 javascript: 仍然可执行。
function safeUrl(str) {
  if (str == null) return '';
  var s = String(str).trim();
  if (/^\s*(javascript|data|vbscript):/i.test(s)) return '';
  if (/^[a-z][a-z0-9+.-]*:/i.test(s) && !/^https?:/i.test(s)) return '';
  return escHtml(s);
}

function escHtml(str) {
  if (str == null) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

var ERROR_MAP = {
  'Failed to fetch': '网络连接失败，请检查网络',
  'NetworkError': '网络连接失败，请检查网络',
  'TypeError: Failed to fetch': '网络连接失败，请检查网络',
  'TypeError: NetworkError when attempting to fetch': '网络连接失败，请检查网络',
  'net::ERR_INTERNET_DISCONNECTED': '网络已断开，请检查网络连接',
  'net::ERR_CONNECTION_REFUSED': '服务器拒绝连接，请稍后重试',
  'net::ERR_CONNECTION_TIMEDOUT': '连接超时，请稍后重试',
  '404': '请求的资源不存在',
  '403': '没有权限访问该资源',
  '500': '服务器内部错误，请稍后重试',
  '502': '服务器网关错误，请稍后重试',
  '503': '服务暂时不可用，请稍后重试',
};

function getFriendlyError(msg) {
  if (!msg) return '发生未知错误，请稍后重试';
  // Check exact match first
  if (ERROR_MAP[msg]) return ERROR_MAP[msg];
  // Check if msg contains any key
  for (var key in ERROR_MAP) {
    if (msg.indexOf(key) !== -1) return ERROR_MAP[key];
  }
  // Generic fallback
  if (msg.indexOf('fetch') !== -1 || msg.indexOf('network') !== -1 || msg.indexOf('Network') !== -1) {
    return '网络连接失败，请检查网络';
  }
  if (msg.indexOf('timeout') !== -1) return '请求超时，请稍后重试';
  if (msg.indexOf('abort') !== -1) return '请求已被取消';
  // For other errors, show a generic message without exposing details
  return '操作失败，请稍后重试';
}

function showToast(msg, type) {
  type = type || 'info';
  var toast = document.getElementById('toast');
  if (!toast) return;
  toast.textContent = msg;
  toast.className = 'toast show ' + type;
  if (toast._timer) clearTimeout(toast._timer);
  toast._timer = setTimeout(function() {
    toast.classList.remove('show');
  }, 4000);
}

})();

// ============ 内容生成面板 ============

var state = state || {};
state.genType = 'ppt';

function initGeneratePanel() {
  // 类型切换
  document.querySelectorAll('.gen-type-btn').forEach(function(btn) {
    btn.addEventListener('click', function() {
      document.querySelectorAll('.gen-type-btn').forEach(function(b) { b.classList.remove('active'); });
      btn.classList.add('active');
      var type = btn.getAttribute('data-type');
      state.genType = type;
      // 显示/隐藏选项区
      document.querySelectorAll('.gen-options').forEach(function(el) { el.style.display = 'none'; });
      var optEl = document.getElementById('gen-options-' + type);
      if (optEl) optEl.style.display = '';
      // 清空结果
      var resultArea = document.getElementById('gen-result-area');
      if (resultArea) resultArea.style.display = 'none';
    });
  });

  // 提交按钮
  var submitBtn = document.getElementById('gen-submit-btn');
  if (submitBtn && !submitBtn.dataset.bound) {
    submitBtn.dataset.bound = 'true';
    submitBtn.addEventListener('click', doGenerateSubmit);
  }

  // 回车提交（Ctrl+Enter）
  var topicInput = document.getElementById('gen-topic');
  if (topicInput && !topicInput.dataset.bound) {
    topicInput.dataset.bound = 'true';
    topicInput.addEventListener('keydown', function(e) {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        doGenerateSubmit();
      }
    });
  }
}

function doGenerateSubmit() {
  var topic = document.getElementById('gen-topic').value.trim();
  if (!topic) {
    showToast('请输入内容主题', 'warn');
    return;
  }

  var type = state.genType;
  var btn = document.getElementById('gen-submit-btn');
  btn.disabled = true;
  btn.textContent = '生成中...';

  var resultArea = document.getElementById('gen-result-area');
  var statusEl = document.getElementById('gen-result-status');
  var infoEl = document.getElementById('gen-result-info');
  var previewEl = document.getElementById('gen-result-preview');

  resultArea.style.display = '';
  statusEl.textContent = '⏳ 正在生成，请稍候...';
  infoEl.innerHTML = '';
  previewEl.innerHTML = '';

  var body = { topic: topic, top_k: 3 };

  if (type === 'infographic') {
    var layoutRadio = document.querySelector('input[name="info-layout"]:checked');
    var styleRadio = document.querySelector('input[name="info-style"]:checked');
    body.layout = layoutRadio ? layoutRadio.value : 'article';
    body.style = styleRadio ? styleRadio.value : 'modern';
    body.query = topic;
  } else if (type === 'tts') {
    body.query = topic;
    body.mode = 'single';
  } else if (type === 'podcast') {
    body.query = topic;
    body.mode = 'dialogue';
    body.text = topic;
  }
  // ppt: body = { topic, query, top_k }  ← /api/generate/ppt 兼容
  body.query = topic;

    var apiMap = {
    ppt: '/api/generate/ppt',
    infographic: '/api/generate/infographic',
    tts: '/api/generate/tts',
    podcast: '/api/generate/tts',
  };

  // 异步提交 + 轮询
  fetch(apiMap[type], {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  .then(function(r) { return r.json(); })
  .then(function(data) {
    if (data.task_id) {
      // 异步模式：轮询任务状态
      var taskId = data.task_id;
      var pollCount = 0;
      var pollInterval = setInterval(function() {
        pollCount++;
        fetch('/api/generate/task/' + taskId)
          .then(function(r) { return r.json(); })
          .then(function(task) {
            if (task.status === 'ok') {
              clearInterval(pollInterval);
              btn.disabled = false;
              btn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="5 3 19 12 5 21 5 3"/></svg> 生成';
              var result = task.result || {};
              var fileType = result.type || type;
              statusEl.textContent = '✅ ' + { ppt:'PPT 生成成功', infographic:'信息图生成成功', audio:'语音生成成功' }[fileType] || '生成成功';
              var _genFile = ((result.filepath) || (result.filename) || '').replace('/tmp','').split('/').pop();
              var _genPath = '/api/download/' + encodeURIComponent(_genFile);
              infoEl.innerHTML = '📁 访问地址：<a href="' + safeUrl(_genPath) + '" target="_blank">' + escHtml(_genPath) + '</a>';
              if (fileType === 'infographic' && result.filepath) {
                var _genFile2 = ((result.filepath)||'').replace('/tmp','').split('/').pop();
                var _genPath2 = '/api/download/' + encodeURIComponent(_genFile2);
                previewEl.innerHTML = '<img src="' + safeUrl(_genPath2) + '" alt="信息图预览" style="max-width:100%;border-radius:8px;">';
              } else {
                previewEl.innerHTML = '<div style="margin-top:8px;font-size:0.85rem;color:var(--text-secondary);">文件已生成，请使用上方路径下载</div>';
              }
            } else if (task.status === 'error') {
              clearInterval(pollInterval);
              btn.disabled = false;
              btn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="5 3 19 12 5 21 5 3"/></svg> 生成';
              statusEl.textContent = '❌ 生成失败';
              infoEl.textContent = task.message || '未知错误';
            } else {
              statusEl.textContent = '⏳ ' + (task.message || '处理中…') + '（' + (pollCount * 3) + 's）';
            }
          })
          .catch(function() {});
        // 最多轮询 5 分钟（100 次）
        if (pollCount >= 100) {
          clearInterval(pollInterval);
          btn.disabled = false;
          btn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="5 3 19 12 5 21 5 3"/></svg> 生成';
          statusEl.textContent = '⚠️ 生成超时';
          infoEl.textContent = '任务处理超时，请稍后重试';
        }
      }, 3000);

    } else if (data.status === 'ok') {
      // 同步返回（兼容模式）
      btn.disabled = false;
      btn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="5 3 19 12 5 21 5 3"/></svg> 生成';
      var fileType = data.type || type;
      statusEl.textContent = '✅ ' + { ppt:'PPT 生成成功', infographic:'信息图生成成功', tts:'语音生成成功', podcast:'播客生成成功' }[fileType] || '生成成功';
      var _genFile = ((data.filepath)||(data.filename)||'').replace('/tmp','').split('/').pop();
      var _genPath = '/api/download/' + encodeURIComponent(_genFile);
      infoEl.innerHTML = '📁 访问地址：<a href="' + safeUrl(_genPath) + '" target="_blank">' + escHtml(_genPath) + '</a>';
      if (fileType === 'infographic' && data.filepath) {
        var _genFile2 = ((data.filepath)||'').replace('/tmp','').split('/').pop();
        var _genPath2 = '/api/download/' + encodeURIComponent(_genFile2);
        previewEl.innerHTML = '<img src="' + safeUrl(_genPath2) + '" alt="信息图预览" style="max-width:100%;border-radius:8px;">';
      } else {
        previewEl.innerHTML = '<div style="margin-top:8px;font-size:0.85rem;color:var(--text-secondary);">文件已生成，请使用上方路径下载</div>';
      }
    } else {
      btn.disabled = false;
      btn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="5 3 19 12 5 21 5 3"/></svg> 生成';
      statusEl.textContent = '❌ 生成失败';
      infoEl.textContent = data.detail || '未知错误';
    }
  })
  .catch(function(err) {
    btn.disabled = false;
    btn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="5 3 19 12 5 21 5 3"/></svg> 生成';
    statusEl.textContent = '❌ 请求失败';
    infoEl.textContent = err.message || String(err);
  });
}

function renderGenerateResult(data) {
  // 占位：内容生成不使用通用渲染，由 doGenerateSubmit 直接处理
}
