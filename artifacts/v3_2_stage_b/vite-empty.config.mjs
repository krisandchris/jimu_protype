export default {
  esbuild: { jsx: 'automatic' },
  server: { host: '127.0.0.1', port: 23864, strictPort: true, proxy: { '/api': 'http://127.0.0.1:23865' } },
};
