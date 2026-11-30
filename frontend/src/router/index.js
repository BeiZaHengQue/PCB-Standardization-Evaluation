import { createRouter, createWebHashHistory } from 'vue-router'
import HomeView from '../views/HomeView.vue'
import MobileCaptureView from '../views/MobileCaptureView.vue'
import WorkspaceView from '../views/WorkspaceView.vue'
import OverviewView from '../views/workspace/OverviewView.vue'
import KitsView from '../views/workspace/KitsView.vue'
import KitDetailView from '../views/workspace/KitDetailView.vue'
import KitSetupView from '../views/workspace/KitSetupView.vue'
import DetectionView from '../views/workspace/DetectionView.vue'
import AnnotateView from '../views/workspace/AnnotateView.vue'
import ReportsView from '../views/workspace/ReportsView.vue'
import DetectionReportView from '../views/workspace/DetectionReportView.vue'
import DetectionReviewView from '../views/workspace/DetectionReviewView.vue'

const routes = [
  {
    path: '/',
    name: 'home',
    component: HomeView,
    meta: { title: '目利工坊' },
  },
  {
    path: '/c/:token',
    name: 'mobile-capture',
    component: MobileCaptureView,
    meta: { title: '手机上传' },
  },
  {
    path: '/workspace',
    name: 'workspace',
    component: WorkspaceView,
    redirect: { name: 'workspace-overview' },
    meta: { sidebar: true, title: '检测工作台' },
    children: [
      {
        path: 'overview',
        name: 'workspace-overview',
        component: OverviewView,
        meta: { title: '概览' },
      },
      {
        path: 'kits',
        name: 'workspace-kits',
        component: KitsView,
        meta: { title: '套件库' },
      },
      {
        path: 'kits/:kitId/setup',
        redirect: (to) => ({
          name: 'workspace-kit-setup',
          params: { kitId: to.params.kitId, step: 'upload' },
        }),
      },
      {
        path: 'kits/:kitId/setup/:step',
        name: 'workspace-kit-setup',
        component: KitSetupView,
        meta: { title: '创建套件' },
      },
      {
        path: 'kits/:kitId',
        name: 'workspace-kit-detail',
        component: KitDetailView,
        meta: { title: '套件详情' },
      },
      {
        path: 'detection',
        name: 'workspace-detection',
        component: DetectionView,
        meta: { title: '开始检测' },
      },
      {
        path: 'annotate',
        name: 'workspace-annotate',
        component: AnnotateView,
        meta: { title: '标注查看' },
      },
      {
        path: 'reports',
        name: 'workspace-reports',
        component: ReportsView,
        meta: { title: '检测报告' },
      },
      {
        path: 'reports/:kitId/:recordId',
        name: 'workspace-detection-report',
        component: DetectionReportView,
        meta: { title: '检测报告' },
      },
      {
        path: 'reports/:kitId/:recordId/review',
        name: 'workspace-detection-review',
        component: DetectionReviewView,
        meta: { title: '人工审核' },
      },
    ],
  },
  {
    path: '/:pathMatch(.*)*',
    redirect: '/',
  },
]

const router = createRouter({
  history: createWebHashHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})

router.afterEach((to) => {
  document.title = to.meta?.title ? `${to.meta.title} · 目利工坊` : '目利工坊'
})

export default router
