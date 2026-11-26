// All report data stays in the document. Filters also search collapsed evidence.
(() => {
  const search = document.getElementById('search');
  const risk = document.getElementById('risk-filter');
  const review = document.getElementById('review-filter');
  const reset = document.getElementById('reset-filters');
  const count = document.getElementById('visible-count');
  const empty = document.getElementById('no-matches');
  const rows = Array.from(document.querySelectorAll('.citation-card'), card => ({
    card,
    text: card.textContent.toLowerCase(),
    outcome: card.querySelector('[data-review-outcome]')?.dataset.reviewOutcome || 'METADATA',
  }));

  function filter() {
    const query = search.value.trim().toLowerCase();
    let shown = 0;
    for (const {card, text, outcome} of rows) {
      const matches = (risk.value === 'all' || card.dataset.risk === risk.value)
        && (!review || review.value === 'all' || outcome === review.value)
        && text.includes(query);
      card.hidden = !matches;
      if (matches) shown++;
    }
    count.textContent = '显示 ' + shown + ' / ' + rows.length + ' 条';
    empty.hidden = shown > 0 || rows.length === 0;
    reset.disabled = !search.value && risk.value === 'all' && (!review || review.value === 'all');
  }

  search.addEventListener('input', filter);
  risk.addEventListener('change', filter);
  review?.addEventListener('change', filter);
  if (review) {
    for (const choice of document.querySelectorAll('button[data-review-choice]')) {
      choice.addEventListener('click', () => {
        search.value = '';
        risk.value = 'all';
        review.value = choice.dataset.reviewChoice;
        filter();
        const heading = document.getElementById('results-heading');
        heading.focus({preventScroll: true});
        heading.scrollIntoView({block: 'start'});
      });
      choice.disabled = false;
    }
  }
  function resetFilters() {
    search.value = '';
    risk.value = 'all';
    if (review) review.value = 'all';
    filter();
  }
  reset.addEventListener('click', () => {
    resetFilters();
    search.focus();
  });
  function revealRecord(hash) {
    const target = document.getElementById(hash.slice(1));
    if (target?.matches('.citation-card[hidden]')) resetFilters();
  }
  document.querySelector('.masthead').addEventListener('click', event => {
    const link = event.target.closest('a[data-sky-link]');
    if (link && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) revealRecord(link.hash);
  });
  window.addEventListener('hashchange', () => revealRecord(window.location.hash));
  document.getElementById('print-report').addEventListener('click', () => window.print());
  filter();
  document.querySelectorAll('[data-interactive]').forEach(control => { control.hidden = false; });
})();
