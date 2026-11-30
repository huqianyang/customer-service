/**
 * Vite 配置（管理端 admin-frontend）。与学员端相同：plugin-vue 编译 .vue；vitest 用 jsdom 模拟浏览器。
 * 开发端口 5174 写在 package.json 的 dev 脚本里（SPEC-01 §1）。
 */
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  test: {
    environment: 'jsdom',
    globals: true,
  },
})
