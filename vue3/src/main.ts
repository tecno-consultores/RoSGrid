// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)

import { createApp } from 'vue';
import { createPinia } from 'pinia';
import App from './App.vue';
import { router } from './router';
import { captureVueAppError, useDiagnosticsCollector } from './composables/useDiagnosticsCollector';
import './assets/themes.css';
import 'leaflet/dist/leaflet.css';

const app = createApp(App);
const pinia = createPinia();

useDiagnosticsCollector();

app.config.errorHandler = (err, _instance, info) => {
  captureVueAppError(err, info);
};

app.use(pinia);
app.use(router);

app.mount('#app');
