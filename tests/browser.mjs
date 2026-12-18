// Explicit disposable deployment only. Credentials arrive on stdin and stay in memory.
import { createHmac } from 'node:crypto';
import { chromium } from '../../xarionix-web/node_modules/playwright/index.mjs';

let input = '';
for await (const chunk of process.stdin) input += chunk;
const state = JSON.parse(input);
const browser = await chromium.launch({ headless: true });
try {
  for (const [name, user] of Object.entries(state.users)) {
    const context = await browser.newContext();
    const page = await context.newPage();
    page.on('response', response => {
      if (response.status() >= 400) console.log('HTTP', response.status(), new URL(response.url()).pathname);
    });
    await page.goto(state.origin + '/login');
    const pending = page.waitForRequest((r) => r.url().startsWith(state.issuer + '/protocol/openid-connect/auth'));
    await page.getByRole('button', { name: 'Войти через Keycloak' }).click();
    const authorization = new URL((await pending).url());
    if (authorization.searchParams.get('code_challenge_method') !== 'S256') throw new Error('PKCE required');
    await page.locator('#username').fill(name);
    await page.locator('#password').fill(user.password);
    await page.locator('#kc-login').click();
    await page.locator('#otp').waitFor();
    const before = Math.floor(Date.now() / 30000);
    while (Math.floor(Date.now() / 30000) === before) await page.waitForTimeout(200);
    const counter = Buffer.alloc(8);
    counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
    const digest = createHmac('sha1', user.otp).update(counter).digest();
    const offset = digest[19] & 15;
    const otp = ((digest.readUInt32BE(offset) & 0x7fffffff) % 1000000).toString().padStart(6, '0');
    await page.locator('#otp').fill(otp);
    await page.locator('#kc-login').click();
    try {
      await page.waitForURL('**/dashboard', { timeout: 30000 });
    } catch {
      console.log('Login stopped at', new URL(page.url()).pathname);
      await page.screenshot({ path: 'state/browser-failure.png', mask: [page.locator('#username'),page.locator('#password'),page.locator('#otp')] });
      throw new Error('Login flow did not reach dashboard');
    }
    if (name === state.admin) {
      await page.locator('a[href="/admin/modules/installations"]').first().click();
      try {
        await page.getByRole('heading', { name: 'Установленные модули', exact: true }).waitFor();
      } catch {
        console.log('Admin stopped at', new URL(page.url()).pathname);
        await page.screenshot({ path: 'state/browser-admin-failure.png' });
        throw new Error('Platform administration did not open');
      }
    } else {
      if (await page.locator('a[href^="/admin/"]').count()) throw new Error('Administration visible to member');
      await page.goto(state.origin + '/admin/modules');
      await page.waitForURL(/(unavailable|login)/, { timeout: 15000 });
    }
    await context.close();
    console.log('PKCE + OTP + platform authorization passed for ' + (name === state.admin ? 'admin' : 'member'));
  }
} finally {
  await browser.close();
}
