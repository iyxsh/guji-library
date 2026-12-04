(() => {
  'use strict';

  const params = new URLSearchParams(location.search);
  const state = {
    bookId: params.get('book') || 'shuowen',
    catalog: null,
    book: null,
    frontmatter: null,
    volumes: new Map(),
    current: null,
    searchActive: false,
    searchQuery: '',
    searchToken: 0,
    searchIndexPromise: null,
    searchDocuments: null,
    searchResults: [],
    searchShown: 0,
    savedScroll: 0,
    notesOpen: false,
    fontSize: 18
  };

  const $ = (selector) => document.querySelector(selector);
  const main = $('#reader-main');
  const content = $('#reader-content');
  const status = $('#reader-status');
  const searchInput = $('#reader-search');
  const number = new Intl.NumberFormat('zh-Hant');
  const escapeHTML = (value = '') => String(value).replace(/[&<>'"]/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;'
  })[char]);
  const normalized = (value = '') => String(value).normalize('NFKD').toLowerCase()
    .replace(/\p{M}/gu, '').replace(/\s+/g, '');

  async function fetchJSON(url) {
    const response = await fetch(url);
    if (!response.ok) throw new Error(`無法載入 ${url}（${response.status}）`);
    return response.json();
  }

  function categoryOf(book) {
    return state.catalog.categories.find((item) => item.id === book.category);
  }

  function subcategoryOf(book) {
    return categoryOf(book)?.subcategories.find((item) => item.id === book.subcategory);
  }

  function readingURL(current = state.current) {
    const query = new URLSearchParams({ book: state.bookId });
    if (current.type === 'front') query.set('front', current.id);
    if (current.type === 'volume') {
      query.set('volume', current.id);
      if (current.target?.entry) query.set('entry', current.target.entry);
      if (current.target?.section) query.set('section', current.target.section);
    }
    return `reader.html?${query}`;
  }

  function updateHistory(mode) {
    const url = readingURL();
    if (mode === 'push') history.pushState(state.current, '', url);
    if (mode === 'replace') history.replaceState(state.current, '', url);
  }

  function setTitle(suffix = '') {
    document.title = `${state.book.title}${suffix ? ` · ${suffix}` : ''} · 稽古文庫`;
  }

  function closeSidebar() {
    document.body.classList.remove('sidebar-open');
    $('#toc-toggle').setAttribute('aria-expanded', 'false');
  }

  function updateTOC() {
    for (const element of document.querySelectorAll('#reader-toc [data-front], #reader-toc [data-volume]')) {
      const active = state.current && (
        (state.current.type === 'front' && element.dataset.front === state.current.id) ||
        (state.current.type === 'volume' && element.dataset.volume === state.current.id &&
          (element.dataset.section || '') === (state.current.target?.section || '') &&
          !element.dataset.entry)
      );
      element.classList.toggle('active', Boolean(active));
      if (active) element.setAttribute('aria-current', 'location');
      else element.removeAttribute('aria-current');
    }
    if (state.current?.type === 'volume') {
      const details = document.querySelector(`[data-volume-details="${CSS.escape(state.current.id)}"]`);
      if (details) details.open = true;
    }
  }

  function renderTOC() {
    const front = state.frontmatter.sections.map((section) =>
      `<button class="toc-link" type="button" data-front="${escapeHTML(section.id)}">${escapeHTML(section.navTitle || section.title)}</button>`
    ).join('');
    const sectionLabel = state.book.sectionLabel || '章';
    const volumes = state.book.volumes.map((volume) => {
      const links = volume.sections.map((section) =>
        `<button class="toc-link" type="button" data-volume="${escapeHTML(volume.id)}" data-section="${escapeHTML(section.id)}">${section.glyph ? `<span class="toc-glyph">${escapeHTML(section.glyph)}</span>` : ''}<span>${escapeHTML(section.title)}</span></button>`
      ).join('');
      return `<details class="toc-volume" data-volume-details="${escapeHTML(volume.id)}">
        <summary>${escapeHTML(volume.title)}<span class="volume-count">${volume.sections.length} ${escapeHTML(sectionLabel)}</span></summary>
        <div class="toc-volume-sections">
          <button class="toc-link" type="button" data-volume="${escapeHTML(volume.id)}">卷首 · 閱讀全卷</button>
          ${links}
        </div>
      </details>`;
    }).join('');
    $('#reader-toc').innerHTML = `<div class="toc-frontmatter"><span class="toc-label">卷前</span>${front}</div><span class="toc-label">正文卷次</span>${volumes}`;
  }

  function masthead() {
    const book = state.book;
    const category = categoryOf(book);
    const subcategory = subcategoryOf(book);
    return `<header class="book-masthead" data-glyph="${escapeHTML(book.coverGlyph || book.title[0])}">
      <p class="masthead-category">${escapeHTML(category?.name || '')} · ${escapeHTML(subcategory?.name || '')}</p>
      <h1>${escapeHTML(book.title)}</h1>
      <p class="masthead-byline">${escapeHTML(book.dynasty)} · ${escapeHTML(book.author)} 撰${book.commentator ? `　${escapeHTML(book.commentatorDynasty ? book.commentatorDynasty + ' · ' : '')}${escapeHTML(book.commentator)} 注` : ''}</p>
      <p class="masthead-description">${escapeHTML(book.longDescription || book.description)}</p>
      <div class="masthead-actions">
        <button class="button button-primary" type="button" data-volume="${escapeHTML(book.volumes[0].id)}">從${escapeHTML(book.volumes[0].title)}讀起 <span aria-hidden="true">→</span></button>
        <button class="text-link" type="button" data-open-info>版本與下載</button>
      </div>
    </header>`;
  }

  function updateNotesButton() {
    const button = $('#notes-toggle');
    button.textContent = state.notesOpen ? '折疊注疏' : '展開注疏';
    button.setAttribute('aria-pressed', String(state.notesOpen));
    button.disabled = !content.querySelector('.commentary');
    button.style.opacity = button.disabled ? '.35' : '';
  }

  async function navigateFront(id, { history: historyMode = 'push', scrollTop = 0 } = {}) {
    const section = state.frontmatter.sections.find((item) => item.id === id) || state.frontmatter.sections[0];
    state.current = { type: 'front', id: section.id, target: null };
    state.searchActive = false;
    content.innerHTML = `${masthead()}<section class="frontmatter-section" id="front-${escapeHTML(section.id)}">${section.html}</section>`;
    $('#volume-pager').hidden = true;
    status.textContent = '';
    setTitle(section.navTitle || section.title);
    updateTOC();
    updateNotesButton();
    updateHistory(historyMode);
    main.scrollTop = scrollTop;
  }

  function renderParagraphs(paragraphs = [], className = 'section-paragraphs') {
    if (!paragraphs.length) return '';
    return `<div class="${className}">${paragraphs.map((text) => `<p>${escapeHTML(text)}</p>`).join('')}</div>`;
  }

  function renderEntry(entry) {
    const dictionary = state.book.layout === 'dictionary';
    const meta = (entry.meta || []).map((item) => `<span class="meta-chip ${escapeHTML(item.kind || '')}">${escapeHTML(item.text)}</span>`).join('');
    const variants = entry.variants?.length ? `<div class="variants"><span class="variant-label">重文</span>${entry.variants.map((item) => `<span class="variant-item"><b>${escapeHTML(item.glyph)}</b>${escapeHTML(item.text)}</span>`).join('')}</div>` : '';
    const notes = (entry.notes || []).map((note) => `<p class="entry-note ${escapeHTML(note.kind || '')}">${escapeHTML(note.text)}</p>`).join('');
    const commentary = entry.commentary?.length ? `<details class="commentary"${state.notesOpen ? ' open' : ''}>
      <summary>${escapeHTML(state.book.commentaryTitle || '注疏對讀')}（${entry.commentary.length} 段）</summary>
      <div class="commentary-body">${entry.commentary.map((item) => `<div class="commentary-item"><span class="commentary-source">${escapeHTML(item.source)}</span><span class="commentary-text">${escapeHTML(item.text)}</span></div>`).join('')}</div>
    </details>` : '';
    const title = `<span class="entry-title">${escapeHTML(entry.title)}</span>`;
    return `<article class="entry${dictionary ? '' : ' prose-entry'}${state.book.presentation === 'poetry' ? ' poetry-entry' : ''}" id="${escapeHTML(entry.id)}">
      ${dictionary ? `<div class="entry-heading">${title}</div>` : ''}
      <div class="entry-body">${dictionary ? '' : title}${meta ? `<div class="entry-meta">${meta}</div>` : ''}${renderParagraphs(entry.paragraphs, 'entry-paragraphs')}${variants}${notes}${commentary}</div>
    </article>`;
  }

  function renderVolume(volume) {
    const sectionLabel = state.book.sectionLabel || '章';
    const entryLabel = state.book.entryLabel || '條';
    const entryCount = volume.sections.reduce((sum, section) => sum + (section.entries?.length || 0), 0);
    const sections = volume.sections.map((section) => `<section class="text-section" id="${escapeHTML(section.id)}">
      <div class="text-section-heading">${section.glyph ? `<span class="section-glyph">${escapeHTML(section.glyph)}</span>` : ''}<h2>${escapeHTML(section.title)}</h2><span class="section-count">${section.entries?.length ? `${number.format(section.entries.length)} ${escapeHTML(entryLabel)}` : ''}</span></div>
      ${renderParagraphs(section.paragraphs)}
      ${(section.entries || []).map(renderEntry).join('')}
    </section>`).join('');
    return `<header class="volume-heading"><p class="kicker">${escapeHTML(state.book.title)} · 正文</p><h1>${escapeHTML(volume.title)}</h1><p>${volume.sections.length} ${escapeHTML(sectionLabel)} · ${number.format(entryCount)} ${escapeHTML(entryLabel)}${volume.description ? `　${escapeHTML(volume.description)}` : ''}</p></header>${sections}`;
  }

  function renderPager(volumeId) {
    const index = state.book.volumes.findIndex((item) => item.id === volumeId);
    const previous = state.book.volumes[index - 1];
    const next = state.book.volumes[index + 1];
    const pager = $('#volume-pager');
    if (!previous && !next) {
      pager.hidden = true;
      return;
    }
    pager.innerHTML = `${previous ? `<button class="pager-link" type="button" data-volume="${escapeHTML(previous.id)}"><span>上一卷</span><strong>← ${escapeHTML(previous.title)}</strong></button>` : '<span></span>'}${next ? `<button class="pager-link next" type="button" data-volume="${escapeHTML(next.id)}"><span>下一卷</span><strong>${escapeHTML(next.title)} →</strong></button>` : ''}`;
    pager.hidden = false;
  }

  function scrollToTarget(target) {
    if (!target) return false;
    const id = target.entry || target.section;
    const element = document.getElementById(id);
    if (!element) return false;
    const top = element.getBoundingClientRect().top - main.getBoundingClientRect().top + main.scrollTop - 20;
    main.scrollTop = top;
    element.classList.add('deep-linked');
    setTimeout(() => element.classList.remove('deep-linked'), 2400);
    return true;
  }

  async function navigateVolume(id, { target = null, history: historyMode = 'push', scrollTop = 0 } = {}) {
    const descriptor = state.book.volumes.find((item) => item.id === id);
    if (!descriptor) throw new Error(`找不到卷次：${id}`);
    status.textContent = '正在載入本卷…';
    const volume = state.volumes.get(id) || await fetchJSON(descriptor.file);
    state.volumes.set(id, volume);
    state.current = { type: 'volume', id, target };
    state.searchActive = false;
    content.innerHTML = renderVolume(volume);
    renderPager(id);
    status.textContent = '';
    setTitle(volume.title);
    updateTOC();
    updateNotesButton();
    updateHistory(historyMode);
    if (!scrollToTarget(target)) main.scrollTop = scrollTop;
  }

  function renderInfo() {
    const book = state.book;
    const category = categoryOf(book);
    const subcategory = subcategoryOf(book);
    $('#book-info-content').innerHTML = `<p class="kicker">BOOK INFORMATION</p><h2>${escapeHTML(book.title)}</h2>
      <p class="info-byline">${escapeHTML(book.dynasty)} · ${escapeHTML(book.author)} 撰${book.commentator ? `　${escapeHTML(book.commentator)} 注` : ''}</p>
      <p class="info-description">${escapeHTML(book.longDescription || book.description)}</p>
      <dl class="info-list">
        <div><dt>部類</dt><dd>${escapeHTML(category?.name || '')} · ${escapeHTML(subcategory?.name || '')}</dd></div>
        <div><dt>版本</dt><dd>${escapeHTML(book.edition || '見本書整理說明')}</dd></div>
        <div><dt>規模</dt><dd>${number.format(book.stats.volumes)} 卷 · ${number.format(book.stats.sections)} ${escapeHTML(book.stats.sectionLabel || '章')} · ${number.format(book.stats.entries)} 條目</dd></div>
        <div><dt>整理說明</dt><dd>${escapeHTML(book.sourceNote || '文本以本書校記為準。')}</dd></div>
      </dl>
      <div class="download-list">${(book.downloads || []).map((item) => `<a class="download-link" href="${escapeHTML(item.file)}" download>${escapeHTML(item.label)}<span>${escapeHTML(item.format)} ↓</span></a>`).join('')}</div>`;
  }

  function openInfo() {
    renderInfo();
    const dialog = $('#book-info');
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
  }

  function makeSnippet(document, query) {
    const text = document.text.replace(/\s+/g, ' ');
    const rawQuery = query.trim();
    const index = rawQuery ? text.toLowerCase().indexOf(rawQuery.toLowerCase()) : -1;
    const start = index > 35 ? index - 35 : 0;
    const snippet = `${start ? '…' : ''}${text.slice(start, start + 135)}${start + 135 < text.length ? '…' : ''}`;
    if (index < 0 || !rawQuery) return escapeHTML(snippet);
    const localIndex = snippet.toLowerCase().indexOf(rawQuery.toLowerCase());
    if (localIndex < 0) return escapeHTML(snippet);
    return `${escapeHTML(snippet.slice(0, localIndex))}<mark>${escapeHTML(snippet.slice(localIndex, localIndex + rawQuery.length))}</mark>${escapeHTML(snippet.slice(localIndex + rawQuery.length))}`;
  }

  function renderSearchResults() {
    const total = state.searchResults.length;
    const shown = state.searchResults.slice(0, state.searchShown);
    content.innerHTML = `<header class="search-heading"><h1>書內檢索</h1><p>「${escapeHTML(state.searchQuery)}」共檢得 ${number.format(total)} 條${total > shown.length ? `，先列 ${number.format(shown.length)} 條` : ''}</p></header>
      ${shown.length ? shown.map((document) => `<a class="search-result" href="reader.html?book=${encodeURIComponent(state.bookId)}&volume=${encodeURIComponent(document.volume)}&entry=${encodeURIComponent(document.id)}" data-volume="${escapeHTML(document.volume)}" data-entry="${escapeHTML(document.id)}">
        <div class="result-top"><strong class="result-title">${escapeHTML(document.title)}</strong><span class="result-location">${escapeHTML(document.location)}</span><span class="result-pinyin">${escapeHTML(document.pinyin)}</span></div>
        <p class="result-snippet">${makeSnippet(document, state.searchQuery)}</p>
      </a>`).join('') : '<div class="empty-catalog"><strong>書中未見此詞</strong>可嘗試縮短關鍵詞，或改用字頭、部首、拼音檢索。</div>'}
      ${total > shown.length ? '<button class="more-results" type="button" data-more-results>再顯示 50 條</button>' : ''}`;
    $('#volume-pager').hidden = true;
    updateNotesButton();
    status.textContent = '';
  }

  async function ensureSearchIndex() {
    if (state.searchDocuments) return state.searchDocuments;
    if (!state.searchIndexPromise) {
      state.searchIndexPromise = fetchJSON(state.book.searchIndex).then((index) => {
        state.searchDocuments = index.entries.map((row, order) => {
          const document = { id: row[0], volume: row[1], section: row[2], title: row[3], pinyin: row[4], location: row[5], text: row[6], order };
          document.normalized = normalized([document.title, document.pinyin, document.location, document.text].join(' '));
          return document;
        });
        return state.searchDocuments;
      }).catch((error) => {
        state.searchIndexPromise = null;
        throw error;
      });
    }
    return state.searchIndexPromise;
  }

  async function runSearch(query) {
    const token = ++state.searchToken;
    state.searchQuery = query;
    state.searchActive = true;
    status.textContent = state.searchDocuments ? '正在檢索…' : '首次檢索正在載入索引，之後即可即時查閱…';
    content.innerHTML = '<div class="reader-loading"><span class="loading-mark">檢</span><p>正在檢索全書…</p></div>';
    $('#volume-pager').hidden = true;
    try {
      const documents = await ensureSearchIndex();
      if (token !== state.searchToken) return;
      const terms = query.split(/\s+/).map(normalized).filter(Boolean);
      const exact = normalized(query);
      state.searchResults = documents.filter((document) => terms.every((term) => document.normalized.includes(term))).map((document) => {
        const title = normalized(document.title);
        const pinyin = normalized(document.pinyin);
        document.score = title === exact ? 100 : title.includes(exact) ? 60 : pinyin.includes(exact) ? 30 : 1;
        return document;
      }).sort((a, b) => b.score - a.score || a.order - b.order);
      state.searchShown = 50;
      renderSearchResults();
      setTitle(`檢索：${query}`);
    } catch (error) {
      if (token !== state.searchToken) return;
      status.textContent = '';
      content.innerHTML = `<div class="reader-error"><h1>檢索暫不可用</h1><p>${escapeHTML(error.message)}</p><button class="button button-primary" type="button" data-retry-search>重新檢索</button></div>`;
    }
  }

  function clearSearch({ restore = true } = {}) {
    state.searchToken++;
    state.searchActive = false;
    state.searchQuery = '';
    searchInput.value = '';
    $('#search-clear').hidden = true;
    if (restore && state.current) {
      const options = { history: 'none', scrollTop: state.savedScroll, target: state.current.target };
      if (state.current.type === 'front') navigateFront(state.current.id, options);
      else navigateVolume(state.current.id, options);
    }
  }

  function renderError(error) {
    console.error(error);
    status.textContent = '';
    content.innerHTML = `<div class="reader-error"><h1>暫時無法展卷</h1><p>${escapeHTML(error.message)}</p><p>請確認通過 HTTP 服務訪問網站，而非直接雙擊本地文件。</p><a class="button button-primary" href="index.html">返回館藏首頁</a> <a class="text-link" href="downloads/shuowen/shuowen.html">下載離閱讀版</a></div>`;
  }

  async function openLocation({ history: historyMode = 'replace' } = {}) {
    const locationParams = new URLSearchParams(location.search);
    const volume = locationParams.get('volume');
    const front = locationParams.get('front');
    if (volume) {
      await navigateVolume(volume, {
        target: { entry: locationParams.get('entry'), section: locationParams.get('section') },
        history: historyMode
      });
    } else {
      await navigateFront(front || state.frontmatter.sections[0].id, { history: historyMode });
    }
    const query = locationParams.get('q');
    if (query) {
      searchInput.value = query;
      $('#search-clear').hidden = false;
      runSearch(query);
    }
  }

  function bindEvents() {
    $('#reader-toc').addEventListener('click', (event) => {
      const front = event.target.closest('[data-front]');
      const volume = event.target.closest('[data-volume]');
      if (front) {
        clearSearch({ restore: false });
        navigateFront(front.dataset.front);
        closeSidebar();
      } else if (volume) {
        clearSearch({ restore: false });
        navigateVolume(volume.dataset.volume, { target: { section: volume.dataset.section || null } });
        closeSidebar();
      }
    });

    content.addEventListener('click', (event) => {
      const volume = event.target.closest('[data-volume]');
      if (volume) {
        event.preventDefault();
        clearSearch({ restore: false });
        navigateVolume(volume.dataset.volume, { target: { entry: volume.dataset.entry || null, section: volume.dataset.section || null } });
        return;
      }
      if (event.target.closest('[data-open-info]')) openInfo();
      if (event.target.closest('[data-more-results]')) {
        state.searchShown += 50;
        renderSearchResults();
      }
      if (event.target.closest('[data-retry-search]')) runSearch(state.searchQuery);
    });

    $('#volume-pager').addEventListener('click', (event) => {
      const button = event.target.closest('[data-volume]');
      if (button) navigateVolume(button.dataset.volume);
    });

    let searchTimer;
    searchInput.addEventListener('input', () => {
      clearTimeout(searchTimer);
      const query = searchInput.value.trim();
      $('#search-clear').hidden = !query;
      if (!query) {
        clearSearch({ restore: false });
        if (state.current) {
          const options = { history: 'none', scrollTop: state.savedScroll, target: state.current.target };
          state.current.type === 'front' ? navigateFront(state.current.id, options) : navigateVolume(state.current.id, options);
        }
        return;
      }
      if (!state.searchActive) state.savedScroll = main.scrollTop;
      searchTimer = setTimeout(() => runSearch(query), 180);
    });
    $('#search-clear').addEventListener('click', () => clearSearch());

    $('#toc-toggle').addEventListener('click', () => {
      const open = document.body.classList.toggle('sidebar-open');
      $('#toc-toggle').setAttribute('aria-expanded', String(open));
    });
    $('#toc-close').addEventListener('click', closeSidebar);
    $('#sidebar-backdrop').addEventListener('click', closeSidebar);
    $('#info-open').addEventListener('click', openInfo);
    $('#info-close').addEventListener('click', () => $('#book-info').close());
    $('#book-info').addEventListener('click', (event) => {
      if (event.target === $('#book-info')) $('#book-info').close();
    });

    function setFontSize(size) {
      state.fontSize = Math.max(16, Math.min(24, size));
      document.body.style.setProperty('--reader-font-size', `${state.fontSize}px`);
      try { localStorage.setItem('guji-reader-font-size', String(state.fontSize)); } catch (_) { /* Storage is optional. */ }
    }
    $('#font-decrease').addEventListener('click', () => setFontSize(state.fontSize - 1));
    $('#font-increase').addEventListener('click', () => setFontSize(state.fontSize + 1));
    try {
      const savedSize = Number(localStorage.getItem('guji-reader-font-size'));
      if (savedSize) setFontSize(savedSize);
    } catch (_) { /* Storage is optional. */ }

    $('#notes-toggle').addEventListener('click', () => {
      state.notesOpen = !state.notesOpen;
      for (const details of content.querySelectorAll('.commentary')) details.open = state.notesOpen;
      updateNotesButton();
    });

    document.addEventListener('keydown', (event) => {
      if (event.key === '/' && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) {
        event.preventDefault();
        searchInput.focus();
      }
      if (event.key === 'Escape') {
        if (document.body.classList.contains('sidebar-open')) closeSidebar();
        else if (document.activeElement === searchInput && searchInput.value) clearSearch();
      }
    });

    window.addEventListener('popstate', () => {
      clearSearch({ restore: false });
      openLocation({ history: 'none' }).catch(renderError);
    });
  }

  async function init() {
    try {
      state.catalog = await fetchJSON('data/catalog.json');
      const summary = state.catalog.books.find((book) => book.id === state.bookId);
      if (!summary) throw new Error(`書目中沒有「${state.bookId}」。`);
      const manifest = await fetchJSON(summary.manifest);
      const frontmatter = await fetchJSON(manifest.frontmatter);
      state.book = { ...summary, ...manifest };
      state.frontmatter = frontmatter;
      if (!state.book.volumes.length) throw new Error('本書尚未配置正文卷次。');
      $('#header-book-title').textContent = state.book.title;
      $('#header-book-title').href = `reader.html?book=${encodeURIComponent(state.bookId)}`;
      searchInput.placeholder = state.book.layout === 'dictionary' ? '書內檢索：字頭、拼音、部首、釋文或注文' : '書內檢索：章名、原文或注文';
      renderTOC();
      bindEvents();
      await openLocation();
      document.documentElement.dataset.ready = 'true';
    } catch (error) {
      renderError(error);
    }
  }

  init();
})();
