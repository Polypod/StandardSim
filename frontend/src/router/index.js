import { createRouter, createWebHistory } from 'vue-router'
import Home from '../views/Home.vue'
import Process from '../views/MainView.vue'
import ReportView from '../views/ReportView.vue'
import MeetingView from '../views/MeetingView.vue'

const routes = [
  {
    path: '/',
    name: 'Home',
    component: Home
  },
  {
    path: '/process/:projectId',
    name: 'Process',
    component: Process,
    props: true
  },
  {
    path: '/meeting/:simulationId',
    name: 'Meeting',
    component: MeetingView,
    props: true
  },
  {
    path: '/report/:reportId',
    name: 'Report',
    component: ReportView,
    props: true
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

export default router
