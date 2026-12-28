/**
 * DeployEase shared frontend utilities.
 * Handles CSRF-protected fetch, toast notifications, escaping (XSS safety),
 * status pills, date formatting, and responsive sidebar controls.
 */
const DE = {
  getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : '';
  },

  async api(url, options = {}) {
    const headers = Object.assign(
      {
        'Accept': 'application/json',
        'X-CSRFToken': this.getCsrfToken(),
      },
      options.headers || {}
    );
    if (options.body && typeof options.body === 'object' && !(options.body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(options.body);
    }
    const resp = await fetch(url, Object.assign({ credentials: 'same-origin' }, options, { headers }));
    let data = {};
    try {
      data = await resp.json();
    } catch (_) {
      data = {};
    }
    if (!resp.ok) {
      const err = new Error(data.error || `Request failed (${resp.status})`);
      err.status = resp.status;
      err.data = data;
      throw err;
    }
    return data;
  },

  esc(value) {
    if (value === null || value === undefined) return '';
    return String(value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  },

  toast(message, type = 'info') {
    let container = document.getElementById('deToastContainer');
    if (!container) {
      container = document.createElement('div');
      container.id = 'deToastContainer';
      container.className = 'toast-container-de';
      document.body.appendChild(container);
    }
    const icons = {
      success: 'bi-check-circle-fill text-success',
      danger: 'bi-x-circle-fill text-danger',
      warning: 'bi-exclamation-triangle-fill text-warning',
      info: 'bi-info-circle-fill text-primary',
    };
    const el = document.createElement('div');
    el.className = `toast-de ${type}`;
    el.innerHTML = `<div class="d-flex align-items-start gap-2">
      <i class="bi ${icons[type] || icons.info} mt-1"></i>
      <div class="flex-grow-1">${this.esc(message)}</div>
      <button type="button" class="btn-close btn-close-sm ms-2" aria-label="Close"></button>
    </div>`;
    el.querySelector('.btn-close').onclick = () => el.remove();
    container.appendChild(el);
    setTimeout(() => el.remove(), 4500);
  },

  statusBadge(status) {
    const raw = status || 'Unknown';
    const slug = raw.toLowerCase().replace(/[^a-z0-9]+/g, '-');
    const animated = ['pending', 'validating', 'provisioning', 'installing', 'deploying', 'health-checking', 'rolling-back'].includes(slug);
    return `<span class="status-pill status-${slug}"><span class="pulse-dot ${animated ? 'animated' : ''}"></span>${this.esc(raw)}</span>`;
  },

  formatDate(iso) {
    if (!iso) return '—';
    const d = new Date(iso.endsWith('Z') ? iso : iso + 'Z');
    if (isNaN(d.getTime())) return iso;
    return d.toLocaleString(undefined, {
      year: 'numeric', month: 'short', day: 'numeric',
      hour: '2-digit', minute: '2-digit',
    });
  },

  toggleSidebar(open) {
    const sidebar = document.getElementById('deSidebar');
    const backdrop = document.getElementById('deSidebarBackdrop');
    if (!sidebar) return;
    if (open === undefined) {
      sidebar.classList.toggle('open');
      if (backdrop) backdrop.classList.toggle('open');
    } else {
      sidebar.classList.toggle('open', open);
      if (backdrop) backdrop.classList.toggle('open', open);
    }
  },

  async refreshUnreadBell() {
    const badge = document.getElementById('navUnreadBadge');
    const list = document.getElementById('navNotifDropdownList');
    if (!badge) return;
    try {
      const res = await this.api('/api/notifications');
      const count = res.unread_count || 0;
      badge.textContent = count > 9 ? '9+' : String(count);
      badge.classList.toggle('d-none', count === 0);
      if (list) {
        if (!res.notifications.length) {
          list.innerHTML = `<div class="p-3 text-center text-muted small">No notifications yet.</div>`;
        } else {
          list.innerHTML = res.notifications.slice(0, 5).map(n => `
            <a href="${n.deployment_id ? '/deployments/' + n.deployment_id : '/notifications'}"
               class="dropdown-item py-2 px-3 border-bottom ${n.is_read ? '' : 'bg-light'}">
              <div class="fw-semibold small text-wrap">${this.esc(n.title)}</div>
              <div class="text-muted text-wrap" style="font-size:.76rem">${this.esc(n.message)}</div>
            </a>`).join('');
        }
      }
    } catch (_) { /* silent when unauthenticated */ }
  },
};

document.addEventListener('DOMContentLoaded', () => {
  if (document.getElementById('navUnreadBadge')) {
    DE.refreshUnreadBell();
    setInterval(() => DE.refreshUnreadBell(), 30000);
  }
});
