(() => {
  'use strict';

  const state = { catalog: null, filter: { type: 'all', id: '' }, query: '' };
  const $ = (selector) => document.querySelector(selector);
  const number = new Intl.NumberFormat('zh-Hant');
  const escapeHTML = (value = '') => String(value).replace(/[&<>'"]/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;'
  })[char]);
  const normalized = (value = '') => String(value).normalize('NFKC').toLowerCase().replace(/\s+/g, '');

  function categoryOf(book) {
    return state.catalog.categories.find((item) => item.id === book.category);
  }

  function subcategoryOf(book) {
    return categoryOf(book)?.subcategories.find((item) => item.id === book.subcategory);
  }

  function matchesFilter(book) {
    const { type, id } = state.filter;
    if (type === 'category' && book.category !== id) return false;
    if (type === 'subcategory' && book.subcategory !== id) return false;
    if (type === 'topic' && !book.topics.includes(id)) return false;
    if (!state.query) return true;
    const haystack = normalized([
      book.title, book.dynasty, book.author, book.commentator,
      categoryOf(book)?.name, subcategoryOf(book)?.name,
      book.description, ...(book.tags || []),
      ...(book.topics || []).map((topic) => state.catalog.topics.find((item) => item.id === topic)?.name)
    ].filter(Boolean).join(' '));
    return haystack.includes(normalized(state.query));
  }

  function bookCard(book, index) {
    const category = categoryOf(book);
    const subcategory = subcategoryOf(book);
    const featured = book.featured && index === 0;
    const stats = book.stats || {};
    const sectionLabel = stats.sectionLabel || '章節';
    return `<article class="book-card${featured ? ' featured' : ''}">
      <a class="book-cover" href="reader.html?book=${encodeURIComponent(book.id)}" aria-label="閱讀${escapeHTML(book.title)}">
        <span class="cover-category">${escapeHTML(category?.name || '')} · ${escapeHTML(subcategory?.name || '')}</span>
        <span class="cover-glyph" aria-hidden="true">${escapeHTML(book.coverGlyph || book.title.slice(0, 1))}</span>
        <span class="cover-title">${escapeHTML(book.dynasty)} · ${escapeHTML(book.author)} 撰</span>
      </a>
      <div class="book-card-content">
        <p class="card-eyebrow">${escapeHTML(category?.name || '')} / ${escapeHTML(subcategory?.name || '')}</p>
        <h3><a href="reader.html?book=${encodeURIComponent(book.id)}">${escapeHTML(book.title)}</a></h3>
        <p class="book-byline">${escapeHTML(book.dynasty)} · ${escapeHTML(book.author)} 撰${book.commentator ? `　${escapeHTML(book.commentatorDynasty ? book.commentatorDynasty + ' · ' : '')}${escapeHTML(book.commentator)} 注` : ''}</p>
        <p class="book-description">${escapeHTML(featured ? book.longDescription : book.description)}</p>
        <div class="book-tags">${(book.tags || []).map((tag) => `<span class="book-tag">${escapeHTML(tag)}</span>`).join('')}</div>
        <div class="book-card-footer">
          <div class="book-numbers">
            <span><b>${number.format(stats.volumes || 0)}</b>卷</span>
            <span><b>${number.format(stats.sections || 0)}</b>${escapeHTML(sectionLabel)}</span>
            ${stats.entries ? `<span><b>${number.format(stats.entries)}</b>${escapeHTML(stats.entryLabel || '條目')}</span>` : ''}
            ${stats.commentaries ? `<span><b>${number.format(stats.commentaries)}</b>注條</span>` : ''}
          </div>
          <a class="read-link" href="reader.html?book=${encodeURIComponent(book.id)}">展卷閱讀 <span aria-hidden="true">→</span></a>
        </div>
      </div>
    </article>`;
  }

  function renderBooks() {
    const books = state.catalog.books.filter(matchesFilter);
    const grid = $('#book-grid');
    if (!books.length) {
      grid.innerHTML = '<div class="empty-catalog"><strong>未找到相應典籍</strong>請更換關鍵詞，或清除門類篩選後再試。</div>';
    } else {
      grid.innerHTML = books.map(bookCard).join('');
    }
    $('#catalog-count').textContent = books.length === state.catalog.books.length
      ? `現藏 ${number.format(books.length)} 部典籍`
      : `篩得 ${number.format(books.length)} / ${number.format(state.catalog.books.length)} 部`;
    renderFilters();
  }

  function renderFilters() {
    const filters = [{ id: '', name: '全部', count: state.catalog.books.length, type: 'all' }];
    for (const category of state.catalog.categories) {
      filters.push({
        id: category.id,
        name: category.name,
        count: state.catalog.books.filter((book) => book.category === category.id).length,
        type: 'category'
      });
    }
    $('#filter-row').innerHTML = filters.map((filter) => {
      const active = state.filter.type === filter.type && state.filter.id === filter.id;
      return `<button class="filter-chip${active ? ' active' : ''}" type="button" data-filter-type="${filter.type}" data-filter-id="${filter.id}" aria-pressed="${active}">${escapeHTML(filter.name)}<span>${filter.count}</span></button>`;
    }).join('');

    for (const button of document.querySelectorAll('.topic-button')) {
      const active = state.filter.type === 'topic' && state.filter.id === button.dataset.topic;
      button.classList.toggle('active', active);
      button.setAttribute('aria-pressed', String(active));
    }
  }

  function renderTaxonomy() {
    $('#category-grid').innerHTML = state.catalog.categories.map((category, index) => {
      const count = state.catalog.books.filter((book) => book.category === category.id).length;
      const subs = category.subcategories.map((sub) => {
        const subCount = state.catalog.books.filter((book) => book.subcategory === sub.id).length;
        return `<li class="${subCount ? 'has-books' : ''}"><button type="button" data-subcategory="${escapeHTML(sub.id)}" title="篩選${escapeHTML(category.name)}${escapeHTML(sub.name)}">${escapeHTML(sub.name)}${subCount ? ` ${subCount}` : ''}</button></li>`;
      }).join('');
      return `<article class="category-card">
        <span class="category-index">${String(index + 1).padStart(2, '0')} / 05</span>
        <span class="category-count">${count} 部</span>
        <h3>${escapeHTML(category.name)}</h3>
        <p class="category-description">${escapeHTML(category.description)}</p>
        <ul class="subcategory-list">${subs}</ul>
      </article>`;
    }).join('');

    $('#topic-list').innerHTML = state.catalog.topics.map((topic) => {
      const count = state.catalog.books.filter((book) => book.topics.includes(topic.id)).length;
      return `<button class="topic-button" type="button" data-topic="${escapeHTML(topic.id)}" aria-pressed="false" title="${escapeHTML(topic.description)}">${escapeHTML(topic.name)}<span>${count}</span></button>`;
    }).join('');
  }

  function selectFilter(type, id, scroll = false) {
    state.filter = { type, id };
    renderBooks();
    if (scroll) $('#collection').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function bindEvents() {
    $('#catalog-search').addEventListener('input', (event) => {
      state.query = event.target.value.trim();
      renderBooks();
    });
    $('#filter-row').addEventListener('click', (event) => {
      const button = event.target.closest('[data-filter-type]');
      if (button) selectFilter(button.dataset.filterType, button.dataset.filterId);
    });
    $('#category-grid').addEventListener('click', (event) => {
      const button = event.target.closest('[data-subcategory]');
      if (button) selectFilter('subcategory', button.dataset.subcategory, true);
    });
    $('#topic-list').addEventListener('click', (event) => {
      const button = event.target.closest('[data-topic]');
      if (!button) return;
      const active = state.filter.type === 'topic' && state.filter.id === button.dataset.topic;
      selectFilter(active ? 'all' : 'topic', active ? '' : button.dataset.topic, true);
    });
    document.addEventListener('keydown', (event) => {
      const input = $('#catalog-search');
      if (event.key === '/' && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) {
        event.preventDefault();
        input.focus();
        $('#collection').scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
      if (event.key === 'Escape' && document.activeElement === input) {
        input.value = '';
        state.query = '';
        renderBooks();
        input.blur();
      }
    });
  }

  async function init() {
    try {
      const response = await fetch('data/catalog.json');
      if (!response.ok) throw new Error(`書目載入失敗（${response.status}）`);
      state.catalog = await response.json();
      const books = state.catalog.books;
      $('#stat-books').textContent = number.format(books.length);
      $('#stat-volumes').textContent = number.format(books.reduce((sum, book) => sum + (book.stats?.volumes || 0), 0));
      $('#stat-entries').textContent = number.format(books.reduce((sum, book) => sum + (book.stats?.entries || 0), 0));
      renderTaxonomy();
      renderBooks();
      bindEvents();
      document.documentElement.dataset.ready = 'true';
    } catch (error) {
      console.error(error);
      $('#catalog-count').textContent = '書目暫未載入';
      $('#book-grid').innerHTML = `<div class="empty-catalog"><strong>館藏目錄載入失敗</strong><p>${escapeHTML(error.message)}</p><a class="text-link" href="reader.html?book=shuowen">直接閱讀《說文解字》 →</a></div>`;
    }
  }

  init();
})();
