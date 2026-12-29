import { createApp } from "vue";
import App from "./App.vue";
import { migrateAndCleanStorage } from "./utils/storageMigration.js";
import "./style.css";
import "./dialogs.css";

// 启动前先执行幂等缓存无损迁移与登录/漫画垃圾键清理
migrateAndCleanStorage();

createApp(App).mount("#app");
