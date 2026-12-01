export default {
  esbuild: { jsx: 'automatic' },
  server: { host: '127.0.0.1', port: 23866, strictPort: true, proxy: { '/api': 'http://127.0.0.1:23867' } },
};
