/* omher download links for /desktop/download/. Same lookup as the home page's inline script: the newest non-draft
   omher-v* release from the GitHub releases API. Each [data-asset] link in [data-omher-dl] points at
   omher-<version>-<asset> on that release, else the release page; when the API fails the links keep their
   releases?q=omher fallback. */
(() => {
  const row = document.querySelector('[data-omher-dl]'); if (!row) return;
  const note = document.querySelector('[data-omher-version]');
  const key = t => { const m = /^omher-v(\d+)\.(\d+)\.(\d+)(-.+)?$/.exec(t) || []; return [+m[1] || 0, +m[2] || 0, +m[3] || 0, m[4] ? 0 : 1]; };
  const newer = (a, b) => { const x = key(a), y = key(b); for (let i = 0; i < 4; i++) if (x[i] !== y[i]) return x[i] > y[i]; return false; };
  fetch('https://api.github.com/repos/rlaope/oh-my-hermes/releases?per_page=100', {headers:{Accept:'application/vnd.github+json'}})
    .then(r => r.ok ? r.json() : null)
    .then(list => {
      const rel = (Array.isArray(list) ? list : []).filter(r => !r.draft && /^omher-v\d/.test(r.tag_name || '')).reduce((m, r) => !m || newer(r.tag_name, m.tag_name) ? r : m, null);
      if (!rel) return;
      const v = rel.tag_name.slice(7), assets = rel.assets || [];
      row.querySelectorAll('[data-asset]').forEach(a => {
        const f = assets.find(x => x.name === 'omher-' + v + '-' + a.dataset.asset);
        if (f) a.href = f.browser_download_url; else if (rel.html_url) a.href = rel.html_url;
      });
      row.dataset.version = v;
      if (note) note.textContent = 'Newest release: omher ' + v + '.';
    }).catch(() => {});
})();
