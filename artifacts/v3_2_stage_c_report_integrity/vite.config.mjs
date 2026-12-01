const backend = process.env.JIMU_STAGE_C_API ?? 'http://127.0.0.1:24061';
export default {
  esbuild: { jsx: 'automatic' },
  server: { host: '127.0.0.1', port: Number(process.env.JIMU_STAGE_C_WEB_PORT ?? '24062'), strictPort: true,
    proxy: { '/api': backend } },
};
