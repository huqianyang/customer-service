/**
 * 学员端入口：创建 Vue 应用，挂载路由，引入全局样式。
 */
import { createApp } from 'vue'
import App from './App.vue'
import { router } from './router.js'
import './styles.css'

createApp(App).use(router).mount('#app')
