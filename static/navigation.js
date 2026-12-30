(() => {
  const physical = location.pathname.startsWith('/hardware');
  const model = location.pathname.startsWith('/hardware/model');
  const sidebar = document.querySelector('aside.sidebar, aside.system-sidebar');
  if (!sidebar) return;
  sidebar.className = 'system-sidebar';
  sidebar.setAttribute('aria-label', 'Điều hướng hệ thống');
  const items = [['monitor','◉','Giám sát giả lập'],['experiments','▤','Kết quả mô hình'],['dataset','▥','Dữ liệu & phương pháp']];
  const simulationLinks = items.map(([id, icon, label]) => physical
    ? `<a class="system-link" href="/#${id}"><span aria-hidden="true">${icon}</span>${label}</a>`
    : `<button class="system-link nav${id === 'monitor' ? ' active' : ''}" data-tab="${id}"><span aria-hidden="true">${icon}</span>${label}</button>`).join('');
  sidebar.innerHTML = `<a class="system-brand" href="/"><span class="system-brand-mark" aria-hidden="true">◇</span><span>OUTLIER<span class="system-brand-small">RESEARCH LAB</span></span></a>
    <div class="system-nav-label">THỰC NGHIỆM GIẢ LẬP</div>${simulationLinks}
    <div class="system-nav-label hardware">THỰC NGHIỆM THIẾT BỊ THẬT</div>
    <a class="system-link${physical && !model ? ' active' : ''}" href="/hardware/"><span aria-hidden="true">◉</span>Dữ liệu ESP32–SHT31</a>
    <a class="system-link${model ? ' active' : ''}" href="/hardware/model/"><span aria-hidden="true">▤</span>Kết quả IF / LSTM</a>
    <div class="system-sidebar-bottom"><span class="system-pill">LOCAL PROTOTYPE</span><p>Giả lập và thiết bị thật<br>Isolation Forest / LSTM AE</p><a href="/docs">Tài liệu API</a></div>`;
  function markCurrent() {
    sidebar.querySelectorAll('.system-link').forEach(node => {
      if (node.classList.contains('active')) node.setAttribute('aria-current', 'page');
      else node.removeAttribute('aria-current');
    });
  }
  sidebar.addEventListener('click', event => {
    const button = event.target.closest('button[data-tab]');
    if (button) { history.replaceState(null, '', '#' + button.dataset.tab); queueMicrotask(markCurrent); }
  });
  markCurrent();
  window.addEventListener('DOMContentLoaded', () => {
    if (!physical) {
      const id = location.hash.slice(1);
      const button = [...sidebar.querySelectorAll('button[data-tab]')].find(node => node.dataset.tab === id);
      if (button) button.click();
    }
    markCurrent();
  });
})();
