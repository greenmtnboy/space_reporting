import { createRouter, createWebHistory } from 'vue-router'
import CosmosView from '../views/CosmosView.vue'
import TimelineView from '../views/TimelineView.vue'
import RocketsView from '../views/RocketsView.vue'
import SatellitesView from '../views/SatellitesView.vue'
import EnginesView from '../views/EnginesView.vue'
import ChatView from '../views/ChatView.vue'
import InfoView from '../views/InfoView.vue'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      path: '/',
      name: 'cosmos',
      component: CosmosView,
    },
    {
      path: '/timeline',
      name: 'timeline',
      component: TimelineView,
    },
    {
      path: '/rockets',
      name: 'rockets',
      component: RocketsView,
    },
    {
      path: '/satellites',
      name: 'satellites',
      component: SatellitesView,
    },
    {
      path: '/engines',
      name: 'engines',
      component: EnginesView,
    },
    {
      path: '/chat',
      name: 'chat',
      component: ChatView,
    },
    {
      path: '/info',
      name: 'info',
      component: InfoView,
    },
  ],
})

export default router
