import { request } from './client.js'

/**
 * HomeView（首页）的接口层。
 * 首页只关心后端是否活着；具体业务数据在进入工作台后再拉。
 */
export const homeViewApi = {
  getHealth() {
    return request('/health')
  },
}
