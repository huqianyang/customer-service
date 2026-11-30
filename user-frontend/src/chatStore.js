/**
 * 聊天状态（占位版，M4.5 替换为完整实现）。
 * 目前只有"浮窗是否打开"一个状态，路由 /chat 需要用它。
 */
import { reactive } from 'vue'

export const chat = reactive({ open: false })
