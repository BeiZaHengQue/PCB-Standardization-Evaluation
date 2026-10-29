import { request, toQuery } from './client.js'

/**
 * OverviewView（概览）的接口层。
 * 只做汇总：最近套件、最近任务、能力摘要。
 */
export const overviewViewApi = {
  listKits(params = { limit: 5 }) {
    return request(`/kits${toQuery(params)}`)
  },

  listJobs(params = { limit: 5 }) {
    return request(`/jobs${toQuery(params)}`)
  },

  getCapabilities() {
    return request('/system/capabilities')
  },
}
