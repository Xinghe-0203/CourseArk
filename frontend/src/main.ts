import { createApp } from "vue";
import App from "./App.vue";
import { router } from "./router";
import "./style.css";
const app = createApp(App).use(router);
// 在挂载主界面之前确定初始路由，避免迷你监控窗误触发主界面的打开事件。
void router.isReady().then(() => app.mount("#app"));
