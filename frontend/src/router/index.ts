import { createRouter, createWebHistory } from 'vue-router'

import CrossDashboard from '@/views/CrossDashboard.vue'
import Overview from '@/views/Overview.vue'
import VerificationView from '@/views/VerificationView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/cross', name: 'cross-dashboard', component: CrossDashboard },
    { path: '/verification', name: 'verification', component: VerificationView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router