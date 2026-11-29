        (function() {
            // ============ DATA ============
const COMMANDS = [{
                name: '/help',
                icon: '❓',
                desc: 'Show all available commands',
                shortcut: 'h',
                action: () => showHelp()
            }, {
                name: '/remember',
                icon: '💾',
                desc: 'Store a memory: /remember "text" [--lang=en] [--type=doc|semantic|episodic|working|short_term|long_term|knowledge]',
                shortcut: 'm',
                action: (args) => rememberMemory(args)
            }, {
                name: '/clear',
                icon: '🧹',
                desc: 'Clear the terminal screen',
                shortcut: 'c',
                action: () => clearTerminal()
            }, {
                name: '/create',
                icon: '👤',
                desc: 'Register a new NebulonMind user',
                shortcut: 'u',
                action: (args) => createUser(args)
            }, {
                name: '/setup',
                icon: '🔁',
                desc: 'Switch user: /setup <username> [token] (paste token if the user has one)',
                shortcut: 'z',
                action: (args) => setupUser(args)
            }, {
                name: '/token',
                icon: '🔑',
                desc: 'Save API token: /token <paste-token> (shown once at /create)',
                shortcut: 'k',
                action: (args) => setToken(args)
            }, {
                name: '/mytoken',
                icon: '🔐',
                desc: 'Re-show this browser’s saved token with a Copy button',
                action: () => showMyToken()
            }, {
                name: '/tokens',
                icon: '📇',
                desc: 'List your API tokens (never shows secrets)',
                shortcut: 't',
                action: () => listTokens()
            }, {
                name: '/tokens-new',
                icon: '➕',
                desc: 'Create token: /tokens-new <name> [scope...] (plaintext shown once)',
                shortcut: 'w',
                action: (args) => createToken(args)
            }, {
                name: '/tokens-revoke',
                icon: '🚫',
                desc: 'Revoke a token: /tokens-revoke <token_id> (see /tokens)',
                shortcut: 'v',
                action: (args) => revokeToken(args)
            }, {
                name: '/whoami',
                icon: '🪪',
                desc: 'Show the current user',
                shortcut: 'n',
                action: () => whoami()
            }, {
                name: '/status',
                icon: '🟢',
                desc: 'API + backend + LLM health',
                shortcut: 's',
                action: () => showServerStatus()
            }, {
                name: '/search',
                icon: '🔎',
                desc: 'Recall memories for a query',
                shortcut: 'r',
                action: (args) => searchMemories(args)
            }, {
                name: '/context',
                icon: '📋',
                desc: 'Build bounded context for a query',
                shortcut: 'x',
                action: (args) => showContext(args)
            }, {
                name: '/sessions',
                icon: '💬',
                desc: 'List active agent sessions',
                shortcut: 'g',
                action: () => showSessions()
            }, {
                name: '/llm',
                icon: '🤖',
                desc: 'Show configured LLM provider status',
                shortcut: 'l',
                action: () => showLLMStatus()
            }, {
                name: '/bg',
                icon: '🕰️',
                desc: 'Background scheduler status',
                shortcut: 'b',
                action: () => backgroundStatus()
            }, {
                name: '/eval',
                icon: '📊',
                desc: 'Run the agent evaluation suite',
                shortcut: 'e',
                action: () => runEval()
            }, {
                name: '/monitor',
                icon: '📈',
                desc: 'Show monitoring traces (use /monitor <trace_id> to view spans)',
                shortcut: 'o',
                action: (args) => showMonitorTraces(args)
            }, {
                name: '/feedback',
                icon: '⭐',
                desc: 'Submit feedback for a trace: /feedback <trace_id> <score> [tag] [comment]',
                shortcut: 'f',
                action: (args) => submitFeedback(args)
            }, {
                name: '/feedback-list',
                icon: '📝',
                desc: 'Show submitted feedback: /feedback-list [trace_id] [limit]',
                shortcut: 'd',
                action: (args) => listFeedback(args)
            }, ];

// ============ STATE ============
// ============ STATE ============
            let messageCount = 0;
            let commandHistory = [];
            let historyIndex = -1;
            let isPaletteOpen = false;
            let paletteSelectedIndex = 0;
            let filteredCommands = [...COMMANDS];
            let theme = 'dark';

            // ============ DOM REFS ============
            const messageArea = document.getElementById('messageArea');
            const terminalInput = document.getElementById('terminalInput');
            const commandPalette = document.getElementById('commandPalette');
            const paletteItems = document.getElementById('paletteItems');
            const terminalContainer = document.getElementById('terminalContainer');
            const inputArea = document.getElementById('inputArea');
            const inputPrompt = document.querySelector('.input-prompt');
            const bgParticles = document.getElementById('bgParticles');

            // ============ NEBULONMIND API ============
            const API_BASE = window.location.origin + '/api/NebulonMind';
            // Per-tab identity: this tab's session value wins; the saved
            // localStorage value is the default for new tabs and reloads.
            // Switching users in one tab no longer hijacks other tabs.
            function idGet(kind) {
                try {
                    return sessionStorage.getItem('nmd_tab_' + kind) || localStorage.getItem('nmd_' + kind) || null;
                } catch (_) {
                    try { return localStorage.getItem('nmd_' + kind) || null; } catch (_2) { return null; }
                }
            }
            function idSet(kind, value) {
                try { sessionStorage.setItem('nmd_tab_' + kind, value); } catch (_) { /* private mode */ }
                try { localStorage.setItem('nmd_' + kind, value); } catch (_) { /* storage unavailable */ }
            }
            // Saved default only (new tabs + reloads). Never touches this tab's active identity.
            function idSetDefault(kind, value) {
                try { localStorage.setItem('nmd_' + kind, value); } catch (_) { /* storage unavailable */ }
            }
            let currentUser = idGet('user');
            let authToken = idGet('token');
            let chatHistory = [];
            let currentChatId = null;
            let savedChats = loadSavedChats();

            function loadSavedChats() {
                try {
                    const raw = JSON.parse(localStorage.getItem('nmd_chats') || '[]');
                    return Array.isArray(raw) ? raw : [];
                } catch (_) { return []; }
            }

            function loadChatsFromServer(restoreMode) {
                apiGet('/chats', { user_id: currentUser, _: Date.now() }).then(body => {
                    const rows = (body.data && body.data.chats) || [];
                    savedChats = rows;
                    persistChats();
                    renderChatHistory();
                    // Server is source of truth: always render server state, never stale localStorage.
                    if (rows.length) {
                        renderFullChat(rows[0]);
                    } else {
                        chatHistory = [];
                        currentChatId = Date.now().toString();
                        localStorage.removeItem('nmd_active_chat');
                        messageArea.innerHTML = '';
                        messageCount = 0;
                        showWelcomeMessage();
                    }
                }).catch(() => {
                    // Offline / unreachable: fall back to the welcome
                    // screen instead of a stuck loader.
                    messageArea.innerHTML = '';
                    messageCount = 0;
                    showWelcomeMessage();
                });
            }

            function persistChats() {
                localStorage.setItem('nmd_chats', JSON.stringify(savedChats));
            }

            function chatsForUser(user) {
                return savedChats.filter(c => (c.user || '') === user);
            }

            function titleFromHistory(hist) {
                const first = hist.find(m => m.role === 'user');
                return first ? first.content.slice(0, 40) : 'Untitled chat';
            }

            function persistActiveChat() {
                localStorage.setItem('nmd_active_chat', JSON.stringify({
                    id: currentChatId,
                    user: currentUser,
                    messages: chatHistory,
                    createdAt: Date.now(),
                }));
            }

            function touchCurrentChat() {
                if (!chatHistory.length) return;
                persistActiveChat();
                let entry = savedChats.find(c => c.id === currentChatId);
                const createdAt = entry ? entry.createdAt : Date.now();
                if (entry) {
                    entry.messages = chatHistory.slice();
                    entry.title = titleFromHistory(chatHistory);
                    entry.user = currentUser;
                } else {
                    savedChats.unshift({
                        id: currentChatId,
                        title: titleFromHistory(chatHistory),
                        user: currentUser,
                        createdAt,
                        messages: chatHistory.slice(),
                    });
                    entry = savedChats[0];
                }
                persistChats();
                renderChatHistory();
                apiPost('/chats', { user_id: currentUser, chat: entry }).catch(() => { });
            }

            function restoreActiveChat() {
                let mode = 'none';
                try {
                    const raw = JSON.parse(localStorage.getItem('nmd_active_chat') || 'null');
                    if (raw && Array.isArray(raw.messages)) {
                        if (raw.user !== currentUser) {
                            mode = 'server';
                        } else {
                            currentChatId = raw.id || Date.now().toString();
                            chatHistory = raw.messages.slice();
                            chatHistory.forEach(m =>
                                addMessage(m.role === 'assistant' ? 'ai' : m.role, m.content,
                                    m.role === 'assistant' ? 'ai' : 'user'));
                            if (raw.messages.length && !savedChats.find(c => c.id === raw.id)) {
                                savedChats.unshift({
                                    id: raw.id,
                                    title: titleFromHistory(raw.messages),
                                    user: raw.user,
                                    createdAt: raw.createdAt || Date.now(),
                                    messages: raw.messages.slice(),
                                });
                                persistChats();
                            }
                            scrollToBottom();
                            mode = 'local';
                        }
                    } else {
                        mode = 'server';
                    }
                } catch (_) { mode = 'server'; }
                return mode;
            }

            function startNewChat() {
                touchCurrentChat();
                currentChatId = Date.now().toString();
                chatHistory = [];
                persistActiveChat();
                messageArea.innerHTML = '';
                messageCount = 0;
                renderChatHistory();
                scrollToBottom();
                addMessage('success', 'New chat started. 💬', 'success');
                updatePrompt();
            }

            function restoreChat(id) {
                const entry = savedChats.find(c => c.id === id);
                if (!entry) {
                    apiGet(`/chats/${encodeURIComponent(id)}`, { user_id: currentUser }).then(body => {
                        const full = (body.data && body.data.chat) || null;
                        if (!full) return;
                        savedChats.unshift(full);
                        persistChats();
                        renderChatHistory();
                        renderFullChat(full);
                    }).catch(err => addMessage('error', `Chat load failed: ${err.message}`, 'error'));
                    return;
                }
                touchCurrentChat();
                renderFullChat(entry);
            }

            function renderFullChat(entry) {
                messageArea.innerHTML = '';
                messageCount = 0;
                // History present: terminal shows history only — the
                // welcome lines are reserved for a new/empty chat.
                chatHistory = (entry.messages || []).slice();
                chatHistory.forEach(m =>
                    addMessage(m.role === 'assistant' ? 'ai' : m.role, m.content,
                        m.role === 'assistant' ? 'ai' : 'user'));
                currentChatId = entry.id;
                persistActiveChat();
                renderChatHistory();
                scrollToBottom();
            }

            function deleteChat(id) {
                const wasCurrent = (id === currentChatId);
                // Remove locally first for instant UI feedback.
                savedChats = savedChats.filter(c => c.id !== id);
                persistChats();
                if (wasCurrent) {
                    chatHistory = [];
                    currentChatId = Date.now().toString();
                    try { localStorage.removeItem('nmd_active_chat'); } catch (_) {}
                    persistActiveChat();
                    messageArea.innerHTML = '';
                    messageCount = 0;
                    showWelcomeMessage();
                }
                renderChatHistory();
                scrollToBottom();
                apiRequest('DELETE', `/chats/${encodeURIComponent(id)}`, { params: { user_id: currentUser } })
                    .then(body => {
                        const deleted = body && body.data && body.data.deleted;
                        addMessage('system', deleted ? `Chat deleted (server + local).` : `Chat removed locally; not found on server.`, 'system');
                        // Reload server list so UI never shows DB-deleted/stale chats.
                        loadChatsFromServer();
                    })
                    .catch(err => {
                        addMessage('error', `Delete failed: ${err.message} — list reloaded from server.`, 'error');
                        loadChatsFromServer();
                    });
            }

            function resetChatContext() {
                chatHistory = [];
                currentChatId = Date.now().toString();
                persistActiveChat();
                renderChatHistory();
            }

            // Prompt once for the API key on 401, then retry once.
            // The key is stored per-tab (session) + as the browser default.
            async function promptForApiKey() {
                let key = "";
                try {
                    key = window.prompt("API key required (server NAK_SERVE_API_KEY / Mind token). Paste it:", "") || "";
                } catch (_) { key = ""; }
                key = (key || "").trim();
                if (key) { authToken = key; idSet('token', key); }
                return key;
            }

            async function apiRequest(method, path, options = {}) {
                const { body, params, _retried } = options;
                let url = API_BASE + path;
                const qs = new URLSearchParams();
                if (params) {
                    Object.entries(params).forEach(([k, v]) => {
                        if (v !== undefined && v !== null) qs.set(k, v);
                    });
                }
                if (qs.toString()) url += '?' + qs.toString();
                const meta = {
                    method,
                    headers: { 'Accept': 'application/json', 'Content-Type': 'application/json', 'Cache-Control': 'no-cache', 'Pragma': 'no-cache' },
                    cache: 'no-store',
                };
                if (authToken) meta.headers['Authorization'] = 'Bearer ' + authToken;
                if (body !== undefined) meta.body = JSON.stringify(body);
                const resp = await fetch(url, meta);
                try {
                    updateTiming(
                        resp.headers.get('X-Server-Time'),
                        resp.headers.get('X-Duration-Ms')
                    );
                } catch (_) { /* headers unavailable */ }
                let json = null;
                try { json = await resp.json(); } catch (_) { /* non-JSON response */ }
                if (resp.status === 401 && !_retried && !(options.headers || {}).Authorization) {
                    // No (working) token was sent — ask once, then retry once.
                    // Any stored token already rode along above, so this
                    // 401 means it is missing or rejected.
                    if (await promptForApiKey()) {
                        return apiRequest(method, path, Object.assign({}, options, { _retried: true }));
                    }
                }
                if (!resp.ok || (json && json.success === false)) {
                    const detail = (json && (json.message || json.detail)) || `HTTP ${resp.status}`;
                    throw new Error(detail);
                }
                return json;
            }
            const apiGet = (path, params) => apiRequest('GET', path, { params });
            const apiPost = (path, body, params) => apiRequest('POST', path, { body, params });

            // ============ INITIALIZATION ============
            function resolveDefaultUser() {
                const saved = idGet('user');
                if (saved) { currentUser = saved; return Promise.resolve(); }
                return apiGet('/config/cfg').then(body => {
                    const groups = (body.data && body.data.groups) || [];
                    const bg = groups.find(g => g.id === 'background') || {};
                    const keys = bg.keys || [];
                    const entry = keys.find(k => k.key === 'nmd_background_user');
                    const value = entry && entry.value ? String(entry.value).trim() : '';
                    if (value && !value.startsWith('/')) currentUser = value;
                }).catch(() => { }).finally(() => {
                    // No hardcoded default user: without a saved user the
                    // welcome message guides to /create (which also saves
                    // the entry token).
                    if (currentUser) idSet('user', currentUser);
                });
            }

            function init() {
                applyTheme(localStorage.getItem('nmd_theme') || 'dark', true);
                currentChatId = Date.now().toString();
                createBackgroundParticles();
                // Drop stale pre-API cache: server is source of truth for chats.
                try {
                    localStorage.removeItem('nmd_chats');
                    localStorage.removeItem('nmd_active_chat');
                    savedChats = [];
                } catch (_) { /* storage unavailable */ }
                messageArea.innerHTML = '';
                messageCount = 0;
                // Welcome lines are shown only for a new/empty chat (see
                // loadChatsFromServer): never render them upfront, or they
                // duplicate when history loads a moment later.
                addMessage('system', 'Loading chats from server…', 'system');
                resolveDefaultUser().then(() => {
                    refreshApiBadge();
                    loadChatsFromServer('server');
                });
                setupEventListeners();
                terminalInput.focus();
                updatePrompt();
            }

            function formatDuration(ms) {
                const n = parseInt(ms, 10);
                if (isNaN(n) || n < 0) return null;
                if (n < 1000) return `${n}ms`;
                const s = n / 1000;
                if (s < 60) return `${s.toFixed(1)}s`;
                const m = Math.floor(s / 60);
                return `${m}m ${(s % 60).toFixed(0)}s`;
            }

            function formatServerTime(iso) {
                // "2026-09-29T14:30:05.123Z" -> "2026-09-29 14:30:05 UTC"
                const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})/.exec(iso || '');
                return m ? `${m[1]} ${m[2]} UTC` : (iso || null);
            }

            function updateTiming(serverTime, durationMs) {
                const el = document.getElementById('timingInfo');
                if (!el) return;
                const t = formatServerTime(serverTime);
                const d = formatDuration(durationMs);
                if (!t && !d) return;
                el.textContent = `🕒 ${t || '--'} · ⏱️ ${d ? `last call ${d}` : '--'}`;
            }

            function refreshApiBadge() {
                const badge = document.querySelector('.header-badge');
                if (!badge) return;
                apiGet('/health').then(body => {
                    const d = body.data || {};
                    badge.innerHTML = `<span class="dot"></span>online · ${currentUser} · ${d.backend || ''} backend`;
                    badge.style.color = 'var(--green)';
                }).catch(() => {
                    badge.innerHTML = 'api offline';
                    badge.style.color = 'var(--red)';
                });
            }

            // ============ BACKGROUND PARTICLES ============
            function createBackgroundParticles() {
                const symbols = ['</>', '{}', '[]', '()', '=>', '&&', '||', ';', '~', '*', '#', '0', '1'];
                for (let i = 0; i < 25; i++) {
                    const span = document.createElement('span');
                    span.textContent = symbols[Math.floor(Math.random() * symbols.length)];
                    span.style.left = Math.random() * 95 + '%';
                    span.style.fontSize = (Math.random() * 10 + 8) + 'px';
                    span.style.animationDuration = (Math.random() * 20 + 15) + 's';
                    span.style.animationDelay = (Math.random() * 15) + 's';
                    span.style.opacity = Math.random() * 0.2 + 0.05;
                    bgParticles.appendChild(span);
                }
            }

            // ============ WELCOME MESSAGE ============
            const WELCOME_LINES = [
                { prompt: 'system', text: '╔══════════════════════════════════════════════════╗', type: 'system' },
                { prompt: 'system',
                text: '║   Welcome to NebulonMind Terminal v0.1        ║', type: 'system' },
                { prompt: 'system', text: '║   Type "/" to see all available commands.         ║', type: 'system' },
                { prompt: 'system', text: '║   Note: press Esc once to close menus.          ║', type: 'system' },
                { prompt: 'system',
                text: '║   Start chatting or use commands to explore.       ║', type: 'system' },
                { prompt: 'system',
                text: '╚══════════════════════════════════════════════════╝', type: 'system' },
                { prompt: 'ai', text: 'Hello! I\'m NebulonMind, your memory-driven AI assistant. Type /help to see what I can do, or just start chatting! 👋',
                    type: 'ai' },
                { prompt: 'system',
                text: 'No user yet? Run /create <username> (saves your login token), or /setup <username> [token] to switch.',
                type: 'system' },
            ];

            function showWelcomeMessage() {
                WELCOME_LINES.forEach((line, index) => {
                    setTimeout(() => {
                        addMessage(line.prompt, line.text, line.type);
                        scrollToBottom();
                    }, index * 120);
                });
            }

            // ============ EVENT LISTENERS ============
            function setupEventListeners() {
                // Input events
                terminalInput.addEventListener('input', handleInput);
                terminalInput.addEventListener('keydown', handleKeydown);
                terminalInput.addEventListener('focus', () => updatePrompt());

                // Palette click events (delegation)
                paletteItems.addEventListener('click', (e) => {
                    const item = e.target.closest('.palette-item');
                    if (item) {
                        const index = parseInt(item.dataset.index);
                        selectPaletteCommand(index);
                    }
                });

                // Palette mouse hover
                paletteItems.addEventListener('mouseover', (e) => {
                    const item = e.target.closest('.palette-item');
                    if (item) {
                        paletteSelectedIndex = parseInt(item.dataset.index);
                        updatePaletteHighlight();
                    }
                });

                // Header buttons
                document.getElementById('btnSettings').addEventListener('click', openSettings);
                document.getElementById('btnNewChat').addEventListener('click', startNewChat);
                document.getElementById('btnExpand').addEventListener('click', () => toggleTheme());

                // Settings panel
                document.getElementById('settingsCloseBtn').addEventListener('click', closeSettings);
                document.getElementById('settingsSaveBtn').addEventListener('click', saveSettings);
                document.getElementById('settingsRestartBtn').addEventListener('click', restartService);
                document.getElementById('settingsOverlay').addEventListener('click', (e) => {
                    if (e.target.id === 'settingsOverlay') closeSettings();
                });

                // Click on message area to focus input
                messageArea.addEventListener('click', () => {
                    terminalInput.focus();
                });

                // Close palette when clicking outside
                document.addEventListener('click', (e) => {
                    if (!inputArea.contains(e.target) && !commandPalette.contains(e.target) && !messageArea
                        .contains(e.target)) {
                        closePalette();
                    }
                });
            }

            // ============ INPUT HANDLING ============
            function handleInput(e) {
                const value = terminalInput.value;
                const cursorPos = terminalInput.selectionStart || 0;

                // Check if we should open the palette
                const textBeforeCursor = value.substring(0, cursorPos);
                const startsWithSlash = textBeforeCursor.startsWith('/') &&
                    !textBeforeCursor.includes(' ') &&
                    !textBeforeCursor.includes('\n');

                if (startsWithSlash) {
                    const searchTerm = textBeforeCursor.substring(1).toLowerCase();
                    filterCommands(searchTerm);
                    openPalette();
                } else {
                    closePalette();
                }

                updatePrompt();
            }

            function isEscKey(e) {
                return e.key === 'Escape' || e.key === 'Esc' || e.code === 'Escape' || e.keyCode === 27;
            }

            function handleKeydown(e) {
                // Single-press Escape: close settings first, then palette.
                // Also clears a lone "/" filter so the palette doesn't
                // instantly reopen (which felt like needing 2x Esc).
                if (isEscKey(e)) {
                    if (document.getElementById('settingsOverlay').classList.contains('visible')) {
                        closeSettings();
                    } else if (isPaletteOpen) {
                        closePalette();
                        const v = terminalInput.value;
                        if (v.startsWith('/') && !v.includes(' ')) {
                            terminalInput.value = '';
                            updatePrompt();
                        }
                    }
                    e.preventDefault();
                    e.stopPropagation();
                    return;
                }

                // Palette navigation
                if (isPaletteOpen && filteredCommands.length > 0) {
                    if (e.key === 'ArrowDown') {
                        e.preventDefault();
                        paletteSelectedIndex = (paletteSelectedIndex + 1) % filteredCommands.length;
                        updatePaletteHighlight();
                        scrollPaletteToSelected();
                        return;
                    }
                    if (e.key === 'ArrowUp') {
                        e.preventDefault();
                        paletteSelectedIndex = (paletteSelectedIndex - 1 + filteredCommands.length) %
                            filteredCommands.length;
                        updatePaletteHighlight();
                        scrollPaletteToSelected();
                        return;
                    }
                    if (e.key === 'Tab') {
                        e.preventDefault();
                        const cmd = filteredCommands[paletteSelectedIndex];
                        if (cmd) {
                            terminalInput.value = cmd.name + ' ';
                            closePalette();
                            updatePrompt();
                            terminalInput.focus();
                            terminalInput.setSelectionRange(terminalInput.value.length, terminalInput.value
                                .length);
                        }
                        return;
                    }
                    if (e.key === 'Enter') {
                        e.preventDefault();
                        const cmd = filteredCommands[paletteSelectedIndex];
                        if (cmd) {
                            terminalInput.value = cmd.name + ' ';
                            closePalette();
                            updatePrompt();
                            // Don't submit, let user add args
                            terminalInput.focus();
                            terminalInput.setSelectionRange(terminalInput.value.length, terminalInput.value
                                .length);
                        }
                        return;
                    }
                }

                // Enter to submit
                if (e.key === 'Enter') {
                    e.preventDefault();
                    if (isPaletteOpen) {
                        // If palette open and enter pressed, select the command
                        const cmd = filteredCommands[paletteSelectedIndex];
                        if (cmd) {
                            terminalInput.value = cmd.name + ' ';
                            closePalette();
                            updatePrompt();
                            terminalInput.focus();
                            terminalInput.setSelectionRange(terminalInput.value.length, terminalInput.value
                                .length);
                        }
                    } else {
                        submitInput();
                    }
                    return;
                }

                // Arrow up/down for history (when palette is not open)
                if (!isPaletteOpen) {
                    if (e.key === 'ArrowUp') {
                        e.preventDefault();
                        if (historyIndex < commandHistory.length - 1) {
                            historyIndex++;
                            terminalInput.value = commandHistory[commandHistory.length - 1 - historyIndex] ||
                                '';
                        }
                        updatePrompt();
                        return;
                    }
                    if (e.key === 'ArrowDown') {
                        e.preventDefault();
                        if (historyIndex > 0) {
                            historyIndex--;
                            terminalInput.value = commandHistory[commandHistory.length - 1 - historyIndex] ||
                                '';
                        } else if (historyIndex === 0) {
                            historyIndex = -1;
                            terminalInput.value = '';
                        }
                        updatePrompt();
                        return;
                    }
                }

                // Tab for autocomplete even without palette
                if (e.key === 'Tab' && !isPaletteOpen) {
                    const value = terminalInput.value;
                    if (value.startsWith('/') && !value.includes(' ')) {
                        e.preventDefault();
                        const matches = COMMANDS.filter(c => c.name.startsWith(value));
                        if (matches.length === 1) {
                            terminalInput.value = matches[0].name + ' ';
                            updatePrompt();
                        } else if (matches.length > 1) {
                            filterCommands(value.substring(1));
                            openPalette();
                        }
                    }
                    return;
                }
            }

            // ============ SUBMIT ============
            function submitInput() {
                const value = terminalInput.value.trim();
                if (!value) return;

                commandHistory.push(value);
                historyIndex = -1;
                terminalInput.value = '';

                if (value.startsWith('/')) {
                    handleCommand(value);
                } else {
                    handleChatMessage(value);
                }
                updatePrompt();
            }

            // ============ CHAT MESSAGES ============
            function handleChatMessage(text) {
                addMessage('user', text, 'user');
                chatHistory.push({ role: 'user', content: text });
                scrollToBottom();
                touchCurrentChat();
                simulateTyping(() => apiPost('/agent/chat', { text, messages: chatHistory.slice(0, -1) }, { user_id: currentUser })
                    .then(body => {
                        const answer = (body.data && body.data.answer) || '(no answer)';
                        chatHistory.push({ role: 'assistant', content: answer });
                        addMessage('ai', answer, 'ai');
                        touchCurrentChat();
                    })
                    .catch(err => {
                        chatHistory.pop();
                        addMessage('error', err.message, 'error');
                    })
                    .finally(() => scrollToBottom()));
            }

            // ============ COMMAND HANDLING ============
            function handleCommand(input) {
                const parts = input.split(' ');
                const commandName = parts[0].toLowerCase();
                const args = parts.slice(1).join(' ');

                const command = COMMANDS.find(c => c.name === commandName);

                if (command) {
                    addMessage('user', input, 'user');
                    scrollToBottom();
                    setTimeout(() => {
                        command.action(args);
                        scrollToBottom();
                    }, 200);
                } else {
                    // Unknown command
                    addMessage('user', input, 'user');
                    addMessage('error', `Command not found: ${commandName}`, 'error');
                    addMessage('system', 'Type /help to see all available commands.', 'system');
                    scrollToBottom();
                }
            }

            // ============ COMMAND ACTIONS ============
            function showHelp() {
                const lines = [
                    { prompt: 'system', text: '━━━ Available Commands ━━━', type: 'system' },
                ];
                COMMANDS.forEach(cmd => {
                    lines.push({ prompt: 'cmd', text: `  ${cmd.icon}  ${cmd.name.padEnd(12)} — ${cmd.desc}`,
                        type: 'system' });
                });
                lines.push({ prompt: 'system', text: '━━━━━━━━━━━━━━━━━━━━━━━━━━━', type: 'system' });
                lines.push({ prompt: 'ai', text: 'Note: press Esc once to close the command menu or settings. 💬',
                    type: 'ai' });
                lines.push({ prompt: 'ai', text: 'You can also just type a regular message to chat with me! 💬',
                    type: 'ai' });
                lines.forEach((line, i) => {
                    setTimeout(() => {
                        addMessage(line.prompt, line.text, line.type);
                        scrollToBottom();
                    }, i * 40);
                });
            }

            function clearTerminal() {
                messageArea.innerHTML = '';
                messageCount = 0;
                addMessage('system', 'Terminal cleared. Fresh start! ✨', 'system');
                scrollToBottom();
            }

            function applyTheme(t, silent) {
                theme = t === 'light' ? 'light' : 'dark';
                terminalContainer.setAttribute('data-theme', theme);
                const input = document.getElementById('setTheme');
                if (input) input.value = theme;
                document.body.style.background = theme === 'light' ? '#d5dde5' : '#05070a';
                localStorage.setItem('nmd_theme', theme);
                if (!silent) {
                    addMessage('system', `Theme switched to ${theme} mode. ${theme === 'dark' ? '🌙' : '☀️'}`,
                        'system');
                    scrollToBottom();
                }
            }

            function toggleTheme() {
                applyTheme(theme === 'dark' ? 'light' : 'dark');
            }

            // ============ NEBULONMIND COMMANDS ============
            function validUsername(name) {
                name = (name || '').trim();
                return !!name && !name.startsWith('/');
            }

            // Sticky token card: full token + Copy + new-tab link + Dismiss.
            // Stays until dismissed (never auto-navigates); dismissing only
            // hides the card — it does NOT log out (identity is already saved).
            function showTokenCard(username, token, opts) {
                opts = opts || {};
                const card = document.createElement('div');
                card.className = 'message token-card';
                const title = document.createElement('div');
                title.className = 'message-line';
                const ps = document.createElement('span');
                ps.className = 'message-prompt warning-prompt';
                ps.textContent = '⚠';
                const ts = document.createElement('span');
                ts.className = 'message-text warning-text';
                ts.textContent = (opts.heading || ('🔑 API token for `' + username + '` — shown once, never stored server-side.')) +
                    ' Nothing has switched yet — Dismiss keeps you as you were; Continue switches this tab.';
                title.appendChild(ps);
                title.appendChild(ts);
                card.appendChild(title);
                const row = document.createElement('div');
                row.className = 'message-line token-card-row';
                if (opts.plainText) {
                    const info = document.createElement('span');
                    info.className = 'message-text';
                    info.textContent = token;
                    row.appendChild(info);
                } else {
                    const code = document.createElement('code');
                    code.className = 'token-value';
                    code.textContent = token;
                    row.appendChild(code);
                }
                const copyBtn = document.createElement('button');
                copyBtn.textContent = 'Copy';
                copyBtn.onclick = () => {
                    const done = () => { copyBtn.textContent = 'Copied ✓'; };
                    if (navigator.clipboard && navigator.clipboard.writeText) {
                        navigator.clipboard.writeText(token).then(done, () => fallbackCopy());
                    } else { fallbackCopy(); }
                    function fallbackCopy() {
                        const ta = document.createElement('textarea');
                        ta.value = token;
                        document.body.appendChild(ta);
                        ta.select();
                        try { document.execCommand('copy'); done(); } catch (_) { /* manual copy */ }
                        document.body.removeChild(ta);
                    }
                };
                if (!opts.plainText) { row.appendChild(copyBtn); }
                if (typeof opts.onContinue === 'function') {
                    const contBtn = document.createElement('button');
                    contBtn.textContent = 'Continue as ' + username + ' here';
                    contBtn.onclick = () => { card.remove(); opts.onContinue(); };
                    row.appendChild(contBtn);
                }
                if (opts.newTabLink !== false) {
                    const cont = document.createElement('a');
                    cont.textContent = 'Continue as ' + username + ' in a new tab →';
                    cont.href = window.location.pathname;
                    cont.target = '_blank';
                    cont.rel = 'noopener';
                    cont.className = 'token-card-link';
                    row.appendChild(cont);
                }
                const dismiss = document.createElement('button');
                dismiss.textContent = 'Dismiss';
                dismiss.onclick = () => { card.remove(); };
                row.appendChild(dismiss);
                card.appendChild(row);
                messageArea.appendChild(card);
                scrollToBottom();
            }

            function createUser(args) {
                const name = (args || '').trim();
                if (!validUsername(name)) {
                    addMessage('warning', 'Usage: /create <username> — e.g. /create sathya', 'warning');
                    return;
                }
                // NOTE: handleCommand() already echoed input — do not echo again.
                // Deferred switch: nothing changes until the user picks
                // Continue (this tab) or the new-tab link. Dismissing keeps
                // the previous identity — no silent auto-login.
                const prevUser = currentUser, prevToken = authToken;
                apiPost('/user/create_user', { username: name })
                    .then(body => {
                        const d = body.data || {};
                        const newUser = d.username || name;
                        // Save immediately so the one-time token can never be
                        // lost — as the *default* only. This tab stays put.
                        idSetDefault('user', newUser);
                        if (d.token) { idSetDefault('token', d.token); }
                        const go = () => {
                            currentUser = newUser;
                            idSet('user', currentUser);
                            if (d.token) { authToken = d.token; idSet('token', authToken); }
                            resetChatContext();
                            loadChatsFromServer();
                            refreshApiBadge();
                        };
                        addMessage('success',
                            `User \`${newUser}\` ${d.created ? 'created' : 'already existed'} ` +
                            `(user_id ${d.user_id}). This tab is still \`${prevUser || '(logged out)'}\` until you continue.`,
                            'success');
                        if (d.token) {
                            showTokenCard(newUser, d.token, { onContinue: go });
                        } else if (!d.created) {
                            showTokenCard(newUser, 'No new token issued for an existing user. Continue as ' + newUser + ' (paste a token first with /token if prompted), or open them in a new tab.', { plainText: true, onContinue: go });
                        }
                        refreshApiBadge();
                    })
                    .catch(err => addMessage('error', `Create failed: ${err.message}`, 'error'));
            }

            function showMyToken() {
                const tok = authToken || idGet('token');
                if (!tok) {
                    addMessage('ai',
                        'No token saved in this browser. New users get one at /create; ' +
                        'otherwise paste it: /token <paste-token>.',
                        'ai');
                    return;
                }
                authToken = tok;
                showTokenCard(currentUser || '(saved user)', tok, { heading: '🔑 Saved API token for this browser —', newTabLink: false });
            }

            function setToken(args) {
                const tok = (args || '').trim();
                if (!tok) {
                    const masked = authToken ? authToken.slice(0, 10) + '…' : '(none saved)';
                    addMessage('ai',
                        `Saved token for \`${currentUser || '(no user)'}\`: ${masked}\n` +
                        `Usage: /token <paste-token> — paste the token shown once at /create. ` +
                        `Run /mytoken to re-display the saved one with a Copy button.`,
                        'ai');
                    return;
                }
                authToken = tok;
                idSet('token', authToken);
                addMessage('success', 'Token saved for this tab (and as this browser\u2019s default). Retrying as current user…', 'success');
                if (currentUser) { resetChatContext(); loadChatsFromServer(); }
            }

            function setupUser(args) {
                const parts = (args || '').trim().split(/\s+/).filter(Boolean);
                const name = parts[0] || '';
                const tok = parts[1] || '';
                if (!validUsername(name)) {
                    addMessage('warning', 'Usage: /setup <username> [token] (must already be registered)', 'warning');
                    return;
                }
                if (tok) {
                    authToken = tok;
                    idSet('token', authToken);
                }
                // NOTE: handleCommand() already echoed input — do not echo again.
                apiPost('/user/setup', { username: name })
                    .then(() => {
                        currentUser = name;
                        idSet('user', currentUser);
                        resetChatContext();
                        loadChatsFromServer();
                        let msg = `Now chatting as existing user \`${currentUser}\`.`;
                        if (!authToken) {
                            msg += ' If chat says "authentication required", paste your token: /token <paste-token>.';
                        }
                        addMessage('success', msg, 'success');
                        refreshApiBadge();
                    })
                    .catch(err => addMessage('error',
                        `Setup failed: ${err.message} — use /create to register it.`, 'error'));
            }

            function whoami() {
                addMessage('ai', `Currently chatting as \`${currentUser}\`.`);
            }

            function listTokens() {
                if (!currentUser) {
                    addMessage('warning', 'No user selected — /setup <username> first.', 'warning');
                    return;
                }
                apiGet('/user/tokens', { user_id: currentUser })
                    .then(body => {
                        const tokens = (body.data && body.data.tokens) || [];
                        if (!tokens.length) {
                            addMessage('ai', 'No API tokens yet. New users get an entry token at /create; add more with /tokens-new <name>.', 'ai');
                            return;
                        }
                        addMessage('system', `━━━ API tokens for ${currentUser} (${tokens.length}) ━━━`, 'system');
                        tokens.forEach(t => {
                            addMessage('ai',
                                `• ${t.token_id}  name=${t.name || '-'} prefix=${t.prefix || '-'} ` +
                                `scopes=[${(t.scopes || []).join(',') || 'FULL'}] ` +
                                `last_used=${t.last_used_at || 'never'}${t.revoked ? ' REVOKED' : ''}`,
                                'ai');
                        });
                        addMessage('system', '━━━━━━━━━━━━━━━━━━━━━━━━━━', 'system');
                    })
                    .catch(err => addMessage('error', `Tokens failed: ${err.message}`, 'error'));
            }

            function createToken(args) {
                const parts = (args || '').trim().split(/\s+/).filter(Boolean);
                const name = parts[0] || '';
                const scopes = parts.slice(1);
                if (!currentUser) {
                    addMessage('warning', 'No user selected — /setup <username> first.', 'warning');
                    return;
                }
                if (!name) {
                    addMessage('warning', 'Usage: /tokens-new <name> [scope...] — e.g. /tokens-new laptop memory:read memory:write', 'warning');
                    return;
                }
                apiPost('/user/tokens', { name, scopes }, { user_id: currentUser })
                    .then(body => {
                        const d = body.data || {};
                        addMessage('success', `Token \`${d.token_id}\` (${d.name}) created.`, 'success');
                        if (d.token) {
                            addMessage('warning', `🔑 SAVE THIS NOW — shown once, never stored: ${d.token}`, 'warning');
                        }
                    })
                    .catch(err => addMessage('error', `Token create failed: ${err.message}`, 'error'));
            }

            function revokeToken(args) {
                const tokenId = (args || '').trim();
                if (!currentUser) {
                    addMessage('warning', 'No user selected — /setup <username> first.', 'warning');
                    return;
                }
                if (!tokenId) {
                    addMessage('warning', 'Usage: /tokens-revoke <token_id> (see /tokens).', 'warning');
                    return;
                }
                apiRequest('DELETE', `/user/tokens/${encodeURIComponent(tokenId)}`, { params: { user_id: currentUser } })
                    .then(() => {
                        addMessage('success', `Token \`${tokenId}\` revoked.`, 'success');
                        loadChatsFromServer();
                    })
                    .catch(err => addMessage('error', `Revoke failed: ${err.message}`, 'error'));
            }

            function showServerStatus() {
                apiGet('/health').then(body => {
                    const d = body.data || {};
                    addMessage('system', '━━━ Server Status ━━━', 'system');
                    addMessage('ai',
                        `Service:   ${d.service || 'NebulonMind'}\n` +
                        `Version:   ${d.version || '?'}\n` +
                        `Backend:   ${d.backend || '?'}\n` +
                        `LLM:       ${d.provider || '—'}\n` +
                        `Users:     ${d.minds !== undefined ? d.minds : '?'}\n` +
                        `Chatting:  ${currentUser}`);
                    addMessage('system', '━━━━━━━━━━━━━━━━━━━━━━━━━━', 'system');
                }).catch(err => addMessage('error', `Status failed: ${err.message}`, 'error'));
            }

            function searchMemories(args) {
                const query = (args || '').trim();
                if (!query) {
                    addMessage('warning', 'Usage: /search <natural-language query>', 'warning');
                    return;
                }
                // NOTE: handleCommand() already echoed input — do not echo again.
                apiGet('/search', { query, top_k: 5, user_id: currentUser }).then(body => {
                    const results = (body.data && body.data.results) || [];
                    if (!results.length) {
                        addMessage('ai', 'No memories recalled for that query.', 'ai');
                        return;
                    }
                    addMessage('system', `━━━ Recall: "${query}" (${results.length}) ━━━`, 'system');
                    results.forEach((m, i) => {
                        const cls = m.classification || {};
                        const imp = m.importance || {};
                        const score = imp.score !== undefined
                            ? `score=${imp.score} (${imp.priority || ''})`
                            : (imp.priority || '');
                        addMessage('ai',
                            `[${i + 1}] ${m.content.text || ''}\n` +
                            `    lang=${cls.lang || 'en'} type=${cls.memory_type || cls.category || ''}  ${score}`,
                            'ai');
                    });
                }).catch(err => addMessage('error', `Search failed: ${err.message}`, 'error'));
            }

            function showContext(args) {
                const query = (args || '').trim();
                if (!query) {
                    addMessage('warning', 'Usage: /context <query>', 'warning');
                    return;
                }
                apiPost('/memory/context', {}, { query, top_k: 5, max_characters: 2000, user_id: currentUser })
                    .then(body => {
                        const d = body.data || {};
                        addMessage('system', `━━━ Context: "${query}" ━━━`, 'system');
                        addMessage('ai', d.context || '(empty context)', 'ai');
                    })
                    .catch(err => addMessage('error', `Context failed: ${err.message}`, 'error'));
            }

            function showSessions() {
                apiGet('/agent/sessions', { user_id: currentUser }).then(body => {
                    const sessions = (body.data && body.data.sessions) || [];
                    if (!sessions.length) {
                        addMessage('ai', 'No active agent sessions.', 'ai');
                        return;
                    }
                    addMessage('system', '━━━ Agent Sessions ━━━', 'system');
                    sessions.forEach(s =>
                        addMessage('system',
                            ` ${s.session_id}  •  ${s.message_count} msgs  •  ${s.status}`, 'system'));
                }).catch(err => addMessage('error', `Sessions failed: ${err.message}`, 'error'));
            }

            function showLLMStatus() {
                apiGet('/llm/status').then(body => {
                    const d = body.data || {};
                    addMessage('ai',
                        `LLM provider: ${d.provider || '—'}\n` +
                        `State:        ${d.configured ? 'configured' : 'not configured'}` +
                        (d.model ? `\nModel:        ${d.model}` : '') +
                        (d.error ? `\nError:        ${d.error}` : ''));
                }).catch(err => addMessage('error', `LLM status failed: ${err.message}`, 'error'));
            }

            function backgroundStatus() {
                apiGet('/background/status').then(body => {
                    const d = body.data || {};
                    const jobs = (d.jobs || []).map(j => `${j.job_id} (${j.runs} runs)`).join(', ') || '—';
                    addMessage('ai',
                        `Scheduler running: ${d.running}\n` +
                        `Poll every:  ${d.poll_seconds}s\n` +
                        `Jobs:        ${jobs}`);
                }).catch(err => addMessage('error', `Background status failed: ${err.message}`, 'error'));
            }

            function runEval() {
                // NOTE: handleCommand() already echoed '/eval' — do not echo again (was printing twice).
                addMessage('system', 'Running evaluation — this performs live LLM calls and may take a while.', 'system');
                simulateTyping(() => apiPost('/evaluation/run', { dataset: 'memory_test_v1', seed: true, max_items: 10 })
                    .then(body => {
                        const d = body.data || {};
                        const m = d.metrics || {};
                        addMessage('system', `━━━ Evaluation: ${d.dataset || 'memory_test_v1'} ━━━`, 'system');
                        addMessage('ai',
                            `Questions:      ${m.questions}\n` +
                            `Retrieval acc:  ${((m.retrieval_accuracy || 0) * 100).toFixed(0)}%\n` +
                            `Tool acc:       ${((m.tool_selection_accuracy || 0) * 100).toFixed(0)}%\n` +
                            `Answer acc:     ${((m.answer_correctness || 0) * 100).toFixed(0)}%\n` +
                            `Hallucination:  ${((m.hallucination_rate || 0) * 100).toFixed(1)}%\n` +
                            `Grounding:      ${((m.grounding_accuracy || 0) * 100).toFixed(0)}%\n` +
                            `Unsupported:    ${((m.unsupported_rate || 0) * 100).toFixed(1)}%\n` +
                            `Router forced:  ${((m.router_forced_rate || 0) * 100).toFixed(0)}%\n` +
                            `Avg latency:    ${(m.avg_latency_ms || 0).toFixed(0)} ms`,
                            'ai');
                        addMessage('system', '━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━', 'system');
                    })
                    .catch(err => addMessage('error', `Evaluation failed: ${err.message}`, 'error'))
                    .finally(() => scrollToBottom()));
            }

            function showMonitorTraces(args) {
                const traceId = args ? args.trim() : '';
                // NOTE: handleCommand() already echoed '/monitor' — do not echo again (was printing twice).
                
                if (traceId) {
                    // Show specific trace with spans
                    simulateTyping(() => apiGet(`/monitor/trace/${encodeURIComponent(traceId)}`, { user_id: currentUser })
                        .then(body => {
                            const d = body.data || {};
                            const trace = d.trace || {};
                            addMessage('system', `━━━ Trace: ${traceId} ━━━`, 'system');
                            addMessage('ai',
                                `User:       ${trace.user_id || 'unknown'}\n` +
                                `Input:      ${trace.input_text || 'N/A'}\n` +
                                `Answer:     ${trace.answer || 'N/A'}\n` +
                                `Tools:      ${(trace.tools_used || []).join(', ') || 'none'}\n` +
                                `Status:     ${trace.ok ? '✅ OK' : '❌ Failed'}\n` +
                                `Latency:    ${trace.latency_ms || 0}ms\n` +
                                `Tokens:     ${trace.tokens || 0}`,
                                'ai');
                            if (trace.spans && trace.spans.length > 0) {
                                addMessage('system', 'Spans:', 'system');
                                trace.spans.forEach((span, i) => {
                                    addMessage('ai', `${i + 1}. ${span.name || 'Unnamed'} (${span.status || 'unknown'})`, 'ai');
                                });
                            }
                            addMessage('system', '━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━', 'system');
                        })
                        .catch(err => addMessage('error', `Trace fetch failed: ${err.message}`, 'error'))
                        .finally(() => scrollToBottom()));
                } else {
                    // List traces
                    simulateTyping(() => apiGet('/monitor/traces', { user_id: currentUser })
                        .then(body => {
                            const d = body.data || {};
                            const traces = d.traces || [];
                            addMessage('system', `━━━ Recent Traces (${traces.length}) ━━━`, 'system');
                            if (traces.length === 0) {
                                addMessage('ai', 'No traces found. Start chatting to generate traces!', 'ai');
                            } else {
                                traces.slice(0, 10).forEach((trace, i) => {
                                    const status = trace.ok ? '✅' : '❌';
                                    const preview = (trace.input_text || '').substring(0, 50);
                                    addMessage('ai',
                                        `${i + 1}. ${status} ${trace.trace_id}\n   ` +
                                        `Preview: ${preview}${trace.input_text && trace.input_text.length > 50 ? '...' : ''}\n` +
                                        `Tools: ${(trace.tools_used || []).join(', ') || 'none'}`,
                                        'ai');
                                });
                                if (traces.length > 10) {
                                    addMessage('ai', `... and ${traces.length - 10} more traces. Use /monitor <trace_id> to view details.`, 'ai');
                                }
                            }
                            addMessage('system', '━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━', 'system');
                        })
                        .catch(err => addMessage('error', `Trace list failed: ${err.message}`, 'error'))
                        .finally(() => scrollToBottom()));
                }
            }

            function submitFeedback(args) {
                const parts = args ? args.trim().split(/\s+/) : [];
                if (parts.length < 2) {
                    addMessage('error', 'Usage: /feedback <trace_id> <score> [tag] [comment]', 'error');
                    addMessage('ai', 'Score should be 1-5. Tag is optional (e.g. good, bad, hallucination).', 'ai');
                    scrollToBottom();
                    return;
                }
                
                const traceId = parts[0];
                const score = parseFloat(parts[1]);
                const tag = parts[2] || '';
                const comment = parts.slice(3).join(' ') || '';
                
                if (isNaN(score) || score < 1 || score > 5) {
                    addMessage('error', 'Score must be a number between 1 and 5.', 'error');
                    scrollToBottom();
                    return;
                }
                
                // NOTE: handleCommand() already echoed input — do not echo again.
                addMessage('system', `Submitting feedback for trace ${traceId}...`, 'system');
                
                simulateTyping(() => apiPost('/monitor/feedback', {
                    trace_id: traceId,
                    score: score,
                    tag: tag,
                    comment: comment
                }, { user_id: currentUser })
                    .then(body => {
                        const d = body.data || {};
                        const feedback = d.feedback || {};
                        addMessage('system', '━━━ Feedback Submitted ━━━', 'system');
                        addMessage('ai',
                            `Trace:     ${feedback.trace_id || 'unknown'}\n` +
                            `Score:     ${feedback.score}/5\n` +
                            `Tag:       ${feedback.tag || 'none'}\n` +
                            `Comment:   ${feedback.comment || 'none'}`,
                            'ai');
                        addMessage('system', '━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━', 'system');
                    })
                    .catch(err => addMessage('error', `Feedback submit failed: ${err.message}`, 'error'))
                    .finally(() => scrollToBottom()));
            }

            function listFeedback(args) {
                const parts = args ? args.trim().split(/\s+/).filter(Boolean) : [];
                let traceId = '';
                let limit = 20;
                // /feedback-list [trace_id] [limit] — a leading number is the limit.
                if (parts.length === 1) {
                    if (/^\d+$/.test(parts[0])) limit = Math.min(Math.max(parseInt(parts[0], 10), 1), 200);
                    else traceId = parts[0];
                } else if (parts.length >= 2) {
                    traceId = parts[0];
                    const n = parseInt(parts[1], 10);
                    if (Number.isFinite(n)) limit = Math.min(Math.max(n, 1), 200);
                }
                const params = { user_id: currentUser, limit: limit };
                if (traceId) params.trace_id = traceId;
                // NOTE: handleCommand() already echoed input — do not echo again.
                simulateTyping(() => apiGet('/monitor/feedback', params)
                    .then(body => {
                        const d = body.data || {};
                        const items = d.feedback || [];
                        if (!items.length) {
                            addMessage('system', 'No feedback entries yet. Submit one with /feedback <trace_id> <score> [tag] [comment].', 'system');
                            return;
                        }
                        addMessage('system', `━━━ Feedback (${items.length}) ━━━`, 'system');
                        addMessage('ai',
                            items.map(f =>
                                `Trace: ${(f.trace_id || 'unknown').slice(0, 12)}…\n` +
                                `Score: ${f.score}/5   Tag: ${f.tag || 'none'}\n` +
                                `Comment: ${f.comment || 'none'}`
                            ).join('\n───\n'),
                            'ai');
                        addMessage('system', '━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━', 'system');
                    })
                    .catch(err => addMessage('error', `Feedback list failed: ${err.message}`, 'error'))
                    .finally(() => scrollToBottom()));
            }

            // ============ REMEMBER MEMORY ============
            function rememberMemory(args) {
                if (!args || !args.trim()) {
                    addMessage('warning',
                        'Usage: /remember "text to store" [--lang=en] [--type=doc|semantic|episodic|working|short_term|long_term|knowledge]',
                        'warning');
                    return;
                }

                // Parse args: extract quoted text and flags
                const textMatch = args.match(/"([^"]+)"/) || args.match(/'([^']+)'/);
                if (!textMatch) {
                    addMessage('warning', 'Please provide text to store in quotes: /remember "your text"', 'warning');
                    return;
                }
                const text = textMatch[1];

                // Parse flags
                const langMatch = args.match(/--lang=(\S+)/);
                const typeMatch = args.match(/--type=(\S+)/);

                const lang = langMatch ? langMatch[1] : 'en';
                const memoryType = typeMatch ? typeMatch[1] : 'semantic';

                // Validate memory_type
                const validTypes = ['working', 'short_term', 'long_term', 'episodic', 'semantic', 'knowledge', 'doc'];
                if (!validTypes.includes(memoryType)) {
                    addMessage('warning',
                        `Invalid type: ${memoryType}. Valid types: ${validTypes.join(', ')}`,
                        'warning');
                    return;
                }

                // NOTE: handleCommand() already echoed input — do not echo again.
                addMessage('system', `Storing memory (lang=${lang}, type=${memoryType})...`, 'system');

                const payload = {
                    content: { text: text },
                    lang: lang,
                    memory_type: memoryType
                };

                simulateTyping(() => apiPost('/memory', payload, { user_id: currentUser })
                    .then(body => {
                        const d = body.data || {};
                        const mem = d.memory || {};
                        const cls = mem.classification || {};
                        const storedType = cls.memory_type || memoryType;
                        const storedLang = cls.lang || lang;
                        addMessage('success',
                            `Memory stored: ${mem.memory_id || 'OK'} (${storedType}, ${storedLang})`,
                            'success');
                        addMessage('ai', `Stored: "${text}"`, 'ai');
                    })
                    .catch(err => addMessage('error', `Store failed: ${err.message}`, 'error'))
                    .finally(() => scrollToBottom()));
            }

            // ============ CHAT HISTORY ============
            function renderChatHistory() {
                const holder = document.getElementById('chatHistoryList');
                if (!holder) return;
                const mine = chatsForUser(currentUser);
                if (!mine.length) {
                    holder.innerHTML = '<div class="settings-note">No saved chats for this user yet.</div>';
                    return;
                }
                holder.innerHTML = mine.map(c => `
                    <div class="chat-history-item">
                        <button class="chat-history-restore" data-id="${c.id}">${escHtml(c.title)}</button>
                        <button class="chat-history-del" data-id="${c.id}" title="Delete chat">✕</button>
                    </div>`).join('');
                holder.querySelectorAll('.chat-history-restore').forEach(b =>
                    b.addEventListener('click', () => restoreChat(b.dataset.id)));
                holder.querySelectorAll('.chat-history-del').forEach(b =>
                    b.addEventListener('click', () => deleteChat(b.dataset.id)));
            }

            // ============ SETTINGS PANEL ============
            function escHtml(s) {
                return String(s == null ? '' : s).replace(/[&<>"']/g, c =>
                    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
            }

            function openSettings() {
                document.getElementById('settingsOverlay').classList.add('visible');
                renderSettings();
            }

            function closeSettings() {
                document.getElementById('settingsOverlay').classList.remove('visible');
            }

            function renderSettings() {
                const body = document.getElementById('settingsBody');
                body.innerHTML = '<div class="settings-note">Loading settings…</div>';
                Promise.all([
                    apiGet('/config/cfg'),
                    apiGet('/llm/status').catch(() => ({ data: {} })),
                ]).then(([cfgRes, llmRes]) => {
                    const groups = (cfgRes.data && cfgRes.data.groups) || [];
                    const llm = llmRes.data || {};
                    // Display rule: .env/status wins, cfg [llm] fills gaps (key: .env-only, never filled).
                    const cfgLlm = {};
                    (groups.find(g => g.id === 'llm') || { keys: [] }).keys.forEach(k => {
                        cfgLlm[k.key] = k.value;
                    });
                    const dispProvider = llm.provider || cfgLlm.nmd_llm_provider || '';
                    const dispModel = llm.model || cfgLlm.nmd_llm_model || '';
                    const dispBaseUrl = llm.base_url || cfgLlm.nmd_llm_base_url || '';
                    const keySet = !!(llm.has_key || llm.configured);
                    let html = '';
                    html += `<div class="settings-group">
                        <div class="settings-group-title">Session</div>
                        <div class="settings-row">
                            <span class="settings-label">User</span>
                            <span class="settings-value">${escHtml(currentUser)}</span>
                        </div>
                        <div class="settings-row">
                            <span class="settings-label">Theme</span>
                            <select id="setTheme" class="settings-input">
                                <option value="dark">Dark</option>
                                <option value="light">Light</option>
                            </select>
                        </div>
                    </div>`;
                    html += `<div class="settings-group">
                        <div class="settings-group-title">LLM credentials</div>
                        <div class="settings-note">Provider/model/URL: .env wins, cfg fills gaps. API key: .env only, never shown — blank keeps it.</div>
                        <div class="settings-row">
                            <span class="settings-label">Provider</span>
                            <input type="text" class="settings-input" data-cred="provider" value="${escHtml(dispProvider)}" placeholder="nvidia / ollama / openai / ...">
                        </div>
                        <div class="settings-row">
                            <span class="settings-label">Model</span>
                            <input type="text" class="settings-input" data-cred="model" value="${escHtml(dispModel)}" placeholder="model name">
                        </div>
                        <div class="settings-row">
                            <span class="settings-label">API key (.env only)${keySet ? ' — set ✓' : ''}</span>
                            <input type="password" class="settings-input" data-cred="api_key" autocomplete="off" placeholder="${keySet ? '••••••  (key set — leave blank to keep)' : 'not set'}">
                        </div>
                        <div class="settings-row">
                            <span class="settings-label">Base URL</span>
                            <input type="text" class="settings-input" data-cred="base_url" value="${escHtml(dispBaseUrl)}" placeholder="https://… (optional)">
                        </div>
                    </div>`;
                    html += `<div class="settings-group">
                        <div class="settings-group-title">Chat history</div>
                        <div id="chatHistoryList" class="chat-history-list">…</div>
                        <button class="settings-btn settings-btn-small" id="btnNewChatInSettings">＋ New chat</button>
                    </div>`;
                    groups.forEach(g => {
                        if (g.id === 'background') return;
                        html += `<div class="settings-group">
                            <div class="settings-group-title">${escHtml(g.title)}</div>
                            <div class="settings-note">${escHtml(g.description || '')}</div>`;
                        g.keys.forEach(k => {
                            html += settingsRow(g.id, k);
                        });
                        html += `</div>`;
                    });
                    body.innerHTML = html;

                    const themeSelect = document.getElementById('setTheme');
                    if (themeSelect) {
                        themeSelect.value = theme;
                        themeSelect.addEventListener('change', () => applyTheme(themeSelect.value));
                    }
                    const newChatBtn = document.getElementById('btnNewChatInSettings');
                    if (newChatBtn) newChatBtn.addEventListener('click', startNewChat);
                    renderChatHistory();
                }).catch(err => {
                    body.innerHTML = `<div class="settings-note">Could not load settings: ${escHtml(err.message)}</div>`;
                });
            }

            function settingsRow(section, k) {
                const val = escHtml(String(k.value == null ? '' : k.value));
                const id = `set-${k.key}`;
                if (k.type === 'bool') {
                    const checked = k.value ? 'checked' : '';
                    return `<div class="settings-row">
                        <span class="settings-label">${escHtml(k.label)}</span>
                        <input type="checkbox" class="settings-check" id="${id}"
                            data-section="${escHtml(section)}" data-key="${escHtml(k.key)}" ${checked}>
                    </div>`;
                }
                const inputType = k.type === 'int' || k.type === 'float' ? 'number' : 'text';
                return `<div class="settings-row">
                    <span class="settings-label" title="${escHtml(k.key)}">${escHtml(k.label)}</span>
                    <input type="${inputType}" class="settings-input" id="${id}"
                        data-section="${escHtml(section)}" data-key="${escHtml(k.key)}" value="${val}">
                </div>`;
            }

            function settingsToConfig() {
                const config = {};
                document.querySelectorAll('#settingsBody [data-section][data-key]').forEach(el => {
                    const section = el.dataset.section;
                    const key = el.dataset.key;
                    if (!config[section]) config[section] = {};
                    if (el.type === 'checkbox') config[section][key] = el.checked ? 'true' : 'false';
                    else config[section][key] = el.value.trim();
                });
                return config;
            }

            function saveSettings() {
                const cfgConfig = settingsToConfig();
                const credPart = {};
                document.querySelectorAll('#settingsBody [data-cred]').forEach(el => {
                    const key = el.dataset.cred;
                    const value = el.type === 'checkbox' ? (el.checked ? 'true' : 'false') : el.value.trim();
                    if (key === 'api_key' && !value) return; // blank = keep current key
                    if ((key === 'provider' || key === 'model' || key === 'base_url') && !value) return; // don't wipe .env with ""
                    credPart[key] = value;
                });
                const tasks = [];
                if (Object.keys(cfgConfig).length) {
                    tasks.push(apiRequest('PUT', '/config/cfg', { body: { config: cfgConfig } }));
                }
                if (Object.keys(credPart).length) {
                    tasks.push(apiRequest('PUT', '/dashboard/config', { body: { config: { llm: credPart } } }));
                }
                if (!tasks.length) {
                    addMessage('system', 'No settings changed.', 'system');
                    closeSettings();
                    return;
                }
                Promise.all(tasks)
                    .then(() => {
                        addMessage('success',
                            'Settings saved (.env updated). Restart service to apply provider/model/key changes, then reopen Settings to verify.',
                            'success');
                        scrollToBottom();
                        closeSettings();
                        refreshApiBadge();
                    })
                    .catch(err => addMessage('error', `Save failed: ${err.message}`, 'error'));
            }

            function restartService() {
                if (!window.confirm('Restart the NebulonMind service now? Chat will reconnect shortly.')) {
                    return;
                }
                apiPost('/config/restart', { confirm: true })
                    .then(() => {
                        closeSettings();
                        addMessage('system', 'Restarting service… the console will reconnect shortly.', 'system');
                        setTimeout(() => window.location.reload(), 11000);
                    })
                    .catch(err => addMessage('error', `Restart failed: ${err.message}`, 'error'));
            }

            // ============ PALETTE ============
            function openPalette() {
                if (isPaletteOpen) return;
                isPaletteOpen = true;
                paletteSelectedIndex = 0;
                commandPalette.classList.add('visible');
                renderPalette();
                updatePaletteHighlight();
            }

            function closePalette() {
                if (!isPaletteOpen) return;
                isPaletteOpen = false;
                commandPalette.classList.remove('visible');
            }

            function filterCommands(searchTerm) {
                if (!searchTerm) {
                    filteredCommands = [...COMMANDS];
                } else {
                    filteredCommands = COMMANDS.filter(c =>
                        c.name.toLowerCase().includes(searchTerm.toLowerCase()) ||
                        c.desc.toLowerCase().includes(searchTerm.toLowerCase())
                    );
                }
                paletteSelectedIndex = 0;
                renderPalette();
                updatePaletteHighlight();
            }

            function renderPalette() {
                if (filteredCommands.length === 0) {
                    paletteItems.innerHTML = `
                <div class="palette-item" style="cursor: default; opacity: 0.6;">
                  <div class="palette-info">
                    <div class="palette-name">No commands found</div>
                  </div>
                </div>
              `;
                    return;
                }
                paletteItems.innerHTML = filteredCommands.map((cmd, index) => `
              <div class="palette-item" data-index="${index}">
                <div class="palette-icon">${cmd.icon}</div>
                <div class="palette-info">
                  <div class="palette-name">${cmd.name}</div>
                  <div class="palette-desc">${cmd.desc}</div>
                </div>
                <div class="palette-shortcut">${cmd.shortcut}</div>
              </div>
            `).join('');
            }

            function updatePaletteHighlight() {
                const items = paletteItems.querySelectorAll('.palette-item');
                items.forEach((item, index) => {
                    if (index === paletteSelectedIndex) {
                        item.classList.add('selected');
                    } else {
                        item.classList.remove('selected');
                    }
                });
            }

            function scrollPaletteToSelected() {
                const items = paletteItems.querySelectorAll('.palette-item');
                const selected = items[paletteSelectedIndex];
                if (selected) {
                    selected.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
                }
            }

            function selectPaletteCommand(index) {
                const cmd = filteredCommands[index];
                if (cmd) {
                    terminalInput.value = cmd.name + ' ';
                    closePalette();
                    updatePrompt();
                    terminalInput.focus();
                    terminalInput.setSelectionRange(terminalInput.value.length, terminalInput.value.length);
                }
            }

            // ============ MESSAGE RENDERING ============
            function addMessage(prompt, text, type = 'system') {
                messageCount++;
                const messageDiv = document.createElement('div');
                messageDiv.className = 'message';

                const lineDiv = document.createElement('div');
                lineDiv.className = 'message-line';

                const promptSpan = document.createElement('span');
                promptSpan.className = `message-prompt ${prompt}-prompt`;
                const promptSymbols = {
                    'user': '❯',
                    'ai': '◉',
                    'system': '◆',
                    'error': '✖',
                    'success': '✔',
                    'warning': '⚠',
                    'cmd': '›',
                };
                promptSpan.textContent = promptSymbols[prompt] || '◆';

                const textSpan = document.createElement('span');
                textSpan.className = `message-text ${type}-text`;
                textSpan.textContent = text;

                lineDiv.appendChild(promptSpan);
                lineDiv.appendChild(textSpan);
                messageDiv.appendChild(lineDiv);
                messageArea.appendChild(messageDiv);

                // Auto scroll if near bottom
                const nearBottom = messageArea.scrollHeight - messageArea.scrollTop - messageArea.clientHeight < 100;
                if (nearBottom) {
                    scrollToBottom();
                }
            }

            function scrollToBottom() {
                messageArea.scrollTop = messageArea.scrollHeight;
            }

            function simulateTyping(callback, delay = 800) {
                if (document.querySelector('.typing-indicator')) return;
                const typingDiv = document.createElement('div');
                typingDiv.className = 'message';
                const lineDiv = document.createElement('div');
                lineDiv.className = 'message-line';
                const promptSpan = document.createElement('span');
                promptSpan.className = 'message-prompt ai-prompt';
                promptSpan.textContent = '◉';
                const typingSpan = document.createElement('span');
                typingSpan.className = 'typing-indicator';
                typingSpan.innerHTML = '<span></span><span></span><span></span>';
                lineDiv.appendChild(promptSpan);
                lineDiv.appendChild(typingSpan);
                typingDiv.appendChild(lineDiv);
                messageArea.appendChild(typingDiv);
                scrollToBottom();

                const stopTyping = () => {
                    typingDiv.remove();
                    scrollToBottom();
                };
                const randomDelay = delay + Math.random() * 500;
                setTimeout(() => {
                    try {
                        const result = callback();
                        if (result && typeof result.then === 'function') {
                            result.then(stopTyping, stopTyping);
                        } else {
                            stopTyping();
                        }
                    } catch (e) {
                        stopTyping();
                    }
                }, randomDelay);
            }

            // ============ PROMPT UPDATE ============
            function updatePrompt() {
                const value = terminalInput.value;
                const cursorPos = terminalInput.selectionStart || 0;
                const textBeforeCursor = value.substring(0, cursorPos);
                const startsWithSlash = textBeforeCursor.startsWith('/') &&
                    !textBeforeCursor.includes(' ') &&
                    !textBeforeCursor.includes('\n');

                if (startsWithSlash) {
                    inputPrompt.style.color = 'var(--accent)';
                    inputPrompt.textContent = '❯';
                } else {
                    inputPrompt.style.color = 'var(--prompt-color)';
                    inputPrompt.textContent = '❯';
                }
            }

            // ============ GLOBAL KEYBOARD SHORTCUT ============
            // Capture-phase so Esc works even when focus is in input/palette/settings.
            document.addEventListener('keydown', (e) => {
                // Single-press Esc anywhere: close settings/palette (fixes "need 2x Esc" when input not focused)
                if (isEscKey(e)) {
                    if (document.getElementById('settingsOverlay').classList.contains('visible')) {
                        closeSettings();
                        e.preventDefault();
                        return;
                    }
                    if (isPaletteOpen) {
                        closePalette();
                        if (document.activeElement === terminalInput) {
                            const v = terminalInput.value;
                            if (v.startsWith('/') && !v.includes(' ')) {
                                terminalInput.value = '';
                                updatePrompt();
                            }
                        }
                        e.preventDefault();
                        return;
                    }
                    return;
                }
                // Ctrl+L to clear
                if (e.ctrlKey && e.key === 'l') {
                    e.preventDefault();
                    clearTerminal();
                }
                // Ctrl+K to focus input
                if (e.ctrlKey && e.key === 'k') {
                    e.preventDefault();
                    terminalInput.focus();
                }
                // Auto-focus "/" typing
                if (e.key === '/' && document.activeElement !== terminalInput) {
                    e.preventDefault();
                    terminalInput.value = '/';
                    terminalInput.focus();
                    handleInput({ target: terminalInput });
                }
            }, true);
            window.__NMD_ESC_FIX = 'v2';

            // ============ START ============
            init();
        })();
