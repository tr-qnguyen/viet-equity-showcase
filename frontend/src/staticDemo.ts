// Online demo (GitHub Pages): built with `vite build --mode demo`, the app reads API answers recorded from the demo database
// (scripts/record_static_demo.py) instead of calling the Python API. Same file-name rule on both sides.
export const STATIC = import.meta.env.VITE_STATIC === "1";

// Key = the URL as the browser sends it (percent-encoded), minus "/api/v1/", with every other character spelled out.
export const staticKey = (path: string) => {
  const u = new URL("/api/v1" + path, "http://demo.invalid");
  return (u.pathname + u.search).replace(/^\/api\/v1\//, "").replace(/[^A-Za-z0-9._-]/g, (c) => "_" + c.charCodeAt(0).toString(16));
};

export const staticUrl = (path: string) => `${import.meta.env.BASE_URL}api/${staticKey(path)}.json`;

export const STATIC_MISSING = "Not part of the online demo (5 companies, read-only snapshot). Run the project locally to see it.";
