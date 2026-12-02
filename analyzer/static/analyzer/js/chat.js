/**
 * Financial Report Analyzer - Chat UI Controller
 * Uses Fetch API for async requests and safe DOM construction (no untrusted innerHTML).
 */
(function () {
    "use strict";

    const configEl = document.getElementById("chat-config");
    if (!configEl) return;

    const SEND_URL = configEl.dataset.sendUrl;
    const UPLOAD_URL = configEl.dataset.uploadUrl;
    const RENAME_URL_TEMPLATE = configEl.dataset.renameUrlTemplate;
    const DELETE_URL_TEMPLATE = configEl.dataset.deleteUrlTemplate;
    let currentSessionId = configEl.dataset.sessionId || "";

    const chatMessagesEl = document.getElementById("chat-messages");
    const chatThreadEl = document.getElementById("chat-thread");
    const welcomeScreenEl = document.getElementById("welcome-screen");
    const messageInput = document.getElementById("message-input");
    const sendBtn = document.getElementById("send-btn");
    const docSelector = document.getElementById("doc-selector");
    const sidebar = document.getElementById("chat-sidebar");
    const mobileMenuBtn = document.getElementById("mobile-menu-btn");
    const sidebarUploadBtn = document.getElementById("sidebar-upload-btn");
    const sidebarFileInput = document.getElementById("sidebar-file-input");

    let isSending = false;

    function getCsrfToken() {
        const meta = document.querySelector('meta[name="csrf-token"]');
        if (meta) return meta.getAttribute("content");
        const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return match ? decodeURIComponent(match[1]) : "";
    }

    function scrollToBottom() {
        if (chatMessagesEl) {
            chatMessagesEl.scrollTop = chatMessagesEl.scrollHeight;
        }
    }

    function autoResizeTextarea() {
        if (!messageInput) return;
        messageInput.style.height = "auto";
        messageInput.style.height = Math.min(messageInput.scrollHeight, 160) + "px";
    }

    /**
     * Safely render Markdown text into DOM nodes without inserting raw HTML.
     * Supports headings, tables, fenced code blocks, blockquotes, hr, lists, bold, italic, and inline code.
     */
    function renderSafeFormattedText(text) {
        const container = document.createElement("div");
        container.className = "msg-content";

        const lines = (text || "").split(/\r?\n/);
        let currentList = null;

        function appendInlineFormatted(parent, lineText) {
            const tokenRegex = /(\*\*[^*]+\*\*|\*[^*\n]+\*|`[^`]+`)/g;
            let lastIndex = 0;
            let match;
            while ((match = tokenRegex.exec(lineText)) !== null) {
                if (match.index > lastIndex) {
                    parent.appendChild(
                        document.createTextNode(lineText.slice(lastIndex, match.index))
                    );
                }
                const token = match[0];
                if (token.startsWith("**") && token.endsWith("**")) {
                    const strong = document.createElement("strong");
                    strong.textContent = token.slice(2, -2);
                    parent.appendChild(strong);
                } else if (token.startsWith("*") && token.endsWith("*")) {
                    const em = document.createElement("em");
                    em.textContent = token.slice(1, -1);
                    parent.appendChild(em);
                } else if (token.startsWith("`") && token.endsWith("`")) {
                    const code = document.createElement("code");
                    code.textContent = token.slice(1, -1);
                    parent.appendChild(code);
                }
                lastIndex = tokenRegex.lastIndex;
            }
            if (lastIndex < lineText.length) {
                parent.appendChild(document.createTextNode(lineText.slice(lastIndex)));
            }
        }

        function parseTableRow(line) {
            let trimmed = line.trim();
            if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
            if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
            return trimmed.split("|").map((cell) => cell.trim());
        }

        function isTableSeparator(line) {
            const trimmed = line.trim();
            return /^\|?(\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?$/.test(trimmed);
        }

        let i = 0;
        while (i < lines.length) {
            const rawLine = lines[i];
            const line = rawLine.trimEnd();

            // Fenced code blocks ```
            if (line.trim().startsWith("```")) {
                currentList = null;
                const codeLines = [];
                i++;
                while (i < lines.length && !lines[i].trim().startsWith("```")) {
                    codeLines.push(lines[i]);
                    i++;
                }
                const pre = document.createElement("pre");
                const code = document.createElement("code");
                code.textContent = codeLines.join("\n");
                pre.appendChild(code);
                container.appendChild(pre);
                i++;
                continue;
            }

            // Markdown tables
            if (
                line.includes("|") &&
                i + 1 < lines.length &&
                isTableSeparator(lines[i + 1])
            ) {
                currentList = null;
                const tableWrap = document.createElement("div");
                tableWrap.className = "msg-table-wrap";
                const table = document.createElement("table");
                const thead = document.createElement("thead");
                const headRow = document.createElement("tr");
                for (const cellText of parseTableRow(line)) {
                    const th = document.createElement("th");
                    appendInlineFormatted(th, cellText);
                    headRow.appendChild(th);
                }
                thead.appendChild(headRow);
                table.appendChild(thead);

                const tbody = document.createElement("tbody");
                i += 2; // Skip header and separator row
                while (i < lines.length && lines[i].trim().includes("|") && lines[i].trim() !== "") {
                    const tr = document.createElement("tr");
                    for (const cellText of parseTableRow(lines[i])) {
                        const td = document.createElement("td");
                        appendInlineFormatted(td, cellText);
                        tr.appendChild(td);
                    }
                    tbody.appendChild(tr);
                    i++;
                }
                table.appendChild(tbody);
                tableWrap.appendChild(table);
                container.appendChild(tableWrap);
                continue;
            }

            // Horizontal rule
            if (/^\s*([-*_])\1{2,}\s*$/.test(line)) {
                currentList = null;
                container.appendChild(document.createElement("hr"));
                i++;
                continue;
            }

            // Blockquote
            const quoteMatch = line.match(/^\s*>\s?(.*)$/);
            if (quoteMatch) {
                currentList = null;
                const bq = document.createElement("blockquote");
                appendInlineFormatted(bq, quoteMatch[1]);
                container.appendChild(bq);
                i++;
                continue;
            }

            // Lists
            const bulletMatch = line.match(/^\s*[-*+]\s+(.*)$/);
            const numMatch = line.match(/^\s*\d+\.\s+(.*)$/);
            if (bulletMatch || numMatch) {
                const listTag = bulletMatch ? "ul" : "ol";
                if (!currentList || currentList.tagName.toLowerCase() !== listTag) {
                    currentList = document.createElement(listTag);
                    container.appendChild(currentList);
                }
                const li = document.createElement("li");
                appendInlineFormatted(li, (bulletMatch || numMatch)[1]);
                currentList.appendChild(li);
                i++;
                continue;
            }

            currentList = null;
            if (line.trim() === "") {
                i++;
                continue;
            }

            // Headings (# through ######)
            const headingMatch = line.match(/^(#{1,6})\s+(.*)$/);
            if (headingMatch) {
                const level = Math.min(4, Math.max(2, headingMatch[1].length));
                const h = document.createElement("h" + level);
                appendInlineFormatted(h, headingMatch[2]);
                container.appendChild(h);
                i++;
                continue;
            }

            const p = document.createElement("p");
            appendInlineFormatted(p, line);
            container.appendChild(p);
            i++;
        }

        if (!container.hasChildNodes()) {
            const p = document.createElement("p");
            p.textContent = text || "";
            container.appendChild(p);
        }
        return container;
    }

    function appendMessageBubble(role, content, sources) {
        if (welcomeScreenEl) {
            welcomeScreenEl.style.display = "none";
        }

        const row = document.createElement("div");
        row.className = "msg-row " + (role === "user" ? "user" : "assistant");

        const bubble = document.createElement("div");
        bubble.className = "msg-bubble";

        if (role === "user") {
            bubble.textContent = content;
        } else {
            bubble.appendChild(renderSafeFormattedText(content));
            if (Array.isArray(sources) && sources.length > 0) {
                const sourcesBox = document.createElement("div");
                sourcesBox.className = "sources-box";

                const title = document.createElement("div");
                title.className = "sources-title";
                title.textContent = "Sources";
                sourcesBox.appendChild(title);

                const pills = document.createElement("div");
                pills.className = "source-pills";

                for (const src of sources) {
                    const pill = document.createElement("span");
                    pill.className = "source-pill";
                    const pagePart = src.page_number ? ` · p.${src.page_number}` : "";
                    const secPart = src.section_title ? ` · ${src.section_title}` : "";
                    pill.textContent = `${src.document_name}${pagePart}${secPart}`;
                    if (src.excerpt) {
                        pill.title = src.excerpt;
                    }
                    pills.appendChild(pill);
                }

                sourcesBox.appendChild(pills);
                bubble.appendChild(sourcesBox);
            }
        }

        row.appendChild(bubble);
        chatThreadEl.appendChild(row);
        scrollToBottom();
        return row;
    }

    function appendLoadingBubble() {
        if (welcomeScreenEl) {
            welcomeScreenEl.style.display = "none";
        }
        const row = document.createElement("div");
        row.className = "msg-row assistant";
        row.id = "loading-bubble";

        const bubble = document.createElement("div");
        bubble.className = "msg-bubble";

        const loader = document.createElement("div");
        loader.className = "typing-indicator";
        for (let i = 0; i < 3; i++) {
            const dot = document.createElement("span");
            dot.className = "typing-dot";
            loader.appendChild(dot);
        }
        bubble.appendChild(loader);
        row.appendChild(bubble);
        chatThreadEl.appendChild(row);
        scrollToBottom();
        return row;
    }

    function setComposerDisabled(disabled) {
        isSending = disabled;
        if (messageInput) messageInput.disabled = disabled;
        if (sendBtn) sendBtn.disabled = disabled;
    }

    async function sendMessage(overrideText) {
        if (isSending) return;
        const text = (overrideText !== undefined ? overrideText : messageInput.value).trim();
        if (!text) return;

        if (overrideText === undefined) {
            messageInput.value = "";
            autoResizeTextarea();
        }

        appendMessageBubble("user", text, []);
        const loadingEl = appendLoadingBubble();
        setComposerDisabled(true);

        try {
            const response = await fetch(SEND_URL, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": getCsrfToken(),
                    "X-Requested-With": "XMLHttpRequest",
                },
                body: JSON.stringify({
                    message: text,
                    session_id: currentSessionId || null,
                    document_id: docSelector ? docSelector.value : "",
                }),
            });

            const data = await response.json();
            loadingEl.remove();

            if (!response.ok || !data.ok) {
                appendMessageBubble(
                    "assistant",
                    data.error || "Unable to process your request right now.",
                    []
                );
                return;
            }

            if (!currentSessionId && data.session_id) {
                currentSessionId = String(data.session_id);
                window.history.replaceState({}, "", `/chat/${currentSessionId}/`);
            }

            appendMessageBubble(
                "assistant",
                data.assistant_message.content,
                data.assistant_message.sources || []
            );
        } catch (err) {
            loadingEl.remove();
            appendMessageBubble(
                "assistant",
                "Network error while contacting the server. Please try again.",
                []
            );
        } finally {
            setComposerDisabled(false);
            if (messageInput) messageInput.focus();
        }
    }

    // Format pre-rendered assistant messages on initial load
    document.querySelectorAll(".js-markdown-msg").forEach((el) => {
        const raw = el.dataset.raw !== undefined ? el.dataset.raw : el.textContent;
        el.textContent = "";
        el.appendChild(renderSafeFormattedText(raw));
    });

    if (messageInput) {
        messageInput.addEventListener("input", autoResizeTextarea);
        messageInput.addEventListener("keydown", function (e) {
            if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                sendMessage();
            }
        });
    }

    if (sendBtn) {
        sendBtn.addEventListener("click", function () {
            sendMessage();
        });
    }

    document.querySelectorAll(".js-example-prompt").forEach((btn) => {
        btn.addEventListener("click", function () {
            sendMessage(btn.dataset.prompt || btn.textContent);
        });
    });

    if (mobileMenuBtn && sidebar) {
        mobileMenuBtn.addEventListener("click", function () {
            sidebar.classList.toggle("open");
        });
    }

    // Rename & Delete Chat Sessions
    document.querySelectorAll(".js-rename-session").forEach((btn) => {
        btn.addEventListener("click", async function (e) {
            e.preventDefault();
            e.stopPropagation();
            const sid = btn.dataset.sessionId;
            const currentTitle = btn.dataset.title || "";
            const nextTitle = window.prompt("Rename conversation:", currentTitle);
            if (!nextTitle || !nextTitle.trim()) return;

            const url = RENAME_URL_TEMPLATE.replace("0", sid);
            const res = await fetch(url, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": getCsrfToken(),
                },
                body: JSON.stringify({ title: nextTitle.trim() }),
            });
            if (res.ok) {
                window.location.reload();
            }
        });
    });

    document.querySelectorAll(".js-delete-session").forEach((btn) => {
        btn.addEventListener("click", async function (e) {
            e.preventDefault();
            e.stopPropagation();
            if (!window.confirm("Delete this conversation?")) return;
            const sid = btn.dataset.sessionId;
            const url = DELETE_URL_TEMPLATE.replace("0", sid);
            const res = await fetch(url, {
                method: "POST",
                headers: {
                    "X-CSRFToken": getCsrfToken(),
                    "X-Requested-With": "XMLHttpRequest",
                },
            });
            if (res.ok) {
                if (String(sid) === String(currentSessionId)) {
                    window.location.href = "/chat/";
                } else {
                    window.location.reload();
                }
            }
        });
    });

    // Quick upload from chat sidebar
    if (sidebarUploadBtn && sidebarFileInput) {
        sidebarUploadBtn.addEventListener("click", function () {
            sidebarFileInput.click();
        });

        sidebarFileInput.addEventListener("change", async function () {
            const file = sidebarFileInput.files[0];
            if (!file) return;

            sidebarUploadBtn.disabled = true;
            sidebarUploadBtn.textContent = "Indexing...";
            const formData = new FormData();
            formData.append("file", file);

            try {
                const res = await fetch(UPLOAD_URL, {
                    method: "POST",
                    headers: {
                        "X-CSRFToken": getCsrfToken(),
                        "X-Requested-With": "XMLHttpRequest",
                    },
                    body: formData,
                });
                const data = await res.json();
                if (!res.ok || !data.ok) {
                    window.alert(data.error || "Failed to upload document.");
                } else {
                    window.location.reload();
                }
            } catch (err) {
                window.alert("Upload failed due to a network error.");
            } finally {
                sidebarUploadBtn.disabled = false;
                sidebarUploadBtn.textContent = "+ Upload Document";
                sidebarFileInput.value = "";
            }
        });
    }

    scrollToBottom();
})();
