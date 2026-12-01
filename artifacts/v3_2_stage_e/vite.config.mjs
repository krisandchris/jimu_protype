export default {
  esbuild: { jsx: 'automatic' },
  server: {
    host: '127.0.0.1',
    port: Number(process.env.JIMU_STAGE_E_WEB_PORT),
    strictPort: true,
    watch: null,
    hmr: false,
    proxy: { '/api': process.env.JIMU_STAGE_E_API },
  },
};
