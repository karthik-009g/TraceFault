import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir:"./tests",
  workers:1,
  fullyParallel:false,
  retries:0,
  timeout:60000,
  reporter:[["list"],["json",{outputFile:process.env.TRACEFAULT_BROWSER_REPORT || "browser-results.json"}]],
  use:{baseURL:"http://127.0.0.1:8765",browserName:"chromium",viewport:{width:1440,height:900},acceptDownloads:true,trace:"off",video:"off",screenshot:"off"},
});
