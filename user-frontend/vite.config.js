/**
 * Vite 配置（学员端 user-frontend）。
 *
 * - plugin-vue：让 Vite 能编译 .vue 单文件组件。
 * - test 段：vitest 复用本文件，测试环境用 jsdom（在 Node 里模拟浏览器的 window / localStorage）。
 * - 开发端口 5173 写在 package.json 的 dev 脚本里（SPEC-01 §1）。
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
