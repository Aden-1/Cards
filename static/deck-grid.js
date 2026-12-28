(function () {
  'use strict';

  const grid = document.querySelector('[data-deck-grid]');
  if (!grid) return;

  const defaultPagination = document.querySelector('[data-deck-grid-pagination="default"]');
  const desktopPagination = document.querySelector('[data-deck-grid-pagination="desktop"]');
  if (!defaultPagination || !desktopPagination ||
      typeof window.fetch !== 'function' || typeof window.DOMParser !== 'function') {
    return;
  }

  // Only large screens get two columns of ten rows (twenty cards). Phones keep
  // the server's ten-card page and never make an extra request.
  const desktopQuery = typeof window.matchMedia === 'function'
    ? window.matchMedia('(min-width: 992px)')
    : null;
  if (!desktopQuery) return;

  const desktopPageSize = Number(grid.dataset.desktopPageSize) || 20;
  const serverPageSize = Number(grid.dataset.serverPageSize) || 10;
  const totalCards = Number(grid.dataset.totalCards) || 0;
  const requestedPage = Math.max(1, Number(grid.dataset.serverPage) || 1);
  const explicitPageSize = grid.dataset.explicitPageSize === 'true';

  function cardItems(container) {
    return Array.from(container.children).filter(
      child => child.classList.contains('card-editor-item')
    );
  }

  function cloneNodes(nodes) {
    return nodes.map(node => document.importNode(node, true));
  }

  function capturePagination(container) {
    return cloneNodes(Array.from(container.childNodes));
  }

  // Capture the server view before JS changes anything so mobile can restore
  // the original ten cards and clean/shared URLs stay untouched.
  const initialItems = cloneNodes(cardItems(grid));
  const initialDefaultControls = capturePagination(defaultPagination);
  const initialDesktopControls = capturePagination(desktopPagination);
  const prefetchTemplate = document.querySelector('template[data-deck-grid-desktop-extra]');

  // In-memory only: avoids refetching previous pages without storing share
  // tokens in browser storage.
  const cache = new Map();
  let desktopLoading = false;
  let mobileLoading = false;
  let desktopMode = false;
  let currentDesktopPage = requestedPage;

  function enhanceRichText() {
    if (window.cardsApp && typeof window.cardsApp.enhanceRichText === 'function') {
      window.cardsApp.enhanceRichText(grid);
    }
  }

  function renderDesktop(entry) {
    grid.replaceChildren(...cloneNodes(entry.items));
    desktopPagination.replaceChildren(...cloneNodes(entry.controls));
    defaultPagination.hidden = true;
    desktopPagination.hidden = false;
    enhanceRichText();
  }

  function renderMobile(entry) {
    // Phones show at most one ten-card page and use the normal links.
    grid.replaceChildren(...cloneNodes(entry.items.slice(0, serverPageSize)));
    defaultPagination.replaceChildren(...cloneNodes(entry.controls));
    defaultPagination.hidden = false;
    desktopPagination.hidden = true;
    enhanceRichText();
  }

  // Respect an explicit page_size deep link. Twenty is already complete on
  // the server; smaller sizes stay on the normal ten-card pagination.
  if (explicitPageSize) {
    if (serverPageSize === desktopPageSize && desktopQuery.matches) {
      renderDesktop({ items: initialItems, controls: initialDesktopControls });
    }
    return;
  }

  function desktopPageUrl(page, baseHref) {
    // Reuse the current URL so shared /s/<token> paths and query params stay intact.
    const url = new URL(baseHref || window.location.href);
    url.searchParams.set('page', String(page));
    url.searchParams.set('page_size', String(desktopPageSize));
    return url;
  }

  function desktopPageFromUrl(url) {
    if (url.origin !== window.location.origin ||
        url.pathname !== window.location.pathname) return null;
    const size = url.searchParams.get('page_size');
    if (size !== null && size !== String(desktopPageSize)) return null;
    return Math.max(1, Number(url.searchParams.get('page')) || 1);
  }

  async function fetchDocument(url) {
    // Keep token links same-origin and out of referrers and browser caches.
    const response = await fetch(url.href, {
      headers: { Accept: 'text/html' },
      credentials: 'same-origin',
      cache: 'no-store',
      referrerPolicy: 'no-referrer'
    });
    if (!response.ok) throw new Error('Unable to load more cards.');
    const finalUrl = new URL(response.url || url.href, window.location.href);
    if (finalUrl.origin !== window.location.origin) throw new Error('Unexpected response origin.');
    return new DOMParser().parseFromString(await response.text(), 'text/html');
  }

  async function fetchDesktopEntry(url) {
    const doc = await fetchDocument(url);
    const nextGrid = doc.querySelector('[data-deck-grid]');
    const nextPagination = doc.querySelector('[data-deck-grid-pagination="desktop"]');
    if (!nextGrid || !nextPagination) throw new Error('Unable to read the next card page.');
    return {
      items: cloneNodes(cardItems(nextGrid)),
      controls: capturePagination(nextPagination)
    };
  }

  async function fetchMobileEntry(url) {
    const doc = await fetchDocument(url);
    const nextGrid = doc.querySelector('[data-deck-grid]');
    const nextPagination = doc.querySelector('[data-deck-grid-pagination="default"]');
    if (!nextGrid || !nextPagination) throw new Error('Unable to read the card page.');
    return {
      items: cloneNodes(cardItems(nextGrid)),
      controls: capturePagination(nextPagination)
    };
  }

  function buildFirstPageEntry() {
    const items = cloneNodes(initialItems);
    if (prefetchTemplate && prefetchTemplate.content) {
      const extra = cardItems(prefetchTemplate.content);
      if (extra.length) items.push(...cloneNodes(extra));
    }
    return {
      items: items.slice(0, desktopPageSize),
      controls: cloneNodes(initialDesktopControls)
    };
  }

  async function loadDesktopPage(page, url, historyMode) {
    if (desktopLoading) return;
    desktopLoading = true;
    grid.setAttribute('aria-busy', 'true');
    try {
      let entry = cache.get(page);
      if (!entry) {
        entry = await fetchDesktopEntry(url);
        cache.set(page, entry);
      }
      if (!desktopMode) return;
      renderDesktop(entry);
      currentDesktopPage = page;
      if (historyMode === 'push') {
        history.pushState({ deckGridPage: page }, '', url.href);
      } else if (historyMode === 'mark') {
        // Mark the current entry without changing clean or shared URLs.
        history.replaceState({ deckGridPage: page }, '', window.location.href);
      }
    } catch (error) {
      if (historyMode === 'push' && window.cardsApp && window.cardsApp.showToast) {
        window.cardsApp.showToast('Could not load the requested cards. Check your connection and try again.', 'error');
      }
      // A failed initial upgrade leaves the server's ten-card fallback intact.
    } finally {
      grid.removeAttribute('aria-busy');
      desktopLoading = false;
    }
  }

  async function activateDesktop() {
    desktopMode = true;
    const url = new URL(window.location.href);
    const page = desktopPageFromUrl(url) || 1;
    currentDesktopPage = page;

    if (page === 1) {
      let entry = cache.get(1);
      if (!entry) {
        entry = buildFirstPageEntry();
        const needed = Math.min(totalCards || desktopPageSize, desktopPageSize);
        if (entry.items.length < needed) {
          // Fallback for pages without inert extras; the URL is still untouched.
          await loadDesktopPage(1, desktopPageUrl(1), 'mark');
          return;
        }
        cache.set(1, entry);
      }
      if (!desktopMode) return;
      renderDesktop(entry);
      history.replaceState({ deckGridPage: 1 }, '', window.location.href);
      return;
    }

    const cached = cache.get(page);
    if (cached) {
      if (!desktopMode) return;
      renderDesktop(cached);
      history.replaceState({ deckGridPage: page }, '', window.location.href);
      return;
    }
    await loadDesktopPage(page, desktopPageUrl(page), 'mark');
  }

  async function showMobileView() {
    desktopMode = false;
    const url = new URL(window.location.href);
    const hasDesktopSize = url.searchParams.get('page_size') === String(desktopPageSize);
    const urlPage = Math.max(1, Number(url.searchParams.get('page')) || 1);

    // Initial clean/shared or ten-card deep links already match the server page.
    if (!hasDesktopSize && urlPage === requestedPage) {
      renderMobile({ items: initialItems, controls: initialDefaultControls });
      return;
    }

    // Desktop page N starts at the same card as phone page 2N - 1.
    const desktopPage = Math.max(1, currentDesktopPage || 1);
    const mobilePage = (desktopPage - 1) * 2 + 1;
    const mobileUrl = desktopPageUrl(mobilePage);
    mobileUrl.searchParams.set('page_size', String(serverPageSize));
    if (mobileLoading) return;
    mobileLoading = true;
    try {
      const entry = await fetchMobileEntry(mobileUrl);
      if (!desktopMode) renderMobile(entry);
    } catch (error) {
      if (!desktopMode) {
        renderMobile({ items: initialItems, controls: initialDefaultControls });
      }
    } finally {
      mobileLoading = false;
    }
  }

  function handleViewportChange() {
    if (desktopQuery.matches === desktopMode) return;
    if (desktopQuery.matches) activateDesktop();
    else showMobileView();
  }

  if (typeof desktopQuery.addEventListener === 'function') {
    desktopQuery.addEventListener('change', handleViewportChange);
  } else if (typeof desktopQuery.addListener === 'function') {
    desktopQuery.addListener(handleViewportChange);
  }

  // Delegate clicks so server-rendered next/previous links update in place.
  desktopPagination.addEventListener('click', event => {
    if (!desktopMode || event.defaultPrevented || event.button !== 0) return;
    const link = event.target instanceof Element ? event.target.closest('a[href]') : null;
    if (!link || link.target || link.hasAttribute('download') ||
        event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const url = new URL(link.href, window.location.href);
    if (url.origin !== window.location.origin || url.pathname !== window.location.pathname) return;
    if (url.searchParams.get('page_size') !== String(desktopPageSize)) return;
    event.preventDefault();
    const page = Math.max(1, Number(url.searchParams.get('page')) || 1);
    loadDesktopPage(page, url, 'push');
  });

  // Browser back and forward restore cached pages without reloading or refetching.
  window.addEventListener('popstate', event => {
    const url = new URL(window.location.href);
    const urlPage = desktopPageFromUrl(url);
    if (urlPage === null) return;
    const statePage = Number(event.state && event.state.deckGridPage);
    const page = Number.isInteger(statePage) && statePage > 0 ? statePage : urlPage;
    currentDesktopPage = page;
    if (!desktopMode) {
      showMobileView();
      return;
    }
    const cached = cache.get(page);
    if (cached) {
      renderDesktop(cached);
      return;
    }
    loadDesktopPage(page, desktopPageUrl(page, url.href), null);
  });

  if (desktopQuery.matches) activateDesktop();
  // On phones the server ten-card page is already complete; resizing upgrades it.
})();
