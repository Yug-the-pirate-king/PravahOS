(() => {
  const nativeFetch = window.fetch.bind(window);
  window.fetch = (resource, options = {}) => {
    const url = new URL(typeof resource === 'string' ? resource : resource.url, location.href);
    const method = (options.method || (resource instanceof Request ? resource.method : 'GET')).toUpperCase();
    if (url.origin === location.origin && !['GET','HEAD','OPTIONS'].includes(method)) {
      const headers = new Headers(options.headers || (resource instanceof Request ? resource.headers : {}));
      const cookie = document.cookie.split('; ').find(part => part.startsWith('csrftoken='));
      if (cookie) headers.set('X-CSRFToken', decodeURIComponent(cookie.split('=')[1]));
      options = {...options, headers};
    }
    return nativeFetch(resource, options);
  };
})();

window.escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, character => ({
  '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
})[character]);
