(() => {
  const STORAGE = {
    theme: 'snapdeals_editorial_theme',
    alerts: 'snapdeals_price_alerts',
    prefs: 'snapdeals_shopper_prefs',
    recent: 'snapdeals_recent_scans',
  };

  const ICONS = {
    sun: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/></svg>',
    moon: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>',
  };

  const initialData = JSON.parse(
    document.getElementById('initial-payload')?.textContent || '{}'
  );

  const savedPrefs = (() => {
    try {
      return JSON.parse(localStorage.getItem(STORAGE.prefs) || '{}');
    } catch {
      return {};
    }
  })();

  const state = {
    status: 'idle', // idle | scanning | ok | needs_api_key | vision_failed | no_live_results | error
    errorMessage: '',
    product: null,
    allOffers: [],
    directLinks: [],
    artworkSvg: '',
    miniArtworkSvg: '',
    previewDataUrl: null,
    scanMeta: {
      source: '',
      detected_color_label: '',
      used_gemini_ai: false,
      provider: '',
    },
    inStockOnly: Boolean(savedPrefs.inStockOnly),
    freeDeliveryOnly: Boolean(savedPrefs.freeDeliveryOnly),
    codOnly: Boolean(savedPrefs.codOnly),
    savedCards: Array.isArray(savedPrefs.savedCards) ? savedPrefs.savedCards : [],
    serverHasGemini: Boolean(initialData.server_has_gemini),
    serverHasSerpapi: Boolean(initialData.server_has_serpapi),
    serverHasSerper: Boolean(initialData.server_has_serper),
    serverHasCloudVision: Boolean(initialData.server_has_cloud_vision),
    theme: localStorage.getItem(STORAGE.theme) === 'dark' ? 'dark' : 'light',
    alerts: (() => {
      try {
        return JSON.parse(localStorage.getItem(STORAGE.alerts) || '[]');
      } catch {
        return [];
      }
    })(),
    recentScans: (() => {
      try {
        const list = JSON.parse(localStorage.getItem(STORAGE.recent) || '[]');
        return Array.isArray(list) ? list : [];
      } catch {
        return [];
      }
    })(),
    activeTab: 'upload',
    facingMode: 'environment',
    cameraStream: null,
    isEditingName: false,
    showAlertForm: false,
  };

  const resultsShell = document.getElementById('results-shell');
  const quickSummaryText = document.getElementById('quick-summary-text');
  const settingsDialog = document.getElementById('settings-dialog');
  const fileInput = document.getElementById('file-upload-input');
  const cameraCaptureInput = document.getElementById('camera-capture-input');
  const mobileNavPopover = document.getElementById('mobile-nav-popover');
  const uploadPanel = document.getElementById('panel-upload');
  const uploadBeam = document.getElementById('upload-scan-beam');
  const cameraPanel = document.getElementById('panel-camera');
  const cameraVideo = document.getElementById('camera-video');
  const cameraFallback = document.getElementById('camera-fallback');
  const cameraViewfinder = document.getElementById('camera-viewfinder');
  const cameraErrorMsg = document.getElementById('camera-error-msg');
  const toastPill = document.getElementById('toast-pill');

  let toastTimer = null;
  function showToast(msg) {
    if (!toastPill) return;
    toastPill.textContent = msg;
    toastPill.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toastPill.hidden = true;
    }, 2600);
  }

  function formatInr(amount) {
    return new Intl.NumberFormat('en-IN', {
      style: 'currency',
      currency: 'INR',
      maximumFractionDigits: 0,
    }).format(amount);
  }

  function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = String(text ?? '');
    return div.innerHTML;
  }

  function hasLiveVisionKey() {
    return Boolean(state.serverHasGemini || state.serverHasCloudVision);
  }

  function matchingSavedCard(bankText) {
    if (!bankText || !state.savedCards.length) return '';
    const lower = String(bankText).toLowerCase();
    return (
      state.savedCards.find((card) => {
        const key = String(card).toLowerCase();
        if (key === 'upi') return lower.includes('upi') || lower.includes('rupay');
        return lower.includes(key);
      }) || ''
    );
  }

  function renderBankChipHtml(bankText) {
    if (!bankText) return '';
    const matched = matchingSavedCard(bankText);
    if (matched) {
      return `<span class="bank-chip is-card-match">✓ Your ${escapeHtml(matched)} Card: ${escapeHtml(bankText)}</span>`;
    }
    return `<span class="bank-chip">🏦 ${escapeHtml(bankText)}</span>`;
  }

  function applyTheme() {
    document.documentElement.dataset.theme = state.theme;
    localStorage.setItem(STORAGE.theme, state.theme);
    const icon = document.getElementById('theme-icon');
    if (icon) icon.innerHTML = state.theme === 'light' ? ICONS.moon : ICONS.sun;
  }

  function updateAiStatusBadge() {
    const aiPill = document.getElementById('ai-status-pill');
    const aiText = document.getElementById('ai-status-text');
    if (aiPill && aiText) {
      const hasKey = hasLiveVisionKey();
      aiPill.classList.toggle('is-connected', hasKey);
      aiText.textContent = hasKey ? 'Visual AI Ready' : 'Live Visual Scan';
    }
  }

  function getFilteredOffers() {
    const filtered = state.allOffers.filter((offer) => {
      if (state.inStockOnly && !offer.listing.in_stock) return false;
      if (state.freeDeliveryOnly && offer.shipping_fee > 0) return false;
      if (state.codOnly && !offer.listing.cod_available) return false;
      return true;
    });

    const lowestInStock = filtered.find((o) => o.listing.in_stock);
    const lowestPrice = lowestInStock ? lowestInStock.effective_price : 0;
    return filtered.map((o, idx) => {
      const isLowest = idx === 0 && o.listing.in_stock;
      const delta = o.listing.in_stock && lowestInStock ? Math.max(0, o.effective_price - lowestPrice) : 0;
      return {
        ...o,
        is_lowest: isLowest,
        delta_from_lowest: delta,
        delta_formatted: formatInr(delta),
      };
    });
  }

  function renderDirectLinksHtml() {
    if (!state.directLinks || state.directLinks.length === 0) return '';
    return `
      <div class="direct-links-block">
        <span class="eyebrow-muted">✦ CHECK DIRECTLY ON INDIAN STORES</span>
        <div class="direct-links-grid">
          ${state.directLinks
            .map(
              (link) => `
                <a href="${escapeHtml(link.search_url)}" target="_blank" rel="noopener noreferrer" class="direct-store-pill">
                  <span class="store-tag-mini">${escapeHtml(link.short_tag)}</span>
                  <span>${escapeHtml(link.store_name)} ↗</span>
                </a>
              `
            )
            .join('')}
        </div>
      </div>`;
  }

  function renderResults() {
    if (!resultsShell) return;

    if (state.status === 'idle') {
      resultsShell.innerHTML = '';
      resultsShell.hidden = true;
      return;
    }

    resultsShell.hidden = false;

    if (state.status === 'scanning') {
      resultsShell.innerHTML = `
        <div class="live-status-card is-loading">
          <div class="live-spinner" aria-hidden="true"></div>
          <div>
            <span class="eyebrow-burgundy">✦ LIVE SCAN IN PROGRESS</span>
            <h2>Identifying product &amp; fetching live Indian store prices...</h2>
            <p>Fetching real listings across Indian stores sorted lowest first.</p>
          </div>
        </div>
      `;
      return;
    }

    if (state.status === 'needs_api_key' || state.status === 'vision_failed' || state.status === 'error' || !state.product) {
      const p = state.product;
      const previewHtml = state.previewDataUrl
        ? `<img src="${state.previewDataUrl}" alt="Scanned product" class="status-preview-img" />`
        : '';

      resultsShell.innerHTML = `
        <div class="live-status-card">
          ${previewHtml}
          <div class="live-status-body">
            <span class="eyebrow-burgundy">
              ✦ ${state.status === 'needs_api_key' ? 'API KEY REQUIRED FOR LIVE PRICES' : 'SCAN NOTICE'}
            </span>
            <h2>${escapeHtml(p?.name || 'Ready for Live Price Scan')}</h2>
            <p class="live-status-error">${escapeHtml(state.errorMessage)}</p>

            <form id="inline-fix-form" class="inline-fix-form">
              <input id="fix-product-input" type="text" value="${escapeHtml(p?.name || '')}" placeholder="Type exact product name (e.g. Puma Wave Sandals)..." />
              <button type="submit" class="btn-burgundy">Search Live</button>
            </form>

            <div class="split-cta-row">
              <button type="button" id="status-retry-photo-btn" class="btn-gold">Scan Another Photo ↗</button>
            </div>

            ${renderDirectLinksHtml()}
          </div>
        </div>
      `;

      document.getElementById('status-retry-photo-btn')?.addEventListener('click', () => {
        fileInput?.click();
      });
      document.getElementById('inline-fix-form')?.addEventListener('submit', (e) => {
        e.preventDefault();
        const val = document.getElementById('fix-product-input')?.value?.trim();
        if (val) void runScan({ source: 'search', query_text: val });
      });
      return;
    }

    const p = state.product;

    const offers = getFilteredOffers();
    const lowest = offers.find((o) => o.is_lowest) || offers[0];
    const inStockOffers = offers.filter((o) => o.listing.in_stock);
    const secondLowest = inStockOffers[1];
    const highestOffer = inStockOffers[inStockOffers.length - 1];
    const savingsVsNext =
      lowest && secondLowest
        ? Math.max(0, secondLowest.effective_price - lowest.effective_price)
        : 0;
    const priceSpread =
      lowest && highestOffer
        ? Math.max(0, highestOffer.effective_price - lowest.effective_price)
        : 0;
    const maxPrice = Math.max(p.mrp || 1, ...offers.map((o) => o.effective_price), 1);

    if (quickSummaryText && lowest) {
      quickSummaryText.textContent = lowest.listing.in_stock
        ? `Lowest now: ${p.name} — ${lowest.effective_price_formatted} on ${lowest.store.name}`
        : `${p.name} is currently out of stock on ${lowest.store.name} — check other stores below`;
    }

    const existingAlert = state.alerts.find((a) => a.productId === p.id);
    const isEstimated = state.scanMeta.provider === 'ai_market_estimate';
    const providerLabel =
      state.scanMeta.provider === 'serpapi_google_shopping' || state.scanMeta.provider === 'serper_google_shopping'
        ? '✦ Google Shopping Live'
        : state.scanMeta.provider === 'live_web_snippets'
          ? '✦ Live Web Prices'
          : isEstimated
            ? '✦ AI Vision + Est. Price'
            : state.scanMeta.used_gemini_ai
              ? '✦ Gemini AI Match'
              : '✦ Live Web Match';

    const realThumb = p.thumbnail || lowest?.thumbnail || '';
    const visualHtml = state.previewDataUrl
      ? `<img src="${state.previewDataUrl}" alt="Scanned photo of ${escapeHtml(p.name)}" class="scanned-photo" />`
      : realThumb
        ? `<img src="${escapeHtml(realThumb)}" alt="${escapeHtml(p.name)}" class="scanned-photo" />`
        : state.artworkSvg;

    const hasRealMrp = Boolean(p.mrp && lowest && p.mrp > lowest.effective_price && lowest.discount_percent_from_mrp > 0);

    const winnerInStock = Boolean(lowest && lowest.listing.in_stock);
    const winnerHtml = lowest
      ? `<div class="split-winner-pane">
           <span class="eyebrow-burgundy">
             <span>✦</span>
             <span>${
               !winnerInStock
                 ? `CURRENTLY OUT OF STOCK • ${escapeHtml(lowest.store.name.toUpperCase())}`
                 : isEstimated
                   ? `#1 LOWEST EST. PRICE • ${escapeHtml(lowest.store.name.toUpperCase())}`
                   : `#1 LOWEST LIVE PRICE • ${escapeHtml(lowest.store.name.toUpperCase())}`
             }</span>
           </span>

           <h2>${escapeHtml(p.name)}</h2>

           <div class="winner-store-line">
             <span class="winner-store-badge">${escapeHtml(lowest.store.name)} • ${lowest.listing.seller_rating}★</span>
             <span>${escapeHtml(lowest.listing.matched_title || lowest.listing.seller_name)}</span>
             <span>• ${escapeHtml(lowest.listing.delivery_text)}</span>
           </div>

           <div class="winner-price-stage">
             <span class="price-editorial-huge">${winnerInStock ? lowest.effective_price_formatted : 'Out of Stock'}</span>
             ${
               !winnerInStock
                 ? `<span class="mrp-strike">Last listed ${escapeHtml(lowest.listed_price_formatted)}</span>`
                 : lowest.coupon_discount > 0 && !lowest.is_store_coupon
                   ? `<span class="mrp-strike">Listed <s>${escapeHtml(lowest.listed_price_formatted)}</s></span>`
                   : ''
             }
             ${winnerInStock && hasRealMrp ? `<span class="mrp-strike">MRP <s>${p.mrp_formatted}</s></span>` : ''}
             ${winnerInStock && hasRealMrp ? `<span class="discount-editorial-tag">${lowest.discount_percent_from_mrp}% OFF</span>` : ''}
           </div>

           ${
             winnerInStock && (lowest.listing.coupon_code || lowest.coupon_discount > 0 || lowest.listing.bank_offer_text)
               ? `<div class="winner-offers-row">
                    ${
                      lowest.listing.coupon_code
                        ? `<button type="button" class="coupon-chip" data-copy-coupon="${escapeHtml(lowest.listing.coupon_code)}" title="${escapeHtml(lowest.coupon_rule || 'Click to copy coupon code')}">
                             🎟 Code: <strong>${escapeHtml(lowest.listing.coupon_code)}</strong>${
                               lowest.coupon_discount > 0
                                 ? ` • −${formatInr(lowest.coupon_discount)} off${
                                     lowest.net_after_coupon ? ` → Net ${formatInr(lowest.net_after_coupon)}` : ''
                                   }`
                                 : ''
                             } (Copy)
                           </button>`
                        : lowest.coupon_discount > 0
                          ? `<span class="coupon-chip" style="cursor:default">🎟 Store Coupon Applied: −${formatInr(lowest.coupon_discount)}</span>`
                          : ''
                    }
                    ${
                      renderBankChipHtml(lowest.listing.bank_offer_text)
                    }
                  </div>`
               : ''
           }

           <p class="savings-callout">
             ${
               !winnerInStock
                 ? `Discontinued / out of stock on ${escapeHtml(lowest.store.name)} — check refurbished or store links below`
                 : savingsVsNext > 0
                   ? `Save ${formatInr(savingsVsNext)} compared to ${escapeHtml(secondLowest.store.name)}`
                   : hasRealMrp
                     ? `Save ${lowest.savings_vs_mrp_formatted} off listed MRP`
                     : 'Verified live store listing — ranked lowest first'
             }
           </p>

           <div class="split-cta-row">
             <a href="${escapeHtml(lowest.buy_url)}" target="_blank" rel="noopener noreferrer" class="btn-burgundy">
               <span>${
                 lowest.is_exact_product_url
                   ? `Open Exact Product on ${escapeHtml(lowest.store.name)} ↗`
                   : `Search on ${escapeHtml(lowest.store.name)} ↗`
               }</span>
             </a>
             <button type="button" id="share-deal-btn" class="btn-editorial-ghost">
               Share Deal ↗
             </button>
             <a href="#matrix-section" class="btn-link-underline">
               Compare all ${offers.length} stores ↓
             </a>
           </div>
         </div>`
      : `<div class="split-winner-pane">
           <span class="eyebrow-burgundy">✦ PRODUCT IDENTIFIED • LIVE STORES</span>
           <h2>${escapeHtml(p.name)}</h2>
           <p class="live-status-error">
             ${escapeHtml(
               state.errorMessage ||
                 'Live multi-store prices were unavailable for this item right now. Try searching with the exact product name or check each store directly below.'
             )}
           </p>
           <div class="split-cta-row">
             <button type="button" id="winner-fix-name-btn" class="btn-burgundy">
               Refine Product Name ↗
             </button>
             <a href="#matrix-section" class="btn-link-underline">
               View all stores below ↓
             </a>
           </div>
         </div>`;

    const coveredStoreIds = new Set(offers.map((o) => o.store.id));
    const remainingDirectCardsHtml = (state.directLinks || [])
      .filter((link) => !coveredStoreIds.has(link.store_id))
      .map(
        (link) => `<li class="offer-editorial-card">
          <div class="offer-card-top">
            <div class="offer-store-meta">
              <div class="store-tag-monogram">${escapeHtml(link.short_tag)}</div>
              <div>
                <strong>${escapeHtml(link.store_name)}</strong>
                <small>Live store listing</small>
              </div>
            </div>
            <span class="rank-num">—</span>
          </div>
          <div class="offer-price-line">
            <div>
              <span class="offer-price-big" style="font-size:1.15rem">Check Live Price</span>
              <div class="offer-card-foot" style="border:0;padding:0">${escapeHtml(p.search_query || p.name)}</div>
            </div>
          </div>
          <div class="offer-card-foot">
            <span>Store Search Link</span>
            <a href="${escapeHtml(link.search_url)}" target="_blank" rel="noopener noreferrer" class="open-app-link">
              Open ${escapeHtml(link.store_name)} ↗
            </a>
          </div>
        </li>`
      )
      .join('');

    const cardsHtml = offers
      .map((offer, idx) => {
        const barPct = Math.min(
          100,
          Math.max(18, Math.round((offer.effective_price / maxPrice) * 100))
        );
        const matchScore = Number(offer.visual_match_score || 0);
        const thumbHtml = offer.thumbnail
          ? `<img src="${escapeHtml(offer.thumbnail)}" alt="${escapeHtml(offer.listing.matched_title || offer.store.name)}" class="offer-card-thumb" loading="lazy" />`
          : '';
        return `<li class="offer-editorial-card ${offer.is_lowest ? 'is-lowest' : ''} ${!offer.listing.in_stock ? 'is-oos' : ''}">
          <div class="offer-card-top">
            <div class="offer-store-meta">
              <div class="store-tag-monogram">${escapeHtml(offer.store.short_tag)}</div>
              <div>
                <strong>${escapeHtml(offer.store.name)}</strong>
                <small>${escapeHtml(offer.listing.seller_name)} • ${offer.listing.seller_rating}★</small>
              </div>
            </div>
            <div class="offer-badges-col">
              ${
                offer.is_lowest
                  ? '<span class="rank-pill-burgundy">#1 LOWEST</span>'
                  : `<span class="rank-num">#${idx + 1}</span>`
              }
              ${
                matchScore >= 60
                  ? `<span class="lens-match-pill">Lens ${matchScore}%</span>`
                  : ''
              }
            </div>
          </div>

          <div class="offer-price-line">
            <div>
              <span class="offer-price-big">${offer.listing.in_stock ? offer.effective_price_formatted : 'Unavailable'}</span>
              ${
                offer.coupon_discount > 0
                  ? `<div class="offer-coupon-sub">${
                      offer.is_store_coupon
                        ? `With coupon: ${formatInr(offer.net_after_coupon)} (−${formatInr(offer.coupon_discount)} off)`
                        : `Listed <s>${escapeHtml(offer.listed_price_formatted)}</s> • −${formatInr(offer.coupon_discount)} coupon`
                    }</div>`
                  : ''
              }
              <div class="offer-card-foot" style="border:0;padding:0">${escapeHtml(offer.listing.matched_title || '')}</div>
            </div>
            <div class="offer-badges-col">
              ${thumbHtml}
              ${
                offer.listing.in_stock && !offer.is_lowest
                  ? `<span class="delta-editorial">+${offer.delta_formatted} more</span>`
                  : offer.is_lowest && offer.discount_percent_from_mrp > 0
                    ? `<span class="discount-editorial-tag">${offer.discount_percent_from_mrp}% OFF</span>`
                    : ''
              }
            </div>
          </div>

          ${
            offer.listing.coupon_code || offer.coupon_discount > 0 || offer.listing.bank_offer_text
              ? `<div class="offer-coupon-row">
                   ${
                     offer.listing.coupon_code
                       ? `<button type="button" class="coupon-chip" data-copy-coupon="${escapeHtml(offer.listing.coupon_code)}" title="${escapeHtml(offer.coupon_rule || 'Click to copy')}">
                            🎟 ${escapeHtml(offer.listing.coupon_code)}${
                              offer.coupon_discount > 0 ? ` (−${formatInr(offer.coupon_discount)})` : ''
                            }
                          </button>`
                       : offer.coupon_discount > 0
                         ? `<span class="coupon-chip" style="cursor:default">🎟 Coupon −${formatInr(offer.coupon_discount)}</span>`
                         : ''
                   }
                   ${renderBankChipHtml(offer.listing.bank_offer_text)}
                 </div>`
              : ''
          }

          <div class="offer-bar-track" aria-hidden="true">
            <div class="offer-bar-fill ${offer.is_lowest ? 'is-lowest' : ''}" style="inline-size: ${barPct}%;"></div>
          </div>

          <div class="offer-card-foot">
            <span>${
              offer.is_estimated
                ? 'Est. Market Price'
                : offer.is_page_verified
                  ? '✓ Verified Live Today'
                  : offer.is_exact_product_url
                    ? '✓ Exact Product Link'
                    : 'Store Search Link'
            } • ${escapeHtml(offer.listing.delivery_text)}</span>
            <a href="${escapeHtml(offer.buy_url)}" target="_blank" rel="noopener noreferrer" class="open-app-link">
              ${offer.is_exact_product_url ? 'Buy Exact ↗' : 'Search Store ↗'}
            </a>
          </div>
        </li>`;
      })
      .join('');

    const altQueries = state.scanMeta.alternative_queries || [];
    const altHtml = altQueries.length
      ? `<div class="candidate-pills" aria-label="Visual alternatives">
           <span class="size-label">Try variant:</span>
           ${altQueries
             .map(
               (q) =>
                 `<button type="button" class="candidate-chip" data-alt-query="${escapeHtml(q)}">${escapeHtml(q)}</button>`
             )
             .join('')}
         </div>`
      : '';

    const visualPages = state.scanMeta.visual_pages || [];
    const visualPagesHtml = visualPages.length
      ? `<div class="direct-links-block">
           <span class="eyebrow-muted">✦ EXACT REVERSE-IMAGE PAGES FOUND</span>
           <div class="direct-links-grid">
             ${visualPages
               .map(
                 (vp) => `
                   <a href="${escapeHtml(vp.url)}" target="_blank" rel="noopener noreferrer" class="direct-store-pill">
                     <span>${escapeHtml(vp.title || vp.url)} ↗</span>
                   </a>`
               )
               .join('')}
           </div>
         </div>`
      : '';

    const recentHtml = state.recentScans.length > 1
      ? `<div class="recent-inline-wrap" aria-label="Recent scans">
           ${state.recentScans
             .map(
               (item) =>
                 `<button type="button" class="recent-chip ${item.id === p.id ? 'is-current' : ''}" data-recent-query="${escapeHtml(item.search_query || item.name)}">${escapeHtml(item.name)}</button>`
             )
             .join('')}
         </div>`
      : '';

    resultsShell.innerHTML = `
      ${recentHtml}
      <article id="spotlight-section" class="split-spotlight">
        <div class="split-media-pane">
          <div class="split-media-top">
            <span class="floating-ivory-badge">${providerLabel}</span>
            <span class="floating-ivory-badge">${escapeHtml(p.category || 'Product')}</span>
          </div>

          <div class="split-visual-stage">${visualHtml}</div>

          <div class="split-media-controls">
            ${altHtml}
            <button type="button" id="toggle-fix-name-btn" class="btn-link-underline">
              Wrong product? Type exact name ↗
            </button>
            ${
              state.isEditingName
                ? `<form id="inline-fix-form" class="inline-fix-form">
                     <input id="fix-product-input" type="text" value="${escapeHtml(p.search_query || p.name)}" placeholder="Type exact product..." />
                     <button type="submit" class="btn-burgundy">Go</button>
                   </form>`
                : ''
            }
          </div>
        </div>

        ${winnerHtml}
      </article>

      <section id="matrix-section" class="matrix-section" aria-label="All stores price comparison">
        <div class="matrix-head">
          <div>
            <span class="eyebrow-muted">✦ REAL-TIME STORE BREAKDOWN</span>
            <h3>Live Store Comparison (${offers.length} Stores • Lowest First)</h3>
          </div>
          <div class="matrix-controls">
            <label class="filter-check-pill">
              <input type="checkbox" id="filter-instock" ${state.inStockOnly ? 'checked' : ''} />
              <span>In Stock</span>
            </label>
            <label class="filter-check-pill">
              <input type="checkbox" id="filter-freedelivery" ${state.freeDeliveryOnly ? 'checked' : ''} />
              <span>Free Delivery</span>
            </label>
            <label class="filter-check-pill">
              <input type="checkbox" id="filter-cod" ${state.codOnly ? 'checked' : ''} />
              <span>COD</span>
            </label>
          </div>
        </div>

        <div class="matrix-layout-grid">
          <ol class="offers-cards-grid">${cardsHtml}${remainingDirectCardsHtml}</ol>

          <aside class="radar-card" aria-label="Live price summary and drop alert">
            <div class="radar-head">
              <strong>Live Price Summary</strong>
              <span>${offers.length} stores</span>
            </div>
            <div class="radar-stats">
              <div class="radar-stat-box">
                <span>Lowest Found</span>
                <strong>${lowest ? lowest.effective_price_formatted : '—'}</strong>
              </div>
              <div class="radar-stat-box">
                <span>Price Spread</span>
                <strong>${formatInr(priceSpread)}</strong>
              </div>
            </div>
            <button type="button" id="toggle-alert-form-btn" class="btn-editorial-ghost" style="inline-size:100%">
              ${existingAlert ? `Alert Active @ ${formatInr(existingAlert.targetPrice)}` : 'Set Price Drop Alert'}
            </button>
            ${
              state.showAlertForm
                ? `<form id="alert-price-form" class="alert-form">
                     <input id="alert-price-input" type="number" min="49" value="${
                       lowest ? Math.max(99, Math.round(lowest.effective_price * 0.9)) : 999
                     }" aria-label="Target alert price" />
                     <button type="submit" class="btn-burgundy">Save</button>
                   </form>`
                : ''
            }
            ${renderDirectLinksHtml()}
            ${visualPagesHtml}
          </aside>
        </div>
      </section>
    `;

    bindResultHandlers();
  }

  function renderAlertsList() {
    const badge = document.getElementById('alert-count-badge');
    const countText = document.getElementById('alerts-count-text');
    const list = document.getElementById('alerts-list');
    if (badge) {
      badge.hidden = state.alerts.length === 0;
      badge.textContent = String(state.alerts.length);
    }
    if (countText) countText.textContent = String(state.alerts.length);
    if (!list) return;

    if (state.alerts.length === 0) {
      list.innerHTML = '<li class="setting-help">No price alerts yet. Scan a product and set a target price.</li>';
      return;
    }

    list.innerHTML = state.alerts
      .map(
        (a) =>
          `<li class="alert-item">
             <div><strong>${escapeHtml(a.productName)}</strong><span>Target: ${formatInr(a.targetPrice)}</span></div>
             <button type="button" class="btn-editorial-icon" data-remove-alert="${escapeHtml(a.productId)}" aria-label="Remove alert">✕</button>
           </li>`
      )
      .join('');

    list.querySelectorAll('[data-remove-alert]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const id = btn.getAttribute('data-remove-alert');
        state.alerts = state.alerts.filter((a) => a.productId !== id);
        localStorage.setItem(STORAGE.alerts, JSON.stringify(state.alerts));
        renderAlertsList();
        renderResults();
        showToast('Price alert removed');
      });
    });
  }

  function renderRecentHistoryList() {
    const recentCountText = document.getElementById('recent-count-text');
    const recentList = document.getElementById('settings-recent-list');
    if (recentCountText) recentCountText.textContent = String(state.recentScans.length);
    if (!recentList) return;

    if (state.recentScans.length === 0) {
      recentList.innerHTML = '<li class="setting-help">No scanned products yet. Upload a photo or search above.</li>';
      return;
    }

    recentList.innerHTML = state.recentScans
      .map(
        (item) =>
          `<li class="alert-item">
             <div><strong>${escapeHtml(item.name)}</strong><span>${escapeHtml(item.category || 'Product')}</span></div>
             <button type="button" class="btn-editorial-ghost" data-rescan-query="${escapeHtml(item.search_query || item.name)}">Re-scan ↗</button>
           </li>`
      )
      .join('');

    recentList.querySelectorAll('[data-rescan-query]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const q = btn.getAttribute('data-rescan-query');
        settingsDialog?.close();
        if (q) void runScan({ source: 'search', query_text: q });
      });
    });
  }

  function bindResultHandlers() {
    document.getElementById('winner-fix-name-btn')?.addEventListener('click', () => {
      state.isEditingName = true;
      renderResults();
      document.getElementById('fix-product-input')?.focus();
    });

    document.getElementById('share-deal-btn')?.addEventListener('click', async () => {
      const offers = getFilteredOffers();
      const top = offers[0];
      if (!state.product || !top) return;
      const summary = `SnapDeals Lowest Price: ${state.product.name} — ${top.effective_price_formatted} on ${top.store.name}\n${top.buy_url}`;
      if (navigator.share) {
        try {
          await navigator.share({ title: state.product.name, text: summary, url: top.buy_url });
          return;
        } catch {
          // fall back to clipboard
        }
      }
      try {
        await navigator.clipboard.writeText(summary);
        showToast('Lowest deal copied!');
      } catch {
        showToast('Ready to share deal');
      }
    });

    resultsShell.querySelectorAll('[data-recent-query]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const q = btn.getAttribute('data-recent-query');
        if (q) void runScan({ source: 'search', query_text: q });
      });
    });

    resultsShell.querySelectorAll('[data-alt-query]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const q = btn.getAttribute('data-alt-query');
        if (q) void runScan({ source: 'search', query_text: q });
      });
    });

    document.getElementById('toggle-fix-name-btn')?.addEventListener('click', () => {
      state.isEditingName = !state.isEditingName;
      renderResults();
    });

    document.getElementById('inline-fix-form')?.addEventListener('submit', (e) => {
      e.preventDefault();
      const val = document.getElementById('fix-product-input')?.value?.trim();
      if (!val) return;
      state.isEditingName = false;
      void runScan({ source: 'search', query_text: val });
    });

    document.getElementById('toggle-alert-form-btn')?.addEventListener('click', () => {
      state.showAlertForm = !state.showAlertForm;
      renderResults();
    });

    document.getElementById('alert-price-form')?.addEventListener('submit', (e) => {
      e.preventDefault();
      const price = Number(document.getElementById('alert-price-input')?.value || 0);
      if (price > 0 && state.product) {
        state.alerts = [
          {
            productId: state.product.id,
            productName: state.product.name,
            targetPrice: price,
            createdAt: Date.now(),
          },
          ...state.alerts.filter((a) => a.productId !== state.product.id),
        ];
        localStorage.setItem(STORAGE.alerts, JSON.stringify(state.alerts));
        state.showAlertForm = false;
        renderAlertsList();
        renderResults();
        showToast(`Alert saved for ${formatInr(price)}`);
      }
    });

    resultsShell.querySelectorAll('[data-copy-coupon]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const code = btn.getAttribute('data-copy-coupon');
        if (!code) return;
        try {
          await navigator.clipboard.writeText(code);
          showToast(`Coupon copied: ${code}`);
        } catch {
          showToast(`Use code: ${code}`);
        }
      });
    });

    document.getElementById('filter-instock')?.addEventListener('change', (e) => {
      state.inStockOnly = e.target.checked;
      renderResults();
    });
    document.getElementById('filter-freedelivery')?.addEventListener('change', (e) => {
      state.freeDeliveryOnly = e.target.checked;
      renderResults();
    });
    document.getElementById('filter-cod')?.addEventListener('change', (e) => {
      state.codOnly = e.target.checked;
      renderResults();
    });
  }

  function pushRecent(product) {
    if (!product) return;
    state.recentScans = [
      { id: product.id, name: product.name, category: product.category, search_query: product.search_query },
      ...state.recentScans.filter((x) => x.id !== product.id),
    ].slice(0, 6);
    localStorage.setItem(STORAGE.recent, JSON.stringify(state.recentScans));
  }

  async function runScan(payload, scrollToResult = true) {
    if (uploadBeam) uploadBeam.hidden = false;
    uploadPanel?.classList.add('is-scanning');
    state.status = 'scanning';
    state.errorMessage = '';
    if (payload.data_url) {
      state.previewDataUrl = payload.data_url;
    } else if (payload.source === 'search') {
      state.previewDataUrl = null;
    }
    renderResults();
    if (scrollToResult) {
      resultsShell?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    try {
      const res = await fetch('/api/scan', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ...payload,
          in_stock_only: state.inStockOnly,
          free_delivery_only: state.freeDeliveryOnly,
          cod_only: state.codOnly,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        state.status = 'error';
        state.errorMessage = data.error || 'Scan failed.';
        renderResults();
        return;
      }

      state.status = data.status || (data.offers?.length ? 'ok' : 'no_live_results');
      state.errorMessage = data.error || '';
      state.scanMeta = data.scan || {};
      state.product = data.product || null;
      state.allOffers = data.offers || [];
      state.directLinks = data.direct_links || [];
      state.artworkSvg = data.artwork_svg || '';
      state.miniArtworkSvg = data.mini_artwork_svg || '';

      if (data.product && state.status === 'ok') {
        pushRecent(data.product);
      }
      renderResults();

      const top = data.offers?.[0];
      if (top && data.product) {
        showToast(
          top.listing?.in_stock === false
            ? `${data.product.name} • Out of stock on ${top.store.name}`
            : `Lowest: ${data.product.name} • ${top.effective_price_formatted} on ${top.store.name}`
        );
      } else if (data.error) {
        showToast('Check scan notice');
      }
    } catch (err) {
      state.status = 'error';
      state.errorMessage = 'Network error while fetching live prices.';
      renderResults();
    } finally {
      if (uploadBeam) uploadBeam.hidden = true;
      uploadPanel?.classList.remove('is-scanning');
    }
  }

  let barcodeTimer = null;

  function stopCamera() {
    if (barcodeTimer) {
      clearInterval(barcodeTimer);
      barcodeTimer = null;
    }
    if (state.cameraStream) {
      state.cameraStream.getTracks().forEach((t) => t.stop());
      state.cameraStream = null;
    }
  }

  function startBarcodeWatch() {
    if (!('BarcodeDetector' in window) || !cameraVideo) return;
    try {
      const detector = new window.BarcodeDetector({
        formats: ['ean_13', 'ean_8', 'upc_a', 'upc_e', 'code_128'],
      });
      barcodeTimer = setInterval(async () => {
        if (!cameraVideo || cameraVideo.readyState < 2 || state.status === 'scanning') return;
        try {
          const codes = await detector.detect(cameraVideo);
          const hit = codes?.[0]?.rawValue?.trim();
          if (hit) {
            stopCamera();
            switchTab('upload');
            showToast(`Barcode detected: ${hit}`);
            void runScan({ source: 'search', query_text: hit });
          }
        } catch {
          // ignore frame detection error
        }
      }, 750);
    } catch {
      // BarcodeDetector format unsupported
    }
  }

  async function startCamera() {
    stopCamera();
    if (cameraFallback) cameraFallback.hidden = true;
    if (cameraViewfinder) cameraViewfinder.hidden = false;

    if (!navigator.mediaDevices?.getUserMedia) {
      if (cameraFallback) cameraFallback.hidden = false;
      if (cameraViewfinder) cameraViewfinder.hidden = true;
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: { ideal: state.facingMode },
          width: { ideal: 1280 },
          height: { ideal: 960 },
        },
        audio: false,
      });
      state.cameraStream = stream;
      if (cameraVideo) {
        cameraVideo.srcObject = stream;
        await cameraVideo.play();
        startBarcodeWatch();
      }
    } catch {
      if (cameraFallback) cameraFallback.hidden = false;
      if (cameraViewfinder) cameraViewfinder.hidden = true;
      if (cameraErrorMsg) {
        cameraErrorMsg.textContent =
          'Live viewfinder unavailable or permission denied. Tap "Use Phone Camera" to snap directly or upload a photo.';
      }
    }
  }

  function switchTab(tab) {
    state.activeTab = tab;
    document.querySelectorAll('.pod-tab').forEach((btn) => {
      const active = btn.getAttribute('data-tab') === tab;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', String(active));
    });
    if (uploadPanel) uploadPanel.hidden = tab !== 'upload';
    if (cameraPanel) cameraPanel.hidden = tab !== 'camera';

    if (tab === 'camera') {
      void startCamera();
    } else {
      stopCamera();
    }
  }

  function resizeAndScanImage(file) {
    const reader = new FileReader();
    reader.onload = () => {
      const rawUrl = typeof reader.result === 'string' ? reader.result : '';
      if (!rawUrl) return;
      if (file.size <= 750 * 1024) {
        void runScan({ source: 'upload', data_url: rawUrl, file_name: file.name });
        return;
      }
      const img = new Image();
      img.onload = () => {
        const maxSide = 1200;
        const scale = Math.min(1, maxSide / Math.max(img.width || maxSide, img.height || maxSide));
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(img.width * scale));
        canvas.height = Math.max(1, Math.round(img.height * scale));
        const ctx = canvas.getContext('2d');
        if (!ctx) {
          void runScan({ source: 'upload', data_url: rawUrl, file_name: file.name });
          return;
        }
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
        const compressedUrl = canvas.toDataURL('image/jpeg', 0.85);
        void runScan({ source: 'upload', data_url: compressedUrl, file_name: file.name });
      };
      img.onerror = () => {
        void runScan({ source: 'upload', data_url: rawUrl, file_name: file.name });
      };
      img.src = rawUrl;
    };
    reader.readAsDataURL(file);
  }

  function handleImageFile(file) {
    if (!file) return;
    const isImageType = file.type.startsWith('image/');
    const isImageExt = /\.(jpe?g|png|webp|avif|gif|bmp|heic|heif|jfif)$/i.test(file.name || '');
    if (!isImageType && !isImageExt) return;
    resizeAndScanImage(file);
  }

  document.querySelectorAll('.pod-tab').forEach((btn) => {
    btn.addEventListener('click', () => {
      const tab = btn.getAttribute('data-tab');
      if (tab) switchTab(tab);
    });
  });

  document.getElementById('choose-file-btn')?.addEventListener('click', () => {
    fileInput?.click();
  });
  document.getElementById('native-camera-btn')?.addEventListener('click', () => {
    cameraCaptureInput?.click();
  });
  document.getElementById('fallback-native-camera-btn')?.addEventListener('click', () => {
    cameraCaptureInput?.click();
  });
  document.getElementById('switch-camera-btn')?.addEventListener('click', () => {
    switchTab('camera');
  });
  document.getElementById('fallback-upload-btn')?.addEventListener('click', () => {
    switchTab('upload');
  });
  document.getElementById('retry-camera-btn')?.addEventListener('click', () => {
    void startCamera();
  });
  document.getElementById('close-camera-btn')?.addEventListener('click', () => {
    switchTab('upload');
  });
  document.getElementById('flip-camera-btn')?.addEventListener('click', () => {
    state.facingMode = state.facingMode === 'environment' ? 'user' : 'environment';
    void startCamera();
  });
  document.getElementById('capture-frame-btn')?.addEventListener('click', () => {
    if (!cameraVideo || !cameraVideo.videoWidth) return;
    const canvas = document.createElement('canvas');
    canvas.width = cameraVideo.videoWidth;
    canvas.height = cameraVideo.videoHeight;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.drawImage(cameraVideo, 0, 0, canvas.width, canvas.height);
    const dataUrl = canvas.toDataURL('image/jpeg', 0.88);
    stopCamera();
    switchTab('upload');
    void runScan({ source: 'camera', data_url: dataUrl, file_name: 'camera-scan.jpg' });
  });

  const handleFileInputChange = (e) => {
    const file = e.target.files?.[0];
    if (file) handleImageFile(file);
    e.target.value = '';
  };

  fileInput?.addEventListener('change', handleFileInputChange);
  cameraCaptureInput?.addEventListener('change', handleFileInputChange);

  document.getElementById('dock-snap-btn')?.addEventListener('click', () => {
    cameraCaptureInput?.click();
  });
  document.getElementById('dock-camera-btn')?.addEventListener('click', () => {
    document.getElementById('scanner-hero')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    switchTab('camera');
  });
  document.getElementById('dock-upload-btn')?.addEventListener('click', () => {
    fileInput?.click();
  });
  document.getElementById('dock-search-btn')?.addEventListener('click', () => {
    const searchInput = document.getElementById('product-search-input');
    searchInput?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    searchInput?.focus();
  });

  mobileNavPopover?.querySelectorAll('a').forEach((link) => {
    link.addEventListener('click', () => {
      if (typeof mobileNavPopover.hidePopover === 'function') {
        try {
          mobileNavPopover.hidePopover();
        } catch {
          // ignore if not open
        }
      }
    });
  });

  if (!Object.hasOwn(HTMLElement.prototype, 'popover')) {
    void import('https://unpkg.com/@oddbird/popover-polyfill@latest/dist/popover.min.js').catch(() => {});
  }

  uploadPanel?.addEventListener('dragover', (e) => {
    e.preventDefault();
    uploadPanel.classList.add('is-dragging');
  });
  uploadPanel?.addEventListener('dragleave', () => {
    uploadPanel.classList.remove('is-dragging');
  });
  uploadPanel?.addEventListener('drop', (e) => {
    e.preventDefault();
    uploadPanel.classList.remove('is-dragging');
    const file = e.dataTransfer?.files?.[0];
    if (file) handleImageFile(file);
  });

  window.addEventListener('paste', (e) => {
    const items = e.clipboardData?.items;
    if (!items) return;
    for (const item of items) {
      if (item.type.startsWith('image/')) {
        const file = item.getAsFile();
        if (file) {
          handleImageFile(file);
          break;
        }
      }
    }
  });

  document.getElementById('search-form')?.addEventListener('submit', (e) => {
    e.preventDefault();
    const q = document.getElementById('product-search-input')?.value?.trim();
    if (q) void runScan({ source: 'search', query_text: q });
  });

  document.getElementById('theme-toggle-btn')?.addEventListener('click', () => {
    state.theme = state.theme === 'light' ? 'dark' : 'light';
    applyTheme();
  });

  const openSettings = () => {
    const prefInStock = document.getElementById('pref-instock');
    const prefFreeDelivery = document.getElementById('pref-freedelivery');
    const prefCod = document.getElementById('pref-cod');
    if (prefInStock) prefInStock.checked = state.inStockOnly;
    if (prefFreeDelivery) prefFreeDelivery.checked = state.freeDeliveryOnly;
    if (prefCod) prefCod.checked = state.codOnly;

    document.querySelectorAll('input[name="pref_cards"]').forEach((box) => {
      box.checked = state.savedCards.includes(box.value);
    });
    document.querySelectorAll('input[name="pref_theme"]').forEach((radio) => {
      radio.checked = radio.value === state.theme;
    });

    renderAlertsList();
    renderRecentHistoryList();
    settingsDialog?.showModal();
  };

  document.getElementById('open-settings-btn')?.addEventListener('click', openSettings);
  document.getElementById('ai-status-pill')?.addEventListener('click', () => {
    showToast('Visual AI is ready — snap or upload any product photo!');
  });
  document.getElementById('close-settings-btn')?.addEventListener('click', () => {
    settingsDialog?.close();
  });
  document.getElementById('cancel-settings-btn')?.addEventListener('click', () => {
    settingsDialog?.close();
  });
  document.getElementById('clear-history-btn')?.addEventListener('click', () => {
    state.recentScans = [];
    localStorage.setItem(STORAGE.recent, '[]');
    renderRecentHistoryList();
    renderResults();
    showToast('Recent scan history cleared');
  });

  document.getElementById('settings-form')?.addEventListener('submit', (e) => {
    e.preventDefault();
    state.inStockOnly = Boolean(document.getElementById('pref-instock')?.checked);
    state.freeDeliveryOnly = Boolean(document.getElementById('pref-freedelivery')?.checked);
    state.codOnly = Boolean(document.getElementById('pref-cod')?.checked);
    state.savedCards = Array.from(document.querySelectorAll('input[name="pref_cards"]:checked')).map(
      (el) => el.value
    );
    const selectedTheme = document.querySelector('input[name="pref_theme"]:checked')?.value;
    if (selectedTheme === 'dark' || selectedTheme === 'light') {
      state.theme = selectedTheme;
      applyTheme();
    }
    localStorage.setItem(
      STORAGE.prefs,
      JSON.stringify({
        inStockOnly: state.inStockOnly,
        freeDeliveryOnly: state.freeDeliveryOnly,
        codOnly: state.codOnly,
        savedCards: state.savedCards,
      })
    );
    updateAiStatusBadge();
    renderResults();
    settingsDialog?.close();
    showToast('Preferences saved');
  });

  if (settingsDialog) {
    const outside = (e) => {
      const r = settingsDialog.getBoundingClientRect();
      return (
        e.clientX < r.left ||
        e.clientX > r.right ||
        e.clientY < r.top ||
        e.clientY > r.bottom
      );
    };
    let pressedOutside = false;
    settingsDialog.addEventListener('pointerdown', (e) => {
      pressedOutside = outside(e);
    });
    settingsDialog.addEventListener('pointerup', (e) => {
      if (pressedOutside && outside(e)) settingsDialog.close();
    });
  }

  applyTheme();
  updateAiStatusBadge();
  renderAlertsList();
  renderResults();
})();
