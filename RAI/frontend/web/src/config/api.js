// By default the API runs on the computer that serves this page, so other LAN devices reach it too.
export const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || `http://${window.location.hostname}:8000`
).replace(/\/+$/, '');
