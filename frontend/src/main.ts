import { createApp } from 'vue'
import App from './App.vue'
import './style.css'
import './layout.css'
import './forms.css'

import { installControls } from './ui'
createApp(App).use(installControls).mount('#app')
