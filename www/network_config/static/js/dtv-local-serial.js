'use strict';
// Never show an expired response from browser history, a suspended tab, or a cache.
(() => {
  const receipt = document.getElementById('dtv-local-receipt');
  const message = document.getElementById('dtv-local-message');
  if (!receipt || !message) return;

  const budgetMs = Number(receipt.dataset.validMs);
  // From navigation (before the producer did the read), not from script startup.
  const born = performance.timeOrigin;
  const timeLeft = () => Math.min(budgetMs, 15000) -
    Math.max(performance.now(), Date.now() - born);
  const clear = () => {
    receipt.hidden = true;
    receipt.textContent = '';
    message.hidden = false;
  };
  window.addEventListener('pagehide', clear);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden || timeLeft() <= 0) clear();
  });
  window.addEventListener('focus', () => {
    if (timeLeft() <= 0) clear();
  });
  if (!Number.isFinite(budgetMs) || !Number.isFinite(born) || document.hidden || timeLeft() <= 0) {
    clear();
    return;
  }
  receipt.hidden = false;
  message.hidden = true;
  setTimeout(clear, timeLeft());
})();
