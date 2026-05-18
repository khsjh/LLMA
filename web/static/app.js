let currentChatId = null;

const chatList = document.getElementById('chat-list');
const messagesEl = document.getElementById('messages');
const form = document.getElementById('message-form');
const questionEl = document.getElementById('question');
const filesEl = document.getElementById('files');
const statusEl = document.getElementById('status');

// ── helpers ──────────────────────────────────────────────────────────────────

function escapeHtml(text) {
  return (text || '').replace(/[&<>'"]/g, c => (
    {'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]
  ));
}

function setStatus(text) {
  statusEl.textContent = text;
  statusEl.className = text ? 'muted small active' : 'muted small';
}

function triggerDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  Object.assign(document.createElement('a'), { href: url, download: filename }).click();
  URL.revokeObjectURL(url);
}

function tableToCSV(table) {
  return Array.from(table.querySelectorAll('tr'))
    .map(row => Array.from(row.querySelectorAll('th, td'))
      .map(cell => `"${cell.textContent.replace(/"/g, '""')}"`)
      .join(','))
    .join('\n');
}

function makeDownloadBtn(label, onClick) {
  const btn = document.createElement('button');
  btn.className = 'download-btn';
  btn.textContent = label;
  btn.onclick = onClick;
  return btn;
}

// ── markdown + mermaid rendering ─────────────────────────────────────────────

async function renderMarkdownInto(bubble, text) {
  // Extract mermaid blocks before marked parsing
  const mermaidBlocks = [];
  const placeholder = text.replace(/```mermaid\n([\s\S]*?)```/g, (_, code) => {
    const idx = mermaidBlocks.length;
    mermaidBlocks.push(code.trim());
    return `<div class="mermaid-placeholder" data-idx="${idx}"></div>`;
  });

  bubble.innerHTML = marked.parse(placeholder);

  // Wrap tables
  bubble.querySelectorAll('table').forEach((table, i) => {
    const wrapper = document.createElement('div');
    wrapper.className = 'table-wrapper';
    table.replaceWith(wrapper);
    wrapper.appendChild(table);
    const btn = makeDownloadBtn('표 다운로드 (CSV)', () => {
      triggerDownload(
        new Blob(['﻿' + tableToCSV(table)], { type: 'text/csv;charset=utf-8' }),
        `table_${i + 1}.csv`
      );
    });
    wrapper.insertBefore(btn, table);
  });

  // Render mermaid diagrams
  for (const placeholder of bubble.querySelectorAll('.mermaid-placeholder')) {
    const idx = parseInt(placeholder.dataset.idx, 10);
    const code = mermaidBlocks[idx];
    const wrapper = document.createElement('div');
    wrapper.className = 'mermaid-wrapper';
    try {
      const id = `mermaid-${Date.now()}-${idx}`;
      const { svg } = await mermaid.render(id, code);
      wrapper.innerHTML = svg;
      const svgEl = wrapper.querySelector('svg');
      const btn = makeDownloadBtn('다이어그램 다운로드 (SVG)', () => {
        if (svgEl) triggerDownload(
          new Blob([svgEl.outerHTML], { type: 'image/svg+xml' }),
          `diagram_${idx + 1}.svg`
        );
      });
      wrapper.appendChild(btn);
    } catch (err) {
      wrapper.innerHTML = `<pre><code>${escapeHtml(code)}</code></pre>`;
    }
    placeholder.replaceWith(wrapper);
  }
}

// ── message rendering ─────────────────────────────────────────────────────────

function renderMessage(message) {
  const div = document.createElement('div');
  div.className = `message ${message.role}`;
  const attachments = message.attachments || [];
  const attachmentHtml = attachments.length
    ? `<div class="attachments">${attachments.map(a =>
        `<span class="attachment">${escapeHtml(a.original_name || a.file_name || 'file')} · ${escapeHtml(a.kind || '')}</span>`
      ).join('')}</div>`
    : '';

  const roleDiv = document.createElement('div');
  roleDiv.className = 'role';
  roleDiv.textContent = message.role;

  const bubble = document.createElement('div');
  bubble.className = 'bubble';

  div.appendChild(roleDiv);
  div.appendChild(bubble);
  messagesEl.appendChild(div);

  if (message.role === 'assistant') {
    renderMarkdownInto(bubble, message.content || '').then(() => {
      if (attachmentHtml) bubble.insertAdjacentHTML('beforeend', attachmentHtml);
    });
  } else {
    bubble.innerHTML = escapeHtml(message.content || '') + attachmentHtml;
  }

  return { div, bubble };
}

function createStreamingMessage() {
  const div = document.createElement('div');
  div.className = 'message assistant';
  const roleDiv = document.createElement('div');
  roleDiv.className = 'role';
  roleDiv.textContent = 'assistant';
  const bubble = document.createElement('div');
  bubble.className = 'bubble streaming';
  div.appendChild(roleDiv);
  div.appendChild(bubble);
  messagesEl.appendChild(div);
  return { div, bubble };
}

// ── chat list / load ──────────────────────────────────────────────────────────

let _openDropdown = null;

function closeOpenDropdown() {
  if (_openDropdown) {
    _openDropdown.classList.remove('open');
    _openDropdown.previousElementSibling?.classList.remove('open');
    _openDropdown = null;
  }
}

document.addEventListener('click', (e) => {
  if (!e.target.closest('.chat-item')) closeOpenDropdown();
});

function startRename(chatId, titleEl, menuBtn, dropdown) {
  closeOpenDropdown();
  const current = titleEl.textContent;
  const input = document.createElement('input');
  input.className = 'chat-item-title-input';
  input.value = current;
  titleEl.replaceWith(input);
  menuBtn.style.display = 'none';
  input.focus();
  input.select();

  async function commit() {
    const newTitle = input.value.trim() || current;
    const fd = new FormData();
    fd.append('title', newTitle);
    await fetch(`/api/chats/${chatId}`, { method: 'PATCH', body: fd });
    await loadChats();
  }

  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); commit(); }
    if (e.key === 'Escape') { input.replaceWith(titleEl); menuBtn.style.display = ''; }
  });
  input.addEventListener('blur', commit);
}

async function deleteChat(chatId) {
  if (!confirm('이 채팅을 삭제할까요?')) return;
  await fetch(`/api/chats/${chatId}`, { method: 'DELETE' });
  if (currentChatId === chatId) {
    currentChatId = null;
    messagesEl.innerHTML = '';
  }
  await loadChats();
}

async function loadChats() {
  const res = await fetch('/api/chats');
  if (!res.ok) return;
  const data = await res.json();
  chatList.innerHTML = '';

  for (const chat of data.chats) {
    const item = document.createElement('div');
    item.className = 'chat-item' + (chat.id === currentChatId ? ' active' : '');

    const titleEl = document.createElement('span');
    titleEl.className = 'chat-item-title';
    titleEl.textContent = chat.title;
    titleEl.onclick = () => loadChat(chat.id);

    const menuBtn = document.createElement('button');
    menuBtn.className = 'chat-menu-btn';
    menuBtn.title = '옵션';
    menuBtn.textContent = '⋯';

    const dropdown = document.createElement('div');
    dropdown.className = 'chat-dropdown';

    const renameBtn = document.createElement('button');
    renameBtn.className = 'chat-dropdown-item';
    renameBtn.textContent = '이름 변경';
    renameBtn.onclick = (e) => {
      e.stopPropagation();
      startRename(chat.id, titleEl, menuBtn, dropdown);
    };

    const deleteBtn = document.createElement('button');
    deleteBtn.className = 'chat-dropdown-item danger';
    deleteBtn.textContent = '삭제';
    deleteBtn.onclick = (e) => {
      e.stopPropagation();
      closeOpenDropdown();
      deleteChat(chat.id);
    };

    dropdown.appendChild(renameBtn);
    dropdown.appendChild(deleteBtn);

    menuBtn.onclick = (e) => {
      e.stopPropagation();
      const isOpen = dropdown.classList.contains('open');
      closeOpenDropdown();
      if (!isOpen) {
        dropdown.classList.add('open');
        menuBtn.classList.add('open');
        _openDropdown = dropdown;
      }
    };

    item.appendChild(titleEl);
    item.appendChild(menuBtn);
    item.appendChild(dropdown);
    chatList.appendChild(item);
  }

  if (!currentChatId && data.chats.length) {
    await loadChat(data.chats[0].id);
  }
}

async function createChat() {
  const res = await fetch('/api/chats', { method: 'POST' });
  const data = await res.json();
  currentChatId = data.chat_id;
  messagesEl.innerHTML = '';
  await loadChats();
}

async function loadChat(chatId) {
  currentChatId = chatId;
  const res = await fetch(`/api/chats/${chatId}/messages`);
  if (!res.ok) return;
  const data = await res.json();
  messagesEl.innerHTML = '';
  for (const msg of data.messages) renderMessage(msg);
  await loadChats();
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

document.getElementById('new-chat').onclick = createChat;

// ── streaming submit ──────────────────────────────────────────────────────────

form.onsubmit = async (e) => {
  e.preventDefault();
  const question = questionEl.value.trim();
  if (!question) return;
  if (!currentChatId) await createChat();

  const fileList = Array.from(filesEl.files || []);
  renderMessage({
    role: 'user',
    content: question,
    attachments: fileList.map(f => ({ original_name: f.name, kind: 'upload' })),
  });
  questionEl.value = '';
  filesEl.value = '';
  setStatus('요청 처리 준비 중...');

  const formData = new FormData();
  formData.append('question', question);
  formData.append('show_thinking', 'false');
  const numPredict = document.getElementById('num-predict').value;
  if (numPredict) formData.append('num_predict', numPredict);
  for (const file of fileList) formData.append('files', file);

  const { div: streamDiv, bubble: streamBubble } = createStreamingMessage();
  let rawAccumulated = '';

  try {
    const response = await fetch(`/api/chats/${currentChatId}/messages/stream`, {
      method: 'POST',
      body: formData,
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({}));
      throw new Error(err.detail || 'Request failed');
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        let data;
        try { data = JSON.parse(line.slice(6)); } catch { continue; }

        if (data.type === 'status') {
          setStatus(data.text);

        } else if (data.type === 'chunk') {
          rawAccumulated += data.text;
          streamBubble.textContent = rawAccumulated;
          messagesEl.scrollTop = messagesEl.scrollHeight;

        } else if (data.type === 'done') {
          streamBubble.className = 'bubble';
          streamBubble.textContent = '';
          await renderMarkdownInto(streamBubble, data.answer || rawAccumulated);
          await loadChats();
          setStatus('');
          messagesEl.scrollTop = messagesEl.scrollHeight;

        } else if (data.type === 'error') {
          streamBubble.className = 'bubble';
          streamBubble.textContent = `오류: ${data.text}`;
          setStatus('');
        }
      }
    }
  } catch (err) {
    streamBubble.className = 'bubble';
    streamBubble.textContent = `오류: ${err.message}`;
    setStatus('');
  }

  messagesEl.scrollTop = messagesEl.scrollHeight;
};

// ── init ──────────────────────────────────────────────────────────────────────

loadChats().then(async () => {
  if (!currentChatId) await createChat();
});
