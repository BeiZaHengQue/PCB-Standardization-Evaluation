import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

// /api 反代到后端，开发期本机和手机访问 Vite 都不涉及跨域。
export default defineConfig({
  plugins: [vue()],
  server: {
    host: '0.0.0.0',
    port: 5173,
    // 后端手机扫码页固定 302 到 5173；端口被占用时必须失败，不能自动漂移。
    strictPort: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8765',
        changeOrigin: true,
      },
    },
  },
})
